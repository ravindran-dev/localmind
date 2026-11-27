import json
import time
import uuid
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.database import get_db_connection, log_audit_event
from backend.security.trust import trust_layer
from backend.workflows.reprolens import reprolens_pipeline


class ReproLensGraphState(TypedDict):
    run_id: str
    workflow_id: str
    raw_logs: str
    sanitized_logs: str
    error_info: dict[str, Any]
    diagnosis: dict[str, Any]
    evidence: dict[str, Any]
    approval_granted: bool
    final_output: dict[str, Any]
    events: list[dict[str, Any]]
    status: str


class WorkflowOrchestrator:
    def __init__(self):
        self.active_runs: dict[str, dict[str, Any]] = {}
        self._build_graph()

    def _build_graph(self):
        builder = StateGraph(ReproLensGraphState)

        def node_redact(state: ReproLensGraphState):
            res = reprolens_pipeline.stage_2_redact(state["raw_logs"])
            ev = {
                "id": f"ev-{int(time.time() * 1000)}-1",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-redactor",
                "nodeLabel": "Privacy Redactor",
                "eventType": "tool_call",
                "message": f"Masked {res['redacted_count']} sensitive secrets/tokens.",
            }
            state["events"].append(ev)
            state["sanitized_logs"] = res["sanitized_logs"]
            return state

        def node_extract(state: ReproLensGraphState):
            res = reprolens_pipeline.stage_3_extract_errors(state["sanitized_logs"])
            ev = {
                "id": f"ev-{int(time.time() * 1000)}-2",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-extractor",
                "nodeLabel": "Error & Env Extractor",
                "eventType": "node_complete",
                "message": f"Extracted {res['error_type']} at {res['fault_location']}.",
            }
            state["events"].append(ev)
            state["error_info"] = res
            return state

        def node_diagnose(state: ReproLensGraphState):
            from backend.runtime.manager import RuntimeUnavailable
            last_exc: Exception | None = None
            res: dict[str, Any] | None = None
            for attempt in range(2):
                try:
                    res = reprolens_pipeline.stage_4_route_and_diagnose(
                        state["error_info"], state["sanitized_logs"]
                    )
                    break
                except RuntimeUnavailable as exc:
                    last_exc = exc
                    if attempt == 0:
                        state["events"].append({
                            "id": f"ev-{int(time.time() * 1000)}-retry",
                            "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                            "nodeId": "node-diagnostician",
                            "nodeLabel": "Root Cause Agent",
                            "eventType": "retry",
                            "message": f"Transient runtime error; retrying root cause diagnosis ({exc}).",
                        })
                        time.sleep(0.25)
            if res is None:
                assert last_exc is not None
                raise last_exc
            ev_router = {
                "id": f"ev-{int(time.time() * 1000)}-3",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-router",
                "nodeLabel": "Model Router",
                "eventType": "model_routed",
                "message": f"Routed to {res['model_used']} ({res['routing_reason']}).",
            }
            ev_diag = {
                "id": f"ev-{int(time.time() * 1000)}-4",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-diagnostician",
                "nodeLabel": "Root Cause Agent",
                "eventType": "node_complete",
                "message": f"Identified probable cause and {len(res['reproduction_steps'])} repro steps.",
            }
            state["events"].extend([ev_router, ev_diag])
            state["diagnosis"] = res
            return state

        def node_verify(state: ReproLensGraphState):
            res = reprolens_pipeline.stage_5_verify_evidence(
                state["diagnosis"], state["sanitized_logs"]
            )
            ev = {
                "id": f"ev-{int(time.time() * 1000)}-5",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-verifier",
                "nodeLabel": "Evidence Verifier",
                "eventType": "node_complete",
                "message": f"Collected {res['grounded_evidence_count']} grounded log excerpt(s); model hypotheses still require review.",
            }
            state["events"].append(ev)
            state["evidence"] = res
            return state

        builder.add_node("redactor", node_redact)
        builder.add_node("extractor", node_extract)
        builder.add_node("diagnostician", node_diagnose)
        builder.add_node("verifier", node_verify)

        builder.add_edge(START, "redactor")
        builder.add_edge("redactor", "extractor")
        builder.add_edge("extractor", "diagnostician")
        builder.add_edge("diagnostician", "verifier")
        builder.add_edge("verifier", END)

        self.compiled_graph = builder.compile()

    def run_workflow(self, workflow_id: str, inputs: dict[str, Any]) -> dict[str, Any]:
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        started_epoch = time.time()
        started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_epoch))
        raw_logs = (
            inputs.get("rawLogs")
            or inputs.get("inputLogs")
            or inputs.get("inputPayload")
            or (
                "2026-10-11 18:22:04 [ERROR] worker-3 auth token=eyJhGciOi... IP=192.168.1.104\n"
                "Traceback (most recent call last):\n"
                '  File "server.py", line 142, in process_batch\n'
                "    conn = pool.get_connection(timeout=3.0)\n"
                '  File "db_pool.py", line 88, in get_connection\n'
                '    raise ConnectionTimeoutError("Database pool exhausted: 50/50 connections active")\n'
                "ConnectionTimeoutError: Database pool exhausted"
            )
        )

        initial_state: ReproLensGraphState = {
            "run_id": run_id,
            "workflow_id": workflow_id,
            "raw_logs": raw_logs,
            "sanitized_logs": "",
            "error_info": {},
            "diagnosis": {},
            "evidence": {},
            "approval_granted": False,
            "final_output": {},
            "events": [
                {
                    "id": f"ev-{int(time.time() * 1000)}-0",
                    "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                    "nodeId": "node-log-input",
                    "nodeLabel": "Raw Log Input",
                    "eventType": "node_start",
                    "message": f"Loaded {len(raw_logs.splitlines())} lines of crash logs.",
                }
            ],
            "status": "running",
        }

        # Retain completed LangGraph node updates so a failed workflow can
        # report its last successful node and preserve partial state.
        final_state: dict[str, Any] = dict(initial_state)
        last_completed: str | None = None
        try:
            for update in self.compiled_graph.stream(initial_state, stream_mode="updates"):
                for node_name, node_state in update.items():
                    last_completed = node_name
                    final_state.update(node_state)
        except Exception as exc:
            detail, _ = trust_layer.redact_secrets(str(exc) or exc.__class__.__name__)
            stages = {
                "redactor": ("node-redactor", "Privacy Redactor"),
                "extractor": ("node-extractor", "Error & Environment Extractor"),
                "diagnostician": ("node-diagnostician", "Root Cause Agent"),
                "verifier": ("node-verifier", "Evidence Verifier"),
            }
            next_node = {None: "redactor", "redactor": "extractor", "extractor": "diagnostician",
                         "diagnostician": "verifier"}.get(last_completed, "orchestrator")
            node_id, node_label = stages.get(next_node, ("node-orchestrator", "LangGraph Orchestrator"))
            model = None
            if next_node == "diagnostician":
                try:
                    from backend.router.engine import router_engine
                    route = router_engine.resolve_route("reasoning")
                    model = route.get("modelName") or route.get("selectedModelId")
                except Exception:
                    pass
            message = f"{node_label} failed ({exc.__class__.__name__})"
            if model:
                message += f" using {model}"
            message += f": {detail}"
            error = {"stage": node_label, "type": exc.__class__.__name__, "message": detail, "model": model}
            final_state["status"] = "failed"
            final_state["error"] = error
            final_state.setdefault("events", []).append({
                "id": f"ev-{uuid.uuid4().hex[:12]}",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": node_id, "nodeLabel": node_label, "eventType": "error", "message": message,
            })
            run_record = {
                "id": run_id, "workflowId": workflow_id,
                "workflowName": "ReproLens — Local Log-to-Bug-Report", "status": "failed",
                "startedAt": started_at,
                "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "durationMs": int((time.time() - started_epoch) * 1000),
                "totalTokens": 0, "promptTokens": 0, "completionTokens": 0,
                "events": final_state.get("events", []), "approvalState": None,
                "finalOutput": error, "state_data": {**final_state, "raw_logs": ""},
            }
            self.active_runs[run_id] = run_record
            self._persist_run(run_record)
            log_audit_event("workflow_failed", {"run_id": run_id, "workflow_id": workflow_id,
                                                 "stage": node_label, "error_type": exc.__class__.__name__})
            return run_record

        # Human Approval Gate checkpoint
        approval_gate = {
            "nodeId": "node-approval",
            "action": "Export Verified Bug Report",
            "prompt": "Authorize exporting the sanitized bug report and generating GitHub markdown issue?",
            "data": {
                "error_type": final_state["error_info"].get("error_type"),
                "location": final_state["error_info"].get("fault_location"),
            },
            "requestedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

        inference_meta = final_state.get("diagnosis", {}).get("inference_meta", {})
        run_record = {
            "id": run_id,
            "workflowId": workflow_id,
            "workflowName": "ReproLens — Local Log-to-Bug-Report",
            "status": "paused_approval",
            "startedAt": started_at,
            "durationMs": int((time.time() - started_epoch) * 1000),
            "totalTokens": inference_meta.get("totalTokens", 0),
            "promptTokens": inference_meta.get("promptTokens", 0),
            "completionTokens": inference_meta.get("completionTokens", 0),
            "events": final_state["events"],
            "approvalState": approval_gate,
            # The raw upload can contain secrets. Keep only the redacted form in
            # persistent checkpoints; approval resume does not need raw bytes.
            "state_data": {**final_state, "raw_logs": ""},
        }

        self.active_runs[run_id] = run_record
        self._persist_run(run_record)
        log_audit_event("workflow_started", {"run_id": run_id, "workflow_id": workflow_id})
        return run_record

    def resume_run(
        self, run_id: str, approved: bool, feedback: str | None = None
    ) -> dict[str, Any]:
        run = self.active_runs.get(run_id)
        if not run:
            # Try fetching from DB
            run = self.get_run(run_id)
            if not run:
                raise ValueError(f"Run {run_id} not found")
            self.active_runs[run_id] = run

        if run.get("status") != "paused_approval":
            raise ValueError(f"Run {run_id} is {run.get('status')}; only paused workflows can resume")

        if approved:
            state = run.get("state_data")
            if not isinstance(state, dict) or not all(
                key in state for key in ("error_info", "diagnosis", "evidence")
            ):
                raise ValueError(f"Run {run_id} has no persisted checkpoint and cannot resume safely")
            error_info = state["error_info"]
            diagnosis = state["diagnosis"]
            evidence = state["evidence"]

            issue_result = reprolens_pipeline.stage_6_generate_github_issue(
                error_info, diagnosis, evidence
            )

            ev_appr = {
                "id": f"ev-{int(time.time() * 1000)}-appr",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-approval",
                "nodeLabel": "Human Authorization",
                "eventType": "approval_granted",
                "message": f"Authorization granted. Feedback: '{feedback or 'Approved'}'.",
            }
            ev_out = {
                "id": f"ev-{int(time.time() * 1000)}-out",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-output",
                "nodeLabel": "Verified GitHub Issue",
                "eventType": "node_complete",
                "message": f"Exported {issue_result['export_filename']}.",
            }

            run["events"].extend([ev_appr, ev_out])
            run["status"] = "completed"
            run["completedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            run["approvalState"] = None
            run["finalOutput"] = issue_result
            run["durationMs"] = (run.get("durationMs") or 1200) + 350
        else:
            ev_rej = {
                "id": f"ev-{int(time.time() * 1000)}-rej",
                "timestamp": time.strftime("%H:%M:%S", time.localtime()),
                "nodeId": "node-approval",
                "nodeLabel": "Human Authorization",
                "eventType": "approval_rejected",
                "message": "Authorization rejected by user. Run cancelled.",
            }
            run["events"].append(ev_rej)
            run["status"] = "cancelled"
            run["completedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            run["approvalState"] = None

        self._persist_run(run)
        log_audit_event("workflow_resumed", {"run_id": run_id, "approved": approved})
        return run

    def retry_run(self, run_id: str) -> dict[str, Any]:
        run = self.get_run(run_id)
        if not run:
            raise ValueError(f"Run {run_id} not found")
        if run.get("status") != "failed":
            raise ValueError(f"Run {run_id} is {run.get('status')}; only failed workflows can be retried")
        state = run.get("state_data") or {}
        sanitized_logs = state.get("sanitized_logs")
        if not isinstance(sanitized_logs, str) or not sanitized_logs.strip():
            raise ValueError(f"Run {run_id} has no persisted sanitized logs to retry")
        return self.run_workflow(run["workflowId"], {"rawLogs": sanitized_logs})

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        if run_id in self.active_runs:
            return self.active_runs[run_id]

        conn = get_db_connection()
        row = conn.execute("SELECT * FROM execution_runs WHERE id = ?", (run_id,)).fetchone()
        conn.close()
        if not row:
            return None

        return {
            "id": row["id"],
            "workflowId": row["workflow_id"],
            "workflowName": row["workflow_name"],
            "status": row["status"],
            "startedAt": row["started_at"],
            "completedAt": row["completed_at"],
            "durationMs": row["duration_ms"],
            "totalTokens": row["total_tokens"],
            "promptTokens": row["prompt_tokens"],
            "completionTokens": row["completion_tokens"],
            "approvalState": json.loads(row["approval_state_json"])
            if row["approval_state_json"]
            else None,
            "finalOutput": json.loads(row["final_output_json"])
            if row["final_output_json"]
            else None,
            "events": json.loads(row["events_json"]) if row["events_json"] else [],
            "state_data": json.loads(row["state_data_json"]) if row["state_data_json"] else None,
        }

    def list_runs(self) -> list[dict[str, Any]]:
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM execution_runs ORDER BY started_at DESC").fetchall()
        runs = []
        for r in rows:
            runs.append(
                {
                    "id": r["id"],
                    "workflowId": r["workflow_id"],
                    "workflowName": r["workflow_name"],
                    "status": r["status"],
                    "startedAt": r["started_at"],
                    "completedAt": r["completed_at"],
                    "durationMs": r["duration_ms"],
                    "totalTokens": r["total_tokens"],
                    "promptTokens": r["prompt_tokens"],
                    "completionTokens": r["completion_tokens"],
                    "events": json.loads(r["events_json"]) if r["events_json"] else [],
                    "approvalState": json.loads(r["approval_state_json"])
                    if r["approval_state_json"]
                    else None,
                    "finalOutput": json.loads(r["final_output_json"])
                    if r["final_output_json"]
                    else None,
                }
            )
        conn.close()
        return runs

    def _persist_run(self, run: dict[str, Any]):
        conn = get_db_connection()
        conn.execute(
            """INSERT OR REPLACE INTO execution_runs
               (id, workflow_id, workflow_name, status, started_at, completed_at, duration_ms, total_tokens, prompt_tokens, completion_tokens, approval_state_json, final_output_json, events_json, state_data_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run["id"],
                run["workflowId"],
                run["workflowName"],
                run["status"],
                run["startedAt"],
                run.get("completedAt"),
                run.get("durationMs", 0),
                run.get("totalTokens", 0),
                run.get("promptTokens", 0),
                run.get("completionTokens", 0),
                json.dumps(run["approvalState"]) if run.get("approvalState") else None,
                json.dumps(run["finalOutput"]) if run.get("finalOutput") else None,
                json.dumps(run["events"]),
                json.dumps(run.get("state_data")) if run.get("state_data") else None,
            ),
        )
        conn.commit()
        conn.close()


orchestrator = WorkflowOrchestrator()
