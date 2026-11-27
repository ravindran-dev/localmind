# Arch Linux Hardware Audit

Audited 2026-11-18 on the LocalMind workstation before changing system packages.

| Item | Detected |
| --- | --- |
| Distribution / architecture | Arch Linux rolling, x86_64 |
| Running kernel | `7.2.11-arch1-1` |
| CPU | 13th Gen Intel Core i5-13420H; 8 cores / 12 threads |
| System memory | 15 GiB RAM; 4 GiB swap |
| Integrated graphics | Intel UHD Graphics (Alder Lake-P GT2) |
| NVIDIA graphics | GeForce RTX 4050 Laptop GPU, AD107M / Ada, 6141 MiB VRAM |
| Driver | NVIDIA 580.196.07; `nvidia-smi` reports CUDA compatibility 13.0 |
| NVIDIA module | Working proprietary kernel module; no driver replacement performed |
| Root filesystem | 45 GiB total, 3.7 GiB available at audit |
| Home filesystem | 412 GiB total, 227 GiB available at audit |

The machine has about half the expected 32 GiB RAM. Ollama is therefore configured for one loaded model, one parallel request, and a 4096 token context. Model inference was observed using the RTX 4050. The primary 4B model ran fully on the GPU in the measured test; the desktop also uses the NVIDIA device.

The running proprietary NVIDIA DKMS driver is already functional on the running kernel. The Arch update installed kernel `7.3.4.arch1-2` and matching headers while the machine continues to run `7.2.11-arch1-1`; a reboot is needed to activate the newly installed kernel. No reboot was performed. `nvidia-580xx-dkms` is installed, and no driver replacement was performed. No initramfs, bootloader, Secure Boot, display manager, or Optimus settings were changed. The host has the normal Arch kernel, not the LTS kernel.

## Existing development tools

Already present were Git, Python, Node.js/npm, `uv`, base-devel, SQLite, clang/LLVM, CMake, OpenSSL, GTK3, WebKitGTK, librsvg, and libappindicator. The setup added `pnpm`, `fd`, `fzf`, `tree`, and `rustup`; the stable Rust toolchain, rustfmt, and Clippy are active. `bubblewrap` was already installed. Podman was not added because the current project does not need a container daemon for its workflows.

The official `ollama-cuda` package depends on the official Arch CUDA package, which installed the toolkit as a package dependency. This consumed space on the 45 GiB root filesystem; check `df -h /` before future system or build upgrades. Ollama's managed model store remains on `/home`, which has ample room.

## Re-run the audit

From the repository root, run `scripts/check-host.sh`. Detailed original command output is not copied wholesale into this report; the script prints current values when run.
