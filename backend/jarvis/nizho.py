"""Read typed evidence from the Nizho services shipped in the OS image."""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from backend.security.executables import trusted_system_executable
from backend.security.trust import trust_layer

_SERVICES = {
    "privacy": ("org.nizho.nizhod", "/org/nizho/nizhod", "LastCheck", 120),
    "pulse": ("org.nizho.pulse", "/org/nizho/pulse", "SampledAt", 30),
}
_PRIVACY_PROPERTIES = {
    "PrivacyScore": "y", "DnsStatus": "s", "MacRandomization": "b",
    "HostnamePrivacy": "b", "IPv6Privacy": "b", "Firewall": "b",
    "SandboxStatus": "s", "BrowserSandbox": "s",
}
_PULSE_PROPERTIES = {
    "Health": "s", "Summary": "s", "CpuUtil": "d", "MemPct": "d",
    "TempMax": "d", "Findings": "a(sss)",
}


def inspect_agent_audit() -> dict[str, Any]:
    result = {"category": "agent_audit", "kind": "nizho_agent_audit", "source": "nizho-agent log verify",
              "observed_at": time.time(), "available": False}
    try:
        executable = trusted_system_executable("nizho-agent")
    except RuntimeError:
        return {**result, "error": "Install the current nizho-agent in a system bin directory to verify its log."}
    try:
        process = subprocess.run(
            [executable, "log", "verify", "--json"], stdin=subprocess.DEVNULL,
            capture_output=True, timeout=5, check=False, env={"HOME": str(Path.home()), "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired:
        return {**result, "error": "The audit check exceeded its five-second limit."}
    except OSError:
        return {**result, "error": "Could not start the local Nizho agent."}
    try:
        report = json.loads(process.stdout) if len(process.stdout) <= 1024 else None
    except (ValueError, UnicodeError):
        report = None
    if isinstance(report, dict) and type(report.get("schema_version")) is int and report["schema_version"] == 1:
        status = report.get("status")
        if process.returncode == 0 and status == "empty":
            return {**result, "available": True, "status": status}
        if process.returncode == 0 and status == "verified" and type(report.get("entries")) is int and report["entries"] > 0:
            return {**result, "available": True, "status": status, "entries": report["entries"]}
        if process.returncode == 1 and status == "invalid" and type(report.get("line")) is int and report["line"] > 0:
            return {**result, "available": True, "status": status, "line": report["line"]}
        if process.returncode == 1 and status == "unavailable":
            return {**result, "error": "The Nizho agent could not read its audit log or configuration."}
    return {**result, "error": "The installed Nizho agent did not return a supported audit report."}


def _plain_text(value: str) -> str:
    line = " ".join(value.split())
    return trust_layer.redact_secrets("".join(char for char in line if char.isprintable())[:400])[0]


def _busctl(executable: str, *args: str) -> dict[str, Any]:
    env = dict(os.environ, LC_ALL="C")
    env.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
    result = subprocess.run(
        [executable, "--system", "--no-pager", "--json=short", "--timeout=2s",
         "--auto-start=no", "--allow-interactive-authorization=no", *args],
        capture_output=True, timeout=3, env=env, check=False,
    )
    if result.returncode:
        raise ValueError("The service did not answer on the system bus.")
    if len(result.stdout) > 64 * 1024:
        raise ValueError("The service returned an oversized snapshot.")
    try:
        reply = json.loads(result.stdout)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("The service returned invalid D-Bus JSON.") from exc
    if not isinstance(reply, dict):
        raise ValueError("The service returned an unexpected D-Bus response.")
    return reply


def _property(reply: Any, signature: str) -> Any:
    if not isinstance(reply, dict) or reply.get("type") != signature:
        return None
    value = reply.get("data")
    if signature == "b":
        return value if type(value) is bool else None
    if signature in {"t", "y"}:
        return value if type(value) is int and 0 <= value < (256 if signature == "y" else 2**64) else None
    if signature == "d":
        return value if type(value) in {int, float} and abs(value) <= 1e9 and math.isfinite(value) else None
    if signature == "s":
        return (_plain_text(value) or None) if isinstance(value, str) else None
    if signature == "a(sss)" and isinstance(value, list):
        return [
            tuple(_plain_text(part) or "Unknown" for part in row)
            for row in value[:8]
            if isinstance(row, list) and len(row) == 3 and all(isinstance(part, str) for part in row)
        ]
    return None


def inspect(category: str, *, nizho_host: bool) -> dict[str, Any]:
    service, path, clock, max_age = _SERVICES[category]
    result = {"category": category, "kind": f"nizho_{category}", "source": service,
              "observed_at": time.time(), "available": False}
    if not nizho_host:
        return {**result, "error": "This check requires a running Nizho OS host."}
    try:
        executable = trusted_system_executable("busctl")
        stamp = ("get-property", service, path, service, clock)
        before = _property(_busctl(executable, *stamp), "t")
        if not before:
            raise ValueError("The service has not published a timestamped observation.")
        reply = _busctl(executable, "call", service, path, "org.freedesktop.DBus.Properties",
                        "GetAll", "s", service)
        data = reply.get("data")
        if (reply.get("type") != "a{sv}" or not isinstance(data, list) or len(data) != 1
                or not isinstance(data[0], dict)):
            raise ValueError("The service returned an unexpected property snapshot.")
        properties = data[0]
        if (_property(properties.get(clock), "t") != before
                or _property(_busctl(executable, *stamp), "t") != before):
            raise ValueError("The service refreshed while its properties were being read. Try again.")
        observed_at = time.time()
        age = int(observed_at) - before
        if not 0 <= age <= max_age:
            raise ValueError("The service snapshot is stale or its timestamp is invalid.")
        signatures = _PRIVACY_PROPERTIES if category == "privacy" else _PULSE_PROPERTIES
        facts = {name: _property(properties.get(name), sig) for name, sig in signatures.items()}
        if category == "privacy":
            if facts["PrivacyScore"] is not None and facts["PrivacyScore"] > 100:
                facts["PrivacyScore"] = None
            facts["DnsOverTls"] = {
                "Encrypted": True, "Plaintext": False, "ForcedPlaintext": False,
            }.get(facts["DnsStatus"])
        elif facts["Health"] not in {"OK", "WARN", "CRIT"}:
            raise ValueError("The service has no current health verdict.")
        if not any(value is not None for value in facts.values()):
            raise ValueError("The service returned no recognized observations.")
        for name in ("CpuUtil", "MemPct", "TempMax"):
            if facts.get(name) == -1:
                facts[name] = None
        return {**result, "available": True, "observed_at": observed_at,
                "sampled_at": before, "snapshot_age_seconds": age,
                "facts": facts}
    except subprocess.TimeoutExpired:
        return {**result, "error": "The service timed out on the system bus."}
    except OSError:
        return {**result, "error": "Could not start the system D-Bus client."}
    except (RuntimeError, ValueError) as exc:
        return {**result, "error": str(exc)}
