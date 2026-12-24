"""Bounded Ollama tool loop for the local coding agent."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterator
from typing import Any

from backend.jarvis import tools as jarvis_tools
from backend.runtime.manager import RuntimeOptions, runtime_manager

_TOOL_NAMES = {"filesystem.list", "filesystem.read"}
_JSON_FENCE = re.compile(r"```(?:json)?\s*\n([\s\S]*?)\n```", re.I)


def _extract_text_tool_calls(raw_text: str, names: Collection[str] = _TOOL_NAMES) -> list[dict[str, Any]]:
    """Parse tool calls when a small local model emits JSON in content instead of tool_calls."""
    fenced = _JSON_FENCE.fullmatch(raw_text.strip())
    candidates = [fenced[1] if fenced else raw_text.strip()]
    calls: list[dict[str, Any]] = []
    for candidate in candidates:
        text = candidate.strip()
        if not text.startswith(("{", "[")):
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
            if name in names and isinstance(arguments, dict):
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
    reasoning_scale: float | str | None = None,
    *,
    runtime_options: RuntimeOptions | None = None,
    tool_rounds: int = 5,
) -> Iterator[dict[str, Any]]:
    """Stream model text and validated local filesystem tool results."""
    schemas = _tool_schemas()
    messages = list(messages)
    seen_calls: set[str] = set()
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    runtime_kwargs = {"runtime_options": runtime_options} if runtime_options else {}
    for step in range(tool_rounds + 1):
        tool_calls: list[dict[str, Any]] = []
        text_parts: list[str] = []
        done = streaming = False
        # Leave the final request for synthesis, even if the model wants more reads.
        active_tools = schemas if step < tool_rounds else None
        for line in runtime_manager.chat_stream(
            model_id, messages, max_tokens, 0.2, tools=active_tools,
            reasoning_scale=reasoning_scale if reasoning_scale is not None else "off",
            task_category="coding",
            **runtime_kwargs,
        ):
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError(f"Ollama tool turn failed: {event['error']}")
            current = event.get("message") or {}
            thought = current.get("thinking") or current.get("reasoning_content")
            if thought:
                yield {"event": "thought", "text": thought}
            if current.get("content"):
                text_parts.append(current["content"])
                # Small models sometimes write a tool call as JSON text. Anything
                # else is the answer, so show it as it arrives.
                if streaming:
                    yield {"event": "token", "text": current["content"]}
                elif (opening := "".join(text_parts).lstrip()) and not opening.startswith(("{", "[", "`")):
                    streaming = True
                    yield {"event": "token", "text": opening}
            tool_calls.extend(current.get("tool_calls") or [])
            if event.get("done"):
                done = True
                usage["prompt_tokens"] += event.get("prompt_eval_count", 0)
                usage["completion_tokens"] += event.get("eval_count", 0)

        if not done:
            raise RuntimeError("Ollama disconnected during the workspace turn.")
        raw_text = "".join(text_parts)
        if not tool_calls and raw_text and not streaming:
            fallback_calls = _extract_text_tool_calls(raw_text)
            if fallback_calls:
                tool_calls = fallback_calls
                raw_text = ""

        if not tool_calls:
            if not raw_text.strip():
                raise RuntimeError("The model returned neither an answer nor a workspace tool call.")
            if not streaming:
                yield {"event": "token", "text": raw_text}
            yield {"event": "usage", **usage}
            return
        if not active_tools:
            raise RuntimeError("The workspace read limit was reached before the model answered.")

        if streaming:
            yield {"event": "token", "text": "\n\n"}
        tool_calls = tool_calls[:3]
        messages.append({"role": "assistant", "content": raw_text,
                         "tool_calls": tool_calls})
        for call in tool_calls:
            function = call.get("function", {})
            name = str(function.get("name", ""))
            arguments = function.get("arguments", {})
            try:
                if name not in _TOOL_NAMES:
                    raise PermissionError("This tool turn only allows workspace reads.")
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be an object.")
                signature = json.dumps([name, arguments], sort_keys=True)
                if signature in seen_calls:
                    raise ValueError("This read already ran. Use its result or another path or offset.")
                seen_calls.add(signature)
                result = jarvis_tools.invoke(
                    name, arguments, agent_id="coding", context={"workspace_path": workspace_path},
                )
                tool_result = {"status": result["status"], "result": result["result"]}
            except (KeyError, PermissionError, ValueError, OSError, OverflowError) as exc:
                tool_result = {"status": "failed", "error": str(exc)}
            value = tool_result.get("result", {})
            if tool_result.get("error"):
                detail = tool_result["error"]
            elif "entries" in value:
                detail = f"{len(value['entries'])} entries"
            else:
                detail = f"Read {len(value.get('content', ''))} characters"
            yield {"event": "tool", "name": name, "path": str(value.get("path", "")),
                   "status": tool_result["status"], "detail": detail}
            messages.append({"role": "tool", "tool_name": name,
                             "content": json.dumps(tool_result, ensure_ascii=False)})
