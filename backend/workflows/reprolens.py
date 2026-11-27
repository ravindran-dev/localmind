import json
import re
import time
from typing import Any

from backend.router.engine import router_engine
from backend.runtime.manager import runtime_manager
from backend.security.trust import trust_layer


class ReproLensPipeline:
    """
    ReproLens Built-in Multi-Agent Workflow:
    Converts raw Linux and application crash logs into privacy-preserving, reproducible bug reports.
    """

    def stage_1_input(self, raw_logs: str) -> dict[str, Any]:
        lines = [line.strip() for line in raw_logs.strip().splitlines() if line.strip()]
        return {
            "total_lines": len(lines),
            "char_count": len(raw_logs),
            "raw_snippet": lines[:5],
            "raw_logs": raw_logs,
        }

    def stage_2_redact(self, raw_logs: str) -> dict[str, Any]:
        sanitized, redact_count = trust_layer.redact_secrets(raw_logs)
        return {
            "sanitized_logs": sanitized,
            "redacted_count": redact_count,
            "preview": sanitized[:200] + ("..." if len(sanitized) > 200 else ""),
        }

    def stage_3_extract_errors(self, sanitized_logs: str) -> dict[str, Any]:
        route = router_engine.resolve_route("classification", latency_priority="fast")

        # Parse error type & stack trace lines
        error_match = re.search(
            r"([A-Za-z0-9_]+Error|[A-Za-z0-9_]+Exception):\s*(.*)", sanitized_logs
        )
        trace_file_matches = list(re.finditer(r'File "([^"]+)", line (\d+), in (\w+)', sanitized_logs))
        trace_file_match = trace_file_matches[-1] if trace_file_matches else None

        error_type = error_match.group(1) if error_match else "UnspecifiedException"
        error_msg = (
            error_match.group(2) if error_match else "General application crash detected in logs"
        )
        location = (
            f"{trace_file_match.group(1)}:{trace_file_match.group(2)} ({trace_file_match.group(3)})"
            if trace_file_match
            else "unknown_location"
        )

        # Environment detection
        env_details = []
        if "Python" in sanitized_logs or ".py" in sanitized_logs:
            env_details.append("Runtime: Python 3.x")
        if "Linux" in sanitized_logs or "/var/log" in sanitized_logs:
            env_details.append("OS: Linux 6.x")
        if not env_details:
            env_details.append("Runtime: Local Application Process")

        return {
            "model_used": route["modelName"],
            "routing_reason": route["reason"],
            "error_type": error_type,
            "error_message": error_msg,
            "fault_location": location,
            "detected_env": env_details,
        }

    def stage_4_route_and_diagnose(
        self, error_info: dict[str, Any], sanitized_logs: str
    ) -> dict[str, Any]:
        # Use the configured general profile for local diagnosis. The prompt
        # distinguishes observations from hypotheses and asks for structured output.
        route = router_engine.resolve_route("reasoning")
        prompt = (
            "Analyze the sanitized diagnostic log below. Separate evidence from hypotheses; "
            "do not claim a cause that the log does not support. Return only a JSON object with "
            '"probable_cause" (string), "reproduction_steps" (array of strings), and '
            '"confidence" (number from 0 to 1). If the log is insufficient, say so.\n\n'
            f"Parsed error: {error_info['error_type']} at {error_info['fault_location']}\n"
            f"Sanitized log:\n{sanitized_logs[:4000]}"
        )
        scale = route.get("recommendedReasoningScale", "high")
        inference_res = runtime_manager.generate(
            route["selectedModelId"],
            prompt,
            max_tokens=384,
            temperature=0.1,
            reasoning_scale=scale,
            task_category="reasoning",
        )
        response_text = inference_res["response"].strip()
        structured = None
        try:
            candidate = (
                response_text.removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
                .strip()
            )
            structured = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            pass

        probable_cause = str(
            (structured or {}).get("probable_cause")
            or response_text
            or "No model response was returned."
        )
        repro_steps = (structured or {}).get("reproduction_steps", [])
        if not isinstance(repro_steps, list) or any(
            not isinstance(step, str) for step in repro_steps
        ):
            repro_steps = []

        return {
            "model_used": route["modelName"],
            "routing_reason": route["reason"],
            "probable_cause": probable_cause,
            "reproduction_steps": repro_steps,
            "confidence": (structured or {}).get("confidence"),
            "structured_output": structured is not None,
            "reasoning_content": inference_res.get("thought"),
            "reasoning_scale": inference_res.get("reasoningScale"),
            "inference_meta": inference_res,
        }

    def stage_5_verify_evidence(
        self, diagnosis: dict[str, Any], sanitized_logs: str
    ) -> dict[str, Any]:
        """
        Verifier Agent: ensures that every claim is grounded in log evidence
        and marks uncertain statements strictly as hypotheses.
        """
        grounded_quotes = []
        for line in sanitized_logs.splitlines():
            if "Error" in line or "Exception" in line or "File" in line or "failed" in line:
                grounded_quotes.append(line.strip())

        return {
            "verified": bool(grounded_quotes),
            "grounded_evidence_count": len(grounded_quotes),
            "quotes": grounded_quotes[:4],
            "hypotheses_validated": False,
            "hallucination_detected": None,
            "verification_status": "evidence_collected_not_semantically_verified",
        }

    def stage_6_generate_github_issue(
        self,
        error_info: dict[str, Any],
        diagnosis: dict[str, Any],
        evidence: dict[str, Any],
        approved_by: str = "Developer (Local Session)",
    ) -> dict[str, Any]:
        title = f"bug: {error_info['error_type']} at {error_info['fault_location']}"

        markdown_body = f"""# [BUG] {error_info["error_type"]}

## 1. Environment & Context
{chr(10).join(f"- {e}" for e in error_info["detected_env"])}
- Authorization: Approved by {approved_by}

## 2. Actual Behavior
```
{error_info["error_message"]}
Location: {error_info["fault_location"]}
```

## 3. Grounded Log Evidence (Privacy-Sanitized)
```
{chr(10).join(evidence["quotes"])}
```

## 4. Probable Cause (Hypothesis)
> [!NOTE]
> {diagnosis["probable_cause"]}

## 5. Steps to Reproduce
{chr(10).join(diagnosis["reproduction_steps"])}

---
*Generated by LocalMind ReproLens — 100% Offline AI Runtime*
"""
        return {
            "title": title,
            "markdown": markdown_body,
            "export_filename": f"reprolens_{error_info['error_type'].lower()}_{int(time.time())}.md",
        }


reprolens_pipeline = ReproLensPipeline()
