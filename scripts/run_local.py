"""Supervise the project-local native services and shut down process groups."""
import argparse
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from filling.config import ROOT, env
from filling.db import connect
import pymysql


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--integration-control", action="store_true",
                        help="Enable local file controls for broker and worker reliability tests")
    parser.add_argument("--load-study", action="store_true", help="Verify and import the included simulated study")
    args = parser.parse_args()
    os.chdir(ROOT)
    directory = Path(".local")
    if not (directory / "db-ready").exists():
        raise SystemExit("Run scripts/setup-local.sh first.")
    lock = (directory / "stack.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("The stack already has a supervisor.")
    supervisor = directory / "supervisor.pid"
    supervisor.write_text(str(os.getpid()) + "\n")
    children = {}
    descriptors = {}
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    def launch(name, command, overrides=None):
        output = (directory / (name + ".log")).open("a")
        descriptors[name] = output
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   env=dict(os.environ, **(overrides or {})), start_new_session=True)
        children[name] = process

    def halt(name, force=False):
        child = children.pop(name, None)
        if child is None:
            return
        try:
            os.killpg(child.pid, signal.SIGKILL if force else signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        descriptors.pop(name).close()

    mysql_dir = str(directory.resolve())
    php = os.environ["FILL_PHP"]
    port = env("FILLING_HTTP_PORT", "18080")
    services = {
        "broker": [os.environ["FILL_MQTTD"], "-c", ".local/broker/mosquitto.conf"],
        "station": [sys.executable, "-m", "filling", "station", "--config", "config/station.json"],
    }
    try:
        launch("mysql", [os.environ["FILL_MYSQLD"], "--no-defaults",
                         f"--basedir={os.environ['FILL_MYSQL_BASE']}", f"--datadir={mysql_dir}/db",
                         f"--socket={mysql_dir}/mysql.sock", f"--pid-file={mysql_dir}/mysql.pid",
                         "--bind-address=127.0.0.1", f"--port={env('FILLING_DB_PORT')}",
                         "--mysqlx=OFF", "--innodb-buffer-pool-size=64M", "--max-connections=25",
                         "--performance-schema=OFF", "--skip-log-bin"])
        for _ in range(60):
            try:
                with connect():
                    break
            except pymysql.MySQLError:
                if not running or children["mysql"].poll() is not None:
                    raise RuntimeError("MySQL exited. Inspect .local/mysql.log")
                time.sleep(0.3)
        else:
            raise RuntimeError("MySQL did not become ready. Inspect .local/mysql.log")
        subprocess.run([php, "-n", "scripts/migrate.php"], check=True)
        if args.load_study:
            # Import also registers the matching data-only model. Existing IDs are preserved.
            subprocess.run([sys.executable, "-m", "filling", "import-results",
                            "--input", "artifacts/evaluation"], check=True)
        # AI lab models (physics-informed predictor and RL policy). Registration is idempotent.
        for folder in sorted((ROOT / "artifacts/models").glob("ml-*")):
            subprocess.run([sys.executable, "-m", "filling", "register-model", "--model", str(folder)], check=True)
        launch("broker", services["broker"])
        launch("gateway", [sys.executable, "-m", "filling", "gateway", "--config", "config/gateway.json"])
        launch("station", services["station"])
        launch("comparison", [sys.executable, "-m", "filling.comparison"])
        launch("http", [php, "-n", "-S", f"127.0.0.1:{port}", "-t", "backend/public",
                        "backend/public/router.php"], {"PHP_CLI_SERVER_WORKERS": "5"})
        print(f"Liquid Filling Lab · http://127.0.0.1:{port} · Ctrl+C to stop", flush=True)
        while running:
            if args.integration_control:
                for name, cmd in services.items():
                    flag = directory / f"test-stop-{name}"
                    if flag.exists() and name in children:
                        halt(name, force=name == "station")
                    elif not flag.exists() and name not in children:
                        launch(name, cmd)
            for name, child in children.items():
                if child.poll() is not None:
                    raise RuntimeError(f"{name} exited. Inspect .local/{name}.log")
            time.sleep(0.2)
    finally:
        for name in ("http", "comparison", "station", "gateway", "broker", "mysql"):
            halt(name)
        supervisor.unlink(missing_ok=True)


if __name__ == "__main__":
    run()
