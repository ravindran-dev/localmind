#!/usr/bin/env bash
set -euo pipefail

repo_url="${LOCALMIND_REPOSITORY:-https://github.com/ravindran-dev/localmind.git}"
ref="${LOCALMIND_REF:-main}"
data_dir="${XDG_DATA_HOME:-$HOME/.local/share}/localmind"
default_install_dir="$data_dir/app"
if [[ -d "$data_dir/.git" ]]; then
  default_install_dir="$data_dir"
fi
install_dir="${LOCALMIND_INSTALL_DIR:-$default_install_dir}"

command -v git >/dev/null 2>&1 || { echo "Install git first (Arch: sudo pacman -S git)." >&2; exit 1; }
command -v uv >/dev/null 2>&1 || { echo "Install uv first (Arch: sudo pacman -S uv)." >&2; exit 1; }
command -v cargo >/dev/null 2>&1 || { echo "Install the stable Rust toolchain first (Arch: sudo pacman -S rustup && rustup default stable)." >&2; exit 1; }

if [[ -e "$install_dir" ]]; then
  if [[ ! -d "$install_dir/.git" ]]; then
    echo "Refusing to replace non-repository path: $install_dir" >&2
    exit 2
  fi
  if ! git -C "$install_dir" diff --quiet || ! git -C "$install_dir" diff --cached --quiet; then
    echo "The existing LocalMind checkout has local changes: $install_dir" >&2
    echo "Set LOCALMIND_INSTALL_DIR to a new empty path to install alongside it." >&2
    exit 2
  fi
  git -C "$install_dir" fetch --depth=1 origin "$ref"
  git -C "$install_dir" checkout -q FETCH_HEAD
else
  mkdir -p "$(dirname "$install_dir")"
  git clone --depth=1 --branch "$ref" "$repo_url" "$install_dir"
fi

bin_dir="$HOME/.local/bin"
binary="$bin_dir/localmind"
launcher="$bin_dir/@jarvis"
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/localmind"
marker="$state_dir/launcher-root"
if [[ -e "$binary" && ! -f "$marker" ]]; then
  echo "Refusing to replace an existing unmanaged binary: $binary" >&2
  exit 2
fi
if [[ -f "$marker" && "$(cat "$marker")" != "$install_dir" ]]; then
  echo "The existing LocalMind binary is managed from $(cat "$marker"); choose that path or another install directory." >&2
  exit 2
fi
if [[ -e "$launcher" && ! -L "$launcher" && -e "$launcher.python-wrapper" ]]; then
  echo "Refusing to replace $launcher because backup $launcher.python-wrapper already exists." >&2
  exit 2
fi
if [[ -d "$launcher" ]]; then
  echo "Refusing to replace directory at launcher path: $launcher" >&2
  exit 2
fi

uv sync --project "$install_dir" --locked
LOCALMIND_INSTALL_DIR="$install_dir" cargo build --release --manifest-path "$install_dir/native-launcher/Cargo.toml"

mkdir -p "$bin_dir"
path_line='export PATH="$HOME/.local/bin:$PATH"'
profile="$HOME/.profile"
touch "$profile"
if ! grep -Fq "$path_line" "$profile"; then
  printf '\n# Local user executables\n%s\n' "$path_line" >>"$profile"
fi
if [[ "${SHELL##*/}" == "zsh" ]]; then
  profile="$HOME/.zshrc"
  touch "$profile"
  if ! grep -Fq "$path_line" "$profile"; then
    printf '\n# Local user executables\n%s\n' "$path_line" >>"$profile"
  fi
elif [[ "${SHELL##*/}" == "bash" ]]; then
  profile="$HOME/.bashrc"
  touch "$profile"
  if ! grep -Fq "$path_line" "$profile"; then
    printf '\n# Local user executables\n%s\n' "$path_line" >>"$profile"
  fi
fi
if [[ -e "$launcher" && ! -L "$launcher" ]]; then
  backup="$launcher.python-wrapper"
  mv -- "$launcher" "$backup"
  echo "Preserved the previous launcher at $backup"
fi
install -m 0755 "$install_dir/native-launcher/target/release/localmind" "$binary"
ln -sfn localmind "$launcher"
mkdir -p "$state_dir"
printf '%s\n' "$install_dir" >"$marker"
chmod 0600 "$marker"
printf '\nLocalMind JARVIS installed. Start a fresh terminal, then run:\n  @jarvis\n'
printf 'Native launcher: %s/localmind\nSource checkout: %s\nRuntime data: %s/localmind\n' "$bin_dir" "$install_dir" "${XDG_DATA_HOME:-$HOME/.local/share}"
