import os
import json
import time
from typing import Dict, Any, List, Optional
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.database import init_db, get_db_connection, log_audit_event
from backend.runtime.manager import runtime_manager
from backend.router.engine import router_engine
from backend.scheduler.scheduler import scheduler
from backend.orchestrator.engine import orchestrator
from backend.security.trust import trust_layer

app = FastAPI(
    title="LocalMind Local AI Runtime",
    description="Offline AI Runtime, Intelligent Model Router & Multi-Agent Orchestrator",
    version="1.0.0",
)

# Strict loopback CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "tauri://localhost"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Seed initial models and workflows if database is empty
def seed_initial_data():
    conn = get_db_connection()
    count = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
    if count == 0:
        initial_models = [
            ("m-llama3-8b", "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf", "GGUF", "Q4_K_M", "8.0B", "4.92 GB", 8192, "C:\\localmind\\models\\Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf", "loaded", "llama.cpp", "general", 5240, 42.6, "High-capability general reasoning model."),
            ("m-qwen-coder-7b", "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf", "GGUF", "Q4_K_M", "7.6B", "4.68 GB", 32768, "C:\\localmind\\models\\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf", "unloaded", "llama.cpp", "code-analysis", 0, 45.1, "Specialized code analysis and stack trace parser."),
            ("m-phi35-mini", "Phi-3.5-mini-instruct-Q4_K_M.gguf", "GGUF", "Q4_K_M", "3.8B", "2.39 GB", 4096, "C:\\localmind\\models\\Phi-3.5-mini-instruct-Q4_K_M.gguf", "loaded", "llama.cpp", "fast-classifier", 2650, 78.4, "Ultra-low latency model for log filtering and regex routing."),
            ("m-deepseek-r1-14b", "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf", "GGUF", "Q4_K_M", "14.7B", "9.12 GB", 16384, "C:\\localmind\\models\\DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf", "unloaded", "llama.cpp", "reasoning", 0, 28.2, "Deep chain-of-thought synthesizer for complex crash diagnostics."),
            ("m-bge-large", "bge-large-en-v1.5-f16.gguf", "GGUF", "F16", "335M", "1.34 GB", 512, "C:\\localmind\\models\\bge-large-en-v1.5-f16.gguf", "loaded", "llama.cpp", "embedder", 1420, 110.0, "Dense vector embeddings for local project search."),
        ]
        now = time.time()
        for m in initial_models:
            conn.execute(
                """INSERT INTO models (id, name, format, quantization, parameter_size, file_size, context_length, path, status, backend, role_alias, memory_usage_mb, measured_latency_tps, description, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*m, now)
            )

    wf_count = conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
    if wf_count == 0:
        conn.execute(
            """INSERT INTO workflows (id, name, description, version, is_builtin, workflow_json, created_at, updated_at, last_run_status)
               VALUES (?, ?, ?, ?, 1, ?, ?, ?, 'idle')""",
            (
                "wf-reprolens-builtin",
                "ReproLens — Local Log-to-Bug-Report",
                "Converts raw Linux and application crash logs into privacy-preserving, reproducible bug reports with evidence trails.",
                "1.0.0",
                json.dumps({}),
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
        )
    conn.commit()
    conn.close()

# Initialize immediately on import
init_db()
seed_initial_data()

# ----------------- Runtime & Health -----------------

@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "service": "LocalMind Runtime",
        "version": "1.0.0",
        "loopback_only": True,
    }

@app.get("/api/runtime/status")
@app.get("/api/runtime/resources")
def get_runtime_resources():
    metrics = scheduler.get_hardware_metrics()
    models = runtime_manager.list_models()
    loaded_count = len([m for m in models if m["status"] == "loaded"])
    return {
        "status": "online",
        "host": "127.0.0.1",
        "port": 8420,
        "memoryUsedMb": metrics["memory_used_mb"],
        "memoryTotalMb": metrics["memory_total_mb"],
        "cpuUsagePercent": metrics["cpu_percent"],
        "activeJobs": metrics["active_jobs"],
        "loadedModelsCount": loaded_count,
        "backendEngine": "llama.cpp",
        "loopbackEnforced": True,
        "uptimeSeconds": 3600,
    }

# ----------------- Models API -----------------

@app.get("/api/models")
def get_models():
    return runtime_manager.list_models()

@app.post("/api/models")
def register_model(body: Dict[str, Any]):
    return runtime_manager.register_model(body)

@app.get("/api/models/{model_id}")
def get_model(model_id: str):
    m = runtime_manager.get_model(model_id)
    if not m:
        raise HTTPException(status_code=404, detail="Model not found")
    return m

@app.post("/api/models/{model_id}/load")
def load_model(model_id: str):
    try:
        return runtime_manager.load_model(model_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/models/{model_id}/unload")
def unload_model(model_id: str):
    return runtime_manager.unload_model(model_id)

class ChatRequest(BaseModel):
    prompt: str
    maxTokens: Optional[int] = 512
    temperature: Optional[float] = 0.2

@app.post("/api/models/{model_id}/chat")
def chat_model(model_id: str, req: ChatRequest):
    return runtime_manager.generate(model_id, req.prompt, req.maxTokens, req.temperature)

# ----------------- Router API -----------------

class ResolveRequest(BaseModel):
    taskCategory: str
    latencyPriority: Optional[str] = None
    allowFallback: Optional[bool] = True

@app.post("/api/router/resolve")
def resolve_route(req: ResolveRequest):
    return router_engine.resolve_route(req.taskCategory, req.latencyPriority, req.allowFallback)

# ----------------- Workflows API -----------------

@app.get("/api/workflows")
def list_workflows():
    conn = get_db_connection()
    rows = conn.execute("SELECT * FROM workflows ORDER BY created_at DESC").fetchall()
    wfs = []
    for r in rows:
        wfs.append({
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "version": r["version"],
            "isBuiltin": bool(r["is_builtin"]),
            "nodes": [],
            "edges": [],
            "createdAt": r["created_at"],
            "updatedAt": r["updated_at"],
            "lastRunStatus": r["last_run_status"],
            "lastRunAt": r["last_run_at"],
        })
    conn.close()
    return wfs

@app.post("/api/workflows")
def save_workflow(body: Dict[str, Any]):
    wf_id = body.get("id") or f"wf-{int(time.time()*1000)}"
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = get_db_connection()
    conn.execute(
        """INSERT OR REPLACE INTO workflows (id, name, description, version, is_builtin, workflow_json, created_at, updated_at, last_run_status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            wf_id,
            body.get("name", "Untitled Workflow"),
            body.get("description", ""),
            body.get("version", "1.0.0"),
            1 if body.get("isBuiltin") else 0,
            json.dumps(body),
            body.get("createdAt", now),
            now,
            body.get("lastRunStatus", "idle"),
        )
    )
    conn.commit()
    conn.close()
    return body

@app.delete("/api/workflows/{workflow_id}")
def delete_workflow(workflow_id: str):
    conn = get_db_connection()
    row = conn.execute("SELECT is_builtin FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Workflow not found")
    if row["is_builtin"]:
        conn.close()
        raise HTTPException(status_code=400, detail="Cannot delete built-in reference workflow")
    conn.execute("DELETE FROM workflows WHERE id = ?", (workflow_id,))
    conn.commit()
    conn.close()
    return {"success": True}

@app.post("/api/workflows/{workflow_id}/run")
def run_workflow(workflow_id: str, body: Optional[Dict[str, Any]] = None):
    return orchestrator.run_workflow(workflow_id, body or {})

# ----------------- Execution Runs API -----------------

@app.get("/api/runs")
def list_runs():
    return orchestrator.list_runs()

@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    r = orchestrator.get_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    return r

class ResumeRequest(BaseModel):
    approved: bool
    feedback: Optional[str] = None

@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str, req: ResumeRequest):
    return orchestrator.resume_run(run_id, req.approved, req.feedback)

@app.get("/api/runs/{run_id}/events")
def stream_run_events(run_id: str):
    run = orchestrator.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    def event_generator():
        for ev in run.get("events", []):
            yield f"data: {json.dumps(ev)}\n\n"
            time.sleep(0.05)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

# ----------------- Settings API -----------------

DEFAULT_SETTINGS = {
    "apiHost": "127.0.0.1",
    "apiPort": 8420,
    "inferenceEngine": "llama.cpp",
    "modelsDirectory": "C:\\localmind\\models",
    "defaultModelAlias": "general",
    "maxConcurrency": 2,
    "idleUnloadTimeoutMins": 15,
    "memoryThresholdPercent": 85,
    "enableSecretRedaction": True,
    "secretRedactionPatterns": ["(sk-[a-zA-Z0-9]{20,})", "(eyJ[a-zA-Z0-9_-]{10,})"],
    "loopbackOnly": True,
    "requireHumanApprovalForSandbox": True,
    "dataRetentionDays": 30,
}

@app.get("/api/settings")
def get_settings():
    conn = get_db_connection()
    row = conn.execute("SELECT config_json FROM settings WHERE id = 'default'").fetchone()
    conn.close()
    if row:
        try:
            return json.loads(row["config_json"])
        except Exception:
            pass
    return DEFAULT_SETTINGS

@app.put("/api/settings")
def update_settings(body: Dict[str, Any]):
    current = get_settings()
    current.update(body)
    conn = get_db_connection()
    conn.execute(
        "INSERT OR REPLACE INTO settings (id, config_json, updated_at) VALUES ('default', ?, ?)",
        (json.dumps(current), time.time())
    )
    conn.commit()
    conn.close()
    return current

# ----------------- OpenAI Compatible Endpoints -----------------

@app.get("/v1/models")
def openai_models():
    models = runtime_manager.list_models()
    return {
        "object": "list",
        "data": [
            {
                "id": m["name"],
                "object": "model",
                "created": int(time.time()),
                "owned_by": "localmind",
            }
            for m in models
        ]
    }

class OpenAIChatCompletionRequest(BaseModel):
    model: Optional[str] = None
    messages: List[Dict[str, Any]]
    temperature: Optional[float] = 0.2
    max_tokens: Optional[int] = 512

@app.post("/v1/chat/completions")
def openai_chat_completions(req: OpenAIChatCompletionRequest):
    user_msg = next((m["content"] for m in reversed(req.messages) if m.get("role") == "user"), "Hello")
    res = runtime_manager.generate("default", user_msg, req.max_tokens, req.temperature)

    return {
        "id": f"chatcmpl-{int(time.time()*1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": res["model"],
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": res["response"]
                },
                "finish_reason": "stop"
            }
        ],
        "usage": {
            "prompt_tokens": res["promptTokens"],
            "completion_tokens": res["completionTokens"],
            "total_tokens": res["totalTokens"]
        }
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8420, reload=False)
