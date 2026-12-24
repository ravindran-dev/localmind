"""Ollama-backed model registry, lifecycle, inference, and embedding gateway."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from backend.runtime.reasoning import NeuralReasoningScale, extract_reasoning
from backend.scheduler.scheduler import scheduler


class RuntimeUnavailable(RuntimeError):
    """Raised when Ollama cannot be reached on the configured local endpoint."""


class ModelNotFound(KeyError):
    """Raised when a requested alias or installed Ollama tag is unknown."""


class RuntimeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    num_ctx: int | None = Field(default=None, ge=1024, le=32768, strict=True)
    num_gpu: int | None = Field(default=None, ge=-1, le=256, strict=True)


class RuntimeConfig(BaseModel):
    provider: Literal["ollama"]
    base_url: str
    local_only: bool
    max_loaded_models: int = Field(ge=1, le=1)
    max_parallel_requests: int = Field(ge=1, le=1)
    initial_context_length: int = Field(default=4096, ge=512, le=32768)
    allow_cloud_fallback: bool = False


class ModelProfile(BaseModel):
    name: str
    type: Literal["chat", "embedding"]
    enabled: bool = True
    roles: list[str] = Field(default_factory=list)
    description: str = ""


class ExecutionConfig(BaseModel):
    initial_context_length: int = Field(default=4096, ge=512, le=32768)
    max_concurrent_generations: int = Field(ge=1, le=1)
    request_timeout_seconds: int = Field(default=300, ge=1, le=1800)
    model_keep_alive: str = "5m"
    vision_model: str = "general"
    allow_cloud_fallback: bool = False
    require_local_runtime: bool


class LocalMindModelConfig(BaseModel):
    runtime: RuntimeConfig
    models: dict[str, ModelProfile]
    execution: ExecutionConfig


class ModelRuntimeManager:
    def __init__(self) -> None:
        self._active: dict[str, int] = {}
        self._active_lock = threading.Lock()
        self._config_path = Path(
            os.environ.get(
                "LOCALMIND_MODEL_CONFIG",
                Path(__file__).resolve().parents[2] / "config" / "models.yaml",
            )
        )

    @cached_property
    def config(self) -> dict[str, Any]:
        with self._config_path.open(encoding="utf-8") as handle:
            config = LocalMindModelConfig.model_validate(yaml.safe_load(handle) or {}).model_dump()
        if config.get("runtime", {}).get("provider") != "ollama":
            raise ValueError("LocalMind currently requires the Ollama provider.")
        if config.get("runtime", {}).get("local_only") is not True:
            raise ValueError("The model runtime must be configured as local_only.")
        execution = config.get("execution", {})
        if (
            execution.get("require_local_runtime") is not True
            or execution.get("allow_cloud_fallback") is not False
        ):
            raise ValueError("LocalMind requires local inference and forbids cloud fallback.")
        return config

    @cached_property
    def base_url(self) -> str:
        configured = os.environ.get(
            "LOCALMIND_OLLAMA_BASE_URL",
            self.config["runtime"].get("base_url", "http://127.0.0.1:11434"),
        ).rstrip("/")
        parsed = urlparse(configured)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError(
                "Ollama must use a plain HTTP loopback URL; remote inference is disabled."
            )
        return configured

    @property
    def profiles(self) -> dict[str, dict[str, Any]]:
        return {
            key: value
            for key, value in self.config.get("models", {}).items()
            if value.get("enabled", True)
        }

    def _request(
        self, method: str, path: str, *, timeout: float | None = None, **kwargs: Any
    ) -> Any:
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=timeout
                or self.config.get("execution", {}).get("request_timeout_seconds", 300),
                trust_env=False,
            ) as client:
                response = client.request(method, path, **kwargs)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, OSError) as exc:
            raise RuntimeUnavailable(f"Ollama is not available at {self.base_url}: {exc}") from exc

    def _tags(self) -> dict[str, dict[str, Any]]:
        payload = self._request("GET", "/api/tags", timeout=5)
        # Ollama lists remote-backed tags alongside local weights. A loopback
        # connection to the server does not make those models local.
        return {
            item.get("name", item.get("model", "")): item
            for item in payload.get("models", [])
            if not (item.get("remote_host") or item.get("remote_model"))
        }

    def _processes(self) -> dict[str, dict[str, Any]]:
        payload = self._request("GET", "/api/ps", timeout=5)
        return {item.get("name", item.get("model", "")): item for item in payload.get("models", [])}

    @staticmethod
    def _format_size(size: int | float | None) -> str:
        if not size:
            return "Unknown"
        value = float(size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.1f} {unit}"
            value /= 1024
        return "Unknown"

    def _profile_for_tag(self, tag: str) -> tuple[str, dict[str, Any]] | tuple[None, None]:
        for alias, profile in self.profiles.items():
            if profile.get("name") == tag:
                return alias, profile
        return None, None

    @staticmethod
    def _supports_thinking(tag: str) -> bool:
        lower = tag.lower()
        return any(fam in lower for fam in ("qwen3", "deepseek-r1", "qwq", "glm-zero", "glm-4", "gpt-oss"))

    def _model_record(
        self,
        tag: str,
        details: dict[str, Any],
        loaded: dict[str, Any] | None,
        alias: str | None,
        profile: dict[str, Any] | None,
        *,
        runtime_available: bool = True,
    ) -> dict[str, Any]:
        size = details.get("size", 0)
        size_vram = (loaded or {}).get("size_vram", 0)
        parameter_size = details.get("details", {}).get("parameter_size", "Unknown")
        quantization = details.get("details", {}).get("quantization_level", "Runtime managed")
        context = self.config.get("execution", {}).get(
            "initial_context_length",
            self.config.get("runtime", {}).get("initial_context_length", 4096),
        )
        installed = runtime_available and bool(details)
        is_active = bool(alias and self._active.get(alias, 0))
        if not runtime_available:
            status = "unavailable"
        elif not installed:
            status = "unavailable"
        elif is_active:
            status = "generating"
        elif loaded:
            status = "loaded"
        else:
            status = "unloaded"
        processor = None
        if loaded:
            processor = "GPU" if size_vram >= size else ("CPU/GPU" if size_vram else "CPU")
        path = os.environ.get("OLLAMA_MODELS", "Ollama managed storage")
        return {
            "id": alias or tag,
            "name": tag,
            "format": "GGUF",
            "quantization": quantization,
            "parameterSize": parameter_size,
            "fileSize": self._format_size(size),
            "contextLength": int((loaded or {}).get("context_length") or context),
            "path": path,
            "status": status,
            "installed": installed,
            "backend": "ollama",
            "roleAlias": alias or "other",
            "roles": (profile or {}).get("roles", []),
            "capabilities": details.get("capabilities", []),
            "modelType": (profile or {}).get(
                "type", self._discovered_model_type(details),
            ),
            "memoryUsageMb": round(size_vram / 1024 / 1024) if loaded else 0,
            "processor": processor,
            "gpuInferenceAvailable": bool(loaded and size_vram),
            "description": (profile or {}).get(
                "description", "Installed in the local Ollama registry."
            ),
        }

    def list_models(self) -> list[dict[str, Any]]:
        try:
            tags = self._tags()
            processes = self._processes()
        except RuntimeUnavailable:
            return [
                self._model_record(
                    profile["name"], {}, None, alias, profile, runtime_available=False
                )
                for alias, profile in self.profiles.items()
            ]

        models: list[dict[str, Any]] = []
        used_tags: set[str] = set()
        for alias, profile in self.profiles.items():
            tag = profile["name"]
            used_tags.add(tag)
            models.append(
                self._model_record(tag, tags.get(tag, {}), processes.get(tag), alias, profile)
            )
        for tag, details in tags.items():
            if tag not in used_tags:
                models.append(self._model_record(tag, details, processes.get(tag), None, None))
        return models

    def get_model(self, model_id: str) -> dict[str, Any] | None:
        return next((model for model in self.list_models() if model["id"] == model_id), None)

    @staticmethod
    def _discovered_model_type(details: dict[str, Any]) -> str:
        capabilities = details.get("capabilities") or ()
        return "embedding" if "embedding" in capabilities and "completion" not in capabilities else "chat"

    def select_chat_model(self, model_id: str) -> str:
        """Validate an explicit selection against the local Ollama inventory."""
        tag = (self.profiles.get(model_id) or {}).get("name", model_id)
        details = self._tags().get(tag)
        if details is None:
            raise ModelNotFound(f"Model {model_id} is not installed locally in Ollama.")
        _, profile = self._profile_for_tag(tag)
        if (profile or {}).get("type", self._discovered_model_type(details)) == "embedding":
            raise ValueError(f"{tag} is an embedding model. Select a chat model.")
        return tag

    def _resolve(self, model_id: str) -> tuple[str, str, dict[str, Any] | None]:
        profile = self.profiles.get(model_id)
        tag = profile.get("name") if profile else model_id
        if not tag:
            raise ModelNotFound(model_id)
        tags = self._tags()
        if tag not in tags:
            raise ModelNotFound(f"Model {tag} is not installed in Ollama.")
        alias, resolved_profile = self._profile_for_tag(tag)
        return tag, alias or model_id, resolved_profile

    def register_model(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("Provide an Ollama model tag, for example qwen3.5:4b.")
        model = next((item for item in self.list_models() if item["name"] == name), None)
        if not model or not model["installed"]:
            raise ValueError(
                f"{name} is not installed. Pull it with `ollama pull {name}`, then refresh."
            )
        return model

    def load_model(self, model_id: str, *, warm: bool = False) -> dict[str, Any]:
        tag, _, profile = self._resolve(model_id)
        if profile and profile.get("type") == "embedding":
            self.embed(model_id, ["LocalMind model readiness check"])
        else:
            self._request(
                "POST",
                "/api/generate",
                json={
                    "model": tag,
                    "prompt": "",
                    "stream": False,
                    # The desktop may close while Ollama is still loading.
                    # Expire speculative loads quickly if no reply uses them.
                    "keep_alive": "30s" if warm else self.config.get("execution", {}).get("model_keep_alive", "5m"),
                    "options": {
                        "num_ctx": self.config.get("execution", {}).get(
                            "initial_context_length", 4096
                        ),
                        "num_predict": 0,
                    },
                },
            )
        return self.get_model(model_id) or {}

    def unload_model(self, model_id: str) -> dict[str, Any]:
        tag, alias, profile = self._resolve(model_id)
        if self._active.get(alias, 0):
            raise RuntimeError("The model is generating a response and cannot be unloaded yet.")
        if profile and profile.get("type") == "embedding":
            self._request(
                "POST",
                "/api/embed",
                json={"model": tag, "input": "LocalMind unload request", "keep_alive": 0},
            )
        else:
            self._request(
                "POST",
                "/api/generate",
                json={
                    "model": tag,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": 0,
                    "options": {"num_predict": 0},
                },
            )
        # Ollama may acknowledge keep_alive=0 before its runner disappears from /api/ps.
        # Wait for observable runtime state so the UI and CLI do not report a stale model state.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if tag not in self._processes():
                break
            time.sleep(0.1)
        return self.get_model(model_id) or {}

    def _enter_generation(self, alias: str) -> None:
        if not scheduler.acquire_inference_slot():
            raise RuntimeError(
                "The local inference slot is busy; retry when the active request finishes."
            )
        with self._active_lock:
            self._active[alias] = self._active.get(alias, 0) + 1

    def _leave_generation(self, alias: str) -> None:
        with self._active_lock:
            remaining = self._active.get(alias, 1) - 1
            if remaining:
                self._active[alias] = remaining
            else:
                self._active.pop(alias, None)
        scheduler.release_inference_slot()

    # ------------------------------------------------------------------
    # Request shaping: context fitting and reasoning budgets
    # ------------------------------------------------------------------
    _CHARS_PER_TOKEN = 3.2
    _CONTEXT_SAFETY_TOKENS = 192
    _NOTES_CHAR_LIMIT = 2400

    @classmethod
    def _estimate_tokens(cls, text: str) -> int:
        return int(len(text) / cls._CHARS_PER_TOKEN) + 4

    @classmethod
    def _truncate_middle(cls, text: str, max_tokens: int) -> str:
        max_chars = max(200, int((max_tokens - 5) * cls._CHARS_PER_TOKEN))
        if len(text) <= max_chars:
            return text
        marker = "\n…[context trimmed by LocalMind to fit the model window]…\n"
        head = int(max_chars * 0.7)
        tail = max_chars - head - len(marker)
        return text[:head] + marker + (text[-tail:] if tail > 0 else "")

    @classmethod
    def fit_messages(
        cls, messages: list[dict[str, Any]], num_ctx: int, predict_tokens: int
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Keep the prompt inside num_ctx instead of letting Ollama silently drop its head.

        Ollama truncates overflowing prompts from the *start*, which discards the
        system prompt and grounding evidence first. Trim deliberately instead:
        oldest history turns, then the middle of the oversized system prompt,
        then the middle of the final user turn as a last resort.
        """
        budget = max(512, num_ctx - predict_tokens - cls._CONTEXT_SAFETY_TOKENS)
        fitted = [dict(m) for m in messages]

        def total() -> int:
            return sum(
                cls._estimate_tokens(str(message.get("content") or ""))
                + (cls._estimate_tokens(json.dumps(message["tool_calls"]))
                   if message.get("tool_calls") else 0)
                for message in fitted
            )

        report = {"budgetTokens": budget, "estimatedTokens": total(), "droppedTurns": 0, "trimmed": []}
        if report["estimatedTokens"] <= budget:
            return fitted, report

        def latest_user() -> int:
            return next((i for i in range(len(fitted) - 1, -1, -1)
                         if fitted[i].get("role") == "user"), len(fitted) - 1)

        # Drop old conversation turns as units and keep the current request.
        while total() > budget:
            user = latest_user()
            first = next((i for i, m in enumerate(fitted[:user]) if m.get("role") != "system"), None)
            if first is None:
                break
            end = next((i for i in range(first + 1, user)
                        if fitted[i].get("role") in {"user", "system"}), user)
            del fitted[first:end]
            report["droppedTurns"] += end - first

        # Drop older tool batches as units to keep calls and replies paired.
        while total() > budget:
            rounds = [i for i in range(latest_user() + 1, len(fitted))
                      if fitted[i].get("tool_calls")]
            if len(rounds) <= 1:
                break
            start, end = rounds[:2]
            del fitted[start:end]
            report["droppedTurns"] += end - start

        # Keep instructions above supplemental context and retain the newest
        # tool reply even if its contents need clipping.
        for role in ("system", "tool", "user"):
            candidates = [i for i, message in enumerate(fitted) if message.get("role") == role]
            for index in sorted(candidates, key=lambda i: len(str(fitted[i].get("content") or "")),
                                reverse=True):
                overflow = total() - budget
                if overflow <= 0:
                    break
                content = str(fitted[index].get("content") or "")
                tokens = cls._estimate_tokens(content)
                allowed = max(256 if role in {"system", "user"} else 96, tokens - overflow)
                if allowed < tokens:
                    fitted[index]["content"] = cls._truncate_middle(content, allowed)
                    label = "latest_message" if role == "user" else role
                    if label not in report["trimmed"]:
                        report["trimmed"].append(label)
        report["estimatedTokens"] = total()
        return fitted, report

    def _context_length(self) -> int:
        # A *fixed* num_ctx is deliberate: Ollama reloads the runner whenever
        # num_ctx changes, which costs seconds per request on consumer GPUs.
        return int(self.config.get("execution", {}).get("initial_context_length", 8192))

    def _build_chat_body(
        self,
        tag: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float,
        scale_cfg: Any,
        *,
        stream: bool,
        think: bool | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: str | dict[str, Any] | None = None,
        runtime_options: RuntimeOptions | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        think_on = scale_cfg.think_enabled if think is None else think
        expansion = scale_cfg.predict_expansion if think_on else 0
        num_ctx = runtime_options.num_ctx if runtime_options and runtime_options.num_ctx else self._context_length()
        predict_tokens = max(1, min(int(max_tokens) + expansion, 8192, num_ctx // 2))
        schema_tokens = self._estimate_tokens(json.dumps(tools)) if tools else 0
        fitted, report = self.fit_messages(messages, num_ctx, predict_tokens + schema_tokens)
        effective_temp = (
            scale_cfg.temperature_override
            if scale_cfg.temperature_override is not None and think_on
            else float(temperature)
        )
        body: dict[str, Any] = {
            "model": tag,
            "messages": fitted,
            "stream": stream,
            "keep_alive": self.config.get("execution", {}).get("model_keep_alive", "5m"),
            "options": {
                "num_ctx": num_ctx,
                "num_predict": predict_tokens,
                "temperature": effective_temp,
                "top_p": 0.95 if think_on else 0.9,
                "repeat_penalty": 1.05,
            },
        }
        if self._supports_thinking(tag):
            body["think"] = bool(think_on)
        if runtime_options and runtime_options.num_gpu is not None:
            body["options"]["num_gpu"] = runtime_options.num_gpu
        if tools:
            body["tools"] = tools
        if response_format:
            body["format"] = response_format
        return body, report

    @classmethod
    def _with_reasoning_notes(
        cls, messages: list[dict[str, Any]], thinking: str
    ) -> list[dict[str, Any]]:
        """Carry a cut-off reasoning pass into a direct-answer pass.

        Notes are appended to the *last* user turn so the prompt prefix (system
        prompt + history) stays byte-identical and Ollama reuses its KV cache.
        """
        notes = thinking.strip()
        if len(notes) > cls._NOTES_CHAR_LIMIT:
            notes = "…" + notes[-cls._NOTES_CHAR_LIMIT:]
        updated = [dict(m) for m in messages]
        suffix = (
            "\n\n[LocalMind: your private reasoning pass hit its budget. Draft notes follow; "
            "do not repeat them, answer the request directly and completely now.]\n" + notes
            if notes else
            "\n\n[LocalMind: answer directly and completely now without extended deliberation.]"
        )
        for message in reversed(updated):
            if message.get("role") == "user":
                message["content"] = str(message.get("content") or "") + suffix
                break
        return updated

    def _stream_body(self, body: dict[str, Any]) -> Iterator[str]:
        """Stream one Ollama /api/chat call, retrying once without `think` on HTTP 400."""
        timeout = httpx.Timeout(
            float(self.config.get("execution", {}).get("request_timeout_seconds", 300)),
            connect=5.0,
        )
        for attempt in range(2):
            try:
                with httpx.stream(
                    "POST", f"{self.base_url}/api/chat", json=body, timeout=timeout, trust_env=False
                ) as response:
                    if response.status_code == 400 and "think" in body and attempt == 0:
                        body = {k: v for k, v in body.items() if k != "think"}
                        continue
                    if response.status_code >= 400:
                        detail = response.read().decode("utf-8", errors="replace").strip()
                        raise RuntimeUnavailable(
                            f"Ollama streaming failed ({response.status_code}): {detail or response.reason_phrase}"
                        )
                    for line in response.iter_lines():
                        if line.strip():
                            yield line
                    return
            except httpx.HTTPError as exc:
                raise RuntimeUnavailable(f"Ollama streaming failed: {exc}") from exc

    @staticmethod
    def _latest_user_text(messages: list[dict[str, Any]]) -> str:
        """Score reasoning effort on the user's request only.

        System prompts carry evidence JSON, memory and code excerpts; scoring
        them inflates every request to deep reasoning and adds tens of seconds.
        """
        for message in reversed(messages):
            if message.get("role") == "user":
                return str(message.get("content") or "")
        return ""

    def _chat_request(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._request("POST", "/api/chat", json=body)
        except RuntimeUnavailable as exc:
            if "400" in str(exc) and "think" in body:
                return self._request(
                    "POST", "/api/chat", json={k: v for k, v in body.items() if k != "think"}
                )
            raise

    def chat(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 512,
        temperature: float = 0.2,
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: str | dict[str, Any] | None = None,
        reasoning_scale: float | int | str | None = None,
        reasoning_effort: str | None = None,
        task_category: str = "general",
        runtime_options: RuntimeOptions | None = None,
    ) -> dict[str, Any]:
        tag, alias, profile = self._resolve(model_id)
        if profile and profile.get("type") == "embedding":
            raise ValueError(f"{tag} is an embedding model and cannot serve chat requests.")
        self._enter_generation(alias)
        started = time.perf_counter()
        try:
            scale_cfg = NeuralReasoningScale.resolve_scale(
                reasoning_scale if reasoning_scale is not None else reasoning_effort,
                prompt=self._latest_user_text(messages),
                task_category=task_category,
                base_temperature=float(temperature),
                base_max_tokens=int(max_tokens),
            )
            body, _context = self._build_chat_body(
                tag, messages, max_tokens, temperature, scale_cfg,
                stream=False, tools=tools, response_format=response_format, runtime_options=runtime_options,
            )
            result = self._chat_request(body)
            first_message = result.get("message", {}) or {}
            if (
                body.get("think")
                and not str(first_message.get("content") or "").strip()
                and not first_message.get("tool_calls")
            ):
                # The model spent its whole budget thinking. Answer directly,
                # reusing its notes, instead of failing the request.
                retry_body, _ = self._build_chat_body(
                    tag,
                    self._with_reasoning_notes(messages, str(first_message.get("thinking") or "")),
                    max(int(max_tokens), 512), temperature, scale_cfg,
                    stream=False, think=False, tools=tools, response_format=response_format,
                    runtime_options=runtime_options,
                )
                retry = self._chat_request(retry_body)
                retry_message = dict(retry.get("message", {}) or {})
                if first_message.get("thinking"):
                    retry_message["thinking"] = first_message["thinking"]
                retry["message"] = retry_message
                retry["prompt_eval_count"] = int(result.get("prompt_eval_count", 0)) + int(retry.get("prompt_eval_count", 0))
                retry["eval_count"] = int(result.get("eval_count", 0)) + int(retry.get("eval_count", 0))
                retry["eval_duration"] = float(result.get("eval_duration", 0)) + float(retry.get("eval_duration", 0))
                result = retry
            elapsed = max(time.perf_counter() - started, 0.000001)
            prompt_tokens = int(result.get("prompt_eval_count", 0))
            completion_tokens = int(result.get("eval_count", 0))
            eval_duration = float(result.get("eval_duration", 0)) / 1_000_000_000

            raw_text = result.get("message", {}).get("content", "")
            clean_resp, thought_text, thought_tokens = extract_reasoning(raw_text, result.get("message"))

            msg_payload = dict(result.get("message", {}))
            msg_payload["content"] = clean_resp
            if thought_text:
                msg_payload["reasoning_content"] = thought_text

            return {
                "response": clean_resp,
                "thought": thought_text or None,
                "reasoningContent": thought_text or None,
                "reasoningScale": {
                    "scale": scale_cfg.scale,
                    "effort": scale_cfg.effort,
                    "budget": scale_cfg.thinking_budget,
                    "thinkingTokens": thought_tokens,
                },
                "message": msg_payload,
                "model": tag,
                "promptTokens": prompt_tokens,
                "completionTokens": completion_tokens,
                "totalTokens": prompt_tokens + completion_tokens,
                "latencyTps": round(completion_tokens / eval_duration, 2)
                if eval_duration
                else None,
                "durationMs": round(elapsed * 1000),
                "done": bool(result.get("done", False)),
            }
        finally:
            self._leave_generation(alias)

    def generate(
        self,
        model_id: str,
        prompt: str,
        max_tokens: int = 512,
        temperature: float = 0.2,
        *,
        reasoning_scale: float | int | str | None = None,
        reasoning_effort: str | None = None,
        task_category: str = "general",
    ) -> dict[str, Any]:
        return self.chat(
            model_id,
            [{"role": "user", "content": prompt}],
            max_tokens,
            temperature,
            reasoning_scale=reasoning_scale,
            reasoning_effort=reasoning_effort,
            task_category=task_category,
        )

    def generate_stream(
        self,
        model_id: str,
        prompt: str,
        max_tokens: int = 512,
        temperature: float = 0.2,
        *,
        reasoning_scale: float | int | str | None = None,
        reasoning_effort: str | None = None,
        task_category: str = "general",
    ) -> Iterator[str]:
        yield from self.chat_stream(
            model_id,
            [{"role": "user", "content": prompt}],
            max_tokens,
            temperature,
            reasoning_scale=reasoning_scale,
            reasoning_effort=reasoning_effort,
            task_category=task_category,
        )

    def chat_stream(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 512,
        temperature: float = 0.2,
        *,
        tools: list[dict[str, Any]] | None = None,
        reasoning_scale: float | int | str | None = None,
        reasoning_effort: str | None = None,
        task_category: str = "general",
        runtime_options: RuntimeOptions | None = None,
    ) -> Iterator[str]:
        tag, alias, profile = self._resolve(model_id)
        if profile and profile.get("type") == "embedding":
            raise ValueError(f"{tag} is an embedding model and cannot stream chat.")
        self._enter_generation(alias)
        try:
            scale_cfg = NeuralReasoningScale.resolve_scale(
                reasoning_scale if reasoning_scale is not None else reasoning_effort,
                prompt=self._latest_user_text(messages),
                task_category=task_category,
                base_temperature=float(temperature),
                base_max_tokens=int(max_tokens),
            )
            body, context_report = self._build_chat_body(
                tag, messages, max_tokens, temperature, scale_cfg, stream=True, tools=tools,
                runtime_options=runtime_options,
            )
            if context_report["droppedTurns"] or context_report["trimmed"]:
                yield json.dumps({"localmind": {"event": "context_fitted", **context_report}})
            if not body.get("think"):
                yield from self._stream_body(body)
                return

            # Thinking pass with an enforced budget. Ollama has no native
            # thinking-token cap, so count streamed thinking chunks (one chunk is
            # ~one token) and cut the pass off once the budget is spent.
            budget = max(1, scale_cfg.thinking_budget)
            thinking_parts: list[str] = []
            answered = False
            cutoff_reason = ""
            stream = self._stream_body(body)
            try:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        yield line
                        continue
                    message = event.get("message") or {}
                    if message.get("content") or message.get("tool_calls"):
                        answered = True
                    elif message.get("thinking"):
                        thinking_parts.append(str(message["thinking"]))
                    if event.get("error"):
                        yield line
                        return
                    if event.get("done") and not answered:
                        cutoff_reason = "no_answer"
                        break
                    yield line
                    if not answered and len(thinking_parts) >= budget:
                        cutoff_reason = "budget"
                        break
            finally:
                # Closing the HTTP stream makes Ollama abort the in-flight generation.
                stream.close()
            if not cutoff_reason:
                return
            yield json.dumps({"localmind": {
                "event": "reasoning_cutoff", "reason": cutoff_reason,
                "thinkingTokens": len(thinking_parts), "budget": budget,
            }})
            answer_body, _ = self._build_chat_body(
                tag,
                self._with_reasoning_notes(messages, "".join(thinking_parts)),
                max(int(max_tokens), 512), temperature, scale_cfg,
                stream=True, think=False, tools=tools, runtime_options=runtime_options,
            )
            yield from self._stream_body(answer_body)
        finally:
            self._leave_generation(alias)

    def embed(self, model_id: str, inputs: list[str]) -> dict[str, Any]:
        tag, alias, profile = self._resolve(model_id)
        if profile and profile.get("type") != "embedding":
            raise ValueError(f"{tag} is a chat model and is not configured for embeddings.")
        if not inputs or any(not isinstance(item, str) for item in inputs):
            raise ValueError("Embedding input must be a non-empty list of strings.")
        self._enter_generation(alias)
        try:
            result = self._request(
                "POST", "/api/embed", json={"model": tag, "input": inputs, "truncate": True}
            )
            vectors = result.get("embeddings", [])
            return {
                "model": tag,
                "embeddings": vectors,
                "dimensions": len(vectors[0]) if vectors else 0,
            }
        finally:
            self._leave_generation(alias)

    @staticmethod
    def gpu_available() -> bool:
        executable = shutil.which("nvidia-smi")
        if not executable:
            return False
        try:
            result = subprocess.run(
                [executable, "--query-gpu=name", "--format=csv,noheader"],
                check=True,
                capture_output=True,
                text=True,
                timeout=3,
            )
            return bool(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            return False

    def runtime_status(self) -> dict[str, Any]:
        try:
            self._request("GET", "/api/version", timeout=5)
            processes = self._processes()
            gpu = self.gpu_available()
            gpu_inference = any(model.get("size_vram", 0) > 0 for model in processes.values())
            cpu_offloading = any(
                model.get("size_vram", 0) < model.get("size", 0) for model in processes.values()
            )
            return {
                "ollamaAvailable": True,
                "ollamaBaseUrl": self.base_url,
                "ollamaVersion": self._request("GET", "/api/version", timeout=5).get("version"),
                "nvidiaGpuDetected": gpu,
                "gpuInferenceAvailable": gpu_inference,
                "usingCpuOffload": cpu_offloading,
                "activeGenerations": sum(self._active.values()),
                "loadedModels": list(processes),
                "localOnly": True,
                "cloudFallbackAllowed": False,
            }
        except RuntimeUnavailable:
            return {
                "ollamaAvailable": False,
                "ollamaBaseUrl": self.base_url,
                "ollamaVersion": None,
                "gpuInferenceAvailable": False,
                "nvidiaGpuDetected": self.gpu_available(),
                "usingCpuOffload": False,
                "activeGenerations": sum(self._active.values()),
                "loadedModels": [],
                "localOnly": True,
                "cloudFallbackAllowed": False,
            }


runtime_manager = ModelRuntimeManager()
