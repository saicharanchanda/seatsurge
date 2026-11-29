"""Print "<critical> <high>" for a Trivy JSON report (used by scripts/scan.sh)."""

import json
import sys


def main() -> None:
    try:
        with open(sys.argv[1], encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, IndexError):
        print("? ?")
        return
    severities = [v["Severity"] for r in data.get("Results") or [] for v in r.get("Vulnerabilities") or []]
    print(severities.count("CRITICAL"), severities.count("HIGH"))


if __name__ == "__main__":
    main()
