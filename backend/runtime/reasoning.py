"""Neural-inspired test-time reasoning scaling for local models.

Modeled after frontier open-source reasoning architectures (GLM-4 / GLM-Zero,
Google Gemini / Gemma Thinking, DeepSeek-R1, and Qwen 2.5/3.5). Dynamically
scales test-time thinking compute, token budget, context allocation, and
disciplined temperature sampling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

ReasoningEffortLevel = Literal["off", "low", "medium", "high", "neural_adaptive"]


@dataclass(frozen=True)
class ReasoningScaleConfig:
    scale: float  # 0.0 to 1.0
    effort: ReasoningEffortLevel
    think_enabled: bool
    thinking_budget: int
    temperature_override: float | None
    predict_expansion: int


class NeuralReasoningScale:
    """Scales model reasoning compute analogous to neural test-time reasoning."""

    # Presets modeled after frontier reasoning standards
    PRESETS: dict[str, tuple[float, ReasoningEffortLevel, int]] = {
        "off": (0.0, "off", 0),
        "none": (0.0, "off", 0),
        "false": (0.0, "off", 0),
        "low": (0.33, "low", 384),
        "medium": (0.66, "medium", 1100),
        "high": (1.0, "high", 2048),
        "deep": (1.0, "high", 2048),
        "neural_adaptive": (0.5, "neural_adaptive", 1024),
        "auto": (0.5, "neural_adaptive", 1024),
    }

    @classmethod
    def resolve_scale(
        cls,
        scale_or_effort: float | int | str | None = None,
        *,
        prompt: str = "",
        task_category: str = "general",
        base_temperature: float = 0.2,
        base_max_tokens: int = 512,
    ) -> ReasoningScaleConfig:
        """Resolve a dynamic reasoning scale configuration."""
        if scale_or_effort is None:
            # Default: derive based on task category or prompt
            scale_val = cls._default_scale_for_category(task_category)
            effort = cls._effort_from_float(scale_val)
        elif isinstance(scale_or_effort, (int, float)):
            scale_val = max(0.0, min(1.0, float(scale_or_effort)))
            effort = cls._effort_from_float(scale_val)
        elif isinstance(scale_or_effort, str):
            key = scale_or_effort.strip().lower()
            if key in cls.PRESETS:
                scale_val, effort, _ = cls.PRESETS[key]
                if effort == "neural_adaptive":
                    scale_val = cls.compute_adaptive_scale(prompt, task_category)
                    effort = cls._effort_from_float(scale_val)
            else:
                try:
                    scale_val = max(0.0, min(1.0, float(key)))
                    effort = cls._effort_from_float(scale_val)
                except ValueError:
                    scale_val = cls._default_scale_for_category(task_category)
                    effort = cls._effort_from_float(scale_val)
        else:
            scale_val = 0.0
            effort = "off"

        think_enabled = scale_val >= 0.1
        budget = cls.thinking_budget_for(scale_val) if think_enabled else 0

        # High reasoning requires disciplined lower temperature to avoid divergence;
        # low reasoning preserves higher creativity.
        if think_enabled and scale_val >= 0.7:
            temp_override = min(base_temperature, 0.15)
        elif think_enabled and scale_val >= 0.4:
            temp_override = min(base_temperature, 0.2)
        else:
            temp_override = None

        # Predict expansion allocates headroom so CoT tokens do not truncate the final answer
        predict_expansion = budget if think_enabled else 0

        return ReasoningScaleConfig(
            scale=round(scale_val, 2),
            effort=effort,
            think_enabled=think_enabled,
            thinking_budget=budget,
            temperature_override=temp_override,
            predict_expansion=predict_expansion,
        )

    # Hard ceiling on hidden reasoning tokens. Small local models (2-4B) on
    # consumer GPUs decode ~30-60 tok/s, so 2048 thinking tokens is already
    # 35-70s of silence before the first answer token. The runtime enforces
    # this budget mid-stream (see ModelRuntimeManager.chat_stream).
    MAX_THINKING_BUDGET = 2048
    MIN_THINKING_BUDGET = 256

    @classmethod
    def thinking_budget_for(cls, scale: float) -> int:
        """Superlinear budget: light requests think briefly, deep ones get the full ceiling."""
        scale = max(0.0, min(1.0, scale))
        return max(cls.MIN_THINKING_BUDGET, int(round((scale ** 1.5) * cls.MAX_THINKING_BUDGET)))

    @classmethod
    def compute_adaptive_scale(cls, prompt: str, task_category: str = "general") -> float:
        """Dynamically scale reasoning effort based on query complexity heuristics."""
        text = prompt.lower()
        score = 0.3  # Base level

        # Reasoning & analytical markers (Google / GLM benchmark indicators)
        deep_markers = (
            "prove", "proof", "derive", "analyze", "why", "root cause",
            "diagnose", "investigate", "traceback", "exception", "deadlock",
            "concurrency", "starvation", "optimize", "architecture", "algorithm",
            "complexity", "step by step", "reasoning", "tradeoff", "compare",
        )
        for marker in deep_markers:
            if marker in text:
                score += 0.12

        # Code or mathematical notation increases reasoning compute
        if any(sym in prompt for sym in ("def ", "class ", "fn ", "struct ", "```", "===", "->", "=>")):
            score += 0.2
        if any(sym in prompt for sym in ("∫", "∑", "\\frac", "^", "lim_", "O(n")):
            score += 0.25

        # Query length / information density scaling
        words = len(prompt.split())
        if words > 120:
            score += 0.2
        elif words > 40:
            score += 0.1
        elif words < 12 and score <= 0.3 and not any(m in text for m in ("why", "how", "prove", "plan")):
            # Short factual/conversational turns: answer immediately, no hidden reasoning.
            score = 0.0

        # Task category modulation
        cat = task_category.lower()
        if cat in {"reasoning", "synthesis", "root_cause", "planning"}:
            score = max(score, 0.85)
        elif cat in {"coding", "debug", "refactoring"}:
            score = max(score, 0.65)
        elif cat in {"quick", "quick_task", "classification", "filter"}:
            score = min(score, 0.0)

        return max(0.0, min(1.0, score))

    @staticmethod
    def _effort_from_float(val: float) -> ReasoningEffortLevel:
        if val < 0.1:
            return "off"
        if val <= 0.4:
            return "low"
        if val <= 0.75:
            return "medium"
        return "high"

    @staticmethod
    def _default_scale_for_category(category: str) -> float:
        cat = category.lower().replace("-", "_")
        if cat in {"reasoning", "synthesis", "root_cause", "planning"}:
            return 1.0
        if cat in {"coding", "debug", "refactoring", "stacktrace"}:
            return 0.7
        if cat in {"classification", "filter", "fast", "summary", "quick_task", "quick"}:
            return 0.0
        return 0.5


_THINK_TAG_REGEX = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)


def extract_reasoning(
    raw_content: str, message: dict[str, Any] | None = None
) -> tuple[str, str, int]:
    """
    Extract reasoning chain-of-thought and clean response.

    Supports both frontier delimited formats (<think>...</think> from DeepSeek,
    GLM, Qwen) and native thinking payloads (Ollama 0.5+, Google Gemini thought parts).
    """
    message = message or {}
    native_thinking = str(message.get("thinking") or message.get("reasoning_content") or "").strip()

    if "<think>" in raw_content and "</think>" in raw_content:
        match = _THINK_TAG_REGEX.search(raw_content)
        if match:
            tag_thinking = match.group(1).strip()
            clean_text = _THINK_TAG_REGEX.sub("", raw_content).strip()
            combined_thinking = f"{native_thinking}\n{tag_thinking}".strip() if native_thinking else tag_thinking
            approx_tokens = len(combined_thinking.split())
            return clean_text, combined_thinking, approx_tokens

    if native_thinking:
        clean_text = raw_content.strip()
        approx_tokens = len(native_thinking.split())
        return clean_text, native_thinking, approx_tokens

    return raw_content, "", 0
