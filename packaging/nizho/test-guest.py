#!/usr/bin/env python3
"""Verify the packaged user service and audit bridge in a disposable Nizho VM."""

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

CLI = "/usr/bin/@jarvis"


def run(*argv):
    return subprocess.check_output(argv, text=True, timeout=45)


def request(path, value=None):
    data = json.dumps(value).encode() if value is not None else None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(f"http://127.0.0.1:8420{path}", data=data,
                                            headers={"Content-Type": "application/json"}), timeout=10) as response:
        return json.load(response)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"seed", "verify"}:
        raise SystemExit("Usage: python3 test-guest.py seed|verify")
    if (os.getuid() == 0 or not Path("/etc/nizho-archon-disposable-test").is_file()
            or not Path("/usr/lib/nizho-release").is_file()
            or run("systemd-detect-virt").strip() not in {"kvm", "qemu"}):
        raise SystemExit("Run as a non-root user inside a marked disposable Nizho VM.")

    run("rpm", "-q", "localmind-jarvis", "nizho-agent")
    desktop = Path("/usr/share/applications/org.localmind.Jarvis.desktop").read_text()
    assert "Exec=/usr/bin/localmind\n" in desktop and "Terminal=true\n" in desktop
    capabilities = json.loads(run(CLI, "archon", "status", "--json"))
    assert capabilities["host"] == "nizho" and capabilities["localmind_install"] == "archon-terminal", capabilities
    assert run("systemctl", "--user", "is-active", "localmind-jarvis.service").strip() == "active"
    listeners = run("ss", "-Hlt", "sport = :8420").splitlines()
    assert len(listeners) == 1 and listeners[0].split()[3] == "127.0.0.1:8420", listeners
    print("PASS packaged launcher, user service, loopback listener and Nizho Archon capability")

    home = Path.home()
    marker = home / ".localmind-disposable-session"
    log = home / ".local/state/nizho-agent/audit.jsonl"
    if sys.argv[1] == "seed":
        if log.exists() or marker.exists():
            raise SystemExit("Use an unused guest test account to seed fixtures.")
        session = str(uuid.uuid4())
        request(f"/api/jarvis/sessions/{session}/local-turn", {
            "prompt": "Disposable Nizho reboot fixture", "response": "Stored marker one.",
        })
        entry = {"time_ms": time.time_ns() // 1_000_000, "request": "fixture", "tool": "system_status",
                 "args": {}, "decision": "auto", "result": "fixture", "prev": "genesis"}
        canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"))
        entry["hash"] = hashlib.sha256(canonical.encode()).hexdigest()
        log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with log.open("x") as stream:
            stream.write(json.dumps(entry) + "\n")
        with marker.open("x") as stream:
            stream.write(session + "\n")

    session = marker.read_text().strip()
    assert request(f"/api/jarvis/sessions/{session}")["messages"][-1]["content"] == "Stored marker one."
    audit = json.loads(run(CLI, "system", "audit", "--json"))
    assert audit["available"] and audit["status"] == "verified" and audit["entries"] == 1, audit
    print("PASS saved conversation and Rust audit bridge")


if __name__ == "__main__":
    os.umask(0o077)
    main()
