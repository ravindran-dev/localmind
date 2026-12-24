"""Files, apps, windows and commands for the JARVIS task agent.

Every tool is prepared before it runs. Preparation resolves the real paths,
writes the summary the user sees and returns a closure bound to exactly that
work, so an approved action cannot turn into a different one.
"""

from __future__ import annotations

import configparser
import difflib
import fnmatch
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.jarvis import memory, system
from backend.security.trust import trust_layer

MAX_WRITE = 100_000
MAX_BATCH = 500
READ_CHARS = 5000


class NothingToDo(ValueError):
    """The request is valid, but no file currently matches it."""


@dataclass
class TaskContext:
    workspace: Path
    # Set once file contents or window titles reach the model. From then on a URL
    # the model opens could carry that text off the machine, so it needs approval.
    saw_private_text: bool = False
    # Files, commands and other sources read during the task, as opposed to the app in use.
    saw_other_text: bool = False
    model: str = "general"
    # The app being operated, its latest screen, and the apps approved for this task.
    window: dict[str, Any] | None = None
    screen: dict[str, Any] | None = None
    screen_text: str = ""
    screen_version: int = 0
    controlled: set[str] = field(default_factory=set)
    watch: Any = None
    stopped: threading.Event = field(default_factory=threading.Event)


@dataclass
class Prepared:
    summary: str
    run: Callable[[], dict[str, Any]]
    ask: bool = False
    changes: bool = False
    undoable: bool = False
    detail: str = ""
    # Where on screen this will happen, so clients can highlight it.
    target: dict[str, Any] | None = None


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...]
    prepare: Callable[[dict[str, Any], TaskContext], Prepared] = field(repr=False)

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": self.properties,
                           "required": list(self.required)},
        }}


# --- Paths -----------------------------------------------------------------

_SECRET_NAMES = {
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".mozilla",
    ".netrc", ".npmrc", ".pypirc", ".git-credentials", "keyrings", "google-chrome", "chromium",
    "bravesoftware", "microsoft-edge", "vivaldi", "gcloud", ".claude", ".codex", ".gemini",
}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")
_SECRET_TERMS = ("credential", "private_key", "id_rsa", "id_ed25519")


def _home() -> Path:
    return Path.home().resolve()


def _is_secret(path: Path) -> bool:
    return any(
        part in _SECRET_NAMES or part.startswith(".env") or part.endswith(_SECRET_SUFFIXES)
        or any(term in part for term in _SECRET_TERMS)
        for part in (item.lower() for item in path.parts)
    )


def _path(value: str, context: TaskContext) -> Path:
    if "\0" in value or not value.strip():
        raise ValueError("Give a file or folder path.")
    raw = Path(value.strip()).expanduser()
    path = Path(os.path.realpath(raw if raw.is_absolute() else context.workspace / raw))
    if _is_secret(path) or _is_secret(raw):
        raise PermissionError("That path holds credentials or private keys, so I leave it alone.")
    return path


def _sensitive(path: Path) -> bool:
    """Hidden files and anything outside the home folder need the user's approval."""
    home = _home()
    return not path.is_relative_to(home) or any(
        part.startswith(".") for part in path.relative_to(home).parts)


def _writable(value: str, context: TaskContext) -> Path:
    path = _path(value, context)
    home = _home()
    if path == home or not path.is_relative_to(home):
        raise PermissionError("I only change files inside your home folder.")
    return path


def _short(path: Path) -> str:
    home = _home()
    return "~/" + str(path.relative_to(home)) if path != home and path.is_relative_to(home) else str(path)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _clean(text: str) -> str:
    return trust_layer.redact_secrets(text)[0]


def _reject_redacted(*values: str) -> None:
    if any(re.search(r"\[REDACTED_\w+\]", value) for value in values):
        raise ValueError("The text contains a redaction marker. Writing it would destroy the real value.")


def _capture(argv: list[str], timeout: float = 10, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                          check=False, stdin=subprocess.DEVNULL, cwd=cwd)


# --- Reading ---------------------------------------------------------------

_SKIP_DIRS = ("node_modules", "__pycache__", "target", ".git", ".venv")


def _find_files(args: dict[str, Any], context: TaskContext) -> Prepared:
    folder = _path(args.get("folder") or "~", context)
    words = [word for word in (part.strip("*") for part in args["query"].split()) if word]
    if not words:
        raise ValueError("Give part of the file name.")
    if not folder.is_dir():
        raise FileNotFoundError(f"There is no folder at {_short(folder)}.")

    def search(terms: list[str]) -> list[Path]:
        executable = shutil.which("fd") or shutil.which("fdfind")
        if executable:
            argv = [executable, "--absolute-path", "--ignore-case", "--fixed-strings", "--max-results", "300"]
            for name in _SKIP_DIRS:
                argv += ["--exclude", name]
            argv += [f"--and={term}" for term in terms[1:]]
            found = _capture([*argv, "--", terms[0], str(folder)], 20).stdout.splitlines()
            return [Path(line.rstrip("/")) for line in found]
        matches: list[Path] = []
        deadline = time.monotonic() + 8
        for root, dirs, files in os.walk(folder):
            dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIP_DIRS]
            matches += [Path(root, name) for name in (*dirs, *files)
                        if not name.startswith(".") and all(term.lower() in name.lower() for term in terms)]
            if len(matches) >= 300 or time.monotonic() > deadline:
                break
        return matches

    def run() -> dict[str, Any]:
        found, note = search(words), ""
        if not found and len(words) > 1:
            # Small models often add a filler word such as "file" or "document".
            found = list(dict.fromkeys(path for word in words for path in search([word])))
            note = "Nothing matched every word. These match at least one." if found else ""

        def modified(path: Path) -> float:
            try:
                return path.lstat().st_mtime
            except OSError:
                return 0

        found = sorted((path for path in found if not _is_secret(path)), key=modified, reverse=True)
        return {"matches": [_short(path) + ("/" if path.is_dir() else "") for path in found[:25]],
                "total": len(found), "order": "newest first", **({"note": note} if note else {})}

    return Prepared(f"Find “{' '.join(words)}” in {_short(folder)}", run, ask=_sensitive(folder))


def _search_text(args: dict[str, Any], context: TaskContext) -> Prepared:
    folder = _path(args.get("folder") or str(context.workspace), context)
    executable = shutil.which("rg")
    if not executable:
        raise RuntimeError("Text search needs ripgrep (rg), which is not installed.")

    def run() -> dict[str, Any]:
        result = _capture([
            executable, "--json", "--ignore-case", "--fixed-strings", "--max-count", "3",
            "--max-filesize", "1M", *[f"--glob=!{name}" for name in _SKIP_DIRS],
            "--", args["text"], str(folder),
        ], 20)
        matches = []
        for line in result.stdout.splitlines():
            event = json.loads(line)
            if event["type"] != "match":
                continue
            data = event["data"]
            path = Path(data["path"].get("text", ""))
            if _is_secret(path):
                continue
            text = _clean(data["lines"].get("text", "").strip()[:180])
            matches.append(f"{_short(path)}:{data['line_number']}: {text}")
            if len(matches) == 30:
                break
        if matches:
            context.saw_private_text = context.saw_other_text = True
        return {"matches": matches}

    return Prepared(f"Search for “{args['text'][:60]}” in {_short(folder)}", run, ask=_sensitive(folder))


def _list_folder(args: dict[str, Any], context: TaskContext) -> Prepared:
    folder = _path(args["path"], context)
    if not folder.is_dir():
        raise FileNotFoundError(f"There is no folder at {_short(folder)}.")

    def run() -> dict[str, Any]:
        names, kinds = [], {}
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(".") or _is_secret(Path(entry.name)):
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                kind = "folders" if is_dir else (Path(entry.name).suffix.lower() or "no extension")
                kinds[kind] = kinds.get(kind, 0) + 1
                names.append(entry.name + ("/" if is_dir else ""))
        names.sort(key=str.lower)
        # Counts let a small model plan a tidy-up without reading hundreds of names.
        counts = dict(sorted(kinds.items(), key=lambda item: -item[1])[:20])
        return {"path": _short(folder), "total": len(names), "counts": counts,
                "entries": names[:60], "truncated": len(names) > 60}

    return Prepared(f"List {_short(folder)}", run, ask=_sensitive(folder))


def _read_file(args: dict[str, Any], context: TaskContext) -> Prepared:
    path = _path(args["path"], context)
    if not path.is_file():
        raise FileNotFoundError(f"There is no regular file at {_short(path)}. Use find_files to locate it.")
    offset = max(0, args.get("offset", 0))

    def run() -> dict[str, Any]:
        with path.open("rb") as stream:
            stream.seek(offset)
            data = stream.read(READ_CHARS + 1)
        if b"\0" in data:
            raise ValueError("That is not a text file.")
        context.saw_private_text = context.saw_other_text = True
        more = len(data) > READ_CHARS
        return {"path": _short(path), "content": _clean(data[:READ_CHARS].decode(errors="replace")),
                **({"next_offset": offset + READ_CHARS} if more else {})}

    return Prepared(f"Read {_short(path)}", run, ask=_sensitive(path))


# --- Changing files --------------------------------------------------------

def _replace_text(path: Path, content: str, mode: int = 0o644) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".jarvis-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _text_of(path: Path) -> tuple[bytes, str]:
    if path.stat().st_size > MAX_WRITE:
        raise ValueError("That file is too large to edit here.")
    data = path.read_bytes()
    try:
        return data, data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("That is not a UTF-8 text file.") from exc


def _overwrite(path: Path, before: bytes, old: str, new: str, summary: str) -> Prepared:
    if old == new:
        raise ValueError("The file already has that content.")
    diff = "\n".join(list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2))[2:42])

    def run() -> dict[str, Any]:
        if path.read_bytes() != before:
            raise RuntimeError("The file changed after I prepared this edit. Read it again first.")
        _replace_text(path, new, path.stat().st_mode & 0o777)
        return {"path": _short(path), "saved": True, "undo": [
            {"kind": "restore", "path": str(path), "content": old, "after": _digest(new.encode())}]}

    return Prepared(summary, run, ask=True, changes=True, undoable=not _sensitive(path), detail=_clean(diff))


def _write_file(args: dict[str, Any], context: TaskContext) -> Prepared:
    path, content = _writable(args["path"], context), args["content"]
    _reject_redacted(content)
    if len(content) > MAX_WRITE:
        raise ValueError("That is too much text for one file write.")
    if path.is_dir():
        raise IsADirectoryError(f"{_short(path)} is a folder. Include a file name.")
    if path.exists():
        before, old = _text_of(path)
        return _overwrite(path, before, old, content, f"Replace the contents of {_short(path)}")

    def run() -> dict[str, Any]:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="") as stream:
            stream.write(content)
        return {"path": _short(path), "created": True, "bytes": path.stat().st_size, "undo": [
            {"kind": "remove", "path": str(path), "after": _digest(content.encode())}]}

    return Prepared(f"Create {_short(path)}", run, ask=_sensitive(path), changes=True,
                    undoable=not _sensitive(path), detail=_clean(content[:1200]))


def _edit_file(args: dict[str, Any], context: TaskContext) -> Prepared:
    path = _writable(args["path"], context)
    _reject_redacted(args["old_text"], args["new_text"])
    if not path.is_file():
        raise FileNotFoundError(f"There is no file at {_short(path)}.")
    before, old = _text_of(path)
    count = old.count(args["old_text"]) if args["old_text"] else 0
    if count != 1:
        raise ValueError(f"old_text appears {count} times. Read the file and copy a unique passage exactly.")
    return _overwrite(path, before, old, old.replace(args["old_text"], args["new_text"], 1), f"Edit {_short(path)}")


def _sources(value: str, context: TaskContext) -> list[Path]:
    """Expand a path whose last part may be a pattern such as *.pdf."""
    raw = Path(value.strip()).expanduser()
    if glob.has_magic(str(raw.parent)):
        raise ValueError("Only the last part of the path can be a pattern, for example ~/Downloads/*.pdf.")
    if ".." in raw.parts:
        raise ValueError("Give the direct path, without '..'.")
    # Resolve the parent only: moving a symlink must move the link, not its target.
    folder = _writable_parent(raw, context)
    exact = folder / raw.name
    if exact.exists() or exact.is_symlink():
        if exact == _home() or not exact.is_relative_to(_home()) or _is_secret(exact):
            raise PermissionError("I can't move or remove that path.")
        return [exact]
    if not glob.has_magic(raw.name):
        raise FileNotFoundError(f"There is nothing at {_short(exact)}. Use find_files to locate it.")
    if not folder.is_dir():
        raise FileNotFoundError(f"There is no folder at {_short(folder)}.")
    found = sorted(
        entry for entry in folder.iterdir()
        if not entry.name.startswith(".") and entry.is_file() and not _is_secret(entry)
        and fnmatch.fnmatchcase(entry.name.lower(), raw.name.lower())
    )
    if not found:
        raise NothingToDo(f"No files match {_short(folder)}/{raw.name}.")
    if len(found) > MAX_BATCH:
        raise ValueError(f"{len(found)} files match. Use a narrower pattern (limit {MAX_BATCH}).")
    return found


def _writable_parent(raw: Path, context: TaskContext) -> Path:
    parent = _path(str(raw.parent), context)
    if not parent.is_relative_to(_home()):
        raise PermissionError("I only change files inside your home folder.")
    return parent


def _names(paths: list[Path], limit: int = 12) -> str:
    lines = [_short(path) for path in paths[:limit]]
    return "\n".join(lines + ([f"… and {len(paths) - limit} more"] if len(paths) > limit else []))


def _move(args: dict[str, Any], context: TaskContext) -> Prepared:
    sources = _sources(args["source"], context)
    copy = bool(args.get("copy"))
    target = _writable(args["destination"], context)
    into_folder = (len(sources) > 1 or target.is_dir() or args["destination"].endswith("/")
                   or glob.has_magic(Path(args["source"]).name) and not target.suffix)
    pairs, skipped = [], []
    for source in sources:
        final = target / source.name if into_folder else target
        if copy and not source.is_file():
            raise ValueError("I can copy files, not whole folders.")
        if final == source or final.exists() or final.is_symlink():
            skipped.append(f"{source.name}: already exists at the destination")
        elif final.is_relative_to(source):
            raise ValueError("A folder can't be moved into itself.")
        else:
            pairs.append((source, final))
    if not pairs:
        raise NothingToDo("Every file already exists at the destination. Nothing was moved.")
    verb = "Copy" if copy else "Move"
    summary = (f"{verb} {_short(pairs[0][0])} to {_short(pairs[0][1])}" if len(pairs) == 1
               else f"{verb} {len(pairs)} files to {_short(target)}/")

    def run() -> dict[str, Any]:
        done, undo, failed = 0, [], list(skipped)
        for source, final in pairs:
            try:
                final.parent.mkdir(parents=True, exist_ok=True)
                if final.exists() or final.is_symlink():
                    raise FileExistsError("already exists at the destination")
                if copy:
                    shutil.copy2(source, final)
                    undo.append({"kind": "remove", "path": str(final), "after": _digest(final.read_bytes())})
                else:
                    shutil.move(source, final)
                    undo.append({"kind": "move", "path": str(final), "to": str(source)})
                done += 1
            except OSError as exc:
                failed.append(f"{source.name}: {exc.strerror or exc}")
        if not done:
            raise RuntimeError("Nothing was moved. " + "; ".join(failed[:5]))
        return {"copied" if copy else "moved": done, "destination": _short(target),
                "undo": undo, **({"skipped": failed[:10], "skipped_total": len(failed)} if failed else {})}

    sensitive = any(_sensitive(path) for pair in pairs for path in pair)
    return Prepared(summary, run, ask=True, changes=True, undoable=not sensitive,
                    detail=_names([source for source, _ in pairs]) if len(pairs) > 1 else "")


def _trash(args: dict[str, Any], context: TaskContext) -> Prepared:
    sources = _sources(args["path"], context)

    def run() -> dict[str, Any]:
        result = _capture(["gio", "trash", "--", *map(str, sources)], 60)
        left = [path.name for path in sources if path.exists() or path.is_symlink()]
        if len(left) == len(sources):
            raise RuntimeError(_clean(result.stderr.strip()) or "Nothing was moved to Trash.")
        return {"trashed": len(sources) - len(left), **({"failed": left[:10]} if left else {})}

    label = _short(sources[0]) if len(sources) == 1 else f"{len(sources)} files"
    return Prepared(f"Move {label} to Trash", run, ask=True, changes=True, detail=_names(sources))


def undo(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Reverse recorded file changes, newest first, leaving later edits untouched."""
    reverted, skipped = 0, []
    for record in reversed(records):
        path = Path(record["path"])
        try:
            if record["kind"] == "move":
                original = Path(record["to"])
                if original.exists() or original.is_symlink():
                    raise FileExistsError("something else is at the original location")
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(path, original)
            else:
                if _digest(path.read_bytes()) != record["after"]:
                    raise ValueError("it changed since the task ran")
                if record["kind"] == "remove":
                    path.unlink()
                else:
                    _replace_text(path, record["content"], path.stat().st_mode & 0o777)
            reverted += 1
        except (OSError, ValueError) as exc:
            skipped.append(f"{_short(path)}: {getattr(exc, 'strerror', None) or exc}")
    return {"reverted": reverted, "skipped": skipped}


# --- Apps and windows ------------------------------------------------------

@dataclass(frozen=True)
class App:
    id: str
    name: str
    generic: str
    categories: str
    wm_class: str


_ROLES = {
    "browser": "webbrowser", "web browser": "webbrowser", "terminal": "terminalemulator",
    "files": "filemanager", "file manager": "filemanager", "text editor": "texteditor",
    "calculator": "calculator", "music": "audio", "email": "email", "mail": "email",
}


def installed_apps() -> list[App]:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    roots = [data_home, *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"),
             "/var/lib/flatpak/exports/share", str(Path(data_home) / "flatpak/exports/share")]
    apps: dict[str, App | None] = {}
    for root in dict.fromkeys(roots):
        folder = Path(root) / "applications"
        for file in sorted(folder.rglob("*.desktop")) if folder.is_dir() else []:
            app_id = str(file.relative_to(folder)).replace("/", "-").removesuffix(".desktop")
            if app_id in apps:
                continue
            parser = configparser.RawConfigParser(strict=False)
            try:
                parser.read(file, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (OSError, UnicodeError, configparser.Error, KeyError):
                continue
            hidden = any(entry.get(key, "").lower() == "true" for key in ("NoDisplay", "Hidden"))
            # A hidden user entry still masks the system entry of the same id.
            apps[app_id] = None if hidden or entry.get("Type", "Application") != "Application" else App(
                app_id, entry.get("Name", app_id), entry.get("GenericName", ""),
                entry.get("Categories", ""), entry.get("StartupWMClass", ""))
    return [app for app in apps.values() if app]


def _default_app(role: str) -> str:
    """Desktop id the user has chosen for a role, if any."""
    if role == "terminalemulator":
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        try:
            lines = (config / "xdg-terminals.list").read_text().splitlines()
        except OSError:
            return ""
        return next((line.strip().partition(":")[0] for line in lines if re.match(r"\s*[\w]", line)), "")
    argv = {"webbrowser": ["xdg-settings", "get", "default-web-browser"],
            "filemanager": ["xdg-mime", "query", "default", "inode/directory"]}.get(role)
    if not argv or not shutil.which(argv[0]):
        return ""
    try:
        return _capture(argv, 5).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def match_app(name: str, apps: list[App]) -> App:
    wanted = re.sub(r"\b(?:the|my|app|application|window)\b", " ", name.lower())
    wanted = " ".join(wanted.split())
    if not wanted:
        raise ValueError("Give the name of an app.")
    role = _ROLES.get(wanted)
    preferred = _default_app(role) if role else ""

    def score(app: App) -> float:
        label, app_id = app.name.lower(), app.id.lower()
        if role:
            fits = role in app.categories.lower().replace(";", " ").split()
            if f"{app.id}.desktop" == preferred:
                return 110
            return 80 if fits else 60 if label == wanted else 0
        if wanted in (label, app_id):
            return 100
        if app_id.split(".")[-1] == wanted:
            return 95
        if label.startswith(wanted):
            return 80
        if wanted in label or wanted in app_id:
            return 70
        if wanted == app.generic.lower():
            return 60
        ratio = difflib.SequenceMatcher(None, wanted, label).ratio()
        return ratio * 60 if ratio >= 0.8 else 0

    ranked = sorted(apps, key=lambda app: (-score(app), len(app.name), app.id))
    if not ranked or not score(ranked[0]):
        close = difflib.get_close_matches(wanted, [app.name.lower() for app in apps], 4, 0.5)
        hint = f" Similar names: {', '.join(close)}." if close else ""
        raise FileNotFoundError(f"No installed app matches “{name}”.{hint}")
    return ranked[0]


def _sway_env() -> dict[str, str]:
    env = dict(os.environ)
    if not Path(env.get("SWAYSOCK") or "/nonexistent").exists():
        # The backend may outlive the session that started it.
        sockets = sorted(Path(f"/run/user/{os.getuid()}").glob("sway-ipc.*.sock"),
                         key=lambda item: item.stat().st_mtime)
        if sockets:
            env["SWAYSOCK"] = str(sockets[-1])
    return env


def _sway(*args: str) -> Any:
    executable = shutil.which("swaymsg")
    if not executable:
        raise RuntimeError("Window control needs a running Sway session.")
    result = subprocess.run([executable, "-r", *args], capture_output=True, text=True, timeout=5,
                            check=False, env=_sway_env())
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError(_clean(result.stderr.strip()) or "Sway did not answer.") from exc
    if isinstance(value, list) and any(isinstance(item, dict) and item.get("success") is False for item in value):
        raise RuntimeError(next(item.get("error", "Sway refused the command.") for item in value
                                if item.get("success") is False))
    return value


def windows() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(node: dict[str, Any], workspace: str) -> None:
        if node.get("type") == "workspace":
            workspace = node.get("name", "")
        children = [*node.get("nodes", []), *node.get("floating_nodes", [])]
        if node.get("pid") and not children:
            properties = node.get("window_properties") or {}
            found.append({"id": node["id"], "app": node.get("app_id") or properties.get("class") or "",
                          "title": _clean(node.get("name") or "")[:100],
                          "workspace": "scratchpad" if workspace == "__i3_scratch" else workspace,
                          "focused": bool(node.get("focused"))})
        for child in children:
            walk(child, workspace)

    walk(_sway("-t", "get_tree"), "")
    return found


def _app_windows(app: App, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    names = {value.lower() for value in (app.id, app.wm_class, app.id.split(".")[-1]) if value}
    return [item for item in items if item["app"].lower() in names]


def _window(target: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    items = windows()
    wanted = target.strip().lower()
    matches = [item for item in items if str(item["id"]) == wanted]
    matches = matches or [item for item in items if item["app"].lower() == wanted]
    if not matches:
        try:
            matches = _app_windows(match_app(target, installed_apps()), items)
        except (FileNotFoundError, ValueError):
            pass
    matches = matches or [item for item in items if wanted and wanted in f"{item['app']} {item['title']}".lower()]
    if not matches:
        raise FileNotFoundError(f"No open window matches “{target}”. Use open_app to start it.")
    # When asked to switch to an app that is already focused, prefer another window of it.
    matches.sort(key=lambda item: item["focused"])
    return matches[0], matches[1:]


def _spawn(argv: list[str]) -> None:
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True, cwd=Path.home(), env=_sway_env())
    try:
        code = process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        return
    if code:
        raise RuntimeError(f"{argv[0]} exited with status {code}.")


def _open_app(args: dict[str, Any], _context: TaskContext) -> Prepared:
    app = match_app(args["name"], installed_apps())

    def run() -> dict[str, Any]:
        try:
            before = windows()
        except RuntimeError:
            before = None
        if before is not None and not args.get("new_window") and (existing := _app_windows(app, before)):
            _sway(f"[con_id={existing[0]['id']}] focus")
            return {"app": app.name, "focused_existing_window": True, "workspace": existing[0]["workspace"]}
        _spawn(["gtk-launch", app.id])
        if before is not None:
            known = {item["id"] for item in before}
            for _ in range(16):
                fresh = [item for item in windows() if item["id"] not in known]
                if fresh:
                    return {"app": app.name, "window": fresh[0]}
                time.sleep(0.25)
        return {"app": app.name, "launched": True, "note": "It started, but no window has appeared yet."}

    return Prepared(f"Open {app.name}", run)


def _open_path(args: dict[str, Any], context: TaskContext) -> Prepared:
    target = args["target"].strip()
    if re.match(r"^(?:https?://|www\.)", target, re.I) or re.fullmatch(r"(?:[\w-]+\.)+(?:com|org|net|dev|io|in|ai)(?:/\S*)?", target):
        url = target if "://" in target else "https://" + target
        if re.search(r"[\s\x00-\x1f]", url):
            raise ValueError("That is not a valid web address.")
        return Prepared(f"Open {url}", lambda: (_spawn(["xdg-open", url]), {"opened": url})[1],
                        ask=context.saw_private_text)
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
        raise ValueError("I open files, folders and http(s) addresses only.")
    path = _path(target, context)
    if not path.exists():
        raise FileNotFoundError(f"There is nothing at {_short(path)}. Use find_files to locate it.")
    # A default handler may run these instead of showing them.
    runnable = path.is_file() and (path.suffix.lower() in {".desktop", ".appimage", ".sh", ".run", ".jar", ".exe"}
                                   or os.access(path, os.X_OK))
    return Prepared(f"Open {_short(path)}", lambda: (_spawn(["xdg-open", str(path)]), {"opened": _short(path)})[1],
                    ask=runnable or _sensitive(path))


def _list_windows(_args: dict[str, Any], context: TaskContext) -> Prepared:
    def run() -> dict[str, Any]:
        context.saw_private_text = context.saw_other_text = True
        return {"windows": windows()}

    return Prepared("List open windows", run)


def _window_action(args: dict[str, Any], _context: TaskContext) -> Prepared:
    action = args["action"]
    workspace = str(args.get("workspace") or "").strip()
    if action in {"go_to_workspace", "move_to_workspace"} and not re.fullmatch(r"[\w .:-]{1,32}", workspace):
        raise ValueError("Give the workspace name or number.")
    place = f"workspace number {workspace}" if workspace.isdigit() else f'workspace "{workspace}"'
    if action == "go_to_workspace":
        return Prepared(f"Go to workspace {workspace}", lambda: (_sway(place), {"workspace": workspace})[1])
    if not args.get("window"):
        raise ValueError("Give the window's app name, title or id.")
    window, others = _window(args["window"])
    label = f"{window['app'] or 'window'} “{window['title'][:50]}”"
    commands = {"focus": "focus", "close": "kill", "fullscreen": "fullscreen toggle",
                "floating": "floating toggle", "move_to_workspace": f"move container to {place}"}

    def run() -> dict[str, Any]:
        _sway(f"[con_id={window['id']}] {commands[action]}")
        result: dict[str, Any] = {"action": action, "window": window["id"], "app": window["app"]}
        if action == "close":
            time.sleep(0.4)
            result["closed"] = all(item["id"] != window["id"] for item in windows())
        if others:
            result["other_matches"] = [{"id": item["id"], "title": item["title"]} for item in others[:4]]
        return result

    summary = {"focus": f"Switch to {label}", "close": f"Close {label}",
               "move_to_workspace": f"Move {label} to workspace {workspace}"}.get(action, f"Toggle {action} for {label}")
    return Prepared(summary, run, ask=action == "close", changes=action == "close")


# --- Commands, system state and memory -------------------------------------

# These print metadata only and have no option that writes or executes.
_READ_ONLY = {"ls", "df", "du", "free", "uptime", "uname", "whoami", "wc", "stat", "lsblk", "sensors", "id", "nproc"}
_REFUSED = {"sudo", "su", "doas", "pkexec", "runuser", "run0", "sh", "bash", "zsh", "fish", "dash", "ksh", "env",
            "xargs", "swaylock", "hyprlock", "gtklock", "loginctl", "dd", "mkfs", "fdisk", "parted", "wipefs"}


def _run_command(args: dict[str, Any], context: TaskContext) -> Prepared:
    command = args["command"].strip()
    if any(char in command for char in "\n\r\0"):
        raise ValueError("Give one command on one line.")
    lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;<>")
    lexer.whitespace_split, lexer.commenters = True, ""
    argv = list(lexer)
    if not argv or any(re.fullmatch(r"[|&;<>]+", item) for item in argv):
        raise ValueError("Run one direct command, without pipes, redirection or chaining.")
    program = argv[0]
    if Path(program).name.split(".")[0] in _REFUSED:
        raise PermissionError(f"The agent does not run {Path(program).name}. For administrator work the user can type /run COMMAND.")
    if not shutil.which(program):
        raise FileNotFoundError(f"{program} is not installed.")
    argv = [str(Path(item).expanduser()) if item.startswith("~") else item for item in argv]
    for item in argv[1:]:
        if _is_secret(Path(item.partition("=")[2] or item)):
            raise PermissionError("That command touches credentials or private keys.")

    def run() -> dict[str, Any]:
        try:
            result = _capture(argv, 60, context.workspace)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("The command ran for 60 seconds and was stopped.") from exc
        context.saw_private_text = context.saw_other_text = True
        output = _clean((result.stdout + result.stderr).strip())
        return {"exit_status": result.returncode, "output": output[-3500:],
                **({"note": "Only the end of the output is shown."} if len(output) > 3500 else {})}

    read_only = program in _READ_ONLY
    return Prepared(f"Run {shlex.join(argv)}", run, ask=not read_only, changes=not read_only,
                    detail=f"In {_short(context.workspace)}")


def _system_info(args: dict[str, Any], context: TaskContext) -> Prepared:
    def run() -> dict[str, Any]:
        context.saw_private_text = context.saw_other_text = True
        value = dict(system.inspect(args["category"]))
        if isinstance(value.get("processes"), list):
            value["processes"] = value["processes"][:12]
        return {"evidence": json.dumps(value, ensure_ascii=False, default=str)[:3500]}

    return Prepared(f"Check {args['category']}", run)


def _remember(args: dict[str, Any], _context: TaskContext) -> Prepared:
    return Prepared(f"Remember: {args['note'][:120]}",
                    lambda: (memory.add_note(args["note"]), {"saved": True})[1], ask=True, changes=True)


def _text(description: str, limit: int = 4096, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, "maxLength": limit, **extra}


# Descriptions are short because all of them sit in an 8K context on every step.
TOOLS = {tool.name: tool for tool in (
    AgentTool("find_files", "Find files or folders by name. Use this whenever the exact path is unknown.",
              {"query": _text("Part of the name, e.g. 'resume pdf'", 200), "folder": _text("Where to look, default ~")},
              ("query",), _find_files),
    AgentTool("search_text", "Search inside files for text.",
              {"text": _text("Text to find", 300), "folder": _text("Where to look")}, ("text",), _search_text),
    AgentTool("list_folder", "List a folder, with counts per file type.", {"path": _text("Folder")}, ("path",), _list_folder),
    AgentTool("read_file", "Read a text file.",
              {"path": _text("File"), "offset": {"type": "integer", "description": "Continue from next_offset"}},
              ("path",), _read_file),
    AgentTool("write_file", "Create a text file, or replace all of it. Creates missing folders.",
              {"path": _text("File"), "content": _text("Full text", MAX_WRITE)}, ("path", "content"), _write_file),
    AgentTool("edit_file", "Replace one exact passage in a text file. Read the file first.",
              {"path": _text("File"), "old_text": _text("Exact current text", 20_000), "new_text": _text("New text", 20_000)},
              ("path", "old_text", "new_text"), _edit_file),
    AgentTool("move", "Move, rename or copy. The source can end in a pattern such as ~/Downloads/*.pdf. Creates the destination.",
              {"source": _text("File, folder or pattern"), "destination": _text("New path, or a folder ending in /"),
               "copy": {"type": "boolean", "description": "Copy instead of move"}}, ("source", "destination"), _move),
    AgentTool("trash", "Move a file, folder or pattern to Trash.", {"path": _text("What to remove")}, ("path",), _trash),
    AgentTool("open_app", "Open an installed app, or switch to it if it is running.",
              {"name": _text("App name, or a kind such as browser or terminal", 100),
               "new_window": {"type": "boolean", "description": "Force another window"}}, ("name",), _open_app),
    AgentTool("open_path", "Open a file, folder or web address in its default app.",
              {"target": _text("Path or URL", 2000)}, ("target",), _open_path),
    AgentTool("list_windows", "List open windows with their id, app, title and workspace.", {}, (), _list_windows),
    AgentTool("window_action", "Control a window or switch workspace.",
              {"action": {"type": "string", "enum": ["focus", "close", "fullscreen", "floating", "move_to_workspace", "go_to_workspace"]},
               "window": _text("App name, title or id", 200), "workspace": _text("Workspace name or number", 32)},
              ("action",), _window_action),
    AgentTool("run_command", "Run one direct command as the user when no other tool fits. No pipes or sudo.",
              {"command": _text("Command", 2000)}, ("command",), _run_command),
    AgentTool("system_info", "Read live system state.",
              {"category": {"type": "string", "enum": ["health", "hardware", "drivers", "network", "storage", "services",
                                                        "logs", "ports", "updates", "packages", "processes", "desktop"]}},
              ("category",), _system_info),
    AgentTool("remember", "Save a lasting note, only when the user asks you to remember something.",
              {"note": _text("The fact", 500)}, ("note",), _remember),
)}


def prepare(name: str, arguments: Any, context: TaskContext) -> Prepared:
    """Validate model-supplied arguments and plan the action without performing it."""
    tool = TOOLS.get(name)
    if tool is None:
        raise ValueError(f"There is no tool called {name}. Available: {', '.join(TOOLS)}.")
    if isinstance(arguments, str):
        arguments = json.loads(arguments or "{}")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object.")
    # Small models send null or "" for options they do not want to set.
    cleaned = {key: value for key, value in arguments.items()
               if key in tool.required or value not in (None, "")}
    missing = [key for key in tool.required if cleaned.get(key) is None]
    unknown = sorted(set(cleaned) - set(tool.properties))
    if missing or unknown:
        raise ValueError("; ".join(filter(None, (
            f"missing {', '.join(missing)}" if missing else "",
            f"unsupported {', '.join(unknown)}" if unknown else "",
        ))) + f". {name} takes: {', '.join(tool.properties) or 'no arguments'}.")
    types = {"string": str, "integer": int, "boolean": bool}
    for key, value in cleaned.items():
        rule = tool.properties[key]
        if rule["type"] == "string" and type(value) in (int, float):
            value = cleaned[key] = str(value)
        if type(value) is not types[rule["type"]]:
            raise ValueError(f"{key} must be a {rule['type']}.")
        if isinstance(value, str) and len(value) > rule.get("maxLength", 100):
            raise ValueError(f"{key} is too long.")
        if "enum" in rule and value not in rule["enum"]:
            raise ValueError(f"{key} must be one of: {', '.join(rule['enum'])}.")
    return tool.prepare(cleaned, context)
