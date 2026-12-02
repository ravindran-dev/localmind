"""Narrow Archon package workflow with a visible plan and OS Polkit auth."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import subprocess
import threading
import time
from pathlib import Path

from backend.jarvis import system
from backend.security.executables import trusted_system_executable
from backend.security.trust import trust_layer

PACKAGE_NAME = re.compile(r"^[A-Za-z0-9@._+][A-Za-z0-9@._+-]{0,127}$")
_APP_ID = r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*){2,}"
_APP_REF = re.compile(rf"(?:{_APP_ID}|app/{_APP_ID}/[A-Za-z0-9_-]+/[A-Za-z0-9._-]+)")
_REVIEWS: dict[str, tuple[float, str]] = {}
_REVIEW_LOCK = threading.Lock()
_REVIEW_SECONDS = 600


def _archon() -> str:
    if host_backend() != "arch":
        raise RuntimeError("Reviewed system-package execution through this API requires an Arch host.")
    return trusted_system_executable("archon")


def host_backend() -> str:
    release = system._os_release()
    if system.is_nizho_host(release):
        return "nizho"
    return "arch" if "arch" in {release.get("id"), *release.get("id_like", "").split()} else "unsupported"


def _client() -> str:
    try:
        return trusted_system_executable("archon")
    except RuntimeError:
        if host_backend() == "nizho":
            raise RuntimeError("The OS-managed Archon CLI was not found. Check the Nizho image's Archon package service.") from None
    home = Path.home().resolve()
    for suffix in (".local/bin/archon", ".cargo/bin/archon"):
        try:
            binary = (home / suffix).resolve(strict=True)
            metadata = binary.stat()
            if (binary.is_relative_to(home) and metadata.st_uid == os.getuid()
                    and stat.S_ISREG(metadata.st_mode) and not metadata.st_mode & 0o6022
                    and os.access(binary, os.X_OK)):
                return str(binary)
        except (OSError, RuntimeError):
            continue
    raise RuntimeError("Archon was not found in a system bin directory, ~/.local/bin, or ~/.cargo/bin.")


def _environment() -> dict[str, str]:
    keep = {key: value for key, value in os.environ.items() if key in {
        "HOME", "USER", "LOGNAME", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
        "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_CACHE_HOME", "TERM",
    }}
    return {**keep, "PATH": "/usr/local/bin:/usr/bin:/bin", "NO_COLOR": "1", "LC_ALL": "C.UTF-8"}


def _display(output: str, limit: int = 12000) -> str:
    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    clean = "".join(char for char in clean if char.isprintable() or char in "\n\t")
    return trust_layer.redact_secrets(clean.strip()[:limit])[0]


def _read(executable: str, command: str, arguments: list[str], timeout: int) -> dict:
    try:
        completed = subprocess.run([executable, command, *arguments], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, errors="replace", timeout=timeout,
                                   check=False, env=_environment())
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Archon {command} timed out.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not start Archon {command}.") from exc
    if completed.returncode:
        raise RuntimeError(_display(completed.stderr or completed.stdout) or f"Archon {command} failed.")
    return {"output": _display(completed.stdout), "truncated": len(completed.stdout) > 12000}


def capabilities() -> dict:
    host = host_backend()
    result = {"host": host, "available": False, "localmind_install": "unavailable"}
    try:
        executable = _client()
        report = _read(executable, "capabilities", [], 8)
        if host == "nizho":
            try:
                native = dict(json.loads(report["output"]))
                operations = native.get("flatpak-system", "").split(",")
            except (ValueError, TypeError, AttributeError) as exc:
                raise RuntimeError("Archon did not report the Nizho Flatpak service contract.") from exc
            if not {"plan", "commit"}.issubset(operations):
                raise RuntimeError("The Nizho Flatpak service does not advertise plan and commit support.")
        install = "localmind-review" if host == "arch" and available() else (
            "archon-terminal" if host in {"arch", "nizho"} else "unavailable"
        )
        return {**result, **report, "available": True, "localmind_install": install}
    except RuntimeError as exc:
        return {**result, "error": str(exc)}


def targets(packages: str | list[str], host: str) -> list[str]:
    if host == "arch":
        return _normalize_packages(packages)
    if host != "nizho":
        raise RuntimeError("JARVIS package installation supports Arch packages and Nizho system Flatpak apps.")
    values = [packages] if isinstance(packages, str) else packages
    if len(values) != 1 or not isinstance(values[0], str) or len(values[0]) > 128 or not _APP_REF.fullmatch(values[0]):
        raise ValueError("Provide one exact Flatpak app ID or app/ID/ARCH/BRANCH. Use Archon search to find IDs.")
    return values


def read_command(command: str, arguments: list[str]) -> dict:
    host = host_backend()
    if command == "plan":
        arguments = targets(arguments, host)
        if host == "nizho" and not capabilities()["available"]:
            raise RuntimeError("The Nizho Archon Flatpak service is unavailable or incompatible. Check Archon status.")
    elif command != "search" or len(arguments) != 1 or not 1 <= len(arguments[0].encode()) <= 128 or (
        arguments[0].startswith("-") or not arguments[0].isprintable()
    ):
        raise ValueError("Provide a printable Archon search query of 1–128 bytes.")
    return {**_read(_client(), command, arguments, 180 if command == "plan" else 45), "host": host}


def terminal_install(packages: list[str]) -> int:
    host = host_backend()
    packages = targets(packages, host)
    if host == "nizho" and not capabilities()["available"]:
        raise RuntimeError("The Nizho Archon Flatpak service is unavailable or incompatible. Check Archon status.")
    # Archon retains the same session between its native preview, terminal
    # confirmation, and Nizho's caller-bound D-Bus commit.
    return subprocess.run([_client(), "install", *packages], env=_environment(), check=False).returncode


def available() -> bool:
    try:
        _archon()
        trusted_system_executable("pkexec")
    except RuntimeError:
        return False
    return True


def _normalize_packages(packages: str | list[str]) -> list[str]:
    values = [packages] if isinstance(packages, str) else packages
    if not isinstance(values, list) or not values or len(values) > 20:
        raise ValueError("Provide between 1 and 20 Arch package names.")
    normalized = list(dict.fromkeys(item.strip() for item in values if isinstance(item, str)))
    if len(normalized) != len(values) or any(not PACKAGE_NAME.fullmatch(item) for item in normalized):
        raise ValueError("Invalid Arch package name.")
    return normalized


def _plan(packages: str | list[str]) -> tuple[str, str, list[str]]:
    packages = _normalize_packages(packages)
    executable = _archon()
    report = _read(executable, "plan", packages, 180)
    return report["output"], executable, packages


def _reviewable_official_plan(output: str, packages: list[str]) -> bool:
    header = re.search(r"^\s*[│┃|]\s*(\d+) packages? · (\d+) official · 0 AUR\s*$", output, re.M)
    return bool(header and header[1] == header[2] and len(output) < 12000 and all(
        re.search(rf"(?m)^\s*[│┃|]\s+{re.escape(package)}\s+\S+", output) for package in packages
    ))


def _reviewed_command(executable: str, packages: list[str]) -> list[str]:
    return [trusted_system_executable("pkexec"), executable, "install", "--yes", *packages]


def _fingerprint(command: list[str], output: str) -> str:
    return hashlib.sha256(("\0".join(command) + "\0" + output).encode()).hexdigest()


def prepare(packages: str | list[str]) -> dict:
    host = host_backend()
    if host != "arch" or not available():
        packages = targets(packages, host)
        plan = read_command("plan", packages)
        return _terminal_plan(packages, host, plan["output"], plan["truncated"])
    output, executable, packages = _plan(packages)
    if not _reviewable_official_plan(output, packages):
        return _terminal_plan(packages, host, output, len(output) >= 12000)
    command = _reviewed_command(executable, packages)
    token = secrets.token_hex(32)
    now = time.monotonic()
    with _REVIEW_LOCK:
        for expired in [key for key, (until, _) in _REVIEWS.items() if until <= now]:
            _REVIEWS.pop(expired)
        if len(_REVIEWS) >= 128:
            _REVIEWS.pop(next(iter(_REVIEWS)))
        _REVIEWS[token] = (now + _REVIEW_SECONDS, _fingerprint(command, output))
    return {"package": packages[0] if len(packages) == 1 else ", ".join(packages),
            "packages": packages, "source": "Official Arch repositories (resolved by Archon)", "plan": output,
            "plan_hash": token, "command": command, "approval_required": True,
            "privilege": "Polkit desktop authentication; password is handled by the OS agent."}


def _terminal_plan(packages: list[str], host: str, output: str, truncated: bool) -> dict:
    return {"package": ", ".join(packages), "packages": packages, "plan": output, "truncated": truncated,
            "source": "Nizho system Flatpak" if host == "nizho" else "Archon",
            "command": ["@jarvis", "install", *packages], "approval_required": False}


def execute(packages: str | list[str], plan_hash: str) -> dict:
    with _REVIEW_LOCK:
        review = _REVIEWS.pop(plan_hash, None)
    if review is None or review[0] <= time.monotonic():
        raise PermissionError("This package review expired or was already used. Request a new plan.")
    output, executable, packages = _plan(packages)
    command = _reviewed_command(executable, packages)
    if not _reviewable_official_plan(output, packages) or not hmac.compare_digest(_fingerprint(command, output), review[1]):
        raise PermissionError("Archon’s package plan changed since review. Review the refreshed plan before authorizing.")
    # No shell, no model-supplied executable, no user-provided extra arguments.
    keep = {key: value for key, value in os.environ.items() if key in {
        "HOME", "USER", "LOGNAME", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
        "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "LANG", "LC_ALL", "TERM",
    }}
    keep["PATH"] = os.defpath
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=3600,
                                check=False, env=keep)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Archon install exceeded the one-hour limit; inspect pacman and Archon state before retrying.") from exc
    output = (result.stdout + ("\n" + result.stderr if result.stderr else "")).strip()
    return {"success": result.returncode == 0, "exit_code": result.returncode,
            "package": packages[0] if len(packages) == 1 else ", ".join(packages),
            "packages": packages,
            "output": output[-24000:], "command": command,
            "message": "Package installed successfully." if result.returncode == 0 else
            "Installation did not complete. Review the Polkit/Archon output; no success is claimed."}
