from typing import Dict, Any, Optional
from backend.runtime.manager import runtime_manager

class ModelRouterEngine:
    def resolve_route(
        self,
        task_category: str,
        latency_priority: Optional[str] = None,
        allow_fallback: bool = True
    ) -> Dict[str, Any]:
        models = runtime_manager.list_models()
        if not models:
            return {
                "selectedModelId": "default-fallback",
                "modelName": "Default-Local-Model",
                "reason": "No models registered; routed to default local runner."
            }

        # 1. Fast classification
        if task_category in ["classification", "filter", "fast"] or latency_priority == "fast":
            fast_m = next((m for m in models if m["roleAlias"] == "fast-classifier"), None)
            if fast_m:
                return {
                    "selectedModelId": fast_m["id"],
                    "modelName": fast_m["name"],
                    "reason": "Task requires low latency filtering; selected fast-classifier profile."
                }

        # 2. Code Analysis & Stack traces
        if task_category in ["code", "stacktrace", "traceback", "analysis"]:
            code_m = next((m for m in models if m["roleAlias"] == "code-analysis"), None)
            if code_m:
                return {
                    "selectedModelId": code_m["id"],
                    "modelName": code_m["name"],
                    "reason": "Task involves code syntax & stack traces; selected code-analysis specialist."
                }

        # 3. Deep reasoning / Synthesis
        if task_category in ["reasoning", "synthesis", "root_cause"]:
            reason_m = next((m for m in models if m["roleAlias"] == "reasoning"), None)
            if reason_m and (reason_m["status"] == "loaded" or not allow_fallback):
                return {
                    "selectedModelId": reason_m["id"],
                    "modelName": reason_m["name"],
                    "reason": "High complexity crash investigation; selected deep reasoning model."
                }

        # 4. Fallback to loaded general model
        loaded_general = next((m for m in models if m["roleAlias"] == "general" and m["status"] == "loaded"), None)
        if loaded_general:
            return {
                "selectedModelId": loaded_general["id"],
                "modelName": loaded_general["name"],
                "reason": "General reasoning task profile; selected active loaded model."
            }

        # Default first model
        chosen = models[0]
        return {
            "selectedModelId": chosen["id"],
            "modelName": chosen["name"],
            "reason": "Deterministic fallback applied to first available local model."
        }

router_engine = ModelRouterEngine()
