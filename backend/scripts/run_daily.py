"""Run a command every day at one time, for a server without a scheduler of its own.

Usage (from the backend/ folder):
    python scripts/run_daily.py 03:00 python scripts/refresh_dashboards.py

The time is that of the time zone in TZ. A failed command is reported and runs again the next
day. The install package (install/compose.yml) refreshes the dashboards with it; the live site
uses a GitHub workflow instead.
"""

import datetime as dt
import subprocess
import sys
import time

STEP_SECONDS = 30  # a computer that slept meanwhile (a laptop) runs the command when it wakes up


def next_time(now: dt.datetime, at: dt.time) -> dt.datetime:
    """The next moment, after `now`, at which the clock shows `at` (both without a time zone)."""
    today = dt.datetime.combine(now.date(), at)
    return today if today > now else today + dt.timedelta(days=1)


def main() -> int:
    try:
        at = dt.datetime.strptime(sys.argv[1], "%H:%M").time()
        command = sys.argv[2:]
        if not command:
            raise IndexError
    except (IndexError, ValueError):
        print("Usage: python scripts/run_daily.py HH:MM command [arguments]", file=sys.stderr)
        return 2
    while True:
        due = next_time(dt.datetime.now(), at)
        print(f"Next run: {due:%Y-%m-%d %H:%M} {time.strftime('%Z')}", flush=True)
        while dt.datetime.now() < due:
            time.sleep(STEP_SECONDS)
        result = subprocess.run(command)
        print(f"[{' OK ' if result.returncode == 0 else 'FAIL'}] {' '.join(command)}: exit code {result.returncode}",
              flush=True)


if __name__ == "__main__":
    sys.exit(main())
