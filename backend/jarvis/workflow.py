"""Small LangGraph router shared by the terminal and desktop assistant."""

from __future__ import annotations

import re
import sqlite3
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from backend.database import DB_PATH
from backend.jarvis import system as jarvis_system
from backend.jarvis import tools as jarvis_tools
from backend.router.engine import router_engine


class JarvisState(TypedDict, total=False):
    request: str
    workspace_tools: bool
    repository_inspection: bool
    structured_output: bool
    has_image_context: bool
    mode: str
    category: str
    model_id: str
    model_name: str
    reasoning_scale: str
    system_area: str
    system_areas: list[str]
    evidence: dict[str, Any]
    collection_errors: list[dict[str, str]]
    context_plan: dict[str, Any]
    tool_id: str
    tool_arguments: dict[str, Any]
    tool_result: dict[str, Any]


_DESKTOP_TERMS = (
    "hyprland", "hyprctl", "hyprlock", "hypridle", "sway", "swaymsg", "wayland", "waybar",
    "compositor", "window manager", "tiling", "desktop", "rice", "ricing", "dotfile",
    "wofi", "rofi", "wlogout", "swaync", "quickshell", "wallpaper", "i3wm", "keybind",
)

_NIZHO_NATIVE_AREAS = {
    "privacy": re.compile(
        r"\b(?:privacy (?:score|status|settings|controls|protections)|dns[- ]over[- ]tls|"
        r"encrypted dns|mac randomi[sz]ation|ipv6 privacy|hostname privacy|"
        r"(?:browser|firefox) sandbox|firewall|nizhod)\b", re.I,
    ),
    "pulse": re.compile(r"\b(?:nizho pulse|pulse health|system health|reliability status)\b", re.I),
    "agent_audit": re.compile(r"\b(?:nizho[- ]agent(?:'s)? audit(?: log| chain)?|nizho audit (?:log|chain))\b", re.I),
}

_SYSTEM_AREAS = {
    "desktop": _DESKTOP_TERMS,
    "drivers": ("driver", "drivers", "gpu", "nvidia", "graphics card"),
    "network": ("network", "dns", "wifi", " wi-fi", "route", "internet", "nmcli"),
    "storage": ("disk", "storage", "filesystem", "file system", "folder", "folders", "drive", "space on", "space usage"),
    "services": ("service", "services", "systemd", "failed unit", "failed units", "daemon"),
    "logs": ("log", "logs", "journal", "kernel", "dmesg"),
    "ports": ("port", "ports", "listening socket", "listening sockets"),
    "updates": ("update", "updates", "upgrade", "upgrades", "checkupdates"),
    "packages": ("package", "packages", "pacman", "orphan package", "orphan packages", "dpkg", "apt"),
    "processes": ("process", "processes", "background task", "background tasks"),
    "hardware": ("hardware", "cpu", "lscpu", "usb", "lsusb", "battery", "temperature", "sensor", "thermals", "ram"),
}


def _system_areas(request: str) -> list[str]:
    """Choose up to two bounded read-only collectors from explicit host-inspection terms."""
    text = request.lower()
    matched: list[str] = []
    for area in ("desktop", "drivers", "network", "storage", "services", "logs", "ports", "updates", "packages", "processes", "hardware"):
        if any(term in text for term in _SYSTEM_AREAS[area]):
            matched.append(area)
    # Questions about RAM/memory consumption or backend/Ollama/server usage need live process RSS data.
    if any(term in text for term in ("ram", "memory", "consuming", "ollama", "llama", "backend", "server")):
        if "processes" not in matched and any(term in text for term in ("consuming", "using", "high", "most", "more", "backend", "server", "ollama", "llama")):
            matched.insert(0, "processes")
        elif "hardware" in matched and "processes" not in matched:
            matched.append("processes")
    # Failing service questions benefit from both service status and recent journal errors.
    if "services" in matched and "logs" not in matched and any(w in text for w in ("fail", "failing", "crash", "error", "why")):
        matched.append("logs")
    if not matched:
        return ["health"]
    return matched[:2]


def _system_area(request: str) -> str:
    """Choose a bounded read-only collector from explicit host-inspection terms."""
    return _system_areas(request)[0]


def _nizho_areas(request: str, *, nizho_host: bool) -> list[str]:
    if not nizho_host and not re.search(r"\b(?:nizho|nizhod)\b", request, re.I):
        return []
    if re.match(r"^\s*(?:what (?:is|are)|define|explain how)\b", request, re.I) and not re.search(
        r"\b(?:my|current|now|status|this (?:machine|system|host)|nizho|nizhod)\b", request, re.I,
    ):
        return []
    if re.match(r"^\s*(?:please\s+)?(?:create|write|implement|build|design|how (?:do|can|to))\b", request, re.I):
        return []
    return [area for area, pattern in _NIZHO_NATIVE_AREAS.items() if pattern.search(request)]


def _classify(state: JarvisState) -> dict[str, Any]:
    request = state["request"].lower()
    package = jarvis_tools.package_install_intent(request)
    if package:
        return {"category": "tool", "model_id": "archon", "model_name": "Archon CLI",
                "tool_id": "package.install", "tool_arguments": {"package": package},
                "tool_result": {}, "system_area": "", "evidence": {}}
    words = set(re.findall(r"[a-z0-9_]+", request))
    mode = state.get("mode", "chat")
    nizho_host = jarvis_system.is_nizho_host()
    native_areas = _nizho_areas(request, nizho_host=nizho_host)
    source_like = (
        "```" in request
        or (
            bool(re.search(r"(?m)^\s*(?:class|struct|def|function|fn|public:|private:|return\b|for\s*\(|if\s*\()", request))
            and any(mark in request for mark in ("{", "}", ";", "=>"))
        )
        or bool(re.search(r"\b[\w./-]+\.(?:py|rs|ts|tsx|js|jsx|go|java|c|h|cpp)\b", request))
    )
    if state.get("repository_inspection") or mode in {"code", "coding", "plan", "review"}:
        category = "coding"
    elif mode == "system":
        category = "system"
    elif state.get("has_image_context"):
        category = "general"
    elif (re.search(r"\b(?:read|open|show|list|find|search|write|create|edit|modify|rename|move|copy)\b", request)
          and ("/" in request or any(word in words for word in ("file", "files", "folder", "folders", "directory", "directories", "workspace", "home")))):
        category = "coding"
    elif re.search(r"\b(?:create|write|develop|build|make|implement|generate|design|draft)\b", request) and words.intersection(
        {"script", "scripts", "automation", "automations", "calculator", "app", "application", "gui", "timer"}
    ):
        category = "coding"
    elif source_like:
        # A pasted source snippet plus "space complexity" is a code question;
        # the word "space" alone must not trigger disk diagnostics.
        category = "coding"
    elif native_areas:
        category = "system"
    elif any(word in words for word in ("summarize", "summary", "classify", "extract", "convert", "format", "rewrite", "briefly")) or "quick task" in request:
        category = "quick"
    elif "nizho" in words and not nizho_host:
        category = "general"
    elif any(term in request for term in _DESKTOP_TERMS):
        # Desktop/compositor questions are about *this* machine: collect its
        # live session and config instead of answering generically.
        category = "system"
    elif any(word in words for word in ("gpu", "system", "driver", "drivers", "kernel", "port", "ports", "service", "services", "systemd", "daemon", "process", "processes", "background", "memory", "ram", "cpu", "hardware", "lscpu", "lsusb", "battery", "thermals", "disk", "storage", "folder", "folders", "drive", "network", "dns", "nmcli", "log", "logs", "health", "temperature", "sensor", "pacman", "apt", "dpkg", "wifi", "journal", "dmesg")) or "file system" in request or "filesystem" in request or "graphics card" in request or any(phrase in request for phrase in ("system update", "system updates", "check updates", "available updates", "upgrade packages", "update packages", "package update", "package updates", "orphan packages")):
        category = "system"
    elif any(
        word in words for word in ("rust", "python", "typescript", "compile", "repository", "repo", "readme", "workspace", "project", "file", "files", "code", "coding", "test", "tests", "debug", "refactor", "implement", "complexity", "algorithm")
    ) or re.search(r"\b[\w./-]+\.(?:py|rs|ts|tsx|js|jsx|go|java|c|h|cpp)\b", request):
        category = "coding"
    elif len(words) <= 16 and not words.intersection(
        {"what", "why", "how", "explain", "analyze", "analysis", "compare", "design", "plan", "reason", "recommend", "debug", "review", "define", "definition", "describe", "difference", "continue", "resume"}
    ):
        # Short factual and conversational prompts do not need the larger model;
        # the fast local profile keeps everyday terminal requests responsive.
        category = "quick"
    else:
        category = "general"
    model_category = (
        "general" if state.get("has_image_context") else
        "tool_use" if category == "coding" and (state.get("workspace_tools") or state.get("structured_output")) else
        "code" if category == "coding" else
        "quick_task" if category == "quick" else "general"
    )
    areas = (native_areas or _system_areas(request)) if category == "system" else []
    if areas and areas[0] in _NIZHO_NATIVE_AREAS and not state.get("structured_output") and not state.get("has_image_context"):
        resolved = {"selectedModelId": "system-observer (no LLM)", "modelName": "system-observer (no LLM)"}
    else:
        resolved = router_engine.resolve_route(model_category, allow_fallback=True)
    return {"category": category, "model_id": resolved["selectedModelId"],
            "model_name": resolved["modelName"],
            "reasoning_scale": resolved.get("recommendedReasoningScale", "medium"),
            "system_area": areas[0] if areas else "",
            "system_areas": areas,
            "collection_errors": [],
            "context_plan": {},
            "tool_id": "", "tool_arguments": {}, "tool_result": {}, "evidence": {}}


def _collect(state: JarvisState) -> dict[str, Any]:
    areas = state.get("system_areas") or ([state["system_area"]] if state.get("system_area") else [_system_area(state["request"])])
    primary = areas[0]
    errors: list[dict[str, str]] = []
    evidence: dict[str, Any] = {}
    try:
        evidence = jarvis_tools.invoke("system.inspect", {"category": primary},
                                       agent_id="system_observer")["result"]
    except Exception as exc:
        errors.append({"area": primary, "error": str(exc)})
        if primary != "health":
            try:
                evidence = jarvis_tools.invoke("system.inspect", {"category": "health"},
                                               agent_id="system_observer")["result"]
            except Exception as fallback_exc:
                errors.append({"area": "health", "error": str(fallback_exc)})

    for secondary in areas[1:]:
        if secondary == primary:
            continue
        try:
            extra = jarvis_tools.invoke("system.inspect", {"category": secondary},
                                        agent_id="system_observer")["result"]
            evidence.setdefault("related_observations", {})[secondary] = extra
        except Exception as exc:
            errors.append({"area": secondary, "error": str(exc)})

    return {"evidence": evidence, "collection_errors": errors}


def _prepare_tool(state: JarvisState) -> dict[str, Any]:
    tool_id = state["tool_id"]
    result = jarvis_tools.invoke(tool_id, state["tool_arguments"],
                                 agent_id="package_manager")
    return {"tool_result": result}


def _prepare_answer(state: JarvisState) -> dict[str, Any]:
    category = state.get("category", "general")
    evidence = state.get("evidence") or {}
    return {
        "context_plan": {
            "category": category,
            "reasoning_scale": state.get("reasoning_scale", "medium"),
            "system_areas": state.get("system_areas", []),
            "has_evidence": bool(evidence),
            "collection_errors": state.get("collection_errors", []),
        }
    }


def _next(state: JarvisState) -> str:
    if state.get("tool_id"):
        return "tool"
    return "collect" if state.get("category") == "system" else "answer"


_checkpoint_connection = sqlite3.connect(DB_PATH, check_same_thread=False)
_checkpointer = SqliteSaver(_checkpoint_connection)
_checkpointer.setup()


def build_jarvis_graph():
    graph = StateGraph(JarvisState)
    graph.add_node("classify", _classify)
    graph.add_node("collect", _collect)
    graph.add_node("tool", _prepare_tool)
    graph.add_node("answer", _prepare_answer)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", _next, {"collect": "collect", "tool": "tool", "answer": "answer"})
    graph.add_edge("collect", "answer")
    graph.add_edge("tool", END)
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=_checkpointer)


jarvis_graph = build_jarvis_graph()


def clear_checkpoint(thread_id: str) -> None:
    _checkpointer.delete_thread(thread_id)
