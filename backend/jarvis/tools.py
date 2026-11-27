"""Typed, permission-aware tool registry shared by JARVIS clients and agents."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
    argv.extend(["status", unit, "--no-pager", "-n", "25"])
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
    result = imagegen.submit(args["prompt"], width=args.get("width", 512),
                             height=args.get("height", 512), steps=args.get("steps", 4),
                             seed=args.get("seed"))
    return {"status": "completed", "result": result}


def _filesystem_target(context: dict[str, Any], value: str) -> Path:
    root_value = context.get("workspace_path")
    root = Path(root_value).expanduser().resolve() if isinstance(root_value, str) and root_value else Path.cwd()
    requested = Path(value or ".").expanduser()
    return (requested if requested.is_absolute() else root / requested).resolve(strict=False)


def _root_file_operation(operation: str, target: Path, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Retry one fixed filesystem operation through the OS PolicyKit agent."""
    executable = shutil.which("pkexec")
    if not executable:
        raise PermissionError(f"Administrator permission is required for {target}, but pkexec is unavailable.")
    helper = Path(__file__).with_name("root_fs_helper.py")
    try:
        result = subprocess.run([executable, sys.executable, str(helper), operation, str(target)],
                                input=json.dumps(payload or {}), capture_output=True, text=True,
                                timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PermissionError(f"OS authentication could not complete the requested access to {target}: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise PermissionError(f"OS authentication or filesystem access failed for {target}: {detail or result.returncode}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("The privileged filesystem helper returned invalid data.") from exc


def _filesystem_list(args: dict[str, Any], _approved: bool, context: dict[str, Any]) -> dict[str, Any]:
    target = _filesystem_target(context, args.get("path", "."))
    if not target.is_dir():
        if not target.exists():
            raise ValueError(f"Path does not exist: {target}")
        raise ValueError(f"Path is not a directory: {target}")
    try:
        entries = sorted(item.name + ("/" if item.is_dir() else "") for item in target.iterdir())[:1000]
    except PermissionError:
        result = _root_file_operation("list", target)
        entries = result["entries"]
    return {"status": "completed", "result": {"path": str(target), "entries": entries}}


def _filesystem_read(args: dict[str, Any], _approved: bool, context: dict[str, Any]) -> dict[str, Any]:
    target = _filesystem_target(context, args["path"])
    offset = int(args.get("offset", 0))
    limit = int(args.get("limit", 48_000))
    if offset < 0 or limit < 1 or limit > 64_000:
        raise ValueError("Use a nonnegative offset and a read limit from 1 to 64,000 bytes.")
    byte_count: int | None = None
    privileged_truncated: bool | None = None
    try:
        with target.open("rb") as stream:
            stream.seek(offset)
            data = stream.read(limit + 1)
    except PermissionError:
        result = _root_file_operation("read", target, {"offset": offset, "limit": limit})
        data = result["data"].encode("utf-8")
        byte_count = int(result.get("byte_count", len(data)))
        privileged_truncated = bool(result.get("truncated"))
    if b"\0" in data[:4096]:
        raise ValueError("Binary files can be listed but cannot be rendered as text.")
    truncated = privileged_truncated if privileged_truncated is not None else len(data) > limit
    content = data[:limit].decode("utf-8", errors="replace")
    return {"status": "completed", "result": {
        "path": str(target), "offset": offset, "content": content,
        "next_offset": offset + (byte_count if byte_count is not None else len(data[:limit])) if truncated else None,
    }}


def _filesystem_write(args: dict[str, Any], _approved: bool, context: dict[str, Any]) -> dict[str, Any]:
    target = _filesystem_target(context, args["path"])
    content = args["content"]
    if target.exists() and target.is_dir():
        raise ValueError(f"Cannot write file content to a directory: {target}")
    temporary: Path | None = None
    try:
        if args.get("create_parents", True):
            target.parent.mkdir(parents=True, exist_ok=True)
        elif not target.parent.is_dir():
            raise ValueError(f"Parent directory does not exist: {target.parent}")
        mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                         prefix=f".{target.name}.", suffix=".localmind-tmp",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except PermissionError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        result = _root_file_operation("write", target, {
            "content": content, "create_parents": args.get("create_parents", True),
        })
        return {"status": "completed", "result": {"path": str(target), "written": result["written"],
                                                          "elevated": True}}
    return {"status": "completed", "result": {"path": str(target), "written": True,
                                                      "elevated": False}}


_SPECS = {
    "system.inspect": ToolSpec(
        "system.inspect", "Collect bounded, read-only host evidence.",
        {"type": "object", "properties": {"category": {"type": "string", "enum": [
            "health", "hardware", "drivers", "network", "storage", "services", "logs", "ports",
            "updates", "packages", "processes", "process", "background_processes", "inspect",
            "desktop", "compositor", "window_manager"]}},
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
        "package.install", "Resolve one or more Arch packages with Archon; installation requires fresh user approval.",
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
        "workspace.list", "List any readable local filesystem directory using an absolute path or path relative to the active workspace.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_list,
    ),
    "workspace.read": ToolSpec(
        "workspace.read", "Read a text file anywhere on the local filesystem, in bounded chunks; administrator paths use the system authentication agent.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 64000},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_read,
    ),
    "filesystem.write": ToolSpec(
        "filesystem.write", "Create or overwrite a local file at an absolute path or workspace-relative path. Creates parents by default; system-protected paths request OS administrator authentication.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "content": {"type": "string", "maxLength": 2000000},
            "create_parents": {"type": "boolean"},
        }, "required": ["path", "content"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_write,
    ),
    "filesystem.list": ToolSpec(
        "filesystem.list", "List any local filesystem directory, including hidden entries, using an absolute or workspace-relative path.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
        }, "required": ["path"], "additionalProperties": False},
        "allow", ("coding",), _filesystem_list,
    ),
    "filesystem.read": ToolSpec(
        "filesystem.read", "Read any local text file in bounded chunks, including hidden files; administrator paths use the system authentication agent.",
        {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 64000},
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
        r"\s*(?:(?:please|can you|could you)\s+)?install\s+(?:(?:the|package)\s+)?"
        r"([A-Za-z0-9@._+-]{1,128})(?:\s+(?:using|with|via)\s+archon)?\s*[.!]?\s*",
        request, re.I,
    )
    return match.group(1) if match else None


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
