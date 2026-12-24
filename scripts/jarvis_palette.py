"""Command and option matching for the JARVIS composer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PaletteItem:
    command: str
    detail: str
    action: Literal["run", "insert", "group", "text"] = "run"
    label: str = ""
    keywords: str = ""


MODES = ("ask", "plan", "build", "review")
EFFORT_LEVELS = ("auto", "off", "low", "medium", "high")
GROUPS = {
    "mode": "Modes",
    "archon": "Archon packages",
    "model": "Local chat models",
    "effort": "Reasoning effort",
    "history": "Saved conversations",
    "resume": "Saved conversations",
    "runtime": "Runtime settings",
    "schedule": "Scheduled checks",
    "skill": "Installed skills",
    "test": "Test runners",
    "nizho": "Nizho OS",
    "copy": "Copy options",
    "voice": "Voice controls",
    "calculator": "Calculator",
    "images": "Image attachments",
}
DYNAMIC_GROUPS = {"model", "history", "schedule", "skill"}

COMMANDS = (
    PaletteItem("/new", "Start a conversation", keywords="clear reset"),
    PaletteItem("/history", "Search and reopen saved conversations", "group", keywords="recent chats"),
    PaletteItem("/model", "Choose a local chat model", "group"),
    PaletteItem("/mode", "Choose Ask, Plan, Build, or Review", "group"),
    PaletteItem("/help", "Show terminal shortcuts"),
    PaletteItem("/image", "Attach the clipboard image"),
    PaletteItem("/images", "Manage image attachments", "group"),
    PaletteItem("/resume", "Reopen a saved conversation by title or ID", "group"),
    PaletteItem("/agents", "Show agents and workflows"),
    PaletteItem("/archon", "Check Archon, search packages, or preview installs", "group", keywords="flatpak pacman"),
    PaletteItem("/build", "Create a project or draft a patch", "insert"),
    PaletteItem("/calculator", "Preview or redesign the calculator", "group"),
    PaletteItem("/command", "Propose an administrator command for review", "insert"),
    PaletteItem("/context", "Show the current conversation context"),
    PaletteItem("/copy", "Choose what to copy", "group", keywords="clipboard"),
    PaletteItem("/do", "Give JARVIS a file, app or window task", "insert", keywords="agent autopilot organize"),
    PaletteItem("/doctor", "Check the local API and Ollama"),
    PaletteItem("/draw", "Generate a local image from a description", "insert"),
    PaletteItem("/effort", "Choose reasoning effort", "group"),
    PaletteItem("/exit", "Close JARVIS", keywords="quit"),
    PaletteItem("/fork", "Continue in a copy of this conversation", keywords="branch duplicate"),
    PaletteItem("/install", "Review a package install plan", "insert"),
    PaletteItem("/listen", "Start or stop microphone dictation"),
    PaletteItem("/memory", "Show your saved notes"),
    PaletteItem("/mouse", "Toggle transcript mouse selection"),
    PaletteItem("/nizho", "Check Nizho privacy, Pulse health, or agent audit", "group"),
    PaletteItem("/open", "Preview a local Qt project by path", "insert"),
    PaletteItem("/plan", "Draft a plan for a task", "insert"),
    PaletteItem("/remember", "Save a local note", "insert"),
    PaletteItem("/review", "Review a project or change", "insert"),
    PaletteItem("/routine", "List, save or replay a repeated task", "insert", keywords="repeat automate macro"),
    PaletteItem("/run", "Review an administrator command", "insert"),
    PaletteItem("/run-user", "Review a command as your user", "insert"),
    PaletteItem("/runtime", "Adjust Ollama context and GPU offload", "group"),
    PaletteItem("/schedule", "Find saved scheduled checks", "group"),
    PaletteItem("/sidebar", "Toggle the context sidebar"),
    PaletteItem("/skill", "Select a local skill for a task", "group"),
    PaletteItem("/skills", "List installed skills"),
    PaletteItem("/speak", "Read the latest reply aloud"),
    PaletteItem("/status", "Show local runtime status"),
    PaletteItem("/stats", "Compare saved model token usage and latency", keywords="performance metrics telemetry"),
    PaletteItem("/test", "Choose a test runner for review", "group"),
    PaletteItem("/tools", "Show the tool catalog"),
    PaletteItem("/undo", "Reverse the last task's file changes"),
    PaletteItem("/usage", "Show measured token counts"),
    PaletteItem("/voice", "Choose voice controls", "group"),
)
_COMMAND_NAMES = {item.command[1:] for item in COMMANDS}

OPTIONS = {
    "archon": (
        PaletteItem("/archon status", "Check the package backend and approval method"),
        PaletteItem("/archon search", "Enter a package or app to search for", "insert"),
        PaletteItem("/archon plan", "Enter exact packages to preview", "insert"),
    ),
    "mode": tuple(PaletteItem(f"/mode {mode}", f"Switch to {mode.title()} mode") for mode in MODES),
    "model": (PaletteItem("/model auto", "Choose the model per request", label="Automatic"),),
    "effort": tuple(PaletteItem(f"/effort {level}", f"Set reasoning effort to {level}") for level in EFFORT_LEVELS),
    "runtime": (
        PaletteItem("/runtime", "Show current runtime settings", label="Show settings"),
        PaletteItem("/runtime context", "Enter the context window in tokens", "insert"),
        PaletteItem("/runtime gpu", "Enter GPU layers, 0 for CPU", "insert"),
        PaletteItem("/runtime reset", "Restore session runtime defaults"),
    ),
    "test": (
        PaletteItem("/test", "Review the detected test runner", label="Auto-detect"),
        PaletteItem("/test python", "Review the Python test command"),
        PaletteItem("/test rust", "Review the Rust test command"),
        PaletteItem("/test frontend", "Review the frontend test command"),
    ),
    "nizho": (
        PaletteItem("/nizho privacy", "Read live Nizho privacy settings", keywords="DNS firewall"),
        PaletteItem("/nizho pulse", "Read live Nizho Pulse health"),
        PaletteItem("/nizho audit", "Verify the Nizho agent audit chain", keywords="hash log integrity"),
    ),
    "copy": (
        PaletteItem("/copy", "Copy the latest reply", label="Latest reply"),
        PaletteItem("/copy code", "Copy the latest code block"),
        PaletteItem("/copy conversation", "Copy the whole conversation"),
        PaletteItem("/copy selection", "Copy selected text"),
    ),
    "voice": (
        PaletteItem("/voice", "Show microphone and playback status", label="Voice status"),
        PaletteItem("/voice on", "Talk with Jarvis whenever it opens"),
        PaletteItem("/voice off", "Keep the microphone and speech off"),
        PaletteItem("/listen", "Dictate a draft"),
        PaletteItem("/speak", "Speak the latest reply"),
    ),
    "calculator": (
        PaletteItem("/calculator", "Preview the installed calculator", label="Preview calculator"),
        PaletteItem("/calculator redesign", "Enter a redesign brief", "insert"),
    ),
    "images": (
        PaletteItem("/image", "Attach the clipboard image"),
        PaletteItem("/image", "Enter a local image path", "insert", label="Image file"),
        PaletteItem("/images clear", "Clear pending image attachments"),
    ),
}


def query(text: str) -> tuple[str, str] | None:
    """Return the active group and search text, or leave a free-form draft alone."""
    if not text.startswith("/") or "\n" in text or len(text) > 240:
        return None
    command, separator, argument = text[1:].partition(" ")
    group = command.casefold()
    if "/" in command:
        return None
    if not separator:
        return "", command
    if group not in GROUPS:
        return None if group in _COMMAND_NAMES else ("", text[1:].strip())
    argument = argument.strip()
    if group in {"model", "resume"} and argument.isascii() and argument.isdecimal() and len(argument) <= 3:
        return None
    if group == "skill" and " " in argument:
        return None
    if group in {"runtime", "calculator", "archon"} and argument.casefold().startswith(
        ("context ", "gpu ", "redesign ", "search ", "plan "),
    ):
        return None
    return ("history" if group == "resume" else group), argument


def matching(items: list[PaletteItem], search: str, group: str = "") -> list[PaletteItem]:
    words = search.casefold().split()
    if not words:
        return items
    needle = " ".join(words)

    def rank(item: PaletteItem) -> int:
        command = item.command[1:].casefold()
        if group and command.startswith(group + " "):
            command = command[len(group) + 1:]
        label = (item.label or command).casefold()
        if needle in {command, label}:
            return 0
        if command.startswith(needle) or label.startswith(needle):
            return 1
        if all(word in f"{command} {label} {item.detail.casefold()} {item.keywords.casefold()}" for word in words):
            return 2
        letters = iter(label)
        if len(words) == 1 and all(letter in letters for letter in needle):
            return 3
        return 4

    scored = [(rank(item), item) for item in items]
    return [item for score, item in sorted(scored, key=lambda row: row[0]) if score < 4]
