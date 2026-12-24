"""Editing support for the JARVIS prompt box: keys, history, pastes and file names."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
from prompt_toolkit.keys import Keys

from backend.jarvis.paths import workspace_enabled

# prompt_toolkit has no names for these, so they borrow keys no keyboard sends.
DELETE_WORD_BACK = Keys.ControlF13
DELETE_WORD_FORWARD = Keys.ControlF14
REDO = Keys.ControlF15

_SHIFT, _ALT, _CTRL, _SUPER = 1, 2, 4, 8
# Terminals such as Kitty add these to the modifier number while a lock is on.
_LOCKS = (0, 64, 128, 192)


def _csi_u_key(code: int, held: int) -> Keys:
    """Translate one key from the Kitty keyboard protocol."""
    if held & _SUPER:
        return Keys.Ignore
    if code == 13:
        return Keys.ControlJ if held else Keys.ControlM
    if code == 9:
        return Keys.BackTab if held == _SHIFT else Keys.Ignore if held else Keys.ControlI
    if code == 27:
        return Keys.Escape
    if code == 127:
        return DELETE_WORD_BACK if held & (_ALT | _CTRL) else Keys.ControlH
    letter = chr(code)
    if held == _ALT:
        return {"b": Keys.ControlLeft, "f": Keys.ControlRight, "d": DELETE_WORD_FORWARD}.get(letter, Keys.Ignore)
    if held == _CTRL | _SHIFT:
        return {"z": REDO, "-": Keys.ControlUnderscore}.get(letter, Keys.Ignore)
    if held == _CTRL:
        if letter.isalpha():
            return Keys("c-" + letter)
        return {" ": Keys.ControlAt, "/": Keys.ControlUnderscore, "_": Keys.ControlUnderscore,
                "-": Keys.ControlUnderscore, "\\": Keys.ControlBackslash,
                "]": Keys.ControlSquareClose}.get(letter, Keys.Ignore)
    return Keys.Ignore


def _named_key(name: str, held: int) -> Keys:
    """Translate an arrow, navigation or function key with modifiers."""
    if held == _ALT and name in {"left", "right"}:
        return Keys("c-" + name)
    if held in {_ALT, _CTRL} and name == "delete":
        return DELETE_WORD_FORWARD
    prefix = {0: "", _SHIFT: "s-", _CTRL: "c-", _CTRL | _SHIFT: "c-s-"}.get(held)
    try:
        return Keys.Ignore if prefix is None else Keys(prefix + name)
    except ValueError:
        return Keys.Ignore


_LETTER_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
                "P": "f1", "Q": "f2", "S": "f4"}
_TILDE_KEYS = {2: "insert", 3: "delete", 5: "pageup", 6: "pagedown", 7: "home", 8: "end", 11: "f1", 12: "f2",
               13: "f3", 14: "f4", 15: "f5", 17: "f6", 18: "f7", 19: "f8", 20: "f9", 21: "f10", 23: "f11", 24: "f12"}
_KEYPAD = {57417: "left", 57418: "right", 57419: "up", 57420: "down", 57421: "pageup", 57422: "pagedown",
           57423: "home", 57424: "end", 57425: "insert", 57426: "delete"}


def key_sequences() -> dict[str, Keys]:
    """Every encoding of the keys JARVIS uses, including with Num Lock or Caps Lock on.

    An unknown sequence would be typed into the prompt as text such as "[1;129D".
    """
    keys: dict[str, Keys] = {
        "\x1bb": Keys.ControlLeft, "\x1bf": Keys.ControlRight, "\x1bd": DELETE_WORD_FORWARD,
        "\x1b\x7f": DELETE_WORD_BACK, "\x1b\x08": DELETE_WORD_BACK, "\x1b\r": Keys.ControlJ,
        "\x1b[13~": Keys.F3, "\x1b[57427u": Keys.Ignore,
    }
    codes = [9, 13, 27, 127, *(code for code in range(32, 127) if not chr(code).isupper())]
    for held in range(16):
        for lock in _LOCKS:
            modifier = 1 + held + lock
            for code in codes:
                key = _csi_u_key(code, held)
                keys[f"\x1b[{code};{modifier}u"] = key
                if modifier == 1:
                    keys[f"\x1b[{code}u"] = key
                if code == 13:
                    keys[f"\x1b[27;{modifier};13~"] = key
            for code, key in [(57414, _csi_u_key(13, held)),
                              *((code, _named_key(name, held)) for code, name in _KEYPAD.items())]:
                keys[f"\x1b[{code};{modifier}u"] = key
                if modifier == 1:
                    keys[f"\x1b[{code}u"] = key
            if modifier == 1:
                continue
            for final, name in _LETTER_KEYS.items():
                keys[f"\x1b[1;{modifier}{final}"] = _named_key(name, held)
            for number, name in _TILDE_KEYS.items():
                keys[f"\x1b[{number};{modifier}~"] = _named_key(name, held)
    return keys


def register_keys() -> None:
    if ANSI_SEQUENCES.get("\x1b[1;129D") is not Keys.Left:
        ANSI_SEQUENCES.update(key_sequences())


class PromptHistory:
    """Prompts from every session, stored privately and walked like a shell history."""

    LIMIT = 2000
    ENTRY_CHARS = 64_000

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[str] = []
        self._position: int | None = None
        self._draft = ""
        with suppress(OSError):
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines:
                with suppress(ValueError, TypeError, KeyError):
                    text = json.loads(line)["text"]
                    if isinstance(text, str) and text:
                        self.entries.append(text)
            if len(lines) > self.LIMIT * 2:
                self._compact(lines[-self.LIMIT:])
        self.entries = self.entries[-self.LIMIT:]

    def _compact(self, lines: list[str]) -> None:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
            stream.write("\n".join(lines) + "\n")
        os.replace(stream.name, self.path)

    def add(self, text: str) -> None:
        self.stop()
        text = text.strip()
        if not text or len(text) > self.ENTRY_CHARS or (self.entries and self.entries[-1] == text):
            return
        self.entries.append(text)
        del self.entries[:-self.LIMIT]
        from backend.security.trust import trust_layer

        # The file outlives the session, so it never holds recognised secrets.
        record = json.dumps({"at": round(time.time()), "text": trust_layer.redact_secrets(text)[0]}, ensure_ascii=False)
        with suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as stream:
                stream.write(record + "\n")

    @property
    def active(self) -> bool:
        return self._position is not None

    def stop(self) -> None:
        self._position = None
        self._draft = ""

    def older(self, current: str) -> str | None:
        position = len(self.entries) if self._position is None else self._position
        if position == 0:
            return None
        if self._position is None:
            self._draft = current
        self._position = position - 1
        return self.entries[self._position]

    def newer(self) -> str | None:
        """Step towards the present, ending on the draft that was being written."""
        if self._position is None:
            return None
        self._position += 1
        if self._position < len(self.entries):
            return self.entries[self._position]
        draft = self._draft
        self.stop()
        return draft

    def search(self, query: str, limit: int = 200) -> list[str]:
        words = query.casefold().split()
        found = dict.fromkeys(text for text in reversed(self.entries)
                              if all(word in text.casefold() for word in words))
        return list(found)[:limit]


class PasteStore:
    """Keep long pastes as one-piece labels in the prompt, and expand them on send."""

    INLINE_LINES = 5
    INLINE_CHARS = 400

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self._count = 0

    def add(self, content: str) -> str:
        """Return the text to insert: the paste itself, or a label standing for it."""
        inline = content.rstrip("\n")
        if inline.count("\n") < self.INLINE_LINES and len(inline) <= self.INLINE_CHARS:
            return inline
        self._count += 1
        lines = content.count("\n") + 1
        size = f"{lines} lines" if lines > 1 else f"{len(content)} chars"
        label = f"[paste {self._count} · {size}]"
        self.items[label] = content
        return label

    def spans(self, text: str) -> Iterator[tuple[int, int]]:
        for label in self.items:
            start = text.find(label)
            while start >= 0:
                yield start, start + len(label)
                start = text.find(label, start + len(label))

    def around(self, text: str, start: int, end: int) -> tuple[int, int]:
        """Grow a range so that it never cuts through a label."""
        for left, right in self.spans(text):
            if start < right and end > left:
                start, end = min(start, left), max(end, right)
        return start, end

    def expand(self, text: str, *, marked: bool = False) -> str:
        if not self.items:
            return text
        pattern = "|".join(re.escape(label) for label in self.items)
        template = "\n\n[Pasted content]\n{}\n\n" if marked else "{}"
        return re.sub(pattern, lambda match: template.format(self.items[match[0]]), text)

    def clear(self) -> None:
        self.items.clear()
        self._count = 0


def word_start(text: str, cursor: int) -> int:
    match = re.search(r"(?:\w+|[^\w\s]+)?\s*\Z", text[:cursor])
    return match.start() if match else cursor


def word_end(text: str, cursor: int) -> int:
    match = re.compile(r"\s*(?:\w+|[^\w\s]+)?").match(text, cursor)
    return match.end() if match else cursor


_FILE_TOKEN = re.compile(r"(?:^|(?<=\s))@([^\s@]*)\Z")


def file_token(text: str, cursor: int) -> tuple[int, str] | None:
    """The @name being typed at the cursor, as its start and search text."""
    match = _FILE_TOKEN.search(text[:cursor])
    return (match.start(), match[1]) if match and not text.startswith("/") else None


def checkouts(home: Path) -> list[str]:
    """Projects to offer when JARVIS runs outside of one."""
    try:
        return sorted(f"~/{entry.name}/" for entry in home.iterdir()
                      if workspace_enabled(entry) and (entry / ".git").exists())
    except OSError:
        return []


def match_files(names: Iterable[str], query: str, limit: int = 60) -> list[str]:
    """Rank paths: file name first, then anywhere in the path, then loose letters."""
    needle = query.casefold()
    if not needle:
        return sorted(names, key=lambda name: (name.count("/"), name))[:limit]
    exact, loose = [], []
    letters = re.compile(".*?".join(re.escape(letter) for letter in needle))
    for name in names:
        folded = name.casefold()
        position = folded.find(needle)
        if position >= 0:
            base = folded.rstrip("/").rpartition("/")[2]
            rank = 0 if base == needle else 1 if base.startswith(needle) else 2 if needle in base else 3
            exact.append((rank, len(name), name))
        elif len(exact) < limit and (match := letters.search(folded)):
            loose.append((match.end() - match.start(), len(name), name))
    return [item[2] for item in [*sorted(exact), *sorted(loose)][:limit]]
