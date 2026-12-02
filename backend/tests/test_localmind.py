import io
import json
import os
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from prompt_toolkit.keys import Keys

from backend import database
from backend.database import get_db_connection
from backend.jarvis import memory as jarvis_memory
from backend.jarvis import system as jarvis_system
from backend.jarvis import tools as jarvis_tools
from backend.jarvis.index import match_text, store_chunks, workspace_id
from backend.jarvis.workflow import _classify, clear_checkpoint, jarvis_graph
from backend.main import _measured_process_answer, _measured_storage_answer, app
from backend.orchestrator.engine import WorkflowOrchestrator
from backend.router.engine import router_engine
from backend.runtime.manager import (
    ModelNotFound,
    ModelRuntimeManager,
    RuntimeUnavailable,
    runtime_manager,
)
from backend.security.trust import trust_layer
from backend.workflows.reprolens import reprolens_pipeline
from localmind_sdk import LocalMindClient
from scripts import jarvis_cli

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def test_api_rejects_untrusted_host_origin_and_peer():
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health", headers={"Host": "outside.example"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "https://outside.example"}).status_code == 403
    allowed = client.options("/api/jarvis/chat", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
    })
    assert allowed.status_code == 200
    with TestClient(app, base_url="http://localhost", client=("192.0.2.1", 50000)) as remote:
        assert remote.get("/api/health").status_code == 403


def test_ollama_remote_tags_cannot_be_selected(monkeypatch):
    manager = ModelRuntimeManager()
    monkeypatch.setattr(manager, "_request", lambda *_args, **_kwargs: {"models": [
        {"name": "qwen3.5:4b"},
        {"name": "remote-model", "remote_host": "https://outside.example"},
        {"name": "forwarding-tag", "remote_model": "remote-model"},
    ]})
    assert list(manager._tags()) == ["qwen3.5:4b"]
    with pytest.raises(ModelNotFound):
        manager._resolve("remote-model")
    with pytest.raises(ModelNotFound):
        manager._resolve("forwarding-tag")


def test_archon_review_is_single_use_and_tied_to_command(monkeypatch):
    from backend.jarvis import package_actions

    calls = []
    monkeypatch.setattr(package_actions, "host_backend", lambda: "arch")
    monkeypatch.setattr(package_actions, "_plan", lambda names: (
        "│  1 package · 1 official · 0 AUR\n│    sample  1.2.0", "/usr/bin/archon", names,
    ))
    monkeypatch.setattr(package_actions, "trusted_system_executable", lambda name: "/usr/bin/" + name)

    def run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="Installed", stderr="")

    monkeypatch.setattr(package_actions.subprocess, "run", run)
    with pytest.raises(ValueError, match="Invalid Arch package"):
        package_actions._normalize_packages(["--example"])
    plan = package_actions.prepare(["sample"])
    assert plan["command"] == ["/usr/bin/pkexec", "/usr/bin/archon", "install", "--yes", "sample"]
    assert package_actions.execute(["sample"], plan["plan_hash"])["success"]
    assert calls == [plan["command"]]
    with pytest.raises(PermissionError, match="already used"):
        package_actions.execute(["sample"], plan["plan_hash"])

    plan = package_actions.prepare(["sample"])
    with pytest.raises(PermissionError, match="plan changed"):
        package_actions.execute(["different-sample"], plan["plan_hash"])
    assert len(calls) == 1


def _tags():
    return {
        "qwen3.5:4b": {"name": "qwen3.5:4b", "size": 1000, "details": {"parameter_size": "4.2B"}},
        "qwen2.5-coder:3b": {"name": "qwen2.5-coder:3b", "size": 900},
        "qwen3-embedding:0.6b": {"name": "qwen3-embedding:0.6b", "size": 500},
    }


def test_health_endpoint():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["loopback_only"] is True


def test_runtime_config_is_typed_and_rejects_remote_urls(monkeypatch):
    assert runtime_manager.config["runtime"]["local_only"] is True
    assert runtime_manager.config["execution"]["allow_cloud_fallback"] is False
    monkeypatch.setenv("LOCALMIND_OLLAMA_BASE_URL", "http://192.168.1.10:11434")
    with pytest.raises(ValueError, match="loopback"):
        _ = ModelRuntimeManager().base_url


def test_model_inventory_comes_from_ollama(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})
    monkeypatch.setattr(runtime_manager, "gpu_available", lambda: True)
    response = client.get("/api/models")
    assert response.status_code == 200
    models = {item["id"]: item for item in response.json()}
    assert models["general"]["installed"] is True
    assert models["coding"]["name"] == "qwen2.5-coder:3b"
    assert models["fast"]["installed"] is False


def test_chat_uses_local_ollama_and_reports_usage(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    seen = {}

    def request(method, path, **kwargs):
        seen.update(method=method, path=path, body=kwargs["json"])
        return {
            "message": {"role": "assistant", "content": "local answer"},
            "prompt_eval_count": 8,
            "eval_count": 4,
            "eval_duration": 1_000_000_000,
            "done": True,
        }

    monkeypatch.setattr(runtime_manager, "_request", request)
    response = client.post("/api/models/general/chat", json={"prompt": "hello"})
    assert response.status_code == 200
    assert response.json()["response"] == "local answer"
    assert response.json()["totalTokens"] == 12
    assert seen["path"] == "/api/chat"
    assert seen["body"]["model"] == "qwen3.5:4b"


def test_embedding_endpoint_uses_embedding_profile(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(
        runtime_manager,
        "_request",
        lambda *_args, **_kwargs: {"embeddings": [[0.1, 0.2, 0.3]]},
    )
    response = client.post("/api/models/embeddings/embeddings", json={"input": ["local document"]})
    assert response.status_code == 200
    assert response.json()["dimensions"] == 3


def test_openai_stream_endpoint_emits_sse_chunks(monkeypatch):
    monkeypatch.setattr(
        runtime_manager,
        "chat_stream",
        lambda *_args, **_kwargs: iter(
            ['{"message":{"content":"local "}}', '{"message":{"content":"stream"},"done":true}']
        ),
    )
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "general",
            "messages": [{"role": "user", "content": "test"}],
            "stream": True,
        },
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert '"content": "local "' in response.text
    assert "[DONE]" in response.text


def test_router_selects_installed_local_profiles(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})
    monkeypatch.setattr(runtime_manager, "gpu_available", lambda: True)
    code = client.post("/api/router/resolve", json={"taskCategory": "code"}).json()
    retrieval = client.post("/api/router/resolve", json={"taskCategory": "retrieval"}).json()
    assert code["selectedModelId"] == "coding"
    assert retrieval["selectedModelId"] == "embeddings"


def test_chat_uses_explicit_local_model_and_preserves_reasoning_choice(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})
    calls = []

    def generate(model_id, messages, max_tokens, temperature, **kwargs):
        calls.append((model_id, kwargs["reasoning_scale"]))
        return {"response": "Hello!", "model": model_id, "promptTokens": 20, "completionTokens": 2}

    monkeypatch.setattr(runtime_manager, "chat", generate)
    payload = {"prompt": "Say a short greeting.", "chat_model": "coding", "reasoning_scale": "off"}
    response = client.post("/api/jarvis/chat", json=payload)
    assert response.status_code == 200
    assert response.json()["model"] == "qwen2.5-coder:3b"
    assert calls == [("qwen2.5-coder:3b", "off")]
    assert client.post("/api/jarvis/chat", json={**payload, "chat_model": "embeddings"}).status_code == 400
    assert client.post("/api/jarvis/chat", json={**payload, "chat_model": "unknown"}).status_code == 404


def test_jarvis_routes_pasted_code_complexity_question_to_coding_not_system(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda *_args, **_kwargs: {
        "selectedModelId": "coding", "modelName": "qwen2.5-coder:3b",
    })
    source = """class Solution {
public:
    int coinChange(vector<int>& coins, int a) {
        for (int i = 1; i <= a; i++) {
            for (int j = 0; j < coins.size(); j++) {}
        }
        return a;
    }
};
What is the time and space complexity of this problem?"""
    state = _classify({"request": source, "mode": "chat"})
    assert state["category"] == "coding"
    plain = _classify({"request": "Explain the time and space complexity of coin change", "mode": "chat"})
    assert plain["category"] == "coding"


def test_secret_redaction():
    text = "Bearer eyJhGciOi1234567890.xyz password='supersecretpass' IP=192.168.1.42"
    sanitized, count = trust_layer.redact_secrets(text)
    assert count >= 2
    assert "supersecretpass" not in sanitized
    assert "192.168.1.42" not in sanitized


def test_jarvis_chat_uses_graph_persists_session_and_redacts(monkeypatch):
    session_id = "jarvis-test-session"
    monkeypatch.setattr(
        jarvis_graph,
        "invoke",
        lambda state, config: {
            "category": "coding", "model_id": "coding", "model_name": "qwen2.5-coder:3b",
            "request": state["request"], "thread_id": config["configurable"]["thread_id"],
        },
    )
    seen = {}

    def chat(model_id, messages, *_args, **_kwargs):
        seen.update(model_id=model_id, messages=messages)
        return {"model": "qwen2.5-coder:3b", "response": "local answer", "promptTokens": 4,
                "completionTokens": 2}

    monkeypatch.setattr(runtime_manager, "chat", chat)
    response = client.post(
        "/api/jarvis/chat",
        json={"prompt": "Explain this code password=SuperSecret123", "session_id": session_id, "mode": "code"},
    )
    assert response.status_code == 200
    assert response.json()["model"] == "qwen2.5-coder:3b"
    assert seen["messages"][-1]["content"].endswith("[REDACTED_SECRET]")
    conn = get_db_connection()
    messages = conn.execute(
        "SELECT role,content FROM jarvis_messages WHERE session_id=? ORDER BY id", (session_id,)
    ).fetchall()
    conn.close()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert "SuperSecret123" not in messages[0]["content"]
    client.delete(f"/api/jarvis/sessions/{session_id}")


def test_local_semantic_index_round_trip(monkeypatch):
    scope = workspace_id("/tmp/localmind-index-test")
    response = client.post("/api/jarvis/index", json={
        "workspace_id": scope, "replace_existing": True,
        "chunks": [{"path": "README.md", "index": 0, "text": "Local semantic retrieval test",
                    "embedding": [1.0, 0.0, 0.0]}],
    })
    assert response.status_code == 200
    monkeypatch.setattr(runtime_manager, "embed", lambda *_args: {
        "model": "embedding-test", "embeddings": [[1.0, 0.0, 0.0]],
    })
    found = client.get("/api/jarvis/index/search", params={"workspace_id": scope, "query": "semantic retrieval"})
    assert found.status_code == 200
    assert found.json()["results"][0]["path"] == "README.md"
    assert client.delete(f"/api/jarvis/index/{scope}").json()["deleted_chunks"] == 1


def test_arch_checkupdates_no_update_exit_is_normalized(monkeypatch):
    monkeypatch.setattr(jarvis_system, "_run", lambda *_args, **_kwargs: {
        "available": True, "exit_code": 2, "output": "", "redactions": 0, "truncated": False,
    })
    result = jarvis_system.inspect("updates")
    assert result["checks"][0]["exit_code"] == 0
    assert result["checks"][0]["status"] == "no_updates"


def test_jarvis_graph_routes_quick_tasks_to_fast_profile(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda category, **_kwargs: {
        "selectedModelId": "fast" if category == "quick_task" else "general",
        "modelName": "qwen3.5:2b" if category == "quick_task" else "qwen3.5:4b",
    })
    thread_id = "jarvis-quick-routing-test"
    state = jarvis_graph.invoke({"request": "Summarize what a filesystem does", "mode": "chat"},
                                config={"configurable": {"thread_id": thread_id}})
    assert state["category"] == "quick"
    assert state["model_id"] == "fast"
    clear_checkpoint(thread_id)


def test_disk_storage_questions_route_to_system_evidence(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda category, **_kwargs: {
        "selectedModelId": "general", "modelName": "qwen3.5:4b",
    })
    state = _classify({"request": "what is the large consuming folder or file in my disk", "mode": "chat"})
    assert state["category"] == "system"
    assert state["model_id"] == "general"


def test_process_question_routes_to_local_process_collector():
    state = _classify({"request": "get me all the processes of the system running in the bg", "mode": "chat"})
    assert state["category"] == "system"
    snapshot = jarvis_system.inspect("processes")
    assert snapshot["category"] == "processes"
    assert snapshot["total_visible"] >= 1
    assert snapshot["observer"]["uid"] is not None
    assert snapshot["processes"][0]["pid"] is not None


def test_langgraph_does_not_reuse_system_evidence_for_next_chat_turn(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda category, **_kwargs: {
        "selectedModelId": "general", "modelName": "qwen3.5:4b",
    })
    thread_id = "jarvis-no-stale-system-evidence"
    graph = jarvis_graph
    graph.invoke({"request": "list running processes", "mode": "chat"},
                 config={"configurable": {"thread_id": thread_id}})
    state = graph.invoke({"request": "what is a closure", "mode": "chat"},
                         config={"configurable": {"thread_id": thread_id}})
    assert state["category"] == "general"
    assert state["evidence"] == {}
    clear_checkpoint(thread_id)


def test_process_list_answer_is_measured_and_reports_observer_context():
    answer = _measured_process_answer({
        "category": "processes", "total_visible": 2, "listed": 2, "inaccessible": 1,
        "observer": {"user": "ravi", "uid": 1000, "elevated": False},
        "processes": [{"pid": 1, "process": "systemd", "user": "root", "state": "sleeping",
                       "memory_bytes": 1024**2, "threads": 1}],
    })
    assert answer is not None
    assert "systemd" in answer and "ravi (UID 1000)" in answer
    assert "current user privileges" in answer and "live local `/proc`" in answer


def test_sdk_rejects_non_loopback_inference_endpoints():
    with pytest.raises(ValueError, match="loopback"):
        LocalMindClient("https://example.com/api")


def test_agents_catalog_exposes_implemented_graphs():
    result = client.get("/api/jarvis/agents")
    assert result.status_code == 200
    catalog = result.json()
    assert catalog["local_only"] is True
    assert any(graph["id"] == "jarvis_request_router" for graph in catalog["graphs"])
    assert any(graph["id"] == "reprolens" for graph in catalog["graphs"])
    assert all(agent["status"] == "active" for agent in catalog["agents"])


def test_storage_inspection_sorts_measured_directory_sizes(monkeypatch):
    def fake_run(argv, _timeout=5.0):
        if argv[0] == "du" and argv[-1] == "/home/ravi/.cache":
            return {"available": True, "exit_code": 0,
                    "output": "81G\t/home/ravi/.cache\n33G\t/home/ravi/.cache/nizho-build-tools\n"}
        return {"available": True, "exit_code": 0, "output": "ok"}

    monkeypatch.setattr(jarvis_system, "_run", fake_run)
    result = jarvis_system.inspect("storage")
    assert result["largest_items"][0]["path"] == "/home/ravi/.cache"
    assert result["largest_items"][0]["size"] == "81G"


def test_jarvis_storage_answer_reports_observed_paths_without_model():
    answer = _measured_storage_answer({
        "category": "storage",
        "largest_items": [
            {"path": "/home/ravi/.cache", "size": "81G", "scope": "/home/ravi/.cache"},
            {"path": "/", "size": "39G", "scope": "/"},
            {"path": "/home/ravi/.cache/nizho-build-tools", "size": "33G", "scope": "/home/ravi/.cache"},
            {"path": "/var", "size": "16G", "scope": "/"},
        ],
        "checks": [{"command": ["df", "-hT"], "output": "Filesystem Type Size Used Avail Use% Mounted on\n/dev/sda2 ext4 45G 40G 3.7G 92% /"}],
        "coverage_note": "Some protected directories could not be read.",
    })
    assert answer is not None
    assert "`/home/ravi/.cache` at 81G" in answer
    assert "| `/home/ravi/.cache/nizho-build-tools` | 33G |" in answer
    assert "| `/` | 39G |" not in answer
    assert "| `/` | 45G | 40G | 3.7G | 92% |" in answer


def test_jarvis_storage_chat_returns_measurements_without_generation(monkeypatch):
    session_id = "test-storage-answer-session"
    evidence = {
        "category": "storage",
        "largest_items": [
            {"path": "/home/ravi/.cache", "size": "81G", "scope": "/home/ravi/.cache"},
            {"path": "/home/ravi/.cache/nizho-build-tools", "size": "33G", "scope": "/home/ravi/.cache"},
        ],
        "checks": [],
        "coverage_note": "Some protected directories could not be read.",
    }
    monkeypatch.setattr(jarvis_graph, "invoke", lambda *_args, **_kwargs: {
        "model_id": "general", "category": "system", "evidence": evidence,
    })
    monkeypatch.setattr(runtime_manager, "chat", lambda *_args, **_kwargs: pytest.fail("storage answer must not invoke generation"))
    result = client.post("/api/jarvis/chat", json={"prompt": "largest disk folder", "session_id": session_id})
    assert result.status_code == 200
    assert result.json()["model"] == "system-observer (no LLM)"
    assert result.json()["presentation"]["kind"] == "disk_usage"
    assert "| # | Folder | Size | Scan scope |" in result.json()["response"]
    assert "| `/home/ravi/.cache` | 81G |" in result.json()["response"]
    client.delete(f"/api/jarvis/sessions/{session_id}")


def test_jarvis_storage_stream_includes_presentation_for_terminal_renderer(monkeypatch):
    session_id = "test-storage-stream-presentation"
    evidence = {
        "category": "storage",
        "largest_items": [{"path": "/home/ravi/.cache", "size": "81G", "scope": "/home"}],
        "checks": [],
        "coverage_note": "Readable paths only.",
    }
    monkeypatch.setattr(jarvis_graph, "invoke", lambda *_args, **_kwargs: {
        "model_id": "general", "category": "system", "evidence": evidence,
    })
    response = client.post("/api/jarvis/chat", json={
        "prompt": "largest disk folder", "session_id": session_id, "stream": True,
    })
    assert response.status_code == 200
    assert '"kind": "disk_usage"' in response.text
    assert "event: token" in response.text
    assert "event: done" in response.text
    client.delete(f"/api/jarvis/sessions/{session_id}")


def test_jarvis_stream_surfaces_local_model_failure_and_agent_state(monkeypatch):
    session_id = "test-visible-model-failure"
    monkeypatch.setattr(jarvis_graph, "invoke", lambda *_args, **_kwargs: {
        "model_id": "general", "model_name": "qwen3.5:4b", "category": "general",
    })

    def failed_stream(*_args, **_kwargs):
        yield '{"error":"Ollama returned model not found"}'

    monkeypatch.setattr(runtime_manager, "chat_stream", failed_stream)
    response = client.post("/api/jarvis/chat", json={
        "prompt": "explain this request", "session_id": session_id, "stream": True,
    })
    assert response.status_code == 200
    assert "event: agent" in response.text and '"status": "failed"' in response.text
    assert "local model generation failed" in response.text
    assert "qwen3.5:4b" in response.text and "model not found" in response.text
    assert "event: error" in response.text
    client.delete(f"/api/jarvis/sessions/{session_id}")


def test_jarvis_stats_count_completed_generations_once_across_forks(monkeypatch):
    source = "stats-test-session"
    path = f"/api/jarvis/sessions/{source}"
    model = "stats-fixture:4b"
    monkeypatch.setattr(jarvis_graph, "invoke", lambda *a, **k: {
        "model_id": "general", "model_name": model, "category": "general",
    })
    monkeypatch.setattr(runtime_manager, "chat", lambda *a, **k: {
        "model": model, "response": "Local reply", "promptTokens": 12, "completionTokens": 5,
    })
    monkeypatch.setattr(runtime_manager, "chat_stream", lambda *a, **k: iter((json.dumps({
        "model": model, "message": {"content": "Local reply"}, "done": True,
        "prompt_eval_count": 20, "eval_count": 7,
    }),)))

    def stats():
        rows = client.get("/api/jarvis/stats").json()["models"]
        return next((row for row in rows if row["model"] == model), None)

    payload = {"prompt": "A simple question", "session_id": source}
    assert client.post("/api/jarvis/chat", json=payload).status_code == 200
    assert "event: done" in client.post("/api/jarvis/chat", json={**payload, "stream": True}).text
    report = stats()
    assert report["turns"] == 2 and report["mean_ms"] >= 0
    assert report["prompt_tokens"] == 32 and report["completion_tokens"] == 12

    fork = client.post(f"{path}/fork", json={}).json()["session"]["id"]
    assert stats() == report
    client.delete(path)
    assert stats() is None
    client.delete(f"/api/jarvis/sessions/{fork}")


def test_jarvis_disk_usage_terminal_renderer_uses_scannable_table(capsys):
    jarvis_cli.render_disk_usage({
        "kind": "disk_usage",
        "headline": "Largest readable folder: `/home/ravi/.cache` at 81G.",
        "folders": [
            {"rank": 1, "path": "/home/ravi/.cache", "size": "81G", "filesystem": "cache"},
            {"rank": 2, "path": "/var", "size": "16G", "filesystem": "root"},
        ],
        "filesystems": [{"mount": "/", "total": "45G", "used": "40G", "available": "3.7G", "used_percent": "92%"}],
        "note": "Readable folders only.",
    })
    output = capsys.readouterr().out
    assert "JARVIS / DISK USAGE" in output
    assert "Folder" in output and "/home/ravi/.cache" in output
    assert "FILESYSTEM CAPACITY" in output and "92%" in output


def test_jarvis_interactive_editor_accepts_multiline_and_has_submit_binding():
    editor, bindings = jarvis_cli.create_input_editor()
    assert editor.multiline is True
    assert any(binding.keys == (Keys.Escape, Keys.ControlM) for binding in bindings.bindings)
    assert any(binding.keys == (Keys.ControlS,) for binding in bindings.bindings)
    assert any(binding.keys == (Keys.Escape, "E") for binding in bindings.bindings)
    assert jarvis_cli.normalize_multiline_input("line one\x1bEline two") == "line one\nline two"


def test_jarvis_chat_honors_script_generation_token_budget(monkeypatch):
    session_id = "test-script-token-budget"
    monkeypatch.setattr(jarvis_graph, "invoke", lambda *_args, **_kwargs: {
        "model_id": "general", "category": "coding", "evidence": None,
    })
    seen = {}

    def fake_chat(model, messages, max_tokens, temperature):
        seen["max_tokens"] = max_tokens
        return {"response": "#!/usr/bin/env bash\ntrue", "model": model,
                "promptTokens": 1, "completionTokens": 2}

    monkeypatch.setattr(runtime_manager, "chat", fake_chat)
    response = client.post("/api/jarvis/chat", json={
        "prompt": "write a shell script", "session_id": session_id,
        "mode": "code", "max_tokens": 4096,
    })
    assert response.status_code == 200
    assert seen["max_tokens"] == 4096
    client.delete(f"/api/jarvis/sessions/{session_id}")


def test_jarvis_monitor_script_uses_verified_template_and_never_overwrites(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jarvis_cli, "request_script", lambda _prompt: pytest.fail("monitor template must not invoke a model"))
    monkeypatch.setattr(jarvis_cli.sys, "stdin", io.StringIO(""))
    assert jarvis_cli.is_script_request("write a shell script to monitor CPU cores")
    assert jarvis_cli.create_script("write a shell script to monitor CPU cores") == 0
    target = tmp_path / "monitor-system.sh"
    template = (jarvis_cli.ROOT / "scripts/templates/monitor-system.sh").read_text()
    assert target.read_text() == template
    assert target.stat().st_mode & 0o777 == 0o700
    assert "bash -n passed" in capsys.readouterr().out
    assert jarvis_cli.create_script("write a shell script to monitor CPU cores") == 0
    assert (tmp_path / "monitor-system-2.sh").read_text() == template


def test_jarvis_script_request_extracts_fenced_code_with_surrounding_prose(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jarvis_cli, "request_script", lambda _prompt: (
        "Here is your script:\n```bash\n#!/usr/bin/env bash\n"
        "# No sudo, no package installation, no file deletion\necho ready\n```\n"
        "This script prints a readiness message."
    ))
    monkeypatch.setattr(jarvis_cli.sys, "stdin", io.StringIO(""))
    assert jarvis_cli.create_script("write a shell script named status.sh to print ready") == 0
    assert (tmp_path / "status.sh").read_text() == (
        "#!/usr/bin/env bash\n# No sudo, no package installation, no file deletion\necho ready\n"
    )


def test_jarvis_script_rejects_mutating_commands_before_creating_file(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jarvis_cli, "request_script", lambda _prompt: "#!/usr/bin/env bash\nsudo pacman -Syu\n")
    with pytest.raises(RuntimeError, match="system-changing"):
        jarvis_cli.create_script("write a shell script")
    assert not list(tmp_path.iterdir())


def test_settings_enforce_local_runtime_invariants():
    response = client.put(
        "/api/settings",
        json={
            "apiHost": "0.0.0.0",
            "inferenceEngine": "llama.cpp",
            "modelsDirectory": "/tmp/models",
            "maxConcurrency": 8,
            "idleUnloadTimeoutMins": 12,
        },
    )
    assert response.status_code == 200
    settings = response.json()
    assert settings["apiHost"] == "127.0.0.1"
    assert settings["inferenceEngine"] == "ollama"
    assert settings["modelsDirectory"] == "Ollama managed storage"
    assert settings["maxConcurrency"] == 1
    assert settings["loopbackOnly"] is True
    assert settings["idleUnloadTimeoutMins"] == 12


def test_langgraph_workflow_stops_for_human_approval(monkeypatch):
    monkeypatch.setattr(
        router_engine,
        "resolve_route",
        lambda *_args, **_kwargs: {
            "selectedModelId": "general",
            "modelName": "qwen3.5:4b",
            "reason": "test local profile",
        },
    )
    monkeypatch.setattr(
        reprolens_pipeline,
        "stage_4_route_and_diagnose",
        lambda error, _logs: {
            **error,
            "model_used": "test-local-model",
            "routing_reason": "test stub",
            "probable_cause": "The connection pool was exhausted.",
            "reproduction_steps": ["Exhaust the connection pool."],
            "inference_meta": {"totalTokens": 4, "promptTokens": 2, "completionTokens": 2},
        },
    )
    run = client.post(
        "/api/workflows/wf-reprolens-builtin/run",
        json={"inputPayload": "ConnectionTimeoutError: pool exhausted"},
    )
    assert run.status_code == 200
    data = run.json()
    assert data["status"] == "paused_approval"
    assert data["totalTokens"] == 4
    assert any(event["nodeId"] == "node-diagnostician" for event in data["events"])


def test_langgraph_model_failure_is_persisted_with_stage_model_and_safe_checkpoint(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda *_args, **_kwargs: {
        "selectedModelId": "general", "modelName": "qwen3.5:4b", "reason": "test local route",
    })

    def fail_generation(*_args, **_kwargs):
        raise RuntimeUnavailable("Ollama model load failed: qwen3.5:4b is unavailable")

    monkeypatch.setattr(runtime_manager, "generate", fail_generation)
    worker = WorkflowOrchestrator()
    run = worker.run_workflow("wf-reprolens-builtin", {
        "inputPayload": "token=sk-12345678901234567890\nRuntimeError: test failure",
    })
    assert run["status"] == "failed"
    assert run["finalOutput"]["stage"] == "Root Cause Agent"
    assert run["finalOutput"]["model"] == "qwen3.5:4b"
    assert "unavailable" in run["events"][-1]["message"]
    assert "sk-12345678901234567890" not in str(run["state_data"])

    recovered = WorkflowOrchestrator().get_run(run["id"])
    assert recovered is not None and recovered["state_data"] is not None
    assert recovered["state_data"]["raw_logs"] == ""
    with pytest.raises(ValueError, match="only paused workflows"):
        worker.resume_run(run["id"], approved=True)


def test_neural_reasoning_scale_resolution():
    from backend.runtime.reasoning import NeuralReasoningScale

    off = NeuralReasoningScale.resolve_scale("off")
    assert off.scale == 0.0
    assert off.effort == "off"
    assert off.think_enabled is False
    assert off.thinking_budget == 0

    high = NeuralReasoningScale.resolve_scale("high")
    assert high.scale == 1.0
    assert high.effort == "high"
    assert high.think_enabled is True
    assert high.thinking_budget == 2048
    assert high.temperature_override == 0.15

    adaptive = NeuralReasoningScale.resolve_scale(
        "neural_adaptive",
        prompt="Prove that the time complexity of binary search is O(log n) step by step with traceback analysis"
    )
    assert adaptive.scale >= 0.7
    assert adaptive.think_enabled is True
    assert adaptive.thinking_budget > 1000


def test_neural_reasoning_chain_of_thought_extraction():
    from backend.runtime.reasoning import extract_reasoning

    raw = "<think>First check the connection pool limit.\nNotice 50/50 is exhausted.</think>The root cause is pool exhaustion."
    clean, thought, tokens = extract_reasoning(raw)
    assert clean == "The root cause is pool exhaustion."
    assert "Notice 50/50 is exhausted." in thought
    assert tokens > 0

    native_msg = {"content": "Final result.", "thinking": "Internal GLM/Google reasoning trace."}
    clean_native, thought_native, _ = extract_reasoning("Final result.", native_msg)
    assert clean_native == "Final result."
    assert thought_native == "Internal GLM/Google reasoning trace."


def test_router_engine_recommends_reasoning_scale():
    reasoning_route = router_engine.resolve_route("reasoning")
    assert reasoning_route["recommendedReasoningScale"] == "high"

    code_route = router_engine.resolve_route("code")
    assert code_route["recommendedReasoningScale"] == "medium"

    fast_route = router_engine.resolve_route("quick_task")
    assert fast_route["recommendedReasoningScale"] == "off"


def test_chat_returns_neural_reasoning_metadata(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)

    def fake_request(method, path, **kwargs):
        assert kwargs["json"]["think"] is True
        return {
            "message": {
                "role": "assistant",
                "content": "<think>Analyzing graph topology.</think>Optimized execution plan.",
            },
            "prompt_eval_count": 10,
            "eval_count": 25,
            "eval_duration": 1_000_000_000,
            "done": True,
        }

    monkeypatch.setattr(runtime_manager, "_request", fake_request)
    result = runtime_manager.chat("general", [{"role": "user", "content": "analyze"}], reasoning_scale=0.8)
    assert result["response"] == "Optimized execution plan."
    assert result["thought"] == "Analyzing graph topology."
    assert result["reasoningScale"]["scale"] == 0.8
    assert result["reasoningScale"]["effort"] == "high"


def test_openai_endpoint_surfaces_reasoning_content(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(
        runtime_manager,
        "_request",
        lambda *_args, **_kwargs: {
            "message": {"role": "assistant", "content": "<think>Step 1.</think>Step 2."},
            "prompt_eval_count": 5,
            "eval_count": 10,
            "eval_duration": 500_000_000,
            "done": True,
        },
    )
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "general",
            "messages": [{"role": "user", "content": "solve"}],
            "reasoning_effort": "high",
        },
    )
    assert response.status_code == 200
    choice = response.json()["choices"][0]["message"]
    assert choice["content"] == "Step 2."
    assert choice["reasoning_content"] == "Step 1."


def test_jarvis_graph_multi_area_system_collection(monkeypatch):
    from backend.jarvis import tools as jarvis_tools

    collected: list[str] = []

    def fake_invoke(tool_id, arguments, **_kwargs):
        assert tool_id == "system.inspect"
        cat = arguments["category"]
        collected.append(cat)
        return {"status": "completed", "result": {"category": cat, "checks": []}}

    monkeypatch.setattr(jarvis_tools, "invoke", fake_invoke)
    thread_id = "test-multi-area-services-logs"
    clear_checkpoint(thread_id)
    state = jarvis_graph.invoke(
        {"request": "Why is my systemd service failing?", "mode": "chat"},
        config={"configurable": {"thread_id": thread_id}},
    )
    assert state["category"] == "system"
    assert state["system_area"] == "services"
    assert state["system_areas"] == ["services", "logs"]
    assert collected == ["services", "logs"]
    assert "logs" in state["evidence"]["related_observations"]
    assert state["context_plan"]["has_evidence"] is True


def test_jarvis_system_health_and_service_status_validation(monkeypatch):
    from backend.jarvis import tools as jarvis_tools

    monkeypatch.setattr(
        jarvis_system,
        "_run",
        lambda argv, timeout=5.0: {"available": True, "exit_code": 0, "output": " ".join(argv)},
    )
    health_data = jarvis_system.inspect("health")
    assert "os_release" in health_data["host"]
    assert "uptime_seconds" in health_data["host"]
    assert "physical_cores" in health_data["cpu"]

    hw_data = jarvis_system.inspect("hardware")
    assert hw_data["category"] == "hardware"
    assert any(c["command"][0] == "lscpu" for c in hw_data["checks"])

    res = jarvis_tools.invoke("service.status", {"unit": "ollama.service"}, agent_id="system_observer")
    assert res["status"] == "completed"
    assert res["result"]["unit"] == "ollama.service"

    with pytest.raises(ValueError):
        jarvis_tools.invoke("service.status", {"unit": "bad;rm -rf /"}, agent_id="system_observer")


def test_orchestrator_retries_transient_diagnosis_failure_and_retry_run(monkeypatch):
    from backend.orchestrator.engine import orchestrator
    from backend.runtime.manager import RuntimeUnavailable
    from backend.workflows.reprolens import reprolens_pipeline

    attempts = {"count": 0}

    def flaky_diagnose(_error_info, _sanitized_logs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeUnavailable("temporary Ollama socket reset")
        return {
            "model_used": "qwen3.5:4b",
            "routing_reason": "reasoning",
            "root_cause": "Pool exhausted",
            "reproduction_steps": ["Send 50 concurrent requests"],
            "inference_meta": {"totalTokens": 30, "promptTokens": 10, "completionTokens": 20},
        }

    monkeypatch.setattr(reprolens_pipeline, "stage_4_route_and_diagnose", flaky_diagnose)
    run = orchestrator.run_workflow("reprolens", {"rawLogs": "Traceback:\nValueError: boom"})
    assert run["status"] == "paused_approval"
    assert attempts["count"] == 2
    assert any(ev.get("eventType") == "retry" for ev in run["events"])

    # Also verify retry_run rejects non-failed runs and retries failed ones
    with pytest.raises(ValueError):
        orchestrator.retry_run(run["id"])

    monkeypatch.setattr(
        reprolens_pipeline,
        "stage_4_route_and_diagnose",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("bad prompt")),
    )
    failed_run = orchestrator.run_workflow("reprolens", {"rawLogs": "Traceback:\nValueError: boom"})
    assert failed_run["status"] == "failed"

    monkeypatch.setattr(reprolens_pipeline, "stage_4_route_and_diagnose", flaky_diagnose)
    attempts["count"] = 1  # succeed immediately on retry_run
    retried = orchestrator.retry_run(failed_run["id"])
    assert retried["status"] == "paused_approval"


def test_jarvis_tui_transcript_cursor_stays_within_rendered_line_bounds():
    import sys
    from pathlib import Path

    from prompt_toolkit.formatted_text.utils import split_lines

    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import jarvis_cli
    from jarvis_tui import JarvisTUI

    tui = JarvisTUI(jarvis_cli)
    assert tui.mouse_support is True
    tui.messages = [
        {"role": "user", "text": "check system"},
        {"role": "assistant", "text": "Line 1\nLine 2\nLine 3"},
    ]
    tui._transcript_cursor_line = 999_999
    fragments = tui._transcript()
    lines = list(split_lines(fragments))
    cursor = tui._transcript_cursor()
    assert 0 <= cursor.y < len(lines)

    # Simulate clearing transcript (/new) while cursor line was previously large
    tui.messages.clear()
    fragments_empty = tui._transcript()
    lines_empty = list(split_lines(fragments_empty))
    cursor_empty = tui._transcript_cursor()
    assert 0 <= cursor_empty.y < len(lines_empty)

    # Verify scroll_transcript clamps vertical_scroll and _transcript_cursor_line safely
    class FakeInfo:
        content_height = 50
        window_height = 20
        vertical_scroll = 30
        cursor_position = type("Pt", (), {"y": 49})()

    tui.transcript.render_info = FakeInfo()
    tui._rendered_line_count = 49
    tui._scroll_transcript(-6)
    assert tui.transcript.vertical_scroll == 24
    assert tui._follow_transcript is False
    assert 24 <= tui._transcript_cursor_line <= 43


def test_jarvis_graph_backend_ram_question_collects_processes(monkeypatch):
    from backend.jarvis import tools as jarvis_tools

    collected: list[str] = []

    def fake_invoke(tool_id, arguments, **_kwargs):
        cat = arguments["category"]
        collected.append(cat)
        return {"status": "completed", "result": {"category": cat, "processes": []}}

    monkeypatch.setattr(jarvis_tools, "invoke", fake_invoke)
    thread_id = "test-backend-ram-question"
    clear_checkpoint(thread_id)
    state = jarvis_graph.invoke(
        {"request": "you mean your backend server is consuming more ram?", "mode": "chat"},
        config={"configurable": {"thread_id": thread_id}},
    )
    assert state["category"] == "system"
    assert state["system_area"] == "processes"
    assert "processes" in collected


def test_non_thinking_model_omits_think_parameter(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    seen_bodies: list[dict] = []

    def fake_request(_method, _path, **kwargs):
        seen_bodies.append(kwargs["json"])
        return {
            "message": {"role": "assistant", "content": "Project overview."},
            "prompt_eval_count": 5,
            "eval_count": 5,
            "eval_duration": 200_000_000,
            "done": True,
        }

    monkeypatch.setattr(runtime_manager, "_request", fake_request)
    runtime_manager.chat("coding", [{"role": "user", "content": "explain project"}], reasoning_scale="medium")
    assert "think" not in seen_bodies[-1]

    runtime_manager.chat("general", [{"role": "user", "content": "explain project"}], reasoning_scale="medium")
    assert seen_bodies[-1].get("think") is True


def test_coding_agent_executes_text_json_tool_call_fallback(monkeypatch, tmp_path):
    from backend.jarvis import agent as jarvis_agent

    (tmp_path / "README.md").write_text("# Keynix\nLocal key manager.\n", encoding="utf-8")
    calls = {"n": 0}

    def fake_chat_stream(_model_id, _messages, _max_tokens, _temp, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            yield json.dumps({
                "message": {
                    "role": "assistant",
                    "content": '```json\n{"name": "filesystem.list", "arguments": {"path": "."}}\n```',
                },
                "done": True,
            })
        else:
            yield json.dumps({
                "message": {"role": "assistant", "content": "Keynix is a local key manager."},
                "done": True,
            })

    monkeypatch.setattr(runtime_manager, "chat_stream", fake_chat_stream)
    events = list(jarvis_agent.stream_coding_turn(
        "coding", [{"role": "user", "content": "overview of project"}], 512, str(tmp_path)
    ))
    assert any(ev["event"] == "tool" and ev["name"] == "filesystem.list" and ev["status"] == "completed" for ev in events)
    tokens = "".join(ev["text"] for ev in events if ev["event"] == "token")
    assert "Keynix is a local key manager." in tokens
    assert '"filesystem.list"' not in tokens



def _stream_lines(*events):
    return [json.dumps(e) for e in events]


def test_chat_stream_recovers_when_thinking_exhausts_budget(monkeypatch):
    """Regression: qwen3.5 spent num_predict on thinking and returned no content."""
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    bodies: list[dict] = []

    def fake_stream(body):
        bodies.append(body)
        if body.get("think"):
            yield from _stream_lines(
                {"message": {"role": "assistant", "thinking": "Hyprland uses dwindle. "}, "done": False},
                {"message": {"role": "assistant", "thinking": "Waybar exists."}, "done": False},
                {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "length"},
            )
        else:
            yield from _stream_lines(
                {"message": {"role": "assistant", "content": "Here is the plan."}, "done": False},
                {"message": {"role": "assistant", "content": ""}, "done": True},
            )

    monkeypatch.setattr(runtime_manager, "_stream_body", fake_stream)
    events = [json.loads(line) for line in runtime_manager.chat_stream(
        "general", [{"role": "system", "content": "sys"}, {"role": "user", "content": "plan my desktop"}],
        384, reasoning_scale="medium",
    )]
    content = "".join(e.get("message", {}).get("content", "") for e in events)
    assert content == "Here is the plan."
    assert any(e.get("localmind", {}).get("event") == "reasoning_cutoff" for e in events)
    assert len(bodies) == 2 and bodies[1]["think"] is False
    # Draft reasoning is carried into the answer pass on the last user turn only,
    # leaving the system prompt prefix untouched for KV-cache reuse.
    assert bodies[1]["messages"][0]["content"] == "sys"
    assert "Waybar exists." in bodies[1]["messages"][-1]["content"]


def test_chat_stream_enforces_thinking_budget_mid_stream(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    calls = {"thinking_yielded": 0}

    def fake_stream(body):
        if body.get("think"):
            for _ in range(10_000):
                calls["thinking_yielded"] += 1
                yield json.dumps({"message": {"thinking": "x"}, "done": False})
        else:
            yield json.dumps({"message": {"content": "answer"}, "done": True})

    monkeypatch.setattr(runtime_manager, "_stream_body", fake_stream)
    events = [json.loads(line) for line in runtime_manager.chat_stream(
        "general", [{"role": "user", "content": "hi"}], 384, reasoning_scale="low",
    )]
    from backend.runtime.reasoning import NeuralReasoningScale
    budget = NeuralReasoningScale.resolve_scale("low").thinking_budget
    assert calls["thinking_yielded"] == budget
    assert events[-1]["message"]["content"] == "answer"


def test_chat_non_stream_retries_without_thinking_on_empty_answer(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    bodies: list[dict] = []

    def fake_request(_method, _path, **kwargs):
        bodies.append(kwargs["json"])
        if kwargs["json"].get("think"):
            return {"message": {"role": "assistant", "content": "", "thinking": "long deliberation"},
                    "prompt_eval_count": 10, "eval_count": 900, "eval_duration": 1_000_000_000, "done": True}
        return {"message": {"role": "assistant", "content": "Direct answer."},
                "prompt_eval_count": 12, "eval_count": 20, "eval_duration": 500_000_000, "done": True}

    monkeypatch.setattr(runtime_manager, "_request", fake_request)
    result = runtime_manager.chat("general", [{"role": "user", "content": "plan"}], reasoning_scale="medium")
    assert result["response"] == "Direct answer."
    assert result["thought"] == "long deliberation"
    assert bodies[-1]["think"] is False


def test_fit_messages_keeps_system_and_latest_turn_within_context():
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "y" * 4000} for i in range(12)]
    messages = [{"role": "system", "content": "SYSTEM " + "e" * 60_000}, *history,
                {"role": "user", "content": "latest question"}]
    fitted, report = ModelRuntimeManager.fit_messages(messages, 8192, 1024)
    assert fitted[0]["role"] == "system" and fitted[0]["content"].startswith("SYSTEM")
    assert fitted[-1]["content"] == "latest question"
    assert report["droppedTurns"] == 12 and "system" in report["trimmed"]
    assert sum(ModelRuntimeManager._estimate_tokens(m["content"]) for m in fitted) <= report["budgetTokens"]


def test_context_length_is_fixed_across_reasoning_scales(monkeypatch):
    """Changing num_ctx per request forces Ollama to reload the model."""
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    seen: list[int] = []

    def fake_request(_method, _path, **kwargs):
        seen.append(kwargs["json"]["options"]["num_ctx"])
        return {"message": {"content": "ok"}, "done": True}

    monkeypatch.setattr(runtime_manager, "_request", fake_request)
    for scale in ("off", "low", "high"):
        runtime_manager.chat("general", [{"role": "user", "content": "x"}], reasoning_scale=scale)
    assert len(set(seen)) == 1


def test_desktop_questions_route_to_live_desktop_evidence():
    state = _classify({
        "request": "bro check and plan the sway desktop customizations that can be done using this current hyprland",
        "mode": "chat",
    })
    assert state["category"] == "system"
    assert state["system_areas"][0] == "desktop"
    assert router_engine.resolve_route("general")["recommendedReasoningScale"] == "auto"


def test_adaptive_reasoning_scores_user_request_not_system_evidence(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    seen: list[dict] = []

    def fake_request(_method, _path, **kwargs):
        seen.append(kwargs["json"])
        return {"message": {"content": "ok"}, "done": True}

    monkeypatch.setattr(runtime_manager, "_request", fake_request)
    evidence = "def x(): -> => ``` analyze root cause architecture " * 200
    result = runtime_manager.chat(
        "general",
        [{"role": "system", "content": evidence}, {"role": "user", "content": "plan my waybar theme"}],
        reasoning_scale="auto",
    )
    assert result["reasoningScale"]["effort"] == "low"


def test_short_factual_prompts_skip_thinking():
    from backend.runtime.reasoning import NeuralReasoningScale

    quick = NeuralReasoningScale.resolve_scale("auto", prompt="what is a closure in javascript")
    assert quick.think_enabled is False
    planning = NeuralReasoningScale.resolve_scale("auto", prompt="plan my hyprland waybar customizations")
    assert planning.think_enabled is True


def test_workspace_tools_are_bounded_and_read_only(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("password=secret123\nCode notes")
    (project / ".env").write_text("PRIVATE")
    (tmp_path / "outside.txt").write_text("outside")
    (project / "linked").symlink_to(tmp_path, target_is_directory=True)
    os.mkfifo(project / "pipe")
    context = {"workspace_path": str(project)}

    result = jarvis_tools.invoke("filesystem.read", {"path": "README.md"}, context=context)
    assert result["result"]["content"] == "password=[REDACTED_SECRET]\nCode notes"
    for path in ("../outside.txt", "linked/outside.txt", ".env", str(tmp_path / "outside.txt"), "pipe"):
        with pytest.raises((OSError, ValueError)):
            jarvis_tools.invoke("filesystem.read", {"path": path}, context=context)
    with pytest.raises(KeyError):
        jarvis_tools.invoke("filesystem.write", {"path": "README.md", "content": "replace"}, approved=True)
    assert (project / "README.md").read_text().startswith("password=secret123")
    assert client.post("/api/jarvis/tools/filesystem.read/invoke",
                       json={"arguments": {"path": str(project / "README.md")}}).status_code == 403


def test_context_fitting_keeps_latest_request_and_complete_tool_batch():
    rounds = [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read", "arguments": {"path": name}}}]}
        for name in ("older.md", "latest.md")
    ]
    messages = [
        {"role": "system", "content": "Follow the user."},
        {"role": "user", "content": "Earlier question"}, {"role": "assistant", "content": "Old " * 3000},
        {"role": "user", "content": "Current request"},
        rounds[0], {"role": "tool", "content": "Earlier result " * 1500},
        rounds[1], {"role": "tool", "content": "Current result"},
    ]
    fitted, report = ModelRuntimeManager.fit_messages(messages, 8192, 1024)
    assert fitted == [messages[0], *messages[3:4], *messages[-2:]]
    assert report["estimatedTokens"] <= report["budgetTokens"]


def test_nizho_calculator_uses_target_context_and_primary_model(monkeypatch):
    monkeypatch.setattr(runtime_manager, "_tags", _tags)
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})
    monkeypatch.setattr(jarvis_system, "_os_release", lambda: {"id": "arch", "pretty_name": "Arch Linux"})
    monkeypatch.setattr(jarvis_system.shutil, "which", lambda name: "/usr/bin/qml6" if name == "qml6" else None)
    prompt = "bro create a GUI calculator for Nizho OS"
    assert jarvis_cli.is_software_build_request(prompt)
    assert not jarvis_cli.is_software_build_request("How can I build a GUI calculator?")
    assert not jarvis_cli.is_system_action_request("update packages on Nizho")
    route = _classify({"request": prompt, "structured_output": True})
    assert route["category"] == "coding" and route["model_id"] == "general"
    context = jarvis_system.platform_context(prompt)
    assert all(term in context for term in ("Observed host: Arch Linux", "Fedora bootc", "KDE Plasma", "qml6", "Qt Quick"))


def test_nizho_update_inspection_uses_fresh_snapshot_without_commands(monkeypatch, tmp_path):
    snapshot = tmp_path / "bootc-status.json"
    monkeypatch.setattr(jarvis_system, "_os_release", lambda: {"id": "nizho"})
    monkeypatch.setattr(jarvis_system, "_NIZHO_STATUS_FILE", snapshot)

    def unexpected_command(*_args, **_kwargs):
        pytest.fail("Nizho update inspection must read the published file as the current user")

    monkeypatch.setattr(jarvis_system, "_run", unexpected_command)
    assert jarvis_system.inspect("updates")["available"] is False
    snapshot.write_text(json.dumps({
        "apiVersion": "org.containers.bootc/v1", "kind": "BootcHost",
        "status": {"booted": {"pinned": False, "incompatible": False, "image": {"version": "1.0"}}},
    }))
    assert jarvis_system.inspect("updates")["deployments"]["booted"]["version"] == "1.0"
    os.utime(snapshot, (0, 0))
    assert "stale" in jarvis_system.inspect("updates")["error"]
    response = client.post("/api/jarvis/chat", json={"prompt": "Check Nizho updates", "mode": "system"})
    assert response.status_code == 200
    assert "update status is unavailable" in response.json()["response"]
    assert response.json()["usage"] == {"prompt_tokens": 0, "completion_tokens": 0}


def test_memory_context_does_not_include_other_conversations(monkeypatch):
    monkeypatch.setattr(jarvis_memory, "read", lambda: (
        "# JARVIS Memory\n\n## Work context\n\nOld workspace\n\n## User notes\n"
        "- Prefer local tools.\n\n## Recent conversations\nOther session message.\n"
    ))
    assert jarvis_memory.context() == "- Prefer local tools."


def test_indexed_context_prefers_named_file_in_selected_workspace():
    scope = workspace_id("/tmp/selected")
    store_chunks(scope, [
        {"path": "main.py", "text": "Calls parse_job to load a timer.", "embedding": [1]},
        {"path": "timers.py", "text": "def parse_job(unit): return unit", "embedding": [1]},
    ], replace_existing=True)
    store_chunks(workspace_id("/tmp/another"), [
        {"path": "timers.py", "text": "Private second workspace.", "embedding": [1]},
    ], replace_existing=True)
    found = match_text(scope, "Where does timers.py define parse_job?")
    assert found[0]["path"] == "timers.py"
    assert all("Private second workspace" not in item["text"] for item in found)


def test_calculator_build_rejects_an_unsafe_draft_before_creating_files(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jarvis_cli, "request", lambda *_args, **_kwargs: {
        "response": json.dumps({"files": [
            {"path": "Calculator.qml", "content": "function run(text) { return eval(text) }"},
        ]}),
    })
    with pytest.raises(RuntimeError, match="evaluates input as code"):
        jarvis_cli.create_project("Build a scientific GUI calculator for Nizho")
    assert not list(tmp_path.iterdir())


def test_standard_nizho_calculator_uses_verified_template_and_fresh_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    existing = tmp_path / "gui-calculator"
    existing.mkdir()
    (existing / "Main.qml").write_text("Existing project")

    def unexpected_request(*_args, **_kwargs):
        pytest.fail("Standard calculator should not spend model tokens")

    monkeypatch.setattr(jarvis_cli, "request", unexpected_request)
    artifact = jarvis_cli.create_project(
        "Bro create a GUI calculator for Nizho OS with keyboard input and divide-by-zero handling"
    )
    assert artifact["files"] == ["Main.qml", "README.md"]
    assert (existing / "Main.qml").read_text() == "Existing project"
    assert (tmp_path / "gui-calculator-2" / "Main.qml").is_file()
    assert not jarvis_cli.uses_standard_calculator("Create a GUI calculator for Nizho with history")


def test_legacy_migration_leaves_source_and_existing_destination_intact(monkeypatch, tmp_path):
    legacy, active = tmp_path / "legacy.db", tmp_path / "runtime" / "active.db"
    with closing(sqlite3.connect(legacy)) as conn:
        conn.execute("CREATE TABLE jarvis_messages (content TEXT)")
        conn.execute("INSERT INTO jarvis_messages VALUES ('saved conversation')")
        conn.commit()
    original = legacy.read_bytes()
    monkeypatch.setattr(database, "_explicit_db", None)
    monkeypatch.setattr(database, "_legacy_db", legacy)
    monkeypatch.setattr(database, "DB_PATH", str(active))
    database._migrate_legacy_db()
    with closing(sqlite3.connect(active)) as conn:
        assert conn.execute("SELECT content FROM jarvis_messages").fetchone() == ("saved conversation",)
        conn.execute("INSERT INTO jarvis_messages VALUES ('new conversation')")
        conn.commit()
    updated = active.read_bytes()
    database._migrate_legacy_db()
    assert legacy.read_bytes() == original and active.read_bytes() == updated
