"""HTTP routes for the task agent. The chat server supplies session storage."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.database import get_db_connection
from backend.jarvis import autopilot, memory, routines
from backend.runtime.manager import (
    ModelNotFound,
    RuntimeOptions,
    RuntimeUnavailable,
    runtime_manager,
)
from backend.security.trust import trust_layer


class Interrupted(BaseModel):
    prompt: str = Field(max_length=8000)
    heard: str = Field(default="", max_length=4000)


class AgentRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=8000)
    session_id: str = Field(default="", max_length=128)
    workspace_path: str | None = Field(default=None, max_length=4096)
    # Skips approval for file changes that /undo can reverse, and nothing else.
    trusted: bool = False
    # Stream the reply for speech, as the desktop orb does.
    conversational: bool = False
    # The earlier reply someone talked over, and how much of it was audible.
    interrupted: Interrupted | None = None
    # Things people nearby said to each other since the last turn. Never stored.
    overheard: list[str] = Field(default_factory=list, max_length=12)
    chat_model: str | None = Field(default=None, min_length=1, max_length=256)
    runtime_options: RuntimeOptions | None = None


class RoutineRunRequest(BaseModel):
    session_id: str = Field(default="", max_length=128)
    workspace_path: str | None = Field(default=None, max_length=4096)
    trusted: bool = False


class ApprovalRequest(BaseModel):
    decision: Literal["yes", "all", "no"]


class SteerRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class RoutineRequest(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    task_id: str | None = Field(default=None, max_length=64)


def _workspace(value: str | None) -> Path:
    path = Path(value).expanduser() if value else Path.home()
    if not path.is_dir():
        raise HTTPException(status_code=400, detail="The workspace path must be a folder.")
    return path.resolve()


def cut_reply(session_id: str, prompt: str, heard: str) -> bool:
    """Shorten a saved reply to what people heard before they cut in."""
    with closing(get_db_connection()) as conn, conn:
        rows = conn.execute("SELECT id, role, content FROM jarvis_messages WHERE session_id = ? ORDER BY id DESC LIMIT 2",
                            (session_id,)).fetchall()
        if len(rows) < 2 or rows[0]["role"] != "assistant" or rows[1]["content"] != prompt:
            return False
        # The record of what ran stays, whether or not anyone heard it.
        _, marker, receipts = rows[0]["content"].partition("**What ran**")
        conn.execute("UPDATE jarvis_messages SET content = ? WHERE id = ?",
                     (cut_text(heard) + (f"\n\n{marker}{receipts}" if marker else ""), rows[0]["id"]))
        return True


def cut_text(heard: str) -> str:
    return f"{heard} … [interrupted here]" if heard else "[interrupted before answering]"


def create_router(*, ensure_session: Callable[[str, str], str], session_messages: Callable[[str], list[dict[str, str]]],
                  save_turn: Callable[..., None], streaming_response: Callable[[Any], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/jarvis/agent")

    def stream(events: Iterator[dict[str, Any]], session_id: str, prompt: str, model: str):
        def send(event: str, value: dict[str, Any]) -> str:
            return f"event: {event}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"

        def body():
            answer, usage, started = "", {"prompt_tokens": 0, "completion_tokens": 0}, time.monotonic()
            try:
                yield send("meta", {"session_id": session_id, "model": model, "agent": "task",
                                    "context_used": ["current request", "local tools"]})
                for item in events:
                    value = dict(item)
                    kind = value.pop("event")
                    if kind == "waiting":
                        yield ": waiting for approval\n\n"
                        continue
                    if kind == "agent":
                        value["name"] = "Task Agent"
                    elif kind == "token":
                        answer += value["text"]
                    elif kind == "usage":
                        usage = value
                        continue
                    yield send(kind, value)
                save_turn(session_id, prompt, answer, model, usage=usage,
                          generation_ms=round((time.monotonic() - started) * 1000))
                yield send("done", {"session_id": session_id, "model": model, "usage": usage})
            except Exception as exc:
                detail, _ = trust_layer.redact_secrets(str(exc) or exc.__class__.__name__)
                yield send("error", {"error": f"The task stopped: {detail}", "type": exc.__class__.__name__})
            finally:
                # Closing the task records finished changes and frees the model slot.
                events.close()

        return streaming_response(body())

    @router.post("")
    def run_task(req: AgentRequest):
        goal, _ = trust_layer.redact_secrets(req.goal.strip())
        if not goal:
            raise HTTPException(status_code=400, detail="Describe the task.")
        workspace = _workspace(req.workspace_path)
        if req.session_id and (cut := req.interrupted):
            before, _ = trust_layer.redact_secrets(cut.prompt.strip())
            if not cut_reply(req.session_id, before, cut.heard):
                # The reply was still being written, so nothing was saved.
                save_turn(ensure_session(req.session_id, before), before, cut_text(cut.heard), req.chat_model or autopilot.MODEL)
        history = session_messages(req.session_id) if req.session_id else []
        session_id = ensure_session(req.session_id, goal)
        if events := autopilot.shortcut(goal, workspace, trusted=req.trusted):
            return stream(events, session_id, goal, "Saved routine")
        try:
            model = runtime_manager.select_chat_model(req.chat_model or autopilot.MODEL)
        except ModelNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            notes = memory.context()
        except RuntimeError:
            notes = ""
        return stream(autopilot.run(goal, workspace, trusted=req.trusted, memory=notes, history=history,
                                    model=model, options=req.runtime_options,
                                    conversational=req.conversational,
                                    overheard=[trust_layer.redact_secrets(line[:300])[0] for line in req.overheard]),
                      session_id, goal, model)

    @router.post("/approvals/{approval_id}")
    def approve(approval_id: str, req: ApprovalRequest):
        if not autopilot.approvals.decide(approval_id, req.decision):
            raise HTTPException(status_code=404, detail="That question is no longer open.")
        return {"status": "ok"}

    @router.post("/tasks/{task_id}/steer")
    def steer(task_id: str, req: SteerRequest):
        """Correct a task while it works."""
        text, _ = trust_layer.redact_secrets(req.text.strip())
        if not text or not autopilot.running.steer(task_id, text):
            raise HTTPException(status_code=404, detail="That task is no longer running.")
        return {"status": "ok"}

    @router.post("/tasks/{task_id}/stop")
    def stop(task_id: str):
        if not autopilot.running.stop(task_id):
            raise HTTPException(status_code=404, detail="That task is no longer running.")
        return {"status": "ok"}

    @router.get("/tasks")
    def list_tasks():
        return [{key: task[key] for key in ("id", "goal", "status", "steps", "created_at")}
                | {"undoable": bool(task["undo"])} for task in routines.tasks()]

    @router.post("/undo")
    def undo():
        try:
            return autopilot.undo_last()
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/routines")
    def list_routines():
        return routines.routines()

    @router.post("/routines", status_code=201)
    def save_routine(req: RoutineRequest):
        try:
            return routines.save_routine(req.name, req.task_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/routines/{name}/run")
    def run_routine(name: str, req: RoutineRunRequest):
        routine = routines.get_routine(name)
        if not routine:
            raise HTTPException(status_code=404, detail=f"There is no routine called “{name}”.")
        prompt = f"Run routine {routine['name']}"
        return stream(autopilot.replay(routine, _workspace(req.workspace_path), trusted=req.trusted),
                      ensure_session(req.session_id, prompt), prompt, "Saved routine")

    @router.delete("/routines/{name}")
    def delete_routine(name: str):
        if not routines.delete_routine(name):
            raise HTTPException(status_code=404, detail=f"There is no routine called “{name}”.")
        return {"status": "deleted"}

    return router
