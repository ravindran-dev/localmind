#!/usr/bin/env bash
set -Eeuo pipefail

interval=1
watch=0

usage() {
  cat <<'USAGE'
Usage: monitor_system.sh [--once] [--watch] [--interval SECONDS]

Show per-core CPU utilization, memory, load average, root filesystem usage,
and NVIDIA GPU status when available. A single report is the default.
--watch       Repeat reports until Ctrl-C
--interval N  Seconds between CPU samples (default: 1)
--once        Print one report and exit (default)
USAGE
}

while (($#)); do
  case "$1" in
    --once)
      watch=0
      shift
      ;;
    --watch)
      watch=1
      shift
      ;;
    --interval)
      if (($# < 2)) || [[ ! "$2" =~ ^[1-9][0-9]{0,2}$ ]]; then
        printf 'Interval must be a whole number from 1 to 999 seconds.\n' >&2
        exit 2
      fi
      interval=$2
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ ! -r /proc/stat ]]; then
  printf 'This monitor requires Linux /proc/stat.\n' >&2
  exit 1
fi

read_cpu_counters() {
  awk '
    /^cpu[0-9]+[[:space:]]/ {
      # Linux user/nice counters already include guest time.
      total = $2 + $3 + $4 + $5 + $6 + $7 + $8 + $9
      busy  = $2 + $3 + $4 + $7 + $8 + $9
      print $1, total, busy
    }
  ' /proc/stat
}

print_report() {
  local -a before after
  local name total busy previous_total previous_busy delta_total delta_busy tenths
  local sum_tenths=0 core_count=0
  local -A totals=() busies=()

  mapfile -t before < <(read_cpu_counters)
  sleep "$interval"
  mapfile -t after < <(read_cpu_counters)

  printf '\nJARVIS System Monitor · %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')"
  printf '%s\n' '────────────────────────────────────────────────────────'
  printf 'CPU: %s · %s logical cores\n' \
    "$(awk -F: '/^model name[[:space:]]*:/ { sub(/^[[:space:]]+/, "", $2); print $2; exit }' /proc/cpuinfo)" \
    "$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '?')"
  printf 'CPU usage (sampled over %s second%s):\n' "$interval" "$([[ $interval == 1 ]] || printf s)"

  for line in "${before[@]}"; do
    read -r name total busy <<<"$line"
    totals["$name"]=$total
    busies["$name"]=$busy
  done

  for line in "${after[@]}"; do
    read -r name total busy <<<"$line"
    [[ -v totals["$name"] ]] || continue
    previous_total=${totals["$name"]}
    previous_busy=${busies["$name"]}
    delta_total=$((total - previous_total))
    delta_busy=$((busy - previous_busy))
    ((delta_total > 0)) || continue
    tenths=$((delta_busy * 1000 / delta_total))
    printf '  %-7s %3d.%d%%\n' "$name" "$((tenths / 10))" "$((tenths % 10))"
    if [[ "$name" =~ ^cpu[0-9]+$ ]]; then
      sum_tenths=$((sum_tenths + tenths))
      core_count=$((core_count + 1))
    fi
  done
  if ((core_count > 0)); then
    tenths=$((sum_tenths / core_count))
    printf '  %-7s %3d.%d%%\n' 'Average' "$((tenths / 10))" "$((tenths % 10))"
  fi

  printf 'Load average (1/5/15 min): %s\n' "$(awk '{print $1, $2, $3}' /proc/loadavg)"
  printf 'Memory: '
  awk '
    /^MemTotal:/ { total = $2 }
    /^MemAvailable:/ { available = $2 }
    END {
      if (total > 0) {
        used = total - available
        printf "%.0f MiB used / %.0f MiB total (%.0f%%)\n", used / 1024, total / 1024, used * 100 / total
      } else print "unavailable"
    }
  ' /proc/meminfo
  printf 'Root filesystem: '
  df -hP / | awk 'NR == 2 { printf "%s used / %s (%s used)\n", $3, $2, $5 }'

  if command -v nvidia-smi >/dev/null 2>&1; then
    printf 'NVIDIA GPU: '
    nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu \
      --format=csv,noheader 2>/dev/null || printf 'status unavailable\n'
  else
    printf 'NVIDIA GPU: nvidia-smi is unavailable\n'
  fi
}

while :; do
  print_report
  ((watch)) || break
done
