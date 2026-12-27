"""Run with Python 3.10+ from the device-specific Chat Bridge board folder."""

import argparse
import http.client
import json
import re
import ssl
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def request(path, data=None):
    ctx = ssl.create_default_context(cafile=str(HERE / "ca.crt"))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    config = json.loads((HERE / "network.json").read_text())
    headers = {}
    if (HERE / "device.key").exists():
        token = (HERE / "device.key").read_text(encoding="ascii")
        if not re.fullmatch("[0-9a-f]{64}", token) or (HERE / "client.crt").exists():
            raise RuntimeError("Invalid or conflicting device identity")
        headers["Authorization"] = "Bearer " + token
    else:
        ctx.load_cert_chain(HERE / "client.crt", HERE / "client.key")
    conn = http.client.HTTPSConnection(
        config["host"], config["port"], context=ctx, timeout=8
    )
    try:
        if data is None:
            conn.request("GET", path, headers=headers)
        else:
            conn.request(
                "POST",
                path,
                json.dumps(data),
                {**headers, "Content-Type": "application/json"},
            )
        response = conn.getresponse()
        result = json.loads(response.read())
        if response.status >= 400:
            raise RuntimeError(json.dumps(result))
        return result
    finally:
        conn.close()


def receive(after, seconds=0):
    """Wait for an update from the other client without running any message."""
    deadline = time.monotonic() + seconds
    me = request("/health")["device"]
    while True:
        result = request("/v1/board?after=" + str(after))
        events = result["events"]
        if events:
            after = events[-1]["id"]
        remote = [e for e in events if e["device"] != me]
        if remote or time.monotonic() >= deadline:
            return {"cursor": after, "events": remote, "claims": result["claims"]}
        if len(events) < 100:
            time.sleep(min(2, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["health", "read", "wait", "claim", "note", "release", "done"]
    )
    parser.add_argument("task", nargs="?", default="general")
    parser.add_argument("message", nargs="?", default="")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--seconds", type=int, default=30)
    args = parser.parse_args()
    if args.action == "health":
        result = request("/health")
    elif args.action == "wait":
        result = receive(args.after, min(300, max(0, args.seconds)))
    elif args.action == "read":
        result = request("/v1/board?after=" + str(args.after))
    else:
        result = request(
            "/v1/board", {k: getattr(args, k) for k in ("action", "task", "message")}
        )
    print(json.dumps(result, indent=2))
