"""Steady booking traffic for failure drills: N users loop availability → hold → confirm.

    python scripts/lib/drill_traffic.py --show <show-id> --seconds 60 --users 20

Uses the load-test sessions (loadtest/k6/.sessions.json, from `make loadtest` or
`python -m app.cli loadtest-sessions`). Prints one line per second with the HTTP status codes seen, so you
can watch a drill (stop Redis, restart Postgres, …) and the recovery. Stdlib only.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

SESSIONS = Path(__file__).resolve().parents[2] / "loadtest" / "k6" / ".sessions.json"


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.by_second: dict[int, collections.Counter[str]] = collections.defaultdict(collections.Counter)
        self.bookings: list[str] = []

    def add(self, second: int, label: str) -> None:
        with self.lock:
            self.by_second[second][label] += 1


def call(
    base: str, method: str, path: str, session: dict[str, str], body: object = None, key: str | None = None
) -> tuple[int, dict[str, object]]:
    headers = {
        "Cookie": f"sid={session['sid']}",
        "X-CSRF-Token": session["csrf"],
        "Content-Type": "application/json",
    }
    if key:
        headers["Idempotency-Key"] = key
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return 0, {}


def user(base: str, show: str, session: dict[str, str], stop: float, start: float, stats: Stats) -> None:
    while time.time() < stop:
        status, avail = call(base, "GET", f"/api/booking/shows/{show}/availability", session)
        stats.add(int(time.time() - start), f"avail:{status}")  # bucket by completion time
        if status != 200:
            time.sleep(0.5)
            continue
        taken = set(avail.get("booked", [])) | set(avail.get("held", []))  # type: ignore[arg-type]
        free = [s for s in ALL_SEATS if s not in taken]
        if not free:
            time.sleep(1)
            continue
        status, hold = call(
            base, "POST", "/api/booking/holds", session, {"show_id": show, "seat_ids": [random.choice(free)]}
        )
        stats.add(int(time.time() - start), f"hold:{status}")  # bucket by completion time
        if status != 201:
            time.sleep(0.3)
            continue
        status, booking = call(
            base,
            "POST",
            "/api/booking/bookings",
            session,
            {"hold_id": hold["hold_id"]},
            key=f"drill-{uuid.uuid4().hex}",
        )
        stats.add(int(time.time() - start), f"confirm:{status}")  # bucket by completion time
        if status == 201:
            with stats.lock:
                stats.bookings.append(str(booking["id"]))
        time.sleep(0.2)


ALL_SEATS: list[str] = []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", required=True)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    args = parser.parse_args()

    sessions = json.loads(SESSIONS.read_text(encoding="utf-8"))
    with urllib.request.urlopen(f"{args.base}/api/catalog/shows/{args.show}", timeout=10) as r:
        ALL_SEATS.extend(s["id"] for s in json.loads(r.read())["seats"])
    stats = Stats()
    start = time.time()
    stop = start + args.seconds
    threads = [
        threading.Thread(
            target=user, args=(args.base, args.show, sessions[-(i + 1)], stop, start, stats), daemon=True
        )
        for i in range(args.users)
    ]
    for t in threads:
        t.start()
    printed = 0
    while any(t.is_alive() for t in threads):
        time.sleep(1)
        now = int(time.time() - start)
        while printed < now:
            counts = stats.by_second.get(printed, {})
            print(f"t={printed:3d}s  " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)
            printed += 1
    print(json.dumps({"bookings_created": len(stats.bookings), "booking_ids": stats.bookings}))


if __name__ == "__main__":
    main()
