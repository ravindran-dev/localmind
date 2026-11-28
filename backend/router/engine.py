from typing import Any

from backend.runtime.manager import runtime_manager


class ModelRouterEngine:
    @staticmethod
    def recommended_scale(task_category: str, latency_priority: str | None = None) -> str:
        if latency_priority == "fast":
            return "off"
        cat = task_category.lower().replace("-", "_")
        if cat in {"reasoning", "synthesis", "root_cause", "planning"}:
            return "high"
        if cat in {"code", "coding", "debug", "refactoring", "stacktrace", "traceback"}:
            return "medium"
        if cat in {"classification", "filter", "fast", "summary", "quick_task", "quick", "simple"}:
            return "off"
        # General chat scales thinking with prompt complexity instead of paying
        # a fixed medium budget (tens of seconds) on every conversational turn.
        return "auto"

    def resolve_route(
        self, task_category: str, latency_priority: str | None = None, allow_fallback: bool = True
    ) -> dict[str, Any]:
        scale = self.recommended_scale(task_category, latency_priority)
        models = runtime_manager.list_models()
        if not models:
            return {
                "selectedModelId": "default-fallback",
                "modelName": "Default-Local-Model",
                "reason": "No models registered; routed to default local runner.",
                "recommendedReasoningScale": scale,
            }

        category = task_category.lower().replace("-", "_")
        if category in {"embedding", "embeddings", "retrieval", "semantic_search", "indexing"}:
            preferred, reason = (
                "embeddings",
                "Embedding and retrieval task routed to the local embedding profile.",
            )
        elif category in {
            "code",
            "coding",
            "debug",
            "debugging",
            "refactoring",
            "stacktrace",
            "traceback",
        }:
            preferred, reason = "coding", "Code task routed to the configured coding specialist."
        elif (
            category
            in {
                "classification",
                "filter",
                "fast",
                "summary",
                "lightweight",
                "quick_task",
                "quick",
                "simple",
            }
            or latency_priority == "fast"
        ):
            preferred, reason = "fast", "Latency-sensitive task routed to the fast local profile."
        elif category in {"reasoning", "synthesis", "root_cause", "planning"}:
            preferred, reason = (
                "reasoning",
                "Complex reasoning task routed to the reasoning profile.",
            )
        else:
            preferred, reason = (
                "general",
                "General reasoning task routed to the primary local profile.",
            )

        selected = next(
            (
                model
                for model in models
                if (model["id"] == preferred or preferred in model.get("roles", []))
                and model.get("installed")
            ),
            None,
        )
        if selected is None and allow_fallback and preferred != "embeddings":
            selected = next(
                (model for model in models if model["id"] == "general" and model.get("installed")),
                None,
            )
            if selected:
                reason = f"Preferred profile unavailable; routed locally to the general profile. {reason}"
        elif allow_fallback and preferred == "fast" and selected and selected.get("status") == "unloaded":
            warm = next((model for model in models if model["id"] == "general"
                         and model.get("status") == "loaded"), None)
            if warm:
                selected = warm
                reason = "Kept the resident primary model to avoid a reload for this quick task."
        if selected is None and allow_fallback:
            kind = "embedding" if preferred == "embeddings" else "chat"
            selected = next((model for model in models if model.get("installed")
                             and model.get("modelType", "chat") == kind), None)
            if selected:
                reason = f"Preferred and general profiles unavailable; routed locally to {selected['name']}. {reason}"
        if selected is None:
            return {
                "selectedModelId": "",
                "modelName": "",
                "reason": "No configured local model is installed; cloud fallback is disabled.",
                "recommendedReasoningScale": scale,
            }
        return {
            "selectedModelId": selected["id"],
            "modelName": selected["name"],
            "reason": reason,
            "recommendedReasoningScale": scale,
        }


router_engine = ModelRouterEngine()
