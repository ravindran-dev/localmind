#!/usr/bin/env bash
set -uo pipefail
failures=0
check() { if command -v "$1" >/dev/null 2>&1; then printf 'OK   %-12s %s\n' "$1" "$("$1" --version 2>&1 | head -n1)"; else echo "MISS $1"; failures=$((failures+1)); fi; }
. /etc/os-release
printf 'Host: %s, kernel %s\n' "${PRETTY_NAME:-unknown}" "$(uname -r)"
printf 'CPU: '; lscpu | awk -F: '/Model name/ {gsub(/^ +/,"",$2); print $2; exit}'
printf 'Threads: %s\n' "$(nproc)"
awk '/MemTotal/ {printf "RAM: %.1f GiB\n", $2/1048576}' /proc/meminfo
df -hP / "$HOME" | awk 'NR>1 {printf "Disk %s: %s free (%s used)\n",$6,$4,$5}'
lspci -nnk 2>/dev/null | awk '/VGA compatible controller|3D controller|Display controller/ {print "GPU: " $0}'
if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || failures=$((failures+1)); else echo 'MISS nvidia-smi'; failures=$((failures+1)); fi
for tool in git python uv node npm pnpm rustc cargo; do check "$tool"; done
exit "$failures"
