"""Loopback-only ComfyUI bridge for the optional local image runtime."""

from __future__ import annotations

import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx

COMFY_URL = os.environ.get("LOCALMIND_COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
CHECKPOINT = os.environ.get("LOCALMIND_IMAGE_CHECKPOINT")
DIFFUSION = "z-image-turbo-Q4_K_M.gguf"
TEXT_ENCODER = "Qwen3-4B-Q4_K_M.gguf"
VAE = "ae.safetensors"
MODEL_NAME = CHECKPOINT or "Z-Image-Turbo (Q4_K_M)"
DEFAULT_SIZE = 512 if CHECKPOINT else 768
DEFAULT_STEPS = 4 if CHECKPOINT else 8
_IMAGE_REQUEST = re.compile(
    r"^(?:(?:bro|please|can you|could you|would you)\s+)*"
    r"(?:generate|create|make|draw|render)\s+(?:(?:me|us)\s+)?(?:(?:an?|one|the)\s+)?"
    r"(?:(?:architecture|technical|system|detailed|simple|photorealistic)\s+){0,2}"
    r"(?:image|picture|illustration|infographic|poster|diagram)\b(?!\s*[- ](?:generation|generator|app|script|code|pipeline)\b)",
    re.I,
)
_REPO_SUBJECT = re.compile(
    r"\b(?:this|that|the|our|my|current)\s+(?:project|repo(?:sitory)?|codebase|workspace)\b", re.I,
)
CLIENT_ID = str(uuid.uuid4())
_released_jobs: set[str] = set()


def requested_prompt(text: str) -> str | None:
    text = text.strip()
    if text.casefold().startswith("/draw "):
        return text[6:].strip() or None
    return text if _IMAGE_REQUEST.match(text) else None


def wants_repository(prompt: str) -> bool:
    return bool(_REPO_SUBJECT.search(prompt))


def repository_prompt(prompt: str, project: str, entries: list[str], excerpts: dict[str, str]) -> str:
    facts = []
    for file in ("docs/ARCHITECTURE.md", "README.md", "Cargo.toml"):
        excerpt = excerpts.get(file, "")
        prose = re.sub(r"```[\s\S]*", "", excerpt)
        for line in prose.splitlines():
            line = line.strip()
            if 25 <= len(line) <= 260 and (line[0].isalpha() or line.startswith("- ")):
                facts.append(line.strip("- *"))
    title = f"{project} architecture"
    brief = (
        f'Create a clean technical infographic titled "{title}". Use a readable sans-serif font, '
        "distinct boxes, arrows for data flow and a restrained color palette. Use short, accurate labels. "
        f"User brief: {prompt[:470]}\nLocal project structure: {', '.join(entries[:12])[:220]}.\n"
        "Project documentation: " + " ".join(facts)[:950]
    )
    return brief[:2000]


def _base() -> str:
    parsed = urlparse(COMFY_URL)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Image runtime must use a loopback HTTP endpoint.")
    return COMFY_URL


def status() -> dict:
    try:
        response = httpx.get(f"{_base()}/system_stats", timeout=2, trust_env=False)
        response.raise_for_status()
        return {"available": True, "url": COMFY_URL, "checkpoint": CHECKPOINT or DIFFUSION,
                "model": MODEL_NAME}
    except Exception as exc:
        return {"available": False, "url": COMFY_URL, "checkpoint": CHECKPOINT or DIFFUSION, "model": MODEL_NAME,
                "detail": str(exc)}


def start() -> None:
    if status()["available"]:
        return
    result = subprocess.run(["systemctl", "--user", "start", "localmind-imagegen.service"],
                            capture_output=True, text=True, timeout=20, check=False)
    if result.returncode:
        raise RuntimeError("Could not start local image runtime: " + result.stderr.strip())
    for _ in range(150):
        if status()["available"]:
            return
        time.sleep(1)
    raise RuntimeError("ComfyUI did not become ready. See `journalctl --user -u localmind-imagegen`.")


def _workflow(prompt: str, width: int, height: int, steps: int, seed: int) -> dict:
    if not CHECKPOINT:
        return {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": DIFFUSION}},
            "2": {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": TEXT_ENCODER, "type": "lumina2"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
            "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
            "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "7": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
            "8": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": steps, "cfg": 1.0, "sampler_name": "res_multistep",
                "scheduler": "simple", "denoise": 1.0, "model": ["7", 0],
                "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0]}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"filename_prefix": "localmind", "images": ["9", 0]}},
        }
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": seed,
            "steps": steps, "cfg": 1.0, "sampler_name": "euler_ancestral", "scheduler": "sgm_uniform",
            "denoise": 1.0, "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "localmind", "images": ["6", 0]}},
    }


def submit(prompt: str, *, width: int = DEFAULT_SIZE, height: int = DEFAULT_SIZE, steps: int | None = None,
           seed: int | None = None) -> dict:
    steps = DEFAULT_STEPS if steps is None else steps
    if not prompt.strip() or len(prompt) > 2000:
        raise ValueError("Prompt must contain 1–2000 characters.")
    if width not in {512, 640, 768} or height not in {512, 640, 768}:
        raise ValueError("Image dimensions must be 512, 640, or 768 pixels.")
    if not 1 <= steps <= 8:
        raise ValueError("Image generation steps must be between 1 and 8.")
    if seed is None:
        seed = int.from_bytes(os.urandom(8), "big")
    if not 0 <= seed < 2**64:
        raise ValueError("Image seed must be an unsigned 64-bit integer.")
    start()
    graph = _workflow(prompt, width, height, steps, seed)
    response = httpx.post(f"{_base()}/prompt", json={"prompt": graph, "client_id": CLIENT_ID},
                          timeout=15, trust_env=False)
    if response.status_code == 400:
        raise RuntimeError("ComfyUI rejected the image workflow. Verify the selected model's weights and nodes.")
    response.raise_for_status()
    return {"prompt_id": response.json()["prompt_id"], "status": "queued", "model": MODEL_NAME,
            "width": width, "height": height, "steps": steps}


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
            name = item.get("filename", "")
            if item.get("type") == "output" and re.fullmatch(r"localmind_[\w.-]+\.png", name):
                images.append({"filename": name, "subfolder": item.get("subfolder", ""),
                               "url": f"/api/jarvis/images/{prompt_id}/view?{urlencode({'filename': name})}"})
    completed = bool(status_data.get("completed"))
    if completed and images and prompt_id not in _released_jobs:
        # Release model allocations between image tasks so the local chat model
        # can use the 6 GB card without competing with ComfyUI.
        try:
            queue = httpx.get(f"{_base()}/queue", timeout=5, trust_env=False).json()
            if not (queue.get("queue_running") or queue.get("queue_pending")):
                httpx.post(f"{_base()}/free", json={"unload_models": True, "free_memory": True},
                           timeout=10, trust_env=False).raise_for_status()
                _released_jobs.add(prompt_id)
        except httpx.HTTPError:
            pass
    return {"prompt_id": prompt_id, "status": "completed" if completed and images else
            "failed" if completed or status_data.get("status_str") == "error" else "running", "images": images,
            "detail": status_data.get("messages", [])[-1:]}


def wait(prompt_id: str, *, timeout: float = 480) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = result(prompt_id)
        if job["status"] == "completed":
            return job["images"]
        if job["status"] == "failed":
            detail = next((payload.get("exception_message") for kind, payload in job.get("detail", [])
                           if kind == "execution_error"), None)
            raise RuntimeError(detail or "ComfyUI did not complete the image.")
        time.sleep(1)
    raise RuntimeError("Image generation did not finish in time. The job can still be checked from the image runtime.")


def local_output(image: dict) -> Path | None:
    if not re.fullmatch(r"localmind_[\w.-]+\.png", image["filename"]):
        return None
    output = Path(os.environ.get("LOCALMIND_IMAGEGEN_HOME",
                  Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "localmind/imagegen")) / "output"
    target = (output / image["subfolder"] / image["filename"]).resolve()
    return target if target.is_relative_to(output.resolve()) and target.is_file() else None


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
