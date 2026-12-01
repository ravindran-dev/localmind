"""Narrow Archon package workflow with a visible plan and OS Polkit auth."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import subprocess
import threading
import time

from backend.jarvis import system
from backend.security.executables import trusted_system_executable

PACKAGE_NAME = re.compile(r"^[A-Za-z0-9@._+][A-Za-z0-9@._+-]{0,127}$")
_REVIEWS: dict[str, tuple[float, str]] = {}
_REVIEW_LOCK = threading.Lock()
_REVIEW_SECONDS = 600


def _archon() -> str:
    if system.is_nizho_host():
        raise RuntimeError("This Archon CLI workflow resolves Arch packages. Use Nizho's app or image update workflow.")
    return trusted_system_executable("archon")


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
    result = subprocess.run([executable, "plan", *packages], capture_output=True, text=True,
                            timeout=180, check=False, env={**os.environ, "NO_COLOR": "1"})
    output = (result.stdout + ("\n" + result.stderr if result.stderr else "")).strip()
    if result.returncode:
        raise RuntimeError(output[:12000] or f"Archon plan failed with exit code {result.returncode}.")
    # Archon owns resolution across official repositories and AUR. Require each
    # requested package to appear in the returned plan before exposing approval.
    unresolved = [package for package in packages
                  if not re.search(rf"(?im)^\s*[│┃|]?\s*{re.escape(package)}(?:\s|$)", output)]
    if unresolved:
        raise ValueError("Archon did not resolve: " + ", ".join(unresolved) + ". No install was started.\n" + output[:12000])
    return output, executable, packages


def _reviewed_command(executable: str, packages: list[str]) -> list[str]:
    return [trusted_system_executable("pkexec"), executable, "install", "--report", "--yes", *packages]


def _fingerprint(command: list[str], output: str) -> str:
    return hashlib.sha256(("\0".join(command) + "\0" + output).encode()).hexdigest()


def prepare(packages: str | list[str]) -> dict:
    output, executable, packages = _plan(packages)
    command = _reviewed_command(executable, packages)
    if len(output) > 12000:
        raise ValueError("The package plan is too long to review here. Review it directly with Archon.")
    token = secrets.token_hex(32)
    now = time.monotonic()
    with _REVIEW_LOCK:
        for expired in [key for key, (until, _) in _REVIEWS.items() if until <= now]:
            _REVIEWS.pop(expired)
        if len(_REVIEWS) >= 128:
            _REVIEWS.pop(next(iter(_REVIEWS)))
        _REVIEWS[token] = (now + _REVIEW_SECONDS, _fingerprint(command, output))
    return {"package": packages[0] if len(packages) == 1 else ", ".join(packages),
            "packages": packages, "source": "Arch repositories + AUR (resolved by Archon)", "plan": output,
            "plan_hash": token, "command": command, "approval_required": True,
            "privilege": "Polkit desktop authentication; password is handled by the OS agent."}


def execute(packages: str | list[str], plan_hash: str) -> dict:
    with _REVIEW_LOCK:
        review = _REVIEWS.pop(plan_hash, None)
    if review is None or review[0] <= time.monotonic():
        raise PermissionError("This package review expired or was already used. Request a new plan.")
    output, executable, packages = _plan(packages)
    command = _reviewed_command(executable, packages)
    if not hmac.compare_digest(_fingerprint(command, output), review[1]):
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
