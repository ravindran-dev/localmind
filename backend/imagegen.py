"""Loopback-only ComfyUI bridge for the optional local image runtime."""

from __future__ import annotations

import os
import subprocess
import time
import uuid
from urllib.parse import urlparse

import httpx

COMFY_URL = os.environ.get("LOCALMIND_COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
CHECKPOINT = os.environ.get("LOCALMIND_IMAGE_CHECKPOINT", "sd_turbo.safetensors")
CLIENT_ID = str(uuid.uuid4())
_released_jobs: set[str] = set()


def _base() -> str:
    parsed = urlparse(COMFY_URL)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Image runtime must use a loopback HTTP endpoint.")
    return COMFY_URL


def status() -> dict:
    try:
        response = httpx.get(f"{_base()}/system_stats", timeout=2, trust_env=False)
        response.raise_for_status()
        return {"available": True, "url": COMFY_URL, "checkpoint": CHECKPOINT}
    except Exception as exc:
        return {"available": False, "url": COMFY_URL, "checkpoint": CHECKPOINT,
                "detail": str(exc)}


def start() -> None:
    if status()["available"]:
        return
    result = subprocess.run(["systemctl", "--user", "start", "localmind-imagegen.service"],
                            capture_output=True, text=True, timeout=20, check=False)
    if result.returncode:
        raise RuntimeError("Could not start local image runtime: " + result.stderr.strip())
    for _ in range(60):
        if status()["available"]:
            return
        time.sleep(1)
    raise RuntimeError("ComfyUI did not become ready. See `journalctl --user -u localmind-imagegen`. ")


def submit(prompt: str, *, width: int = 512, height: int = 512, steps: int = 4,
           seed: int | None = None) -> dict:
    if not prompt.strip() or len(prompt) > 2000:
        raise ValueError("Prompt must contain 1–2000 characters.")
    if width not in {512, 640, 768} or height not in {512, 640, 768}:
        raise ValueError("Image dimensions must be 512, 640, or 768 pixels.")
    if steps < 1 or steps > 8:
        raise ValueError("SD-Turbo steps must be between 1 and 8.")
    start()
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": seed if seed is not None else int.from_bytes(os.urandom(8), "big"),
            "steps": steps, "cfg": 1.0, "sampler_name": "euler_ancestral", "scheduler": "sgm_uniform",
            "denoise": 1.0, "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "localmind", "images": ["6", 0]}},
    }
    response = httpx.post(f"{_base()}/prompt", json={"prompt": graph, "client_id": CLIENT_ID},
                          timeout=15, trust_env=False)
    response.raise_for_status()
    return {"prompt_id": response.json()["prompt_id"], "status": "queued", "model": CHECKPOINT}


def result(prompt_id: str) -> dict:
    if not prompt_id or len(prompt_id) > 80 or any(c not in "0123456789abcdef-" for c in prompt_id.lower()):
        raise ValueError("Invalid image job identifier.")
    response = httpx.get(f"{_base()}/history/{prompt_id}", timeout=5, trust_env=False)
    response.raise_for_status()
    entry = response.json().get(prompt_id)
    if not entry:
        return {"prompt_id": prompt_id, "status": "running", "images": []}
    status_data = entry.get("status", {})
    images = []
    for node in entry.get("outputs", {}).values():
        for item in node.get("images", []):
            if item.get("type") == "output" and item.get("filename", "").startswith("localmind_"):
                images.append({"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                               "url": f"/api/jarvis/images/{prompt_id}/view?filename={item['filename']}"})
    completed = bool(status_data.get("completed"))
    if completed and images and prompt_id not in _released_jobs:
        # Release model allocations between image tasks so the local chat model
        # can use the 6 GB card without competing with ComfyUI.
        try:
            httpx.post(f"{_base()}/free", json={"unload_models": True, "free_memory": True},
                       timeout=10, trust_env=False)
            _released_jobs.add(prompt_id)
        except httpx.HTTPError:
            pass
    return {"prompt_id": prompt_id, "status": "completed" if completed and images else
            "failed" if status_data.get("status_str") == "error" else "running", "images": images,
            "detail": status_data.get("messages", [])[-1:]}


def fetch_image(prompt_id: str, filename: str) -> tuple[bytes, str]:
    if not filename.startswith("localmind_") or "/" in filename or "\\" in filename:
        raise ValueError("Invalid generated image name.")
    job = result(prompt_id)
    item = next((image for image in job["images"] if image["filename"] == filename), None)
    if item is None:
        raise FileNotFoundError("Generated image is not available for this job.")
    response = httpx.get(f"{_base()}/view", params={"filename": filename,
                       "subfolder": item["subfolder"], "type": "output"}, timeout=15, trust_env=False)
    response.raise_for_status()
    return response.content, response.headers.get("content-type", "image/png")
