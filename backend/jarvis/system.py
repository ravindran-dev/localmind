"""Bounded, read-only Arch/Linux observations for JARVIS."""

from __future__ import annotations

import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import psutil

from backend.jarvis import nizho
from backend.security.trust import trust_layer

OUTPUT_LIMIT = 24_000
_DU_LINE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)([KMGTPE]?)\s+(.+?)\s*$")
_NIZHO_STATUS_FILE = Path("/run/nizho/bootc-status.json")


def _run(argv: list[str], timeout: float = 5.0, env: dict[str, str] | None = None) -> dict[str, Any]:
    executable = shutil.which(argv[0])
    if not executable:
        return {"available": False, "error": f"{argv[0]} is not installed"}
    try:
        result = subprocess.run(
            [executable, *argv[1:]], capture_output=True, text=True, timeout=timeout,
            check=False, env={**os.environ, **(env or {}), "LC_ALL": "C"},
        )
        out = (result.stdout + result.stderr)[:OUTPUT_LIMIT]
        safe, count = trust_layer.redact_secrets(out)
        return {"available": True, "exit_code": result.returncode, "output": safe,
                "redactions": count, "truncated": len(out) >= OUTPUT_LIMIT}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": str(exc)}


def _os_release() -> dict[str, str]:
    info: dict[str, str] = {}
    path = Path("/etc/os-release")
    if not path.is_file():
        return info
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            key, val = line.split("=", 1)
            if key in {"NAME", "PRETTY_NAME", "ID", "ID_LIKE", "VERSION_ID", "BUILD_ID"}:
                info[key.lower()] = val.strip().strip('"')
    except OSError:
        pass
    return info


def platform_context(request: str) -> str:
    """Describe the observed host and the requested deployment target independently."""
    release = _os_release()
    if not release:
        return ""
    host = release.get("pretty_name", release.get("id", "Linux"))
    desktop_name = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    session = os.environ.get("XDG_SESSION_TYPE", "unknown")
    facts = [f"Observed host: {host}; desktop: {desktop_name}; session: {session}."]
    target_nizho = is_nizho_host(release) or bool(re.search(r"\bnizho\b", request, re.I))
    if target_nizho:
        facts.append(
            "Nizho target: Fedora bootc, immutable OS image, atomic image updates, KDE Plasma Wayland. "
            "Nizho privacy and system health are reported by nizhod and Nizho Pulse. Keep projects and generated scripts "
            "in user space. Prefer a user systemd timer for scheduled work. Deliver OS changes through "
            "the image build and approved update flow. Host tool availability does not prove Nizho availability."
        )
    if re.search(r"\b(gui|desktop app|calculator|graphical|qt|gtk|script|automation)\b", request, re.I):
        executables = ("python3", "bash", "systemctl", "qml", "qml6", "qmake6", "node", "cargo")
        available = [name for name in executables if shutil.which(name)]
        for binding in ("PySide6", "PyQt6"):
            if importlib.util.find_spec(binding):
                available.append(binding)
        if importlib.util.find_spec("tkinter") and importlib.util.find_spec("_tkinter"):
            available.append("Python tkinter")
        facts.append("Tools found on the observed host: " + (", ".join(available) or "none of those checked") + ".")
        if target_nizho:
            facts.append("For a native Nizho GUI, prefer Qt 6 / Qt Quick when the target supplies its runtime. "
                         "Reuse an existing project stack when appropriate. State dependency assumptions.")
    return " ".join(facts)


def is_nizho_host(release: dict[str, str] | None = None) -> bool:
    if release is None:
        release = _os_release()
    return (release.get("id") == "nizho"
            or Path("/usr/lib/systemd/system/nizhod.service").is_file())


def _nizho_update_status() -> dict[str, Any]:
    """Consume the same unprivileged status snapshot as the Nizho shell."""
    result: dict[str, Any] = {"category": "updates", "kind": "nizho_bootc", "observed_at": time.time(),
                              "source": str(_NIZHO_STATUS_FILE)}
    try:
        with _NIZHO_STATUS_FILE.open("rb") as snapshot:
            age = result["observed_at"] - os.fstat(snapshot.fileno()).st_mtime
            if not 0 <= age < 720:
                raise ValueError("Nizho's update snapshot is stale or has an invalid timestamp.")
            payload = json.loads(snapshot.read(256 * 1024))
        if (not isinstance(payload, dict) or payload.get("apiVersion") != "org.containers.bootc/v1"
                or payload.get("kind") != "BootcHost" or not isinstance(payload.get("status"), dict)):
            raise ValueError("Nizho's update snapshot has an unsupported format.")
        status = payload["status"]
        deployments = {}
        for name in ("booted", "staged", "rollback"):
            entry = status.get(name)
            if entry is None:
                deployments[name] = None
                continue
            if (not isinstance(entry, dict) or not isinstance(entry.get("incompatible"), bool)
                    or not isinstance(entry.get("pinned"), bool)):
                raise ValueError(f"Invalid {name} deployment in Nizho's update snapshot.")
            image = entry.get("image") or {}
            version = image.get("version") if isinstance(image, dict) else None
            deployments[name] = {"version": version if isinstance(version, str) else None,
                                 "download_only": entry.get("downloadOnly") is True}
        if deployments["booted"] is None:
            raise ValueError("Nizho's update snapshot does not identify the running deployment.")
        return {**result, "available": True, "snapshot_age_seconds": round(age),
                "deployments": deployments, "read_only": status.get("readOnly") is True}
    except (OSError, ValueError) as exc:
        return {**result, "available": False, "error": str(exc)}


def _psi_pressure() -> dict[str, str]:
    pressure: dict[str, str] = {}
    for resource in ("cpu", "memory", "io"):
        path = Path(f"/proc/pressure/{resource}")
        if path.is_file():
            try:
                first_line = path.read_text(encoding="utf-8", errors="replace").splitlines()[0]
                pressure[resource] = first_line.strip()
            except (OSError, IndexError):
                pass
    return pressure


def health() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    root = psutil.disk_usage("/")
    load = os.getloadavg() if hasattr(os, "getloadavg") else None
    boot_time = psutil.boot_time() if hasattr(psutil, "boot_time") else None
    freq = psutil.cpu_freq() if hasattr(psutil, "cpu_freq") else None
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    result: dict[str, Any] = {
        "observed_at": time.time(),
        "host": {"platform": os.uname().sysname, "kernel": os.uname().release,
                 "architecture": os.uname().machine, "hostname": os.uname().nodename,
                 "os_release": _os_release(),
                 "uptime_seconds": round(time.time() - boot_time) if boot_time else None},
        "cpu": {"logical_threads": psutil.cpu_count(),
                "physical_cores": psutil.cpu_count(logical=False),
                "usage_percent": psutil.cpu_percent(interval=0.15),
                "frequency_mhz": round(freq.current, 1) if freq and freq.current else None,
                "load_average": load},
        "memory": {"total_bytes": vm.total, "available_bytes": vm.available,
                   "used_percent": vm.percent, "swap_total_bytes": swap.total,
                   "swap_used_bytes": swap.used},
        "root_filesystem": {"total_bytes": root.total, "free_bytes": root.free,
                            "used_percent": root.percent},
        "network_interfaces": {name: {"up": stats.isup, "speed_mbps": stats.speed}
                               for name, stats in psutil.net_if_stats().items()},
        "gpu": _run(["nvidia-smi", "--query-gpu=name,driver_version,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader"], 4),
        "failed_services": _run(["systemctl", "--failed", "--no-legend", "--plain"], 5),
        "listening_ports": _run(["ss", "-H", "-lntup"], 4),
        "kernel_errors": _run(["journalctl", "-k", "-p", "err", "-b", "--no-pager", "-n", "40", "-o", "short-iso"], 6),
        "temperatures": _run(["sensors", "-j"], 4),
    }
    if battery is not None:
        result["battery"] = {
            "percent": round(battery.percent, 1),
            "power_plugged": battery.power_plugged,
            "secs_left": battery.secsleft if battery.secsleft >= 0 else None,
        }
    psi = _psi_pressure()
    if psi:
        result["pressure"] = psi
    return result


def processes(limit: int = 500) -> dict[str, Any]:
    """Return an actual, bounded process snapshot under the runtime's own UID."""
    rows: list[dict[str, Any]] = []
    inaccessible = 0
    for proc in psutil.process_iter(
        attrs=["pid", "name", "username", "status", "memory_info", "num_threads"],
        ad_value=None,
    ):
        try:
            info = proc.info
            memory = info.get("memory_info")
            rows.append({
                "pid": info.get("pid"),
                "process": info.get("name") or "(name unavailable)",
                "user": info.get("username") or "(permission restricted)",
                "state": info.get("status") or "unknown",
                "memory_bytes": memory.rss if memory else None,
                "threads": info.get("num_threads"),
            })
        except (psutil.AccessDenied, psutil.ZombieProcess):
            inaccessible += 1
        except psutil.NoSuchProcess:
            continue
    rows.sort(key=lambda row: row["memory_bytes"] or 0, reverse=True)
    return {
        "observed_at": time.time(),
        "category": "processes",
        "observer": {"user": getpass.getuser(), "uid": os.geteuid() if hasattr(os, "geteuid") else None,
                     "elevated": bool(hasattr(os, "geteuid") and os.geteuid() == 0)},
        "total_visible": len(rows),
        "listed": min(len(rows), max(1, limit)),
        "inaccessible": inaccessible,
        "processes": rows[:max(1, min(limit, 1000))],
        "permission_note": "Process visibility reflects the LocalMind service UID; protected details are marked unavailable.",
    }


_DESKTOP_CONFIG_DIRS = (
    "hypr", "sway", "i3", "waybar", "rofi", "wofi", "fuzzel", "mako", "dunst", "swaync",
    "swaylock", "wlogout", "quickshell", "eww", "ags", "kitty", "alacritty", "foot",
    "wezterm", "ghostty", "gtk-3.0", "gtk-4.0", "qt5ct", "qt6ct", "Kvantum", "wallust",
)
_COMPOSITORS = ("Hyprland", "sway", "river", "niri", "wayfire", "labwc", "kwin_wayland",
                "gnome-shell", "i3", "Xorg")
_DESKTOP_PACKAGE_HINTS = (
    "hypr", "sway", "wayland", "waybar", "wlogout", "wofi", "rofi", "fuzzel", "mako", "dunst",
    "swaync", "grim", "slurp", "swappy", "wl-clipboard", "cliphist", "xdg-desktop-portal",
    "kitty", "alacritty", "foot", "wezterm", "ghostty", "quickshell", "wallust", "pywal",
    "swww", "swaybg", "kvantum", "qt5ct", "qt6ct", "nwg-", "autotiling", "i3",
)
_CONFIG_EXCERPT_CHARS = 5000


def _config_excerpt(path: Path) -> str:
    """Non-comment, non-blank lines of a config file, bounded and secret-redacted."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.rstrip() for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith(("#", "--"))]
    excerpt = "\n".join(lines)[:_CONFIG_EXCERPT_CHARS]
    safe, _ = trust_layer.redact_secrets(excerpt)
    return safe


def desktop() -> dict[str, Any]:
    """Read-only snapshot of the graphical session: compositor, configs, related packages."""
    env_keys = ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP",
                "DESKTOP_SESSION", "WAYLAND_DISPLAY", "DISPLAY")
    session = {key: os.environ.get(key, "") for key in env_keys if os.environ.get(key)}
    running = sorted({p.info["name"] for p in psutil.process_iter(["name"])
                      if p.info.get("name") in _COMPOSITORS})
    result: dict[str, Any] = {"observed_at": time.time(), "category": "desktop",
                              "session_env": session, "running_compositors": running,
                              "checks": []}
    # The backend may run outside the graphical session (e.g. a user service),
    # so locate the Hyprland IPC instance from XDG_RUNTIME_DIR when needed.
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    hypr_env: dict[str, str] = {}
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        instances = sorted((runtime_dir / "hypr").glob("*"), key=lambda p: p.stat().st_mtime,
                           reverse=True) if (runtime_dir / "hypr").is_dir() else []
        if instances:
            hypr_env["HYPRLAND_INSTANCE_SIGNATURE"] = instances[0].name
    if "Hyprland" in running or hypr_env or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        for argv in (["hyprctl", "version"], ["hyprctl", "monitors"],
                     ["hyprctl", "getoption", "general:layout"]):
            check = _run(argv, 5.0, hypr_env)
            if check.get("output"):
                check["output"] = check["output"][:2500]
            result["checks"].append({"command": argv, **check})
    if "sway" in running:
        check = _run(["swaymsg", "-t", "get_version"], 5.0)
        result["checks"].append({"command": ["swaymsg", "-t", "get_version"], **check})

    config_root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    inventory: dict[str, list[str]] = {}
    for name in _DESKTOP_CONFIG_DIRS:
        directory = config_root / name
        if not directory.is_dir():
            continue
        try:
            entries = sorted(entry.name + ("/" if entry.is_dir() else "")
                             for entry in directory.iterdir())
        except OSError:
            continue
        inventory[str(directory)] = entries[:30]
    result["config_dirs"] = inventory
    excerpts: dict[str, str] = {}
    for candidate in (config_root / "hypr" / "hyprland.conf", config_root / "sway" / "config"):
        if candidate.is_file():
            excerpts[str(candidate)] = _config_excerpt(candidate)
    result["config_excerpts"] = excerpts
    if shutil.which("pacman"):
        listing = _run(["pacman", "-Qq"], 10.0)
        if listing.get("available"):
            packages = [pkg for pkg in listing.get("output", "").split()
                        if any(hint in pkg for hint in _DESKTOP_PACKAGE_HINTS)]
            result["desktop_packages"] = packages[:120]
    result["safety"] = "Read-only: environment, compositor IPC queries, config file listing/excerpts, package list."
    return result


def inspect(category: str) -> dict[str, Any]:
    key = category.lower().replace("-", "_")
    if key == "agent_audit":
        return nizho.inspect_agent_audit()
    if key in {"privacy", "pulse"}:
        return nizho.inspect(key, nizho_host=is_nizho_host())
    if key in {"desktop", "compositor", "window_manager"}:
        return desktop()
    if key in {"process", "processes", "background_processes"}:
        return processes()
    if key in {"health", "inspect"}:
        return health()
    if key == "updates" and is_nizho_host():
        return _nizho_update_status()
    bootc = shutil.which("bootc")
    commands: dict[str, list[list[str]]] = {
        "hardware": [["lscpu"], ["free", "-h"], ["lsusb"], ["lspci", "-nn"], ["sensors", "-j"]],
        "drivers": [["lspci", "-nnk"], ["nvidia-smi", "-q"], ["lsmod"]],
        "network": [["ip", "-brief", "address"], ["ip", "route"], ["resolvectl", "status"],
                    ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"],
                    ["ss", "-H", "-lntup"]],
        "storage": [["df", "-hT"], ["lsblk", "-f"], ["smartctl", "--scan-open"]],
        "services": [["systemctl", "--failed", "--no-pager"],
                     ["systemctl", "--user", "--failed", "--no-pager"],
                     ["systemctl", "list-units", "--type=service", "--state=running", "--no-pager", "--no-legend", "--plain"],
                     ["systemctl", "--user", "list-units", "--type=service", "--state=running", "--no-pager", "--no-legend", "--plain"]],
        "logs": [["journalctl", "-p", "err", "-b", "--no-pager", "-n", "80", "-o", "short-iso"],
                 ["journalctl", "-k", "-p", "warning", "-b", "--no-pager", "-n", "80", "-o", "short-iso"]],
        "ports": [["ss", "-H", "-lntup"]],
        "updates": [["bootc", "status", "--json"]] if bootc else [["checkupdates"]] if shutil.which("checkupdates") else (
            [["apt", "list", "--upgradable"]] if shutil.which("apt") else [["checkupdates"]]
        ),
        "packages": [["rpm", "-qa", "--qf", "%{NAME}\\n"]] if bootc else [["pacman", "-Dk"], ["pacman", "-Qdt"]] if shutil.which("pacman") else (
            [["dpkg-query", "-f", "${Package}\t${Version}\t${Status}\n", "-W"]] if shutil.which("dpkg-query") else [["pacman", "-Dk"], ["pacman", "-Qdt"]]
        ),
    }
    if key not in commands:
        raise ValueError(f"Unknown read-only system inspection: {category}")
    checks = [{"command": argv, **_run(argv, 10)} for argv in commands[key]]
    if key == "storage":
        # du stays on each filesystem and only reports immediate children.
        # /home may contain hundreds of GB of worktrees and generated caches.
        # Focus on the common cache hotspot instead of recursing through every
        # project and document in the home tree.
        for root in (Path("/"), Path.home() / ".cache"):
            argv = ["du", "-x", "-h", "--max-depth=1", str(root)]
            checks.append({"command": argv, **_run(argv, 5.0)})
    if key == "updates":
        for result in checks:
            # Arch checkupdates uses exit code 2 to report an empty update list.
            if (result["command"][0] == "checkupdates" and result.get("available")
                    and result.get("exit_code") == 2 and not result.get("output", "").strip()):
                result["exit_code"] = 0
                result["status"] = "no_updates"
    result: dict[str, Any] = {"observed_at": time.time(), "category": key,
            "checks": checks,
            "safety": "Read-only commands only; no package database sync or system modifications."}
    if key == "storage":
        mounts: list[dict[str, Any]] = []
        for part in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            mounts.append({
                "device": part.device,
                "mountpoint": part.mountpoint,
                "fstype": part.fstype,
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "used_percent": usage.percent,
            })
        result["mounts"] = mounts
        items = []
        units = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3,
                 "T": 1024**4, "P": 1024**5, "E": 1024**6}
        for check in checks:
            if check.get("command", [None])[0] != "du":
                continue
            for line in check.get("output", "").splitlines():
                match = _DU_LINE.match(line)
                if not match:
                    continue
                amount, unit, path = match.groups()
                items.append({"path": path, "size": f"{amount}{unit}",
                              "size_bytes": int(float(amount) * units[unit]),
                              "scope": check["command"][-1]})
        result["largest_items"] = sorted(items, key=lambda item: item["size_bytes"], reverse=True)[:20]
        result["coverage_note"] = (
            "Sizes come from unprivileged du scans restricted to each filesystem. "
            "Unreadable directories are omitted by du and may make a parent total incomplete."
        )
    return result
