"""Local presentation shapes for evidence-backed JARVIS responses."""

from __future__ import annotations

import re
from typing import Any


def model_stats_markdown(models: list[dict[str, Any]]) -> str:
    if not models:
        return "No measured JARVIS chat turns are saved yet."
    lines = ["### Local model usage", ""]
    for row in models:
        noun = "turn" if row["turns"] == 1 else "turns"
        lines.append(
            f"- **{row['model']}** · {row['turns']:,} {noun} · {row['prompt_tokens']:,} in · "
            f"{row['completion_tokens']:,} out · {row['mean_ms'] / 1000:.2f}s mean model response time"
        )
    return "\n".join(lines)


def nizho_update_markdown(evidence: dict[str, Any]) -> str | None:
    if evidence.get("kind") != "nizho_bootc":
        return None
    if not evidence.get("available"):
        return f"Nizho update status is unavailable. {evidence['error']}"
    lines = ["### Nizho deployments", "", "| Deployment | Version |", "|---|---|"]
    for label, entry in evidence["deployments"].items():
        version = (entry.get("version") or "Version unavailable") if entry else "None reported"
        version = " ".join(version.split()).replace("|", "\\|")
        if entry and entry["download_only"]:
            version += " (downloaded)"
        lines.append(f"| {label.title()} | {version} |")
    lines.extend(["", f"Snapshot age: {evidence['snapshot_age_seconds']} seconds."])
    return "\n".join(lines)


def _nizho_text(value: str) -> str:
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", value)


def nizho_status_markdown(evidence: dict[str, Any]) -> str | None:
    """Render only normalized facts, including independently available native checks."""
    kind = evidence.get("kind")
    if kind == "nizho_agent_audit":
        if not evidence["available"]:
            return f"**Nizho agent audit is unavailable.** {evidence['error']}"
        match evidence["status"]:
            case "verified":
                entries = evidence["entries"]
                noun = "entry" if entries == 1 else "entries"
                summary = f"Hash chain verified across {entries:,} {noun}."
            case "invalid":
                summary = f"**Hash chain verification failed** at line {evidence['line']:,}."
            case _:
                summary = "The audit log has no entries to verify."
        return f"### Nizho agent audit\n\n{summary}\n\nSource `nizho-agent log verify`."
    if kind not in {"nizho_privacy", "nizho_pulse"}:
        return None
    title = "Nizho privacy" if kind == "nizho_privacy" else "Nizho Pulse health"
    if not evidence["available"]:
        text = f"**{title} is unavailable.** {evidence['error']}"
    else:
        facts = evidence["facts"]
        lines = [f"### {title}", ""]
        if kind == "nizho_privacy":
            dns = facts["DnsOverTls"]
            dns_status = facts["DnsStatus"]
            if dns_status == "ForcedPlaintext":
                dns_display = "Plaintext allowed on a network by exception"
            else:
                dns_display = "Enabled" if dns is True else "Disabled" if dns is False else "Unconfirmed"
                if dns_status:
                    dns_display += f" ({_nizho_text(dns_status)})"
            score = facts["PrivacyScore"]
            lines.extend([
                f"- **DNS-over-TLS** {dns_display}",
                f"- **Privacy score** {f'{score}/100' if score is not None else 'Unavailable'}",
            ])
            for key, label in (
                ("MacRandomization", "MAC randomization"), ("HostnamePrivacy", "Hostname privacy"),
                ("IPv6Privacy", "IPv6 privacy"), ("Firewall", "Firewall"),
            ):
                value = facts[key]
                lines.append(f"- **{label}** " + ("Enabled" if value is True else "Disabled" if value is False else "Unknown"))
            for key, label in (("SandboxStatus", "App sandbox"), ("BrowserSandbox", "Browser sandbox")):
                lines.append(f"- **{label}** {_nizho_text(facts[key] or 'Unknown')}")
        else:
            lines.append(f"**{facts['Health']}**" + (f" · {_nizho_text(facts['Summary'])}" if facts["Summary"] else ""))
            metrics = []
            for key, label, unit in (("CpuUtil", "CPU", "%"), ("MemPct", "Memory", "%"), ("TempMax", "Peak temperature", " °C")):
                value = facts[key]
                if value is not None:
                    metrics.append(f"{label} {value:g}{unit}")
            if metrics:
                lines.extend(["", " · ".join(metrics)])
            if facts["Findings"]:
                lines.append("")
                lines.extend(
                    f"- **{_nizho_text(severity)} · {_nizho_text(domain)}** {_nizho_text(summary)}"
                    for severity, domain, summary in facts["Findings"]
                )
        lines.extend(["", f"Source `{evidence['source']}` · observed {evidence['snapshot_age_seconds']}s ago."])
        text = "\n".join(lines)
    for related in evidence.get("related_observations", {}).values():
        report = nizho_status_markdown(related)
        if report:
            text += f"\n\n{report}"
    return text


def disk_usage_presentation(evidence: dict[str, Any]) -> dict[str, Any] | None:
    if evidence.get("category") != "storage":
        return None

    items = evidence.get("largest_items", [])
    folders: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        path = str(item.get("path", ""))
        # `du /` reports the scanned filesystem itself; show its capacity below,
        # but do not rank the mount root as a consuming folder.
        if not path or path == "/" or path in seen:
            continue
        seen.add(path)
        scope = str(item.get("scope", "unknown"))
        scan_label = "root" if scope == "/" else scope.rsplit("/", 1)[-1] or scope
        folders.append({
            "rank": len(folders) + 1,
            "path": path,
            "size": str(item.get("size", "unknown")),
            "filesystem": scan_label,
        })
        if len(folders) == 10:
            break

    filesystems: list[dict[str, str]] = []
    for check in evidence.get("checks", []):
        if check.get("command", [None])[0] != "df":
            continue
        for line in check.get("output", "").splitlines():
            columns = line.split()
            if len(columns) >= 7 and columns[-1] in {"/", "/home"}:
                filesystems.append({
                    "mount": columns[-1],
                    "total": columns[2],
                    "used": columns[3],
                    "available": columns[4],
                    "used_percent": columns[5],
                })

    largest = folders[0] if folders else None
    headline = (
        f"Largest readable folder: `{largest['path']}` at {largest['size']}."
        if largest else "No readable directory sizes were returned by the scan."
    )
    return {
        "kind": "disk_usage",
        "title": "Disk usage",
        "headline": headline,
        "folders": folders,
        "filesystems": filesystems,
        "note": evidence.get("coverage_note", "Directory scan only; unreadable paths may be omitted."),
    }


def disk_usage_markdown(presentation: dict[str, Any]) -> str:
    lines = ["### Largest disk consumers", "", presentation["headline"], ""]
    folders = presentation.get("folders", [])
    if folders:
        lines.extend([
            "| # | Folder | Size | Scan scope |",
            "|---:|---|---:|---|",
        ])
        for item in folders:
            path = str(item["path"]).replace("|", "\\|").replace("`", "\\`")
            scope = str(item["filesystem"]).replace("|", "\\|").replace("`", "\\`")
            lines.append(f"| {item['rank']} | `{path}` | {item['size']} | `{scope}` |")
        lines.append("")
    filesystems = presentation.get("filesystems", [])
    if filesystems:
        lines.extend([
            "**Filesystem capacity**",
            "",
            "| Mount | Total | Used | Available | Usage |",
            "|---|---:|---:|---:|---:|",
        ])
        for item in filesystems:
            lines.append(
                f"| `{item['mount']}` | {item['total']} | {item['used']} | "
                f"{item['available']} | {item['used_percent']} |"
            )
        lines.append("")
    lines.extend(["_Scope note:_ " + str(presentation["note"])])
    return "\n".join(lines)


def process_list_markdown(snapshot: dict[str, Any]) -> str:
    """Render the process collector's measured rows without model paraphrase."""
    observer = snapshot.get("observer", {})
    identity = f"{observer.get('user', 'unknown')} (UID {observer.get('uid', 'unknown')})"
    elevated = "root privileges" if observer.get("elevated") else "current user privileges"
    processes = snapshot.get("processes", [])
    lines = [
        f"### Running processes · {snapshot.get('total_visible', len(processes))} visible",
        "",
        f"Observed under **{identity}** using {elevated}; no commands were started.",
        "",
        "| PID | Process | User | State | RSS | Threads |",
        "|---:|---|---|---|---:|---:|",
    ]
    for item in processes:
        rss = item.get("memory_bytes")
        size = f"{rss / 1024**2:.1f} MiB" if isinstance(rss, int) else "unavailable"
        name = str(item.get("process", "unknown")).replace("|", "\\|")
        user = str(item.get("user", "unknown")).replace("|", "\\|")
        lines.append(f"| {item.get('pid', '?')} | `{name}` | {user} | {item.get('state', 'unknown')} | {size} | {item.get('threads') or '—'} |")
    if snapshot.get("inaccessible"):
        lines.extend(["", f"{snapshot['inaccessible']} process entries changed or denied access during collection."])
    if snapshot.get("listed", 0) < snapshot.get("total_visible", 0):
        lines.extend(["", f"Showing {snapshot['listed']} of {snapshot['total_visible']} visible processes; the snapshot is capped for response size."])
    lines.extend(["", "_Context: live local `/proc` process snapshot via psutil; protected details follow the service user's Linux permissions._"])
    return "\n".join(lines)
