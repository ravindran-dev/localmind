#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
bin_dir="${HOME}/.local/bin"
target="${bin_dir}/@jarvis"
mkdir -p "${bin_dir}"
if [[ -e "${target}" && "${JARVIS_REPLACE_WRAPPER:-0}" != "1" ]]; then
  echo "Refusing to replace existing ${target}; set JARVIS_REPLACE_WRAPPER=1 to replace it." >&2
  exit 2
fi
tmp="${target}.tmp.$$"
cat >"${tmp}" <<EOF
#!/usr/bin/env bash
exec uv run --project '${repo_root}' python '${repo_root}/scripts/jarvis_cli.py' "\$@"
EOF
chmod 0755 "${tmp}"
mv -f -- "${tmp}" "${target}"
case ":${PATH}:" in
  *":${bin_dir}:"*) ;;
  *)
    profile="${HOME}/.profile"
    touch "${profile}"
    if ! grep -Fq 'export PATH="$HOME/.local/bin:$PATH"' "${profile}"; then
      printf '\n# Local user executables\nexport PATH="$HOME/.local/bin:$PATH"\n' >>"${profile}"
    fi
    echo "Added ${bin_dir} to ${profile}; open a new login shell to load it."
    ;;
esac
if [[ "${SHELL##*/}" == "zsh" ]]; then
  profile="${HOME}/.zshrc"
  touch "${profile}"
  if ! grep -Fq 'export PATH="$HOME/.local/bin:$PATH"' "${profile}"; then
    printf '\n# Local user executables\nexport PATH="$HOME/.local/bin:$PATH"\n' >>"${profile}"
  fi
elif [[ "${SHELL##*/}" == "bash" ]]; then
  profile="${HOME}/.bashrc"
  touch "${profile}"
  if ! grep -Fq 'export PATH="$HOME/.local/bin:$PATH"' "${profile}"; then
    printf '\n# Local user executables\nexport PATH="$HOME/.local/bin:$PATH"\n' >>"${profile}"
  fi
fi
echo "Installed ${target} -> ${repo_root}/scripts/jarvis_cli.py"
