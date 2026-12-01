from pathlib import Path

from fastapi.testclient import TestClient

from backend import imagegen
from backend.jarvis import repository
from backend.main import _ensure_jarvis_session, app
from backend.runtime.manager import runtime_manager

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def test_z_image_uses_its_own_quantized_comfy_workflow(monkeypatch):
    monkeypatch.setattr(imagegen, "CHECKPOINT", None)
    graph = imagegen._workflow("a simple illustration", 768, 640, 8, 123)
    assert graph["1"]["class_type"] == "UnetLoaderGGUF"
    assert graph["2"]["inputs"]["type"] == "lumina2"
    assert graph["6"]["class_type"] == "EmptySD3LatentImage"
    assert graph["8"]["inputs"]["sampler_name"] == "res_multistep"
    monkeypatch.setattr(imagegen, "CHECKPOINT", "sd_turbo.safetensors")
    legacy = imagegen._workflow("a simple illustration", 512, 512, 4, 123)
    assert legacy["1"]["class_type"] == "CheckpointLoaderSimple"


def test_architecture_image_uses_saved_repo_and_returns_a_durable_png(tmp_path, monkeypatch):
    project = tmp_path / "keyboard"
    (project / ".git").mkdir(parents=True)
    (project / "README.md").write_text("# Keyboard\n\nA React frontend sends requests to the local Rust daemon.\n")
    images = tmp_path / "runtime" / "output"
    images.mkdir(parents=True)
    name = "localmind_00001_.png"
    (images / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setenv("LOCALMIND_IMAGEGEN_HOME", str(images.parent))
    monkeypatch.setattr(imagegen, "DEFAULT_SIZE", 768)
    session = _ensure_jarvis_session("", "Keyboard repository")
    repository.remember(session, repository.Repository(project, "Explain keyboard"))
    monkeypatch.setattr(runtime_manager, "list_models", lambda: [])
    jobs = []

    def submit(prompt, **options):
        jobs.append((prompt, options))
        return {"prompt_id": "a1", "model": "Z-Image-Turbo (Q4_K_M)"}

    monkeypatch.setattr(imagegen, "submit", submit)
    monkeypatch.setattr(imagegen, "wait", lambda _: [
        {"filename": name, "url": "/api/jarvis/images/a1/view", "subfolder": ""},
    ])
    request = {"prompt": "create me an image which depicts the architecture of this project",
               "workspace_path": str(Path.home()), "session_id": session}
    reply = client.post("/api/jarvis/chat", json=request)
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert data["agent"] == "image" and data["repository_path"] == str(project)
    assert data["usage"]["completion_tokens"] == 0
    assert "React frontend" in jobs[0][0] and str(project) not in jobs[0][0]
    assert jobs[0][1] == {"width": 768, "height": 640}
    assert data["images"][0]["path"] == str(images / name)
    assert client.get(data["images"][0]["url"]).content.startswith(b"\x89PNG")
    streamed = client.post("/api/jarvis/chat", json={**request, "stream": True})
    assert "event: done" in streamed.text and "Open generated image" in streamed.text
    assert client.get("/api/jarvis/image-files/other.png").status_code == 404


def test_draw_intent_does_not_intercept_image_generator_coding():
    assert imagegen.requested_prompt("/draw a mountain at sunrise") == "a mountain at sunrise"
    assert imagegen.requested_prompt("Draw an architecture diagram of this project")
    assert imagegen.requested_prompt("create an image generator app") is None
    assert imagegen.requested_prompt("How do I generate an image?") is None
