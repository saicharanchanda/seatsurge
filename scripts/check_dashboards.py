"""Run every Prometheus query of the provisioned dashboards against a live Prometheus.

    make up-obs && python scripts/check_dashboards.py [http://127.0.0.1:9090]

Fails (exit 1) on any query error. Empty results are listed but are not errors: a panel can be empty simply
because nothing happened yet (no failures, no expirations).
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DASHBOARDS = Path(__file__).resolve().parents[1] / "deploy" / "compose" / "grafana" / "dashboards"


def main() -> int:
    prometheus = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9090"
    errors, total, empty = 0, 0, []
    for path in sorted(DASHBOARDS.glob("*.json")):
        board = json.loads(path.read_text(encoding="utf-8"))
        for panel in board["panels"]:
            if panel.get("datasource", {}).get("uid") != "prometheus":
                continue
            for target in panel.get("targets", []):
                query = target["expr"].replace("$__range", "1h").replace("$service", "booking")
                total += 1
                url = f"{prometheus}/api/v1/query?query={urllib.parse.quote(query)}"
                try:
                    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - local URL
                        result = json.load(response)["data"]["result"]
                except Exception as exc:  # report every broken query, not just the first
                    errors += 1
                    print(f"ERROR {path.name} / {panel['title']}: {exc}")
                    continue
                if not result:
                    empty.append(f"{path.name} / {panel['title']}")
    print(f"{total} queries, {errors} errors, {len(empty)} with no data right now")
    for item in empty:
        print(f"  empty: {item}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
