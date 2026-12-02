"""Typed, permission-aware tool registry shared by JARVIS clients and agents."""

from __future__ import annotations

import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from backend import imagegen
from backend.jarvis import index as jarvis_index
from backend.jarvis import package_actions, system
from backend.runtime.manager import runtime_manager


@dataclass(frozen=True)
class ToolSpec:
    id: str
    description: str
    input_schema: dict[str, Any]
    permission: str
    agents: tuple[str, ...]
    execute: Callable[[dict[str, Any], bool, dict[str, Any]], dict[str, Any]]

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "description": self.description,
                "input_schema": self.input_schema, "permission": self.permission,
                "agents": list(self.agents)}


def _validate(spec: ToolSpec, arguments: dict[str, Any]) -> None:
    schema = spec.input_schema
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    missing = [key for key in required if key not in arguments]
    extra = sorted(set(arguments) - set(properties))
    if missing:
        raise ValueError(f"Missing required tool arguments: {', '.join(missing)}")
    if extra:
        raise ValueError(f"Unsupported tool arguments: {', '.join(extra)}")
    for key, value in arguments.items():
        rule = properties[key]
        expected = rule.get("type")
        valid = {
            "string": lambda item: isinstance(item, str),
            "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
            "boolean": lambda item: isinstance(item, bool),
            "array": lambda item: isinstance(item, list),
        }.get(expected)
        if valid and not valid(value):
            raise ValueError(f"Tool argument '{key}' must be {expected}.")
        if isinstance(value, str):
            if len(value) < rule.get("minLength", 0):
                raise ValueError(f"Tool argument '{key}' is too short.")
            if len(value) > rule.get("maxLength", 100_000):
                raise ValueError(f"Tool argument '{key}' is too long.")
            if "enum" in rule and value not in rule["enum"]:
                raise ValueError(f"Unsupported value for '{key}'.")
        if expected == "integer" and "minimum" in rule and value < rule["minimum"]:
            raise ValueError(f"Tool argument '{key}' is below its minimum.")
        if expected == "integer" and "maximum" in rule and value > rule["maximum"]:
            raise ValueError(f"Tool argument '{key}' is above its maximum.")
        if expected == "array":
            if len(value) < rule.get("minItems", 0) or len(value) > rule.get("maxItems", 100):
                raise ValueError(f"Tool argument '{key}' has an invalid number of items.")
            item_schema = rule.get("items", {})
            item_type = item_schema.get("type")
            if item_type == "string" and any(not isinstance(item, str) for item in value):
                raise ValueError(f"Tool argument '{key}' must contain only strings.")
            if item_type == "string":
                for item in value:
                    if len(item) < item_schema.get("minLength", 0) or len(item) > item_schema.get("maxLength", 100_000):
                        raise ValueError(f"Tool argument '{key}' contains an invalid string length.")


def _system_inspect(args: dict[str, Any], _approved: bool, _context: dict[str, Any]) -> dict[str, Any]:
    return {"status": "completed", "result": system.inspect(args["category"])}


_UNIT_NAME = re.compile(r"^[A-Za-z0-9@._:-]{1,128}$")


def _service_status(args: dict[str, Any], _approved: bool, _context: dict[str, Any]) -> dict[str, Any]:
    unit = args["unit"].strip()
    if not _UNIT_NAME.fullmatch(unit):
        raise ValueError("Invalid systemd unit name.")
    argv = ["systemctl"]
    if args.get("user"):
        argv.append("--user")
    argv.extend(["--no-pager", "-n", "25", "status", "--", unit])
    return {"status": "completed", "result": {"unit": unit, **system._run(argv, 6.0)}}


def _package_install(args: dict[str, Any], approved: bool, _context: dict[str, Any]) -> dict[str, Any]:
    if "package" in args and "packages" in args:
        raise ValueError("Provide 'package' or 'packages', not both.")
    packages = args.get("packages") or [args.get("package", "")]
    if not isinstance(packages, list) or not packages:
        raise ValueError("Provide one or more package names.")
    plan_hash = args.get("plan_hash")
    if not approved or not plan_hash:
        plan = package_actions.prepare(packages)
        if not plan["approval_required"]:
            return {"status": "terminal_required", "result": plan}
        return {
            "status": "permission_required",
            "permission_request": {
                "id": f"package.install:{','.join(packages)}:{plan['plan_hash']}",
                "title": f"Install {plan['package']} with Archon",
                "summary": "Review Archon's resolved package plan, then approve once to open PolicyKit authentication.",
                "source": plan["source"],
                "privilege": plan["privilege"],
                "command": plan["command"],
                "plan": plan["plan"],
                "plan_hash": plan["plan_hash"],
                "package": plan["package"],
                "packages": packages,
                "once_only": True,
            },
        }
    result = package_actions.execute(packages, plan_hash)
    return {"status": "completed" if result["success"] else "failed", "result": result}


def _workspace_search(args: dict[str, Any], _approved: bool, _context: dict[str, Any]) -> dict[str, Any]:
    workspace_id = args["workspace_id"]
    if not jarvis_index.has_workspace(workspace_id):
        return {"status": "completed", "result": {"indexed": False, "results": []}}
    embedded = runtime_manager.embed("embeddings", [args["query"]])
    found = jarvis_index.search(workspace_id, embedded["embeddings"][0], args.get("limit", 5))
    return {"status": "completed", "result": {
        "indexed": True, "model": embedded["model"], "results": found,
    }}


def _image_generate(args: dict[str, Any], _approved: bool, _context: dict[str, Any]) -> dict[str, Any]:
    result = imagegen.submit(args["prompt"], width=args.get("width", imagegen.DEFAULT_SIZE),
                             height=args.get("height", imagegen.DEFAULT_SIZE), steps=args.get("steps"),
                             seed=args.get("seed"))
    return {"status": "completed", "result": result}


_PRIVATE_NAMES = {".git", ".ssh", ".gnupg", ".aws", ".config", ".local", ".codex",
                  ".claude", ".gemini", ".venv", "node_modules", "__pycache__"}


def _private_path(name: str) -> bool:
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
        and not any(part == ".." or _private_path(part) for part in root.parts[1:])
    )


@contextmanager
def _workspace_entry(context: dict[str, Any], value: str, *, directory: bool = False):
    root_value = context.get("workspace_path")
    if not root_value:
        raise PermissionError("Select a project directory to use workspace tools.")
    root = Path(root_value)
    if not workspace_enabled(root):
        raise PermissionError("Select a specific project directory.")
    requested = Path(value)
    try:
        relative = requested.relative_to(root) if requested.is_absolute() else requested
    except ValueError as exc:
        raise PermissionError("The path is outside the selected workspace.") from exc
    if any(part == ".." or _private_path(part) for part in relative.parts):
        raise PermissionError("The path is outside the workspace or contains protected data.")

    # Walk by directory descriptor so changing a path to a symlink mid-request
    # cannot redirect the read. Nonblocking opens also avoid hanging on FIFOs.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    path = root / relative
    descriptor = os.open("/", flags | os.O_DIRECTORY)
    try:
        parts = path.parts[1:]
        for index, part in enumerate(parts):
            entry_flags = flags | (os.O_DIRECTORY if directory or index < len(parts) - 1 else 0)
            child = os.open(part, entry_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        if not directory and not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Workspace reads require a regular text file.")
        yield path, descriptor
    finally:
        os.close(descriptor)


def _filesystem_list(args: dict[str, Any], _approved: bool, context: dict[str, Any]) -> dict[str, Any]:
    with _workspace_entry(context, args.get("path", "."), directory=True) as (target, fd):
        with os.scandir(fd) as entries:
            names = []
            for entry in entries:
                if entry.is_symlink() or _private_path(entry.name):
                    continue
                names.append(entry.name + ("/" if entry.is_dir(follow_symlinks=False) else ""))
                if len(names) == 81:
                    break
    return {"status": "completed", "result": {
        "path": str(target), "entries": sorted(names[:80]), "truncated": len(names) > 80,
    }}


def _filesystem_read(args: dict[str, Any], _approved: bool, context: dict[str, Any]) -> dict[str, Any]:
    offset = args.get("offset", 0)
    limit = args.get("limit", 4000)
    with _workspace_entry(context, args["path"]) as (target, fd):
        data = os.pread(fd, limit + 1, offset)
    if b"\0" in data:
        raise ValueError("Workspace reads require a regular text file.")
    content, _ = system.trust_layer.redact_secrets(data[:limit].decode("utf-8", errors="replace"))
    return {"status": "completed", "result": {
        "path": str(target), "offset": offset, "content": content,
        "next_offset": offset + limit if len(data) > limit else None,
    }}


_SPECS = {
    "system.inspect": ToolSpec(
        "system.inspect", "Collect bounded, read-only host evidence.",
        {"type": "object", "properties": {"category": {"type": "string", "enum": [
            "health", "hardware", "drivers", "network", "storage", "services", "logs", "ports",
            "updates", "packages", "processes", "process", "background_processes", "inspect",
            "desktop", "compositor", "window_manager", "privacy", "pulse", "agent_audit"]}},
         "required": ["category"], "additionalProperties": False},
        "allow", ("system_observer",), _system_inspect,
    ),
    "service.status": ToolSpec(
        "service.status", "Inspect read-only systemd status and recent logs for a specific service unit.",
        {"type": "object", "properties": {
            "unit": {"type": "string", "minLength": 1, "maxLength": 128},
            "user": {"type": "boolean"},
        }, "required": ["unit"], "additionalProperties": False},
        "allow", ("system_observer", "general"), _service_status,
    ),
    "package.install": ToolSpec(
        "package.install", "Preview Arch packages or a Nizho Flatpak app with Archon and route to the host’s approval flow.",
        {"type": "object", "properties": {
            "package": {"type": "string", "minLength": 1, "maxLength": 128},
            "packages": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 128}, "minItems": 1, "maxItems": 20},
            "plan_hash": {"type": "string", "minLength": 64, "maxLength": 64},
        }, "required": [], "additionalProperties": False},
        "ask", ("package_manager", "dependency_analysis"), _package_install,
    ),
    "workspace.search": ToolSpec(
        "workspace.search", "Search the user's explicitly indexed local workspace by semantic similarity.",
        {"type": "object", "properties": {
            "workspace_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "query": {"type": "string", "minLength": 1, "maxLength": 2000},
            "limit": {"type": "integer", "minimum": 1},
        }, "required": ["workspace_id", "query"], "additionalProperties": False},
        "allow", ("coding",), _workspace_search,
    ),
    "workspace.list": ToolSpec(
        "workspace.list", "List up to 80 entries in the selected project directory.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_list,
    ),
    "workspace.read": ToolSpec(
        "workspace.read", "Read a bounded section of a text file inside the selected project directory.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 6000},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_read,
    ),
    "filesystem.list": ToolSpec(
        "filesystem.list", "List up to 80 entries in the selected project directory. Use a project-relative path.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_list,
    ),
    "filesystem.read": ToolSpec(
        "filesystem.read", "Read a text file inside the selected project. Use the next_offset to continue a partial read.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 6000},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_read,
    ),
    "image.generate": ToolSpec(
        "image.generate", "Generate an image using the configured local image backend.",
        {"type": "object", "properties": {
            "prompt": {"type": "string", "minLength": 1, "maxLength": 2000},
            "width": {"type": "integer", "minimum": 64},
            "height": {"type": "integer", "minimum": 64},
            "steps": {"type": "integer", "minimum": 1},
            "seed": {"type": "integer"},
        }, "required": ["prompt"], "additionalProperties": False},
        "allow", ("general",), _image_generate,
    ),
}


def package_install_intent(request: str) -> str | None:
    match = re.fullmatch(
        r"\s*(?:(?:please|can you|could you)\s+)?install\s+(?:(?:the|package|app)\s+)*"
        r"([A-Za-z0-9@._+-]+(?:/[A-Za-z0-9._-]+){0,3})(?:\s+(?:using|with|via)\s+archon)?\s*[.!]?\s*",
        request, re.I,
    )
    target = match.group(1).rstrip(".") if match else ""
    return target if 0 < len(target) <= 128 and target.casefold() not in {"dependencies", "dependency", "packages", "apps"} else None


def list_tools(agent_id: str | None = None) -> list[dict[str, Any]]:
    return [spec.public() for spec in _SPECS.values()
            if agent_id is None or agent_id in spec.agents]


def invoke(tool_id: str, arguments: dict[str, Any], *, approved: bool = False,
           agent_id: str | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = _SPECS.get(tool_id)
    if spec is None:
        raise KeyError(f"Unknown JARVIS tool: {tool_id}")
    if agent_id is not None and agent_id not in spec.agents:
        raise PermissionError(f"Agent '{agent_id}' is not allowed to use '{tool_id}'.")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    _validate(spec, arguments)
    if spec.permission == "ask" and not approved:
        # The first invocation creates a plan only; it does not change system state.
        result = spec.execute(arguments, False, context or {})
    else:
        result = spec.execute(arguments, approved, context or {})
    return {"tool": tool_id, "permission": spec.permission, **result}
