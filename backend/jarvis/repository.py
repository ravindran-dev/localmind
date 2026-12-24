"""Resolve user-selected repositories and collect bounded local project evidence."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.database import get_db_connection
from backend.jarvis import tools
from backend.jarvis.paths import PATH_PATTERN, standalone_path
from backend.runtime.manager import ModelNotFound, RuntimeUnavailable

_REPO = r"(?:repo(?:sitory)?|codebase|project)"
_INSPECT = re.compile(r"\b(?:inspect|review|analy[sz]e|explore|read|look\s+(?:at|in)|check|summari[sz]e|explain|overview|insights?|use)\b", re.I)
_STORAGE = re.compile(r"\b(?:disk (?:usage|space|size)|free space|how much space|directory sizes?)\b", re.I)
_NAME = r"([\w][\w.-]{0,79})"
_BEFORE_NOUN = re.compile(rf"\b{_NAME}\s+{_REPO}\b", re.I)
_AFTER_NOUN = re.compile(rf"\b{_REPO}\s+(?:named\s+|called\s+)?{_NAME}", re.I)
_NAMED_CHILD = re.compile(rf"""\s+(?:as|named|called)\s+[`"']?{_NAME}""", re.I)
_STOP = {"a", "an", "the", "my", "our", "this", "that", "local", "current", "existing",
         "cloned", "where", "is", "and", "for", "from", "at", "in", "it", "you", "its",
         "inspect", "review", "analyze", "analyse", "check", "use", "read", "explain",
         "git", "readme", "readme.md", "file", "files", "code", "structure", "layout",
         "root", "tree", "overview", "architecture", "source", "dependencies"}
_SCOPE_ONLY = re.compile(
    r"^\s*(?:(?:bro|please)\s+|,\s*)*(?:use|look in|(?:it(?:'s| is)|the repo is)\s+in)\b", re.I,
)
_FOLLOW = re.compile(
    r"^\s*(?:(?:bro|please|and)\s+|[, ]+)*(?:continue\b|go on\b|what about\b|"
    r"where (?:is|are)\b.*\b(?:implemented|defined|declared|located)\b|"
    r"(?:how|what|why)\b.*\b(?:it|its|this|that|they)\b|"
    r"how (?:does|do|is|are)\b.*\b(?:work|implemented|wired|used)\b|"
    r"what does\b.*\bdo\b|"
    r"(?:explain|show|find|summari[sz]e|give)\b.*\b"
    r"(?:it|its|this|that|more|entry point|readme|source|tests?)\b)", re.I,
)
_REFERENTIAL = re.compile(rf"\b(?:this|that|the same|our|the current)\s+{_REPO}\b", re.I)
_NOUN = re.compile(rf"\b{_REPO}\b", re.I)
_OVERVIEW = re.compile(
    rf"\b(?:insights?|overview|summari[sz]e|"
    rf"(?:explain(?: to)?(?: me)?|what (?:is|does)) (?:this|that|the) {_REPO}|"
    rf"thoughts (?:on|about|you have)|tell me about|understand the (?:system|{_REPO}))\b", re.I,
)
# Questions that name a checkout without calling it a repo: "how does dmon start?"
_ABOUT = re.compile(
    r"^\s*(?:(?:bro|please|hey|ok|so|and)[,\s]+)*(?:(?:can|could|would) you\s+)?(?:understand|explain|describe|inspect|review|"
    r"analy[sz]e|explore|summari[sz]e|tell me|give me|show me|what|how|why|where|which|who|does|is|are)\b", re.I,
)
_ACCESS_DENIAL = re.compile(
    r"\b(?:cannot|can’t|can't|do not|don’t|don't|unable to)\s+(?:directly\s+)?"
    r"(?:access|inspect|read|open|see|have access to)\b[^.!?\n]{0,80}"
    r"\b(?:repositor(?:y|ies)|repo|local files?|filesystem|project|folder)\b", re.I,
)
_FILES = (
    ("README.md", 2000), ("README.rst", 2000), ("README", 2000),
    ("Cargo.toml", 700), ("package.json", 700), ("pyproject.toml", 700), ("go.mod", 600),
    ("frontend/package.json", 700), ("docs/ARCHITECTURE.md", 1050),
    ("frontend/src/App.tsx", 650), ("frontend/src/api/client.ts", 950),
)
_ENTRY_LINES = re.compile(
    r"^\s*(?:pub mod |(?:pub )?(?:async )?fn main\b)|"
    r"\b(?:UnixListener|TcpListener)::bind\b|\baxum::serve\b|127\.0\.0\.1:",
)


@dataclass(frozen=True)
class Repository:
    root: Path | None = None
    objective: str = ""
    error: str = ""

    def overview(self, prompt: str) -> bool:
        return bool(_OVERVIEW.search(self.objective if _scope_only(prompt) else prompt))


def _repo_root(path: Path, *, parent: Path | None = None) -> Path | None:
    try:
        raw = path.expanduser().absolute()
        if not tools.workspace_enabled(raw):
            return None
        root = raw.resolve(strict=True)
        if (tools.workspace_enabled(root) and root.is_dir()
                and (parent is None or root.is_relative_to(parent.resolve(strict=True)))
                and (root / ".git").exists()):
            return root
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _scope_only(prompt: str) -> bool:
    return bool(standalone_path(prompt) or _SCOPE_ONLY.match(prompt))


def _subject(prompt: str) -> str | None:
    for pattern in (_BEFORE_NOUN, _AFTER_NOUN):
        for match in pattern.finditer(prompt):
            name = match[1].rstrip(".")
            if name and name.casefold() not in _STOP:
                return name
    return None


def _named_checkout(prompt: str, workspace: Path | None) -> Path | None:
    """Match one checkout the user names in a question, such as "how does dmon start?"."""
    if not _ABOUT.match(prompt) or _STORAGE.search(prompt):
        return None
    words = {word.rstrip(".").casefold() for word in re.findall(r"[\w][\w.-]{2,79}", prompt)} - _STOP
    matches = set()
    for base in {Path.home(), workspace or Path.home()}:
        try:
            matches.update(root for entry in base.iterdir() if entry.name.casefold() in words
                           and (root := _repo_root(entry)))
        except OSError:
            continue
    return matches.pop() if len(matches) == 1 else None


def _paths(prompt: str) -> dict[str, re.Match[str]]:
    clean = re.sub(r"```[^\n]*\n[\s\S]*?(?:```|$)", "", prompt)
    paths = {}
    for match in PATH_PATTERN.finditer(clean):
        path = match["quoted"] or match["plain"].rstrip(".,;:!?/")
        if path:
            paths[path] = match
    return paths


def _repository_intent(prompt: str, paths: dict[str, re.Match[str]]) -> bool:
    return bool(standalone_path(prompt) or (
        not _STORAGE.search(prompt) and _INSPECT.search(prompt) and (_NOUN.search(prompt) or paths)
    ))


def resolve(prompt: str, workspace: Path | None, remembered: Repository | None,
            prior_user: str = "") -> Repository | None:
    paths = _paths(prompt)
    intent = _repository_intent(prompt, paths)
    bare = standalone_path(prompt)
    if paths and intent:
        if len(paths) != 1:
            # A request for multiple files can still use the caller's selected workspace.
            return None
        value, match = next(iter(paths.items()))
        path = Path(bare or value).expanduser()
        if not path.is_absolute():
            path = (workspace or Path.home()) / path
        root = _repo_root(path)
        child = _NAMED_CHILD.match(match.string, match.end())
        subject = (child[1].rstrip(".") if child else _subject(prompt)) if not bare else None
        if subject and (not root or root.name.casefold() != subject.casefold()):
            candidate = _repo_root(path / subject, parent=path)
            if candidate:
                root = candidate
            elif child or not root:
                return Repository(error=f"I couldn’t find the local Git checkout `{subject}` directly inside `{path}`.")
        if root:
            if _scope_only(prompt):
                objective = (prior_user if _repository_intent(prior_user, _paths(prior_user))
                             and not _scope_only(prior_user) else "")
                if not objective and remembered and remembered.root == root:
                    objective = remembered.objective
                return Repository(root, objective or "Inspect this repository and give a grounded overview.")
            return Repository(root, prompt[:1000])
        # Ordinary file requests still use the selected workspace's existing read tools.
        if not bare and not _NOUN.search(prompt) and not re.search(r"\b(?:local folder|cloned? folder)\b", prompt, re.I):
            return None
        return Repository(error=f"I couldn’t open `{bare or value}` as a local Git repository. Check the path or give me the checkout directory.")

    if intent:
        subject = _subject(prompt)
        if subject:
            bases = list(dict.fromkeys((workspace or Path.home(), Path.home())))
            candidates = [base / subject for base in bases]
            if workspace and workspace.name.casefold() == subject.casefold():
                candidates.insert(0, workspace)
            matches = list(dict.fromkeys(root for path in candidates if (root := _repo_root(path))))
            if len(matches) == 1:
                return Repository(matches[0], prompt[:1000])
            if matches:
                options = ", ".join(f"`{root}`" for root in matches)
                return Repository(error=f"I found multiple local checkouts of `{subject}` ({options}). Which path should I inspect?")
            return Repository(error=f"I couldn’t find a local Git checkout named `{subject}` in the current directory or your home directory. Share its path and I’ll inspect it.")

    refers_to_repo = bool(_REFERENTIAL.search(prompt) or intent)
    followup = bool(_FOLLOW.match(prompt) and (
        _repository_intent(prior_user, _paths(prior_user)) or _FOLLOW.match(prior_user) or not prior_user
    ))
    if not remembered and followup and _repository_intent(prior_user, _paths(prior_user)):
        remembered = resolve(prior_user, workspace, None)
        if remembered and remembered.error:
            return remembered
    named = None if paths else _named_checkout(prompt, workspace)
    if named and not (remembered and remembered.root == named):
        return Repository(named, prompt[:1000])
    if remembered and (refers_to_repo or followup) and not _STORAGE.search(prompt):
        if remembered.root and (root := _repo_root(remembered.root)):
            return Repository(root, remembered.objective)
        return Repository(error="The repository saved in this chat is unavailable. Give me its current local path.")
    if refers_to_repo and workspace and (root := _repo_root(workspace)):
        return Repository(root, prompt[:1000])
    return remembered if named else None


def recalled(session_id: str) -> Repository | None:
    if not session_id:
        return None
    with closing(get_db_connection()) as conn:
        row = conn.execute("SELECT path, objective FROM jarvis_repositories WHERE session_id = ?", (session_id,)).fetchone()
    return Repository(Path(row["path"]) if row["path"] else None, row["objective"]) if row else None


def remember(session_id: str, repo: Repository) -> None:
    with closing(get_db_connection()) as conn, conn:
        conn.execute(
            "INSERT INTO jarvis_repositories(session_id,path,objective) VALUES(?,?,?) "
            "ON CONFLICT(session_id) DO UPDATE SET path=excluded.path, objective=excluded.objective",
            (session_id, str(repo.root) if repo.root else "", repo.objective),
        )


@dataclass(frozen=True)
class RepositoryEvidence:
    root: Path
    entries: list[str]
    excerpts: dict[str, str]

    def model_context(self) -> str:
        excerpts = "\n\n".join(f"File {path}\n{body}" for path, body in self.excerpts.items())
        return f"Repository read from disk at {self.root}\nRoot entries: {', '.join(self.entries)}\n\n{excerpts}"

    def summary(self) -> str:
        lines = [f"I inspected the local repository at `{self.root}`."]
        readme = next((body for name, body in self.excerpts.items() if name.startswith("README")), "")
        for line in readme.splitlines():
            if line.startswith("# ") and len(line) < 140:
                lines.append(f"\n**{line[2:].strip()}**")
                break
        description = next((line.strip() for line in readme.splitlines()
                            if line[:1].isalpha() and 24 <= len(line) <= 260), "")
        if description:
            lines.append(f"\nThe README describes it this way: {description}")
        if self.entries:
            lines.append("\nTop-level entries include " + ", ".join(f"`{entry}`" for entry in self.entries[:8]) + ".")
        if self.excerpts:
            lines.append("\nFiles read: " + ", ".join(f"`{name}`" for name in self.excerpts) + ".")
        return "\n".join(lines)


def inspect(root: Path) -> RepositoryEvidence:
    context = {"workspace_path": str(root)}
    listed = tools.invoke("filesystem.list", {"path": "."}, agent_id="coding", context=context)["result"]
    entries = listed["entries"]
    root_names = {entry.rstrip("/") for entry in entries}
    excerpts = {}

    def read(path: str, limit: int, offset: int = 0) -> dict[str, Any] | None:
        try:
            return tools.invoke("filesystem.read", {"path": path, "limit": limit, "offset": offset},
                                agent_id="coding", context=context)["result"]
        except (OSError, ValueError, PermissionError):
            return None

    for path, limit in _FILES:
        if path.startswith("README") and any(name.startswith("README") for name in excerpts):
            continue
        if not listed["truncated"] and path.split("/")[0] not in root_names:
            continue
        result = read(path, limit)
        if result and result["content"].strip():
            excerpts[path] = result["content"]
    if cargo := excerpts.get("Cargo.toml"):
        try:
            workspace = tomllib.loads(cargo).get("workspace", {})
        except tomllib.TOMLDecodeError:
            workspace = {}
        members = workspace.get("members", []) if isinstance(workspace, dict) else []
        for member in members[:4] if isinstance(members, list) else []:
            if not isinstance(member, str) or not member:
                continue
            for filename in ("lib.rs", "main.rs"):
                path = f"{member}/src/{filename}"
                result = read(path, 6000)
                if not result:
                    continue
                content = result["content"]
                if result["next_offset"] is not None and (extra := read(path, 3200, result["next_offset"])):
                    content += extra["content"]
                lines = [line.strip()[:150] for line in content.splitlines() if _ENTRY_LINES.search(line)]
                if lines:
                    excerpts[path] = "\n".join(lines[:12])[:700]
                break
    return RepositoryEvidence(root, entries[:32], excerpts)


def grounded_events(events: Iterable[dict[str, Any]], evidence: RepositoryEvidence, *,
                    overview: bool = False) -> Iterator[dict[str, Any]]:
    """Stream a repo answer, replacing a false "I can't access it" opening with real evidence.

    Such denials come first, so only the opening is held back for the check.
    """
    opening = ""
    checked = denied = answered = False

    def release() -> Iterator[dict[str, Any]]:
        nonlocal checked, denied
        checked = True
        denied = bool(_ACCESS_DENIAL.search(opening))
        if denied or opening:
            yield {"event": "token", "text": evidence.summary() if denied else opening}

    try:
        for event in events:
            if event["event"] == "token":
                answered = True
                if not checked:
                    opening += event["text"]
                    if len(opening) >= 240:
                        yield from release()
                elif not denied:
                    yield event
                continue
            if event["event"] == "usage":
                if not checked:
                    yield from release()
                if overview and answered and not denied and evidence.excerpts:
                    paths = ", ".join(f"`{path}`" for path in list(evidence.excerpts)[:8])
                    yield {"event": "token", "text": f"\n\n**Local files inspected:** {paths}."}
            yield event
    except (ModelNotFound, RuntimeUnavailable, RuntimeError, ValueError):
        if opening and not checked:
            yield from release()
        yield {"event": "token", "text": ("\n\n" if answered else "")
               + "The local model couldn’t complete the analysis.\n\n" + evidence.summary()}
        yield {"event": "usage", "prompt_tokens": 0, "completion_tokens": 0}
