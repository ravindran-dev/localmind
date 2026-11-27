"""Bounded Ollama tool loop for the local coding agent."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Iterator
from typing import Any

from backend.jarvis import tools as jarvis_tools
from backend.runtime.manager import runtime_manager

_TOOL_NAMES = {"filesystem.list", "filesystem.read", "filesystem.write", "workspace.search"}
_JSON_FENCE = re.compile(r"```(?:json)?\s*\n([\s\S]*?)\n```", re.I)


def _extract_text_tool_calls(raw_text: str) -> list[dict[str, Any]]:
    """Parse tool calls when a small local model emits JSON in content instead of tool_calls."""
    candidates = _JSON_FENCE.findall(raw_text) or [raw_text.strip()]
    calls: list[dict[str, Any]] = []
    for candidate in candidates:
        text = candidate.strip()
        if not text.startswith("{"):
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            arguments = item.get("arguments")
            if name in _TOOL_NAMES and isinstance(arguments, dict):
                calls.append({"function": {"name": name, "arguments": arguments}})
    return calls


def _tool_schemas() -> list[dict[str, Any]]:
    return [
        {"type": "function", "function": {
            "name": tool["id"], "description": tool["description"],
            "parameters": tool["input_schema"],
        }}
        for tool in jarvis_tools.list_tools("coding") if tool["id"] in _TOOL_NAMES
    ]


def stream_coding_turn(
    model_id: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    workspace_path: str,
) -> Iterator[dict[str, Any]]:
    """Stream model text and validated local filesystem tool results."""
    schemas = _tool_schemas()
    stream_params = inspect.signature(runtime_manager.chat_stream).parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in stream_params.values())
    extra_kwargs: dict[str, Any] = {}
    if has_var_kw or "reasoning_scale" in stream_params:
        extra_kwargs["reasoning_scale"] = "medium"
    if has_var_kw or "task_category" in stream_params:
        extra_kwargs["task_category"] = "coding"

    for _ in range(10):
        assistant_message: dict[str, Any] = {}
        tool_calls: list[dict[str, Any]] = []
        text_parts: list[str] = []
        for line in runtime_manager.chat_stream(
            model_id, messages, max_tokens, 0.2, tools=schemas, **extra_kwargs
        ):
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError(f"Ollama tool turn failed: {event['error']}")
            current = event.get("message", {})
            if current:
                assistant_message = current
            thought = current.get("thinking") or current.get("reasoning_content") or ""
            if thought:
                yield {"event": "thought", "text": thought}
            text = current.get("content", "")
            if text:
                text_parts.append(text)
            if current.get("tool_calls"):
                tool_calls = current["tool_calls"]

        raw_text = "".join(text_parts)
        if not tool_calls and raw_text:
            tool_calls = _extract_text_tool_calls(raw_text)

        if not tool_calls:
            if not text_parts:
                raise RuntimeError("The coding model returned neither text nor a workspace tool call.")
            yield {"event": "token", "text": raw_text}
            return

        if not assistant_message:
            assistant_message = {"role": "assistant", "content": raw_text}
        messages.append(assistant_message)
        for call in tool_calls:
            function = call.get("function", {})
            name = str(function.get("name", ""))
            arguments = function.get("arguments", {})
            try:
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be an object.")
                result = jarvis_tools.invoke(
                    name, arguments, agent_id="coding",
                    context={"workspace_path": workspace_path},
                )
                tool_result = {"status": result.get("status", "completed"),
                               "result": result.get("result", {})}
            except (KeyError, PermissionError, ValueError, OSError, UnicodeError) as exc:
                tool_result = {"status": "failed", "error": str(exc)}
            result_value = tool_result.get("result", {})
            if tool_result.get("error"):
                detail = str(tool_result["error"])
            elif isinstance(result_value, dict) and isinstance(result_value.get("entries"), list):
                detail = f"{len(result_value['entries'])} entries"
            elif isinstance(result_value, dict) and isinstance(result_value.get("content"), str):
                detail = f"Read {len(result_value['content'])} characters"
            elif isinstance(result_value, dict) and result_value.get("written"):
                detail = "File written successfully"
            else:
                detail = str(tool_result.get("status", "completed")).replace("_", " ").title()
            yield {"event": "tool", "name": name,
                   "path": str(arguments.get("path", "")),
                   "status": tool_result["status"], "detail": detail}
            messages.append({"role": "tool", "tool_name": name,
                             "content": json.dumps(tool_result, ensure_ascii=False)})
    raise RuntimeError("The coding agent reached its ten-step workspace tool limit.")
