"""Recognize local project paths and decide which are readable, without loading the runtime."""

import re
from pathlib import Path

PATH_PATTERN = re.compile(r"""(?<![\w:/])(?:(?P<q>[`"'])(?P<quoted>(?:~/|\./|/)[^\r\n]+?)(?P=q)|(?P<plain>(?:~/|\./|/)[^\s`"'<>|()\[\]{}]+))""")


def standalone_path(prompt: str) -> str | None:
    """Recognize a path-only message while reserving bare /names for commands."""
    match = PATH_PATTERN.fullmatch(prompt.strip())
    if not match:
        return None
    path = match["quoted"] or match["plain"]
    if match["quoted"] or path.startswith(("~/", "./")) or "/" in path.rstrip("/")[1:]:
        return path
    return None


_PRIVATE_NAMES = {".git", ".ssh", ".gnupg", ".aws", ".config", ".local", ".codex",
                  ".claude", ".gemini", ".venv", "node_modules", "__pycache__"}


def private_path(name: str) -> bool:
    lower = name.lower()
    return (lower in _PRIVATE_NAMES or lower.startswith((".env", ".netrc", ".npmrc", ".pypirc"))
            or lower.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx", ".db", ".sqlite", ".sqlite3"))
            or any(term in lower for term in ("secret", "credential", "private_key")))


def workspace_enabled(root: Path) -> bool:
    protected_roots = ("/boot", "/dev", "/etc", "/proc", "/run", "/sys", "/usr", "/var/lib")
    return (
        root.is_absolute()
        and len(root.parts) > 2
        and root != Path.home().resolve()
        and not any(root.is_relative_to(parent) for parent in protected_roots)
        and not any(part == ".." or private_path(part) for part in root.parts[1:])
    )
