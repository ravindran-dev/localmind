"""Remember what worked: finished tasks, their undo records, and named routines."""

from __future__ import annotations

import json
import re
import time
from contextlib import closing
from typing import Any

from backend.database import get_db_connection
from backend.jarvis.history import _keywords

_KEEP_TASKS = 200
_NAME = re.compile(r"[\w][\w -]{0,47}")


def save_task(task_id: str, goal: str, status: str, steps: list[dict[str, Any]], undo: list[dict[str, Any]]) -> None:
    with closing(get_db_connection()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO jarvis_agent_tasks VALUES(?,?,?,?,?,?)",
                     (task_id, goal, status, json.dumps(steps), json.dumps(undo), time.time()))
        conn.execute("DELETE FROM jarvis_agent_tasks WHERE id NOT IN "
                     "(SELECT id FROM jarvis_agent_tasks ORDER BY created_at DESC LIMIT ?)", (_KEEP_TASKS,))


def _row(row) -> dict[str, Any]:
    value = dict(row)
    value["steps"] = json.loads(value.pop("steps_json"))
    if "undo_json" in value:
        value["undo"] = json.loads(value.pop("undo_json"))
    return value


def tasks(limit: int = 20) -> list[dict[str, Any]]:
    with closing(get_db_connection()) as conn:
        return [_row(row) for row in conn.execute(
            "SELECT * FROM jarvis_agent_tasks ORDER BY created_at DESC LIMIT ?", (limit,))]


def last_undoable() -> dict[str, Any] | None:
    return next((task for task in tasks(_KEEP_TASKS) if task["undo"] and task["status"] != "undone"), None)


def mark_undone(task_id: str, remaining: list[dict[str, Any]] | None = None) -> None:
    with closing(get_db_connection()) as conn, conn:
        conn.execute("UPDATE jarvis_agent_tasks SET status='undone', undo_json=? WHERE id=?",
                     (json.dumps(remaining or []), task_id))


def _normal(goal: str) -> str:
    return " ".join(re.findall(r"\w+", goal.casefold()))


def times_done(goal: str) -> int:
    return sum(task["status"] == "completed" and bool(task["steps"]) and _normal(task["goal"]) == _normal(goal)
               for task in tasks(_KEEP_TASKS))


def similar(goal: str) -> dict[str, Any] | None:
    """The most similar task that finished and that the user did not undo."""
    words = _keywords(goal)
    best, best_score = None, 0.5
    for task in tasks(_KEEP_TASKS):
        if task["status"] != "completed" or not task["steps"]:
            continue
        other = _keywords(task["goal"])
        score = len(words & other) / len(words | other) if words | other else 0
        if score > best_score:
            best, best_score = task, score
    return best


def experience(goal: str) -> str:
    task = similar(goal)
    if not task:
        return ""
    # File bodies are dropped: the shape of the solution is what transfers.
    steps = [f"{step['tool']} " + json.dumps(
        {key: value[:80] if isinstance(value, str) else value for key, value in step["args"].items()},
        ensure_ascii=False) for step in task["steps"][:8]]
    return (f"A similar earlier task worked: “{task['goal'][:200]}”\n" + "\n".join(steps)
            + "\nReuse the approach if it fits. Check that names and paths suit the current request.")


def save_routine(name: str, task_id: str | None = None) -> dict[str, Any]:
    name = " ".join(name.split()).lower()
    if not _NAME.fullmatch(name):
        raise ValueError("Use letters, numbers, spaces or dashes for the routine name (up to 48).")
    task = next((item for item in tasks(_KEEP_TASKS) if item["steps"] and item["status"] == "completed"
                 and (task_id is None or item["id"] == task_id)), None)
    if not task:
        raise LookupError("There is no finished task to save yet.")
    with closing(get_db_connection()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO jarvis_routines VALUES(?,?,?,?)",
                     (name, task["goal"], json.dumps(task["steps"]), time.time()))
    return {"name": name, "goal": task["goal"], "steps": task["steps"]}


def routines() -> list[dict[str, Any]]:
    with closing(get_db_connection()) as conn:
        return [_row(row) for row in conn.execute("SELECT * FROM jarvis_routines ORDER BY name")]


def get_routine(name: str) -> dict[str, Any] | None:
    return next((item for item in routines() if _normal(item["name"]) == _normal(name)), None)


def delete_routine(name: str) -> bool:
    found = get_routine(name)
    if found:
        with closing(get_db_connection()) as conn, conn:
            conn.execute("DELETE FROM jarvis_routines WHERE name=?", (found["name"],))
    return bool(found)
