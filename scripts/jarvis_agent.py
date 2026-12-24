"""Terminal client for the LocalMind task agent."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

AGENT = "/api/jarvis/agent"
MARKS = {"completed": "✓", "failed": "✗", "declined": "–"}


def describe_undo(result: dict[str, Any]) -> str:
    count = result["reverted"]
    text = f"Reversed {count} file change{'s' if count != 1 else ''} from “{result['goal'][:80]}”."
    if result["skipped"]:
        text += "\nLeft alone:\n" + "\n".join(f"- {item}" for item in result["skipped"][:10])
    return text


def describe_routines(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No routines yet. Finish a task, then save it with `routine save NAME`."
    return "\n".join(f"- **{row['name']}** · {len(row['steps'])} step{'s' if len(row['steps']) != 1 else ''} · {row['goal'][:80]}"
                     for row in rows)


def routine_path(name: str) -> str:
    return f"{AGENT}/routines/{urllib.parse.quote(name, safe='')}"


def _ask() -> str:
    if not sys.stdin.isatty():
        print("  Skipped: this needs approval in an interactive terminal.")
        return "no"
    try:
        answer = input("  Allow? [y]es / [a]ll like this / [N]o: ").strip().lower()
    except EOFError:
        return "no"
    return {"y": "yes", "yes": "yes", "a": "all", "all": "all"}.get(answer, "no")


def run(cli: Any, path: str, body: dict[str, Any]) -> int:
    """Stream one task, asking for approval where the server requires it."""
    payload = {"session_id": cli.saved_session() or str(uuid.uuid4()), "workspace_path": str(Path.cwd()), **body}
    request = urllib.request.Request(cli.API + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    progress, event, finished = cli.AgentProgress("Starting"), "", False
    progress.start()
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if line.startswith("event: "):
                    event = line[7:]
                    continue
                if not line.startswith("data: "):
                    continue
                value = json.loads(line[6:])
                if event == "meta":
                    cli.set_session(value["session_id"])
                elif event == "agent":
                    progress.update(value["detail"])
                elif event == "tool":
                    progress.finish()
                    print(f"  {MARKS.get(value['status'], '·')} {value['detail']}")
                    progress = cli.AgentProgress("Thinking about the next step")
                    progress.start()
                elif event == "approval":
                    progress.finish()
                    print("\n" + cli._paint(value["summary"], "yellow", bold=True))
                    if value["detail"]:
                        print("\n".join("    " + item for item in value["detail"].splitlines()))
                    decision = _ask()
                    try:
                        cli.request(f"{AGENT}/approvals/{value['id']}", {"decision": decision})
                    except urllib.error.HTTPError as exc:
                        if exc.code != 404:
                            raise
                        print("  That question expired, so nothing ran.")
                    progress = cli.AgentProgress("Working")
                    progress.start()
                elif event == "token":
                    progress.finish()
                    print("\n" + value["text"])
                elif event == "error":
                    raise RuntimeError(value["error"])
                elif event == "done":
                    finished = True
    finally:
        progress.finish()
    if not finished:
        raise RuntimeError("The task ended before LocalMind reported completion.")
    return 0


def command(cli: Any, args: list[str]) -> int:
    """Handle `do`, `undo` and `routine`."""
    name, rest = args[0].lower(), args[1:]
    if name == "undo":
        try:
            print(describe_undo(cli.request(f"{AGENT}/undo", {})))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            print("There are no file changes to undo.")
        return 0
    trusted = rest[:1] == ["--trust"]
    rest = rest[1:] if trusted else rest
    if name == "do":
        if not rest:
            raise ValueError('Usage: @jarvis do [--trust] "describe the task"')
        return run(cli, AGENT, {"goal": " ".join(rest), "trusted": trusted})
    action, target = (rest[0].lower() if rest else "list"), " ".join(rest[1:])
    if action == "list":
        print(describe_routines(cli.request(f"{AGENT}/routines")))
    elif action == "save" and target:
        saved = cli.request(f"{AGENT}/routines", {"name": target})
        print(f"Saved “{saved['name']}” with {len(saved['steps'])} step(s). Run it with: @jarvis routine run {saved['name']}")
    elif action == "run" and target:
        return run(cli, routine_path(target) + "/run", {"trusted": trusted})
    elif action == "delete" and target:
        cli.request(routine_path(target), method="DELETE")
        print(f"Deleted “{target}”.")
    else:
        raise ValueError("Use @jarvis routine list, save NAME, run NAME, or delete NAME.")
    return 0
