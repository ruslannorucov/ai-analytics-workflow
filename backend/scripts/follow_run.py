"""Phase 5 demo: ask a question through the API and watch the live SSE events in the terminal.

Start the API first (from backend/). This script does not log in, so the API runs without logins:
    ACCESS_MODE=open uvicorn app.main:app

Then, in a second terminal:
    python scripts/follow_run.py "Analyze why customer delivery delays increased during the last three months."
    python scripts/follow_run.py --run-id <uuid>     # watch only: replay a past run or follow a running one
    python scripts/follow_run.py --auto-approve "..."

This is what the React UI (Phase 6) will do: POST /runs, open GET /runs/{id}/events,
draw every event, and answer awaiting_approval with POST /runs/{id}/approval.
Only the Python standard library is used, so it shows the plain HTTP underneath.
"""

import argparse
import json
import sys
import textwrap
import urllib.error
import urllib.request

ICONS = {
    "run_started": ">>", "node_started": "->", "node_completed": "ok", "node_failed": "!!",
    "data_passed": "=>", "log": "  ", "awaiting_approval": "??", "approval_received": "<-", "run_completed": "##",
}


def post(api: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        api + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        sys.exit(f"{exc.code} from POST {path}: {exc.read().decode()}")


def events(api: str, run_id: str):
    """Read the SSE stream line by line and yield (event type, data) pairs."""
    request = urllib.request.Request(f"{api}/runs/{run_id}/events", headers={"Accept": "text/event-stream"})
    with urllib.request.urlopen(request) as response:  # no timeout: a paused run can wait a long time
        event_type, data = None, None
        for raw in response:
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("event: "):
                event_type = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
            elif line == "" and data is not None:  # a blank line ends one event
                yield event_type, data
                event_type, data = None, None


def describe(event_type: str, data: dict) -> str:
    payload, node = data["payload"], data["node_id"] or "run"
    text = {
        "run_started": lambda: f"question: {payload['question']} (model {payload['model']})",
        "node_started": lambda: f"{payload['label']} started (attempt {payload['attempt']})",
        "node_completed": lambda: f"{payload['status']}: {payload['summary']} ({payload['tokens']} tokens)",
        "node_failed": lambda: f"{payload['status']}: {payload['error']}",
        "data_passed": lambda: f"{payload['source']} -> {payload['target']}: {payload['label']}",
        "log": lambda: payload["message"],
        "awaiting_approval": lambda: f"waiting for SQL approval ({len(payload['queries'])} queries)",
        "approval_received": lambda: "approved" if payload["approved"] else f"rejected: {payload['feedback'] or '-'}",
        "run_completed": lambda: f"{payload['status']} in {payload['duration_ms']} ms, {payload['total_tokens']} tokens"
        + (f" ({payload['error']})" if payload.get("error") else ""),
    }.get(event_type, lambda: json.dumps(payload)[:200])()
    return f"{data['seq']:>3} {ICONS.get(event_type, '  ')} [{node}] {text}"


def ask(request: dict, auto_approve: bool) -> dict:
    print(f"\n    Approach: {request['approach']}")
    for number, query in enumerate(request["queries"], start=1):
        print(f"\n    -- Query {number}: {query['purpose']}")
        print(textwrap.indent(query["sql"], "       "))
    if auto_approve:
        print("\n    [auto-approve] approved\n")
        return {"approved": True}
    answer = input("\n    Approve? y = yes, n = reject, or type feedback for new SQL: ").strip()
    print()
    if answer.lower() in ("y", "yes"):
        return {"approved": True}
    if answer.lower() in ("", "n", "no"):
        return {"approved": False}
    return {"approved": False, "feedback": answer}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="?", help="The analytical question (omit with --run-id).")
    parser.add_argument("--run-id", help="Watch an existing run (no approval prompt).")
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="API base URL.")
    parser.add_argument("--auto-approve", action="store_true", help="Approve the SQL without asking.")
    args = parser.parse_args()
    if not args.question and not args.run_id:
        parser.error("give a question or --run-id")

    try:
        run_id = args.run_id or post(args.api, "/runs", {"question": args.question})["id"]
        print(f"Run {run_id}\n")
        for event_type, data in events(args.api, run_id):
            print(describe(event_type, data))
            if event_type == "awaiting_approval" and not args.run_id:
                post(args.api, f"/runs/{run_id}/approval", ask(data["payload"], args.auto_approve))
            if event_type == "run_completed":
                print(f"\nFull result: {args.api}/runs/{run_id}")
    except urllib.error.URLError as exc:
        sys.exit(f"Cannot reach the API at {args.api} ({exc.reason}). Is uvicorn running?")
    except KeyboardInterrupt:
        print("\nStopped watching; the run continues on the server.")


if __name__ == "__main__":
    main()
