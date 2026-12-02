#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 1 && $# != 3 ]]; then
    printf 'Usage: %s NEW_OUTPUT_DIRECTORY [NIZHO_AGENT_CHECKOUT NIZHO_CHECKOUT]\n' "$0" >&2
    exit 2
fi

root=$(cd "$(dirname "$0")/.." && pwd)
podman=${PODMAN:-podman}
command -v "$podman" >/dev/null
mkdir -- "$1"
output=$(cd "$1" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

localmind_rev=$(git -C "$root" rev-parse --verify "${LOCALMIND_PACKAGE_REF:-HEAD}")
mkdir "$scratch/localmind"
git -C "$root" archive "$localmind_rev" | tar --exclude='backend/localmind.db*' -x -C "$scratch/localmind"
packaging="$scratch/localmind/packaging/nizho"
"$podman" build --target rpm --output "type=local,dest=$output" \
    --file "$packaging/Containerfile.rpm" "$scratch/localmind"
printf 'LocalMind %s\n' "$localmind_rev" > "$output/SOURCES"

if [[ $# == 3 ]]; then
    agent_rev=$(git -C "$2" rev-parse --verify "${NIZHO_AGENT_PACKAGE_REF:-HEAD}")
    nizho_rev=$(git -C "$3" rev-parse --verify "${NIZHO_PACKAGE_REF:-HEAD}")
    mkdir -p "$scratch/agent/nizho-agent" "$scratch/agent/nizho"
    git -C "$2" archive "$agent_rev" | tar -x -C "$scratch/agent/nizho-agent"
    git -C "$3" archive "$nizho_rev" nizho-pulse nizho-shell/nizho-shell-common \
        | tar -x -C "$scratch/agent/nizho"
    cp "$packaging/nizho-agent.spec" "$scratch/agent/"
    "$podman" build --target rpm --output "type=local,dest=$output" \
        --file "$packaging/Containerfile.agent" "$scratch/agent"
    printf 'nizho-agent %s\nNizho %s\n' "$agent_rev" "$nizho_rev" >> "$output/SOURCES"
fi

cp "$packaging/Containerfile.image" "$output/Containerfile"
(cd "$output" && sha256sum -- ./*.rpm SOURCES Containerfile > SHA256SUMS)
printf 'Private Nizho package build saved in %s\n' "$output"
