"""Is the platform itself running? The health check of the container (install/compose.yml).

GET /health also asks every data source. When one of those databases is down, the platform still
runs and the rest of it works, so its container must not count as broken.
"""

import json
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/api/health"


def main() -> int:
    try:
        answer = urllib.request.urlopen(URL, timeout=10)
    except urllib.error.HTTPError as exc:  # 503: something cannot be reached
        answer = exc
    with answer:
        checks = json.load(answer).get("checks", {})
    return 0 if checks.get("run_history_database", {}).get("status") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
