import json
from array import array
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from backend.jarvis import system
from backend.runtime.manager import ModelRuntimeManager, RuntimeOptions
from backend.runtime.reasoning import NeuralReasoningScale
from scripts import jarvis_cli, jarvis_voice, jarvis_workflows


def test_runtime_overrides_apply_to_ollama_without_altering_defaults():
    manager = ModelRuntimeManager()
    messages = [{"role": "user", "content": "Hello"}]
    scale = NeuralReasoningScale.resolve_scale("off")
    body, _ = manager._build_chat_body(
        "qwen3.5:4b", messages, 100, 0.2, scale, stream=True,
        runtime_options=RuntimeOptions(num_ctx=4096, num_gpu=0),
    )
    assert body["options"]["num_ctx"] == 4096
    assert body["options"]["num_gpu"] == 0
    defaults, _ = manager._build_chat_body("qwen3.5:4b", messages, 100, 0.2, scale, stream=False)
    assert defaults["options"]["num_ctx"] == manager._context_length()
    assert "num_gpu" not in defaults["options"]
    with pytest.raises(ValidationError):
        RuntimeOptions(num_ctx=100000, num_gpu=True)


def test_desktop_preparation_only_warms_an_unloaded_model(monkeypatch, capsys):
    monkeypatch.setattr(jarvis_cli, "ensure_backend", lambda *, on_start: on_start(1234))
    fast = {"name": "qwen3.5:2b", "roleAlias": "fast", "status": "unloaded"}
    request = Mock(return_value=[fast, {"name": "qwen3.5:4b", "status": "loaded"}])
    monkeypatch.setattr(jarvis_cli, "request", request)
    assert jarvis_cli.prepare_desktop() == 0
    request.assert_called_once_with("/api/models", timeout=3)

    request.reset_mock()
    request.return_value = [fast]
    assert jarvis_cli.prepare_desktop() == 0
    request.assert_called_with("/api/models/fast/load?warm=true", {}, timeout=300)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events[-1] == {"event": "model", "name": "qwen3.5:2b"}


def test_warming_model_uses_chat_context_and_a_short_lease(monkeypatch):
    manager = ModelRuntimeManager()
    monkeypatch.setattr(manager, "_resolve", lambda _: ("qwen3.5:2b", "fast", {"type": "chat"}))
    monkeypatch.setattr(manager, "get_model", lambda _: {})
    request = Mock()
    monkeypatch.setattr(manager, "_request", request)
    manager.load_model("fast", warm=True)
    payload = request.call_args.kwargs["json"]
    assert payload["options"]["num_ctx"] == manager._context_length()
    assert payload["keep_alive"] == "30s"


def test_voice_detects_pause_and_streams_prose_without_fenced_code():
    gate = jarvis_voice.SilenceGate()
    quiet = bytes(jarvis_voice.FRAME_SAMPLES * 2)
    loud = array("h", [900] * jarvis_voice.FRAME_SAMPLES).tobytes()
    assert not any(gate.feed(quiet) for _ in range(15))
    assert not gate.feed(loud) and not gate.feed(loud)
    assert not any(gate.feed(quiet) for _ in range(9))
    assert gate.feed(quiet)

    speech = jarvis_voice.SpeechBuffer()
    assert speech.feed("The calculator is ready. ") == ["The calculator is ready."]
    assert speech.feed("\n``") == []
    assert speech.feed("`sh\nqml6 Main.qml\n```\nPress Enter") == []
    assert speech.feed(" to calculate.", final=True) == ["Press Enter to calculate."]


def test_desktop_speech_starts_before_a_long_first_sentence_finishes():
    speech = jarvis_voice.SpeechBuffer(first_chunk_chars=38)
    assert speech.feed("The sky looks blue because ") == []
    assert speech.feed("shorter wavelengths of light ") == ["The sky looks blue because shorter"]
    assert speech.feed("scatter strongly.", final=True) == ["wavelengths of light scatter strongly."]


def test_local_skill_install_and_scheduled_evidence_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    source = tmp_path / "SKILL.md"
    source.write_text("---\nname: concise-report\ndescription: Summarize the facts\n---\nUse three bullets.\n")
    skill = jarvis_workflows.install_skill(source)
    assert jarvis_workflows.list_skills() == [skill]
    assert "Use three bullets." in jarvis_workflows.skill_context(jarvis_workflows.get_skill(skill.name))
    with pytest.raises(FileExistsError):
        jarvis_workflows.install_skill(source)
    with pytest.raises(ValueError):
        jarvis_workflows.get_skill("../concise-report")

    clock = [1000.]
    monkeypatch.setattr(jarvis_workflows.time, "time", lambda: clock[0])
    monkeypatch.setattr(system, "inspect", lambda category: {"category": category, "ok": True})
    jarvis_workflows.create_schedule("health-digest", jarvis_workflows.interval_seconds("5m"), "health", "Summarize")
    assert jarvis_workflows.run_schedule() is None
    clock[0] += 301
    result = jarvis_workflows.run_schedule(summarize=lambda brief, evidence: brief + " " + evidence["category"])
    assert result["summary"] == "Summarize health"
    assert jarvis_workflows.show_schedule("health-digest")["last_result"] == result
    assert jarvis_workflows.run_schedule() is None
    jarvis_workflows.set_schedule_enabled("health-digest", False)
    clock[0] += 301
    assert jarvis_workflows.run_schedule() is None


def test_one_shot_ask_exports_reply_and_usage(monkeypatch, capsys):
    monkeypatch.setattr(jarvis_cli, "git_context", lambda: "")
    monkeypatch.setattr(jarvis_cli, "read_stdin", lambda: "")
    monkeypatch.setattr(jarvis_cli, "current_workspace_id", lambda: "test-workspace")

    def request(path, payload, **kwargs):
        assert path == "/api/jarvis/chat"
        assert payload["runtime_options"] == {"num_ctx": 4096, "num_gpu": 0}
        assert payload["chat_model"] == "fast" and payload["stream"] is False
        return {"response": "Ready", "model": "qwen3.5:2b", "thought": "internal",
                "usage": {"prompt_tokens": 12, "completion_tokens": 2}}

    monkeypatch.setattr(jarvis_cli, "request", request)
    assert jarvis_cli.ask_once(["--json", "--num-ctx", "4096", "--num-gpu", "0",
                                "--model", "fast", "Ready?"]) == 0
    response = json.loads(capsys.readouterr().out)
    assert response["response"] == "Ready"
    assert response["usage"]["total_tokens"] == 14
    assert "thought" not in response
