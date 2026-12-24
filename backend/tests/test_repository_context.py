from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.jarvis import agent, repository, tools
from backend.main import _ensure_jarvis_session, _save_jarvis_turn, app
from backend.router.engine import router_engine
from backend.runtime.manager import RuntimeUnavailable, runtime_manager

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def checkout(tmp_path):
    project = tmp_path / "keynix"
    project.mkdir()
    (project / ".git").mkdir()
    (project / "README.md").write_text("# Keynix\n\nA local keyboard configuration project.\n")
    (project / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/keynix-core"]\n')
    return project


def system_text(messages):
    return "\n".join(item["content"] for item in messages if item["role"] == "system")


def offline_route(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda *_a, **_k: {
        "selectedModelId": "general", "modelName": "local model",
    })


def test_named_repo_and_path_correction_ground_the_same_session(tmp_path, monkeypatch):
    project = checkout(tmp_path)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    offline_route(monkeypatch)
    captured = []

    def generate(model, messages, limit, root, *_, **_kwargs):
        captured.append((root, system_text(messages)))
        yield {"event": "token", "text": "Keynix is a keyboard configuration project. See README.md."}
        yield {"event": "usage", "prompt_tokens": 30, "completion_tokens": 12}

    monkeypatch.setattr(agent, "stream_coding_turn", generate)
    original = "bro inspect keynix repo and give me insights on it"
    request = {"prompt": original, "workspace_path": str(tmp_path)}
    answer = client.post("/api/jarvis/chat", json=request).json()
    assert answer["agent"] == "coding" and answer["evidence_collected"] is True
    session = answer["session_id"]
    request["session_id"] = session
    request["prompt"] = f"bro use the local folder where the repo is clone d {project}"
    assert client.post("/api/jarvis/chat", json=request).json()["agent"] == "coding"
    request["prompt"] = "Where is the core implemented?"
    reply = client.post("/api/jarvis/chat", json={**request, "stream": True})
    assert '"evidence_collected": true' in reply.text and "event: done" in reply.text
    assert len(captured) == 3
    for root, system_prompt in captured:
        assert root == str(project)
        assert "A local keyboard configuration project" in system_prompt
        assert "crates/keynix-core" in system_prompt
    assert "Earlier repository task from the user:\n" + original in captured[1][1]
    assert repository.recalled(session).root == project
    assert repository.recalled("new-session") is None
    assert client.delete(f"/api/jarvis/sessions/{session}").json()["deleted"]
    assert repository.recalled(session) is None


def test_repo_context_legacy_followup_and_storage_intent(tmp_path):
    project = checkout(tmp_path)
    last = f"Use the local folder where the repo is cloned `{project}`."
    restored = repository.resolve("Where is the UI implemented?", tmp_path, None, last)
    assert restored and restored.root == project
    assert repository.resolve("How much disk space does this repo use?", tmp_path, restored, last) is None
    assert repository.resolve("Explain photosynthesis", tmp_path, restored, last) is None


def test_parent_path_and_pasted_checkout_preserve_the_request(tmp_path, monkeypatch):
    project = checkout(tmp_path)
    offline_route(monkeypatch)
    captured = []

    def generate(model, messages, limit, root, *_, **kwargs):
        captured.append((root, system_text(messages), kwargs["tool_rounds"]))
        yield {"event": "token", "text": "Keynix is a keyboard configuration project."}
        yield {"event": "usage", "prompt_tokens": 30, "completion_tokens": 12}

    monkeypatch.setattr(agent, "stream_coding_turn", generate)
    request = f"bro check the repo in my {tmp_path} as keynix and explain me that project"
    first = client.post("/api/jarvis/chat", json={"prompt": request, "workspace_path": str(tmp_path)})
    assert first.status_code == 200 and first.json()["repository_path"] == str(project)
    pasted = client.post("/api/jarvis/chat", json={
        "prompt": str(project), "workspace_path": str(tmp_path), "session_id": first.json()["session_id"],
    })
    assert pasted.status_code == 200 and pasted.json()["repository_path"] == str(project)
    assert all(root == str(project) and rounds == 0 for root, _, rounds in captured)
    assert "Earlier repository task from the user:\n" + request in captured[1][1]

    explicit_parent = tmp_path / "different"
    missing = repository.resolve(f"Check the repo in `{explicit_parent}` named keynix", tmp_path, None)
    assert missing and not missing.root and str(explicit_parent) in missing.error


def test_repo_reports_unavailable_paths_and_skips_protected_reads(tmp_path, monkeypatch):
    project = checkout(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("outside file content")
    (project / "docs").mkdir()
    (project / "docs/ARCHITECTURE.md").symlink_to(outside)
    assert "docs/ARCHITECTURE.md" not in repository.inspect(project).excerpts

    def unexpected(*_args, **_kwargs):
        raise AssertionError("A failed repository lookup must not call the model or host inspection")

    monkeypatch.setattr(router_engine, "resolve_route", unexpected)
    monkeypatch.setattr(tools.system, "inspect", unexpected)
    missing = tmp_path / "missing"
    data = client.post("/api/jarvis/chat", json={
        "prompt": f"Inspect the repository at {missing}",
        "workspace_path": str(tmp_path),
    }).json()
    assert data["evidence_collected"] is False
    assert str(missing) in data["response"]
    followup = client.post("/api/jarvis/chat", json={
        "prompt": "Continue", "workspace_path": str(tmp_path), "session_id": data["session_id"],
    }).json()
    assert followup["evidence_collected"] is False


def test_repo_still_reports_verified_files_if_local_model_is_unavailable(tmp_path, monkeypatch):
    project = checkout(tmp_path)
    offline_route(monkeypatch)

    def unavailable(*_args, **_kwargs):
        raise RuntimeUnavailable("Ollama offline")
        yield

    monkeypatch.setattr(agent, "stream_coding_turn", unavailable)
    data = client.post("/api/jarvis/chat", json={"prompt": f"Inspect repo at {project}"}).json()
    assert data["evidence_collected"] is True
    assert "couldn’t complete the analysis" in data["response"]
    assert "README.md" in data["response"] and str(project) in data["response"]


def test_chat_recalls_matching_older_turns_only_from_active_conversation(monkeypatch):
    offline_route(monkeypatch)
    current, other = str(uuid4()), str(uuid4())
    _ensure_jarvis_session(current, "Project discussion")
    _ensure_jarvis_session(other, "Separate discussion")
    _save_jarvis_turn(current, ("Earlier notes. " * 70) + "For atlas-gateway use port 9201.",
                      "Recorded the port.", "local model")
    _save_jarvis_turn(current, "Compare pears and apples", "Orchard details", "local model")
    _save_jarvis_turn(other, "For atlas-gateway use port 9909.", "Off-session detail", "local model")
    for index in range(7):
        _save_jarvis_turn(current, f"Unrelated music topic {index}", "Jazz", "local model")
    captured = []

    def reply(_model, messages, *_args, **_kwargs):
        captured.append(messages)
        return {"response": "A local reply", "model": "local model", "promptTokens": 23, "completionTokens": 3}

    monkeypatch.setattr(runtime_manager, "chat", reply)
    request = {"prompt": "Remind me about atlas-gateway", "session_id": current}
    answer = client.post("/api/jarvis/chat", json=request).raise_for_status().json()
    assert "matching earlier turns from this local session" in answer["context_used"]
    context = system_text(captured[-1])
    assert "For atlas-gateway use port 9201" in context
    assert "9909" not in context and "Orchard details" not in context
    assert [item["role"] for item in captured[-1]].count("user") == 7
    assert captured[-1][-2]["role"] == "system" and "port 9201" not in captured[-1][0]["content"]
    current_path = f"/api/jarvis/sessions/{current}"
    fork = client.post(f"{current_path}/fork", json={}).json()["session"]["id"]
    client.post("/api/jarvis/chat", json={**request, "session_id": fork}).raise_for_status()
    assert "For atlas-gateway use port 9201" in system_text(captured[-1])
    for session in (current, other, fork):
        client.delete(f"/api/jarvis/sessions/{session}")


def test_failed_lookup_preserves_previous_checkout(tmp_path, monkeypatch):
    project = checkout(tmp_path)
    offline_route(monkeypatch)
    session = str(uuid4())
    _ensure_jarvis_session(session, "Inspect Keynix")
    repository.remember(session, repository.Repository(project, "Read Keynix"))
    response = client.post("/api/jarvis/chat", json={
        "prompt": f"Inspect the repository at {tmp_path / 'missing'}", "session_id": session,
    }).raise_for_status().json()
    assert response["evidence_collected"] is False
    assert response["repository_path"] == str(project)
    assert repository.recalled(session).root == project
    client.delete(f"/api/jarvis/sessions/{session}")
