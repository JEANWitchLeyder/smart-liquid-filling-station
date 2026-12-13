"""Acceptance checks for a real native stack started with --integration-control."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

import paho.mqtt.client as mqtt

from filling.config import ROOT, canonical, env
from filling.db import connect
from filling.protocol import Envelope, ROOT_TOPIC, date, now
from smoke import api, command_status, fills, job_status, ready, start, until


def check_error(code, fn):
    try:
        fn()
    except RuntimeError as exc:
        assert exc.args[0] == code, exc.args
    else:
        raise AssertionError(f"Expected HTTP {code}")


def action(job, name, **extra):
    response = api(f"/jobs/{job}/commands", {"action": name, **extra})
    return response["command_id"]


def filling(job):
    return until(lambda: any(evt["event_type"] == "telemetry" and evt["job_id"] == job and
                             evt["payload"]["pump_on"] for evt in api("/events/poll")), 8)


def mqtt_publish(role, suffix, payload):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="filling-check-" + str(uuid4()))
    client.username_pw_set(role, env(f"FILLING_{role.upper()}_PASSWORD"))
    client.connect(env("FILLING_MQTT_HOST"), int(env("FILLING_MQTT_PORT")))
    client.loop_start()
    try:
        info = client.publish(ROOT_TOPIC + suffix, payload, qos=1, retain=False)
        info.wait_for_publish(5)
        assert info.is_published()
    finally:
        client.disconnect()
        client.loop_stop()


def replay_command(command_id, expired=False, invalid=False):
    with connect() as db, db.cursor() as cur:
        cur.execute("SELECT * FROM commands WHERE id=%s", (command_id,))
        row = cur.fetchone()
    stamp = lambda value: value.isoformat(timespec="microseconds").replace("+00:00", "") + "Z"
    params = json.loads(row["payload_json"])
    if invalid:
        params["target_g"] = 220
    if expired or invalid:
        command_id = str(uuid4())
        with connect() as db, db.cursor() as cur:
            cur.execute("INSERT INTO commands(id,job_id,action,payload_json,status,expires_at,created_at) "
                        "VALUES (%s,%s,%s,%s,'expired',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6))",
                        (command_id, row["job_id"], row["action"], canonical(params)))
            db.commit()
    event = Envelope().make("command", {
        "command_id": command_id,
        "job_id": row["job_id"], "action": row["action"],
        "issued_at": stamp(row["created_at"]), "parameters": params,
        "expires_at": stamp(now() + timedelta(seconds=-1 if expired else 8)),
    })
    mqtt_publish("gateway", "commands", canonical(event))
    if expired or invalid:
        path = ROOT / json.loads((ROOT / "config/station.json").read_text())["spool"]
        def lookup():
            with sqlite3.connect(path) as spool:
                row = spool.execute("SELECT document FROM acknowledgments WHERE id=?",
                                    (event["payload"]["command_id"],)).fetchone()
            return json.loads(row[0])["payload"] if row else None
        answer = until(lookup, 5)
        assert answer["status"] == ("expired" if expired else "rejected"), answer
        return answer["reason"]


def browser_replay():
    recent = api("/events/poll")
    cursor = recent[-3]["id"]
    expected = [event["id"] for event in recent if event["id"] > cursor]
    with urlopen(Request("http://127.0.0.1:" + env("FILLING_HTTP_PORT") + "/api/events",
                         headers={"Last-Event-ID": str(cursor)}), timeout=6) as stream:
        assert stream.headers["Content-Type"].startswith("text/event-stream")
        assert api("/health")["database"] == "ok"
        actual = []
        while len(actual) < len(expected):
            line = stream.readline().decode()
            if not line:
                break
            if line.startswith("id:"):
                actual.append(int(line.split(":")[1]))
    assert actual == expected
    assert api("/events/poll?after_id=999999999999")[0]["event_type"] == "reset_required"
    return actual


def check_outage():
    request = start(2)
    job = request["job_id"]
    command_status(request["command_id"], "completed")
    filling(job)
    flag = ROOT / ".local/test-stop-broker"
    path = ROOT / json.loads((ROOT / "config/station.json").read_text())["spool"]
    begin = monotonic()
    flag.touch()
    try:
        until(lambda: not api("/station")["online"] or
              (now() - date(api("/station")["last_seen_at"])).total_seconds() > 3,
              8)
        stale_s = monotonic() - begin
        check_error(503, lambda: api("/jobs", {"target_g": 80, "batch_size": 1, "controller": "fixed",
                                              "scenario_id": "nominal"}))
        def spooled():
            with sqlite3.connect(path) as spool:
                events = [json.loads(row[0]) for row in spool.execute("SELECT document FROM queue")]
                return next((event for event in events if event["type"] == "result" and
                             event["payload"]["job_id"] == job), None)
        event = until(spooled, 16)
        assert event["payload"]["reference_net_g"] is not None
    finally:
        flag.unlink(missing_ok=True)
    assert job_status(job, "completed", 30)["completed_count"] == 2
    mqtt_publish("station", "results", canonical(event))
    sleep(0.6)
    assert len({row["id"] for row in fills(job)}) == len(fills(job)) == 2
    with connect() as db, db.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM processed_events WHERE event_id=%s", (event["event_id"],))
        assert cur.fetchone()["n"] == 1
    return {"job": job, "stale_detected_s": round(stale_s, 2), "fills_after_replay": 2}


def check_restart():
    request = start(2)
    job = request["job_id"]
    command_status(request["command_id"], "completed")
    filling(job)
    boot = api("/station")["boot_id"]
    flag = ROOT / ".local/test-stop-station"
    flag.touch()
    try:
        until(lambda: not api("/station")["online"], 10)
    finally:
        flag.unlink(missing_ok=True)
    job_status(job, "interrupted")
    state = until(ready)
    assert state["boot_id"] != boot and not state["payload"]["pump_on"]
    return {"job": job, "status": "interrupted", "pump_on": False}


def main():
    checks = {}
    base = {"target_g": 80, "batch_size": 3, "controller": "fixed", "scenario_id": "nominal"}
    check_error(422, lambda: api("/jobs", {**base, "target_g": 201}))
    check_error(422, lambda: api("/jobs", {**base, "controller": "unknown"}))
    until(ready)
    def attempt():
        try:
            return api("/jobs", base)
        except RuntimeError as exc:
            assert exc.args[0] == 409, exc.args
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [result for result in pool.map(lambda _: attempt(), range(2)) if result is not None]
    assert len(results) == 1
    winner = results[0]
    jid = winner["job_id"]
    command_status(winner["command_id"], "completed")
    checks["concurrent_starts"] = {"accepted_job": jid, "other_http_status": 409}
    checks["worker_validation"] = {"expired": replay_command(winner["command_id"], expired=True),
                                  "range": replay_command(winner["command_id"], invalid=True)}
    replay_command(winner["command_id"])
    assert api("/station")["active_job_id"] == jid
    filling(jid)
    stop = action(jid, "stop_after_current")
    command_status(stop, "accepted")
    command_status(stop, "completed", 25)
    job_status(jid, "stopped")
    assert len(fills(jid)) == 1
    checks["stop_after_current"] = "one stored fill out of three configured"

    request = start(2)
    jid = request["job_id"]
    command_status(request["command_id"], "completed")
    filling(jid)
    abort = command_status(action(jid, "abort"), "completed")
    job_status(jid, "aborted")
    partial = fills(jid)
    assert len(partial) == 1 and partial[0]["status"] == "aborted" and partial[0]["reference_net_g"] is None
    assert abort["detail"]["pump_on"] is False
    checks["abort"] = {"latency_ms": abort["detail"]["communication_latency_ms"], "partial": partial[0]["id"]}
    checks["mqtt_outage"] = check_outage()
    checks["worker_restart"] = check_restart()
    checks["live_faults"] = {}
    for fault, code in (("no_flow", "NO_FLOW"), ("sensor_timeout", "SENSOR_TIMEOUT"), ("settle_timeout", "SETTLE_TIMEOUT")):
        request = start(2, scenario="fault_demo")
        jid = request["job_id"]
        command_status(request["command_id"], "completed")
        if fault != "no_flow":
            filling(jid)
        command_status(action(jid, "inject_fault", fault=fault, duration_s=19), "completed")
        job_status(jid, "fault", 24)
        assert fills(jid)[0]["fault_code"] == code
        until(lambda: api("/station").get("payload", {}).get("fault_job_id") == jid)
        command_status(action(jid, "reset_fault"), "completed")
        until(lambda: (state := api("/station"))["state"] == "IDLE" and ready())
        checks["live_faults"][fault] = code
    checks["sse_replayed_ids"] = browser_replay()
    result = {"origin": "simulation", "checks": checks}
    target = Path("artifacts/reliability.json")
    target.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
