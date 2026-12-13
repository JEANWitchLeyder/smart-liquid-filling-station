"""Exercise an actual station through the HTTP command and result boundaries."""
import argparse
import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from filling.config import env


def api(path, data=None):
    url = "http://127.0.0.1:" + env("FILLING_HTTP_PORT", "18080") + "/api" + path
    extra = {}
    body = None
    if data is not None:
        extra = {"Content-Type": "application/json", "X-Filling-Token": env("FILLING_API_TOKEN")}
        body = json.dumps(data).encode()
    try:
        with urlopen(Request(url, data=body, headers=extra), timeout=6) as response:
            return json.load(response)["data"]
    except HTTPError as exc:
        raise RuntimeError(exc.code, json.loads(exc.read())["error"]) from exc


def until(fn, seconds=30):
    timeout = time.monotonic() + seconds
    while time.monotonic() < timeout:
        value = fn()
        if value:
            return value
        time.sleep(0.18)
    raise AssertionError("Expected condition did not arrive")


def ready():
    station = api("/station")
    payload = station.get("payload") or {}
    return station["online"] and not station["active_job_id"] and not payload.get("active_job_id") and station


def start(size=1, mode="fixed", scenario="nominal", model=None):
    until(ready)
    return api("/jobs", {"target_g": 80, "controller": mode, "scenario_id": scenario,
                         "batch_size": size, "model_id": model})


def job_status(job, status, seconds=30):
    return until(lambda: (row := api(f"/jobs/{job}"))["status"] == status and row, seconds)


def command_status(command, status, seconds=10):
    return until(lambda: (row := api(f"/commands/{command}"))["status"] == status and row, seconds)


def fills(job):
    return api("/fills?" + urlencode({"job_id": job, "limit": 100}))["items"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1)
    args = parser.parse_args()
    request = start(args.count)
    job, command = request["job_id"], request["command_id"]
    acknowledgment = command_status(command, "completed")
    assert acknowledgment["detail"]["status"] == "completed"
    result = job_status(job, "completed", args.count * 18)
    items = fills(job)
    assert len(items) == result["completed_count"] == args.count
    assert len({item["id"] for item in items}) == args.count
    assert all(item["origin"] == "simulation" and "true_net_g" not in item for item in items)
    for item in items:
        trace = api(f"/fills/{item['id']}/trace")
        assert len(trace["trace"]) >= 60
        assert any(point[3] for point in trace["trace"])
    print(json.dumps({"job_id": job, "command_id": command, "ack": acknowledgment["status"],
                      "origin": "simulation", "reference_g": [r["reference_net_g"] for r in reversed(items)]}))


if __name__ == "__main__":
    main()
