"""Identify and describe the two LocalMind calculator entry points."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

NAME = re.compile(r"\b(?:calculator|calucutor|caluctor|calcultor|caluculator)\b", re.I)
SHORT_REPLY = re.compile(r"(?:qt\s*6?|qml|continue|cotinue|resume|go on)[.!?]*", re.I)
LAUNCH = re.compile(r"^(?:(?:please|(?:can|could|would) you)\s+)*(?:open|launch|start|run)\b", re.I)
DETAILS = re.compile(
    r"\b(?:explain|describe|tell me about|what is|where (?:is|was)|how (?:to|does|do i|can i)|"
    r"ready|installed|remember|open|launch|start|run|find|show|send)\b", re.I,
)
REFERENCE = r"(?:it|the app|the application|the ui|the interface|the redesign|the preview)"
TOPIC_REPLY = re.compile(
    rf"(?:(?:please|(?:can|could|would) you)\s+)*(?:open|launch|start|run|show|explain|describe|tell me about)\s+"
    rf"{REFERENCE}[.!?]*", re.I,
)
REDESIGN = re.compile(r"\b(?:improved|redesign(?:ed)?|preview|new(?:er|est)?|latest)\b", re.I)
NEWEST = re.compile(r"\b(?:new(?:er|est)?|latest)\b", re.I)
INSTALLED = re.compile(r"\b(?:installed|original|default)\b", re.I)
SOURCE = re.compile(r"^QML source: `([^`\r\n]+)`\.?$", re.M)


def desktop_calculator_paths() -> tuple[Path, Path]:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "localmind/apps/calculator/Main.qml", data / "applications/org.localmind.Calculator.desktop"


def preview_root() -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "localmind/previews"


def recent_topic(messages: list[dict[str, str]]) -> str:
    for item in reversed(messages):
        if item["role"] == "user":
            text = item["text"].split("\n\nImages:", 1)[0].strip()
            if not (SHORT_REPLY.fullmatch(text) or TOPIC_REPLY.fullmatch(text)):
                return text
    return ""


def followup_intent(text: str, messages: list[dict[str, str]]) -> str | None:
    text = text.strip()
    if not text or "\n" in text or text.startswith("/") or re.search(
        r"\b(?:create|build|write|implement)\b|\b(?:design|redesign)\s+(?:a|an|the|our|my|it)\b|"
        r"\b(?:repo(?:sitory)?|codebase)\b|\bcalculator\.[a-z]+\b", text, re.I,
    ):
        return None
    if NAME.search(text):
        if re.search(r"\b(?:a|an|any) (?:\w+ )?calculator\b", text, re.I) and not NAME.search(recent_topic(messages)):
            return None
        if not (DETAILS.search(text) or re.fullmatch(r"(?:our |the )?calculator[.!?]*", text, re.I)):
            return None
        return "launch" if LAUNCH.match(text) else "details"
    if not NAME.search(recent_topic(messages)):
        return None
    reference = re.search(rf"\b{REFERENCE}\b", text, re.I)
    if reference and LAUNCH.match(text):
        return "launch"
    if SHORT_REPLY.fullmatch(text) or (DETAILS.search(text) and reference) or re.search(
        r"\b(?:desktop app|standalone app|terminal one|need an? app)\b", text, re.I,
    ):
        return "details"
    return None


def _preview(entry: Path) -> bool:
    root = preview_root()
    return (
        entry.name == "Main.qml"
        and entry.parent.parent == root
        and re.fullmatch(r"calculator-[a-zA-Z0-9_-]+", entry.parent.name) is not None
        and not (entry.is_symlink() or entry.parent.is_symlink() or root.is_symlink())
        and entry.is_file()
    )


@dataclass(frozen=True)
class Calculator:
    entry: Path
    preview: bool

    @property
    def label(self) -> str:
        return "LocalMind Calculator redesign" if self.preview else "LocalMind Calculator"

    def describe(self) -> str:
        status = "is a separate Qt Quick preview." if self.preview else "is installed as a Qt Quick desktop app."
        with self.entry.open("r", encoding="utf-8", errors="replace") as stream:
            source = stream.read(24000)
        features = []
        if "text: calculator.expression" in source and "text: calculator.displayText" in source:
            features.append("The display shows the current calculation above the result.")
        if "function press(key)" in source and "function finish()" in source:
            features.append("It handles addition, subtraction, multiplication, division, and decimals.")
        if "Keys.onPressed" in source:
            features.append("Type directly on the keyboard. Enter calculates, Escape clears, and Backspace removes a digit.")
        intro = f"**{self.label}** {status} " + " ".join(features)
        return f"{intro.rstrip()}\n\nQML source: `{self.entry}`."


def select_calculator(text: str, messages: list[dict[str, str]], *, entry: Path | None = None) -> Calculator | None:
    installed, launcher = desktop_calculator_paths()
    if entry is not None:
        return Calculator(entry, True) if _preview(entry) else None
    installed_app = Calculator(installed, False) if installed.is_file() and launcher.is_file() else None
    if not INSTALLED.search(text):
        if not NEWEST.search(text):
            for item in reversed(messages):
                if item["role"] != "assistant" or item.get("model") != "Local files":
                    continue
                source = SOURCE.search(item["text"])
                if source and _preview(path := Path(source[1])):
                    return Calculator(path, True)
                if source and Path(source[1]) == installed:
                    if not REDESIGN.search(text):
                        return installed_app
                    break
        if REDESIGN.search(text) or REDESIGN.search(recent_topic(messages)):
            entries = []
            for candidate in preview_root().glob("calculator-*/Main.qml"):
                try:
                    if _preview(candidate):
                        entries.append((candidate.stat().st_mtime_ns, candidate))
                except OSError:
                    continue
            if entries:
                return Calculator(max(entries)[1], True)
    return installed_app


def calculator_answer(calculator: Calculator | None, *, launch: bool = False) -> str:
    if calculator is None:
        return "Run `@jarvis calculator install` to add LocalMind Calculator to your desktop app menu."
    answer = calculator.describe()
    if launch:
        return answer
    if calculator.preview:
        return answer + "\n\nSay **open this calculator** in the JARVIS terminal for a launch preview."
    return answer + "\n\nOpen it from your app menu or use `/calculator` in the JARVIS terminal."
