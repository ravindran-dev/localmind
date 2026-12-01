#!/usr/bin/env python3
"""Add the pinned, low-memory Z-Image-Turbo workflow to LocalMind's ComfyUI."""

import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

PLUGIN_REVISION = "6ea2651e7df66d7585f6ffee804b20e92fb38b8a"
WEIGHTS = (
    ("diffusion_models/z-image-turbo-Q4_K_M.gguf",
     "unsloth/Z-Image-Turbo-GGUF/resolve/b40f712c569ecfff42f2307dcc43399ae1d71318/z-image-turbo-Q4_K_M.gguf",
     "4ab6bceb1f0b82c9e725f123848018eac662a6fc1d467c019e13e701afb7b55c"),
    ("text_encoders/Qwen3-4B-Q4_K_M.gguf",
     "unsloth/Qwen3-4B-GGUF/resolve/22c9fc8a8c7700b76a1789366280a6a5a1ad1120/Qwen3-4B-Q4_K_M.gguf",
     "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a"),
    ("vae/ae.safetensors",
     "Comfy-Org/Z-Image-Turbo/resolve/6fc90a3b1b653e935a0d175e260736de25b84df5/split_files/vae/ae.safetensors",
     "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"),
)


def digest(path: Path) -> str:
    with path.open("rb") as artifact:
        return hashlib.file_digest(artifact, "sha256").hexdigest()


def install_weight(models: Path, source: tuple[str, str, str]) -> None:
    name, reference, expected = source
    target = models / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if digest(target) != expected:
            raise RuntimeError(f"The existing model has a different checksum: {target}")
    else:
        with TemporaryDirectory(prefix=".download-", dir=target.parent) as staging:
            download = Path(staging) / target.name
            print(f"Downloading {target.name}", flush=True)
            subprocess.run([
                "curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
                "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
                "--output", str(download), f"https://huggingface.co/{reference}?download=true",
            ], check=True)
            if digest(download) != expected:
                raise RuntimeError(f"Checksum mismatch for {target.name}")
            try:
                os.link(download, target)
            except FileExistsError:
                if digest(target) != expected:
                    raise
    print(f"Verified {target.name}", flush=True)


def install_plugin(runtime: Path, comfy: Path) -> None:
    target = comfy / "custom_nodes" / "ComfyUI-GGUF"
    if not target.exists():
        with TemporaryDirectory(prefix=".gguf-", dir=runtime) as staging:
            checkout = Path(staging) / "plugin"
            subprocess.run(["git", "init", "-q", str(checkout)], check=True)
            subprocess.run([
                "git", "-C", str(checkout), "fetch", "--quiet", "--depth=1",
                "https://github.com/city96/ComfyUI-GGUF.git", PLUGIN_REVISION,
            ], check=True)
            subprocess.run(["git", "-C", str(checkout), "checkout", "--quiet", "--detach", "FETCH_HEAD"], check=True)
            checkout.rename(target)
    subprocess.run([
        "uv", "pip", "install", "--python", str(runtime / ".venv/bin/python"), "gguf==0.19.0",
    ], check=True)


def configure_service_cache(runtime: Path) -> None:
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    unit = config / "systemd/user/localmind-imagegen.service"
    if not unit.is_file():
        return
    cache = runtime.resolve() / "cache"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache_paths = {
        "TRITON_CACHE_DIR": cache / "triton",
        "TORCHINDUCTOR_CACHE_DIR": cache / "torchinductor",
        "CUDA_CACHE_PATH": cache / "cuda",
        "XDG_CACHE_HOME": cache,
    }
    lines = ["[Service]"]
    for name, path in cache_paths.items():
        value = str(path).replace("%", "%%")
        lines.append("Environment=" + json.dumps(f"{name}={value}", ensure_ascii=False))
    text = "\n".join(lines) + "\n"
    dropin = unit.with_suffix(".service.d") / "50-localmind-z-image-cache.conf"
    dropin.parent.mkdir(parents=True, exist_ok=True)
    try:
        with dropin.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        if dropin.read_text(encoding="utf-8") != text:
            raise RuntimeError(f"The existing cache configuration differs: {dropin}") from None
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)


def main() -> None:
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    runtime = Path(os.environ.get("LOCALMIND_IMAGEGEN_HOME", data / "localmind/imagegen"))
    comfy = runtime / "ComfyUI"
    if not (comfy / "main.py").is_file() or not (runtime / ".venv/bin/python").is_file():
        raise SystemExit(f"LocalMind's ComfyUI installation was not found at {runtime}.")
    configure_service_cache(runtime)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(install_plugin, runtime, comfy)]
        jobs.extend(pool.submit(install_weight, comfy / "models", item) for item in WEIGHTS)
        for job in jobs:
            job.result()
    print("Z-Image-Turbo GGUF weights and runtime are ready.")
    print("If ComfyUI is already running, restart the localmind-imagegen user service when its queue is idle.")


if __name__ == "__main__":
    main()
