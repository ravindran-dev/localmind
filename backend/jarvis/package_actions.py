"""Narrow Archon package workflow with a visible plan and OS Polkit auth."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import shutil
import subprocess

from backend.jarvis import system

PACKAGE_NAME = re.compile(r"^[A-Za-z0-9@._+-]{1,128}$")


def _archon() -> str:
    if system.is_nizho_host():
        raise RuntimeError("This Archon CLI workflow resolves Arch packages. Use Nizho's app or image update workflow.")
    executable = shutil.which("archon")
    if not executable:
        raise RuntimeError("Archon is not installed or is missing from PATH.")
    return os.path.realpath(executable)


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
    return output[:12000], executable, packages


def prepare(packages: str | list[str]) -> dict:
    output, executable, packages = _plan(packages)
    command = ["pkexec", executable, "install", "--report", "--yes", *packages]
    digest = hashlib.sha256(("\0".join(packages) + "\0" + output).encode()).hexdigest()
    return {"package": packages[0] if len(packages) == 1 else ", ".join(packages),
            "packages": packages, "source": "Arch repositories + AUR (resolved by Archon)", "plan": output,
            "plan_hash": digest, "command": command, "approval_required": True,
            "privilege": "Polkit desktop authentication; password is handled by the OS agent."}


def execute(packages: str | list[str], plan_hash: str) -> dict:
    output, executable, packages = _plan(packages)
    actual_hash = hashlib.sha256(("\0".join(packages) + "\0" + output).encode()).hexdigest()
    if not hmac.compare_digest(actual_hash, plan_hash):
        raise RuntimeError("Archon’s package plan changed since review. Review the refreshed plan before authorizing.")
    command = ["pkexec", executable, "install", "--report", "--yes", *packages]
    # No shell, no model-supplied executable, no user-provided extra arguments.
    keep = {key: value for key, value in os.environ.items() if key in {
        "PATH", "HOME", "USER", "LOGNAME", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
        "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "LANG", "LC_ALL", "TERM",
    }}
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
