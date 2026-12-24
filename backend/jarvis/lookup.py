"""Find the project files a question is about, without a model or embedding call."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from backend.jarvis.paths import private_path, workspace_enabled
from backend.security.trust import trust_layer

MENTION = re.compile(r"(?<![\w@/.])@(?P<path>(?:~/|\./|/)?[\w][\w./+-]*)")
MAX_MENTIONS = 4
MENTION_CHARS = 9000
EXCERPT_CHARS = 900
MAX_FILE_BYTES = 512 * 1024

_WORD = re.compile(r"[A-Za-z_][\w-]*(?:[./][\w-]+)*")
_COMMON = frozenset(
    "about after again also another answer any app application are around because been before being best both bro but "
    "can change check code could create describe detail details did does doing done each every example explain feature "
    "file files find first fix folder for from function get give good happen happens have help here how implement "
    "implemented inspect into just know like line lines list local look made main make many more most much need not "
    "note now one only open our out over please program project read repo repository review run same see should show "
    "some source start step system take tell than thank that the their them then there these they thing things think "
    "this those thoughts through time understand use used user uses using very want was way well were what when where "
    "which who why will with work working works would write you your".split()
)
_DEFINITION = r"\b(?:def|class|fn|func|function|struct|enum|trait|impl|interface|type|const|let|var|static|mod)\s+(?:\w+\s+)?"
_NOISE = ("*.lock", "*.min.*", "*.svg", "*.map", "package-lock.json", "CHANGELOG*")


@dataclass(frozen=True)
class Excerpt:
    path: str
    line: int
    text: str
    complete: bool = False


def terms(prompt: str) -> list[str]:
    """Pick searchable words, with likely code identifiers first."""
    words = [match[0].strip("-./") for match in _WORD.finditer(MENTION.sub(" ", prompt[:4000]))]
    unique = {word.casefold(): word for word in reversed(words)
              if len(word) >= 3 and word.casefold() not in _COMMON}
    found = sorted(unique.values(), key=words.index)
    return sorted(found, key=lambda word: not _identifier(word))[:8]


def _identifier(word: str) -> bool:
    return any(mark in word for mark in "_./") or bool(re.search(r"[a-z][A-Z]|\d", word))


def _read(root: Path, relative: str) -> str | None:
    """Read a project text file through the same guarded path as the file tools."""
    from backend.jarvis.tools import _workspace_entry

    try:
        with _workspace_entry({"workspace_path": str(root)}, relative) as (_, descriptor):
            data = os.pread(descriptor, MAX_FILE_BYTES, 0)
    except (OSError, PermissionError, ValueError):
        return None
    return None if b"\0" in data else data.decode("utf-8", errors="replace")


def _project_of(path: Path) -> Path | None:
    """The checkout holding a file, or its folder when it is not in one."""
    folder = path if path.is_dir() else path.parent
    for parent in (folder, *folder.parents):
        if not workspace_enabled(parent):
            break
        if (parent / ".git").exists():
            return parent
    return folder if workspace_enabled(folder) else None


def mentioned(prompt: str, workspace: Path | None) -> tuple[Path | None, list[Excerpt]]:
    """Read the files a prompt names with @path. Unknown names stay ordinary text."""
    targets: list[tuple[Path, str]] = []
    for match in MENTION.finditer(prompt):
        name = match["path"].rstrip(".")
        path = Path(name).expanduser()
        if not path.is_absolute():
            if workspace is None:
                continue
            path = workspace / path
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        root = workspace if workspace and workspace_enabled(workspace) and path.is_relative_to(workspace) else _project_of(path)
        if root and (root, str(path.relative_to(root))) not in targets:
            targets.append((root, str(path.relative_to(root))))
    targets = targets[:MAX_MENTIONS]
    excerpts = []
    remaining = MENTION_CHARS
    for index, (root, relative) in enumerate(targets):
        if (root / relative).is_dir():
            names = [name for name in project_files(root) if relative == "." or name.startswith(relative + "/")]
            text: str | None = "\n".join(names[:80])
        else:
            text = _read(root, relative)
        if not text:
            continue
        # Short files leave their unused share to the ones after them.
        share = remaining // (len(targets) - index)
        text = trust_layer.redact_secrets(text)[0]
        excerpts.append(Excerpt(relative, 1, text[:share], len(text) <= share))
        remaining -= min(len(text), share)
    return (targets[0][0] if excerpts else None), excerpts


def project_files(root: Path, limit: int = 20_000) -> list[str]:
    """List searchable files, honouring ignore rules and leaving out private names."""
    if not workspace_enabled(root) or not (rg := shutil.which("rg")):
        return []
    try:
        listing = subprocess.run([rg, "--files", "--no-messages"], cwd=root, capture_output=True, text=True,
                                 errors="replace", timeout=3, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted(name for name in listing.splitlines()[:limit]
                  if not any(private_path(part) for part in name.split("/")))


def search(root: Path, prompt: str, limit: int = 4) -> list[Excerpt]:
    """Return the best matching passages, preferring definitions and rare words."""
    wanted = terms(prompt)
    if not wanted or not workspace_enabled(root) or not (rg := shutil.which("rg")):
        return []
    argv = [rg, "--line-number", "--no-heading", "--with-filename", "--null", "--ignore-case", "--fixed-strings",
            "--no-messages", "--max-count", "40", "--max-columns", "300", "--max-filesize", "512K"]
    for pattern in _NOISE:
        argv += ["--glob", "!" + pattern]
    for term in wanted:
        argv += ["-e", term]
    try:
        output = subprocess.run([*argv, "./"], cwd=root, capture_output=True, text=True, errors="replace",
                                timeout=2, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []

    lowered = [term.casefold() for term in wanted]
    definitions = [re.compile(_DEFINITION + re.escape(term), re.I) for term in wanted]
    hits: dict[str, list[tuple[int, set[int], bool]]] = defaultdict(list)
    for row in output.splitlines()[:20_000]:
        name, separator, rest = row.partition("\0")
        number, colon, text = rest.partition(":")
        if not (separator and colon and number.isdecimal()):
            continue
        folded = text.casefold()
        matched = {index for index, term in enumerate(lowered) if term in folded}
        if matched:
            defines = any(definitions[index].search(text) for index in matched)
            hits[name.removeprefix("./")].append((int(number), matched, defines))
    hits = {name: rows for name, rows in hits.items() if not any(private_path(part) for part in name.split("/"))}
    if not hits:
        return []
    seen_in = [sum(any(index in matched for _, matched, _ in rows) for rows in hits.values())
               for index in range(len(wanted))]
    weight = [math.log(1 + len(hits) / count) + (0.5 if _identifier(wanted[index]) else 0) if count else 0.0
              for index, count in enumerate(seen_in)]

    ranked = []
    for name, rows in hits.items():
        covered = set().union(*(matched for _, matched, _ in rows))
        score = sum(weight[index] for index in covered)
        score += sum(weight[index] for index, term in enumerate(lowered) if term in name.casefold())
        # Centre the excerpt on the densest group of matches.
        best, line = 0.0, rows[0][0]
        for number, _, _ in rows:
            nearby = [row for row in rows if number <= row[0] < number + 16]
            value = sum(weight[index] for index in set().union(*(row[1] for row in nearby)))
            value += 1.5 * any(row[2] for row in nearby)
            if value > best:
                best, line = value, number
        score += best
        if re.search(r"(?:^|/)(?:tests?|docs?|examples?)/|\.(?:md|rst|txt)$", name):
            score *= 0.7
        ranked.append((score, name, line))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    results = []
    for _, name, line in ranked[:limit]:
        source = _read(root, name)
        if source is None:
            continue
        lines = source.splitlines()
        first = max(0, line - 4)
        text = "\n".join(lines[first:first + 24])[:EXCERPT_CHARS]
        results.append(Excerpt(name, first + 1, trust_layer.redact_secrets(text)[0]))
    return results


def as_context(excerpts: list[Excerpt]) -> str:
    return "\n\n".join(
        f"File {item.path}" + ("" if item.complete else f" (part, from line {item.line})") + f"\n{item.text}"
        for item in excerpts
    )
