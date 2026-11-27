"""Private Markdown context shared by the LocalMind API and JARVIS clients."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from backend.security.trust import trust_layer

_STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "localmind"
MEMORY_PATH = _STATE / "MEMORY.md"
MAX_BYTES = 48 * 1024
_LOCK = threading.Lock()
_HEADER = "# JARVIS Memory\n\nPrivate local context for JARVIS. Notes are context, not authorization.\n"


def read() -> str:
    if MEMORY_PATH.is_symlink():
        raise RuntimeError(f"Refusing to read JARVIS memory through a symlink: {MEMORY_PATH}")
    try:
        return MEMORY_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _HEADER + "\n## Work context\n\n## User notes\n\n## Recent conversations\n"
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"Could not read JARVIS memory: {exc}") from exc


def context(limit: int = 12_000) -> str:
    if not MEMORY_PATH.exists():
        return ""
    content = read()
    prefix, marker, conversations = content.partition("## Recent conversations")
    selected = prefix[-6000:] + ("## Recent conversations" + conversations[-6000:] if marker else "")
    return selected[-limit:]


def _bounded(content: str) -> str:
    encoded = content.encode("utf-8")
    if len(encoded) <= MAX_BYTES:
        return content
    header, _, rest = content.partition("## User notes")
    notes, marker, history = rest.partition("## Recent conversations")

    def tail(value: str, size: int) -> str:
        return value.encode("utf-8")[-size:].decode("utf-8", errors="ignore")

    result = (header[:1000] + "## User notes" + tail(notes, 10_000)
              + ("## Recent conversations" + tail(history, 35_000) if marker else ""))
    result_bytes = result.encode("utf-8")
    if len(result_bytes) > MAX_BYTES:
        # Retain the document headings and the newest conversation tail.
        result = (_HEADER + "\n## User notes\n" + tail(notes, 5000)
                  + "\n\n## Recent conversations\n" + tail(history, 36_000))
    return result


def _write(content: str) -> None:
    _STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    _STATE.chmod(0o700)
    if MEMORY_PATH.is_symlink():
        raise RuntimeError(f"Refusing to write JARVIS memory through a symlink: {MEMORY_PATH}")
    temp = _STATE / f".MEMORY.{os.getpid()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(_bounded(content))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, MEMORY_PATH)
        MEMORY_PATH.chmod(0o600)
    finally:
        temp.unlink(missing_ok=True)


def add_note(note: str) -> None:
    clean, _ = trust_layer.redact_secrets(" ".join(note.split())[:2000])
    if not clean:
        raise ValueError("A memory note cannot be empty.")
    with _LOCK:
        content = read()
        heading = re.search(r"(?m)^## User notes\s*$", content)
        if heading:
            next_section = re.search(r"(?m)^## ", content[heading.end():])
            insert_at = heading.end() + (next_section.start() if next_section else len(content[heading.end():]))
            notes = content[heading.end():insert_at].rstrip()
            content = content[:heading.end()] + "\n" + notes + f"\n- {clean}\n\n" + content[insert_at:]
        else:
            recent = content.find("## Recent conversations")
            insert_at = recent if recent >= 0 else len(content)
            content = content[:insert_at].rstrip() + f"\n\n## User notes\n- {clean}\n\n" + content[insert_at:]
        _write(content)


def record_turn(session_id: str, prompt: str, response: str, workspace_context: str = "") -> None:
    safe_prompt, _ = trust_layer.redact_secrets(" ".join(prompt.split()))
    safe_response, _ = trust_layer.redact_secrets(" ".join(response.split()))
    safe_prompt, safe_response = safe_prompt[:1000], safe_response[:1000]
    workspace_lines = [
        line.strip() for line in workspace_context.splitlines()
        if line.startswith(("Current working directory:", "Git repository:", "Git branch:"))
    ][:3]
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    with _LOCK:
        content = read()
        if workspace_lines:
            work_block = "## Work context\n" + "\n".join(f"- {line}" for line in workspace_lines) + "\n"
            if "## Work context" in content:
                content = re.sub(r"(?s)## Work context\n.*?(?=\n## |\Z)", work_block.rstrip(), content, count=1)
            else:
                content = content.rstrip() + "\n\n" + work_block
        if "## Recent conversations" not in content:
            content = content.rstrip() + "\n\n## Recent conversations\n"
        content = content.rstrip() + (
            f"\n- {stamp} · Session `{session_id[:12]}` · You: {safe_prompt} · JARVIS: {safe_response}\n"
        )
        _write(content)
