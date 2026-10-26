import pytest
import os
import json
from fastapi.testclient import TestClient

from backend.database import init_db
from backend.main import app, seed_initial_data
from backend.security.trust import trust_layer
from backend.scheduler.scheduler import scheduler
from backend.router.engine import router_engine
from backend.runtime.manager import runtime_manager
from backend.orchestrator.engine import orchestrator
from backend.workflows.reprolens import reprolens_pipeline

init_db()
seed_initial_data()

client = TestClient(app)

def test_health_endpoint():
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["loopback_only"] is True

def test_runtime_resources():
    res = client.get("/api/runtime/resources")
    assert res.status_code == 200
    data = res.json()
    assert "memoryUsedMb" in data
    assert "cpuUsagePercent" in data
    assert data["backendEngine"] == "llama.cpp"

def test_model_registration_and_lifecycle():
    # 1. Register a test model
    payload = {
        "id": "test-model-q4",
        "name": "TestModel-7B-Q4.gguf",
        "path": "C:\\localmind\\models\\TestModel-7B-Q4.gguf",
        "format": "GGUF",
        "quantization": "Q4_K_M",
        "parameterSize": "7B",
        "roleAlias": "general"
    }
    res = client.post("/api/models", json=payload)
    assert res.status_code == 200
    model = res.json()
    assert model["name"] == "TestModel-7B-Q4.gguf"
    assert model["status"] == "unloaded"

    # 2. Load model
    load_res = client.post("/api/models/test-model-q4/load")
    assert load_res.status_code == 200
    loaded = load_res.json()
    assert loaded["status"] == "loaded"
    assert loaded["memoryUsageMb"] > 0

    # 3. Unload model
    unload_res = client.post("/api/models/test-model-q4/unload")
    assert unload_res.status_code == 200
    unloaded = unload_res.json()
    assert unloaded["status"] == "unloaded"
    assert unloaded["memoryUsageMb"] == 0

def test_intelligent_model_router():
    # Classification routing
    res_fast = client.post("/api/router/resolve", json={"taskCategory": "classification"})
    assert res_fast.status_code == 200
    fast_data = res_fast.json()
    assert "selectedModelId" in fast_data
    assert "classifier" in fast_data["reason"].lower()

    # Code analysis routing
    res_code = client.post("/api/router/resolve", json={"taskCategory": "code"})
    assert res_code.status_code == 200
    code_data = res_code.json()
    assert "code" in code_data["reason"].lower()

def test_secret_redaction_trust_layer():
    raw_sample = "Auth failed: Bearer eyJhGciOi1234567890.xyz password='supersecretpass' from 192.168.1.42"
    sanitized, count = trust_layer.redact_secrets(raw_sample)
    assert count >= 3
    assert "supersecretpass" not in sanitized
    assert "192.168.1.42" not in sanitized
    assert "[REDACTED_SECRET]" in sanitized or "[REDACTED_PRIVATE_IP]" in sanitized

def test_security_tool_permission_gate():
    allowed, err = trust_layer.check_tool_permission("exec_shell", {})
    assert allowed is False
    assert "disallowed" in err.lower()

    allowed_write, _ = trust_layer.check_tool_permission("write_file", {})
    assert allowed_write is True

def test_reprolens_workflow_execution_and_human_approval():
    # 1. Run workflow
    test_log = (
        "2026-10-11 18:22:04 [ERROR] worker-3 auth failed token=eyJhGciOi... IP=192.168.1.104\n"
        "Traceback (most recent call last):\n"
        "  File \"server.py\", line 142, in process_batch\n"
        "    conn = pool.get_connection(timeout=3.0)\n"
        "  File \"db_pool.py\", line 88, in get_connection\n"
        "    raise ConnectionTimeoutError(\"Database pool exhausted: 50/50 connections active\")\n"
        "ConnectionTimeoutError: Database pool exhausted"
    )
    res = client.post("/api/workflows/wf-reprolens-builtin/run", json={"inputPayload": test_log})
    assert res.status_code == 200
    run_data = res.json()
    run_id = run_data["id"]
    assert run_data["status"] == "paused_approval"
    assert run_data["approvalState"] is not None
    assert "events" in run_data
    assert len(run_data["events"]) >= 4

    # 2. Resume run with approval
    resume_res = client.post(f"/api/runs/{run_id}/resume", json={"approved": True, "feedback": "Verified by tester"})
    assert resume_res.status_code == 200
    completed_run = resume_res.json()
    assert completed_run["status"] == "completed"
    assert completed_run["finalOutput"] is not None
    assert "ConnectionTimeoutError" in completed_run["finalOutput"]["title"]
    assert "Probable Cause" in completed_run["finalOutput"]["markdown"]

def test_openai_chat_completions():
    res = client.post(
        "/v1/chat/completions",
        json={
            "model": "Meta-Llama-3.1-8B-Instruct",
            "messages": [{"role": "user", "content": "Explain connection starvation"}],
            "temperature": 0.2
        }
    )
    assert res.status_code == 200
    data = res.json()
    assert data["object"] == "chat.completion"
    assert len(data["choices"]) > 0
    assert "usage" in data
    assert data["usage"]["total_tokens"] > 0
