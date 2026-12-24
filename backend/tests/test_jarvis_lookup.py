import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.jarvis import agent, history, lookup, repository
from backend.main import app
from backend.router.engine import router_engine
from backend.runtime.manager import RuntimeUnavailable, runtime_manager

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "home" / "lanterna"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "README.md").write_text("# Lanterna\n\nLanterna dims the lamps at sunset for the whole house.\n")
    (root / "src/schedule.py").write_text("import time\n\n\ndef next_dimming(now):\n    return now + 3600\n")
    (root / "src/main.py").write_text("from schedule import next_dimming\n\nprint(next_dimming(0))\n")
    (root / "docs/notes.md").write_text("next_dimming next_dimming next_dimming is described here.\n")
    (root / ".env").write_text("next_dimming=hidden\n")
    (root / "credentials.txt").write_text("next_dimming hidden\n")
    (root / "settings.ini").write_text("password=SuperSecret123\n")
    return root


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(router_engine, "resolve_route", lambda *_a, **_k: {
        "selectedModelId": "general", "modelName": "local model",
    })


def test_search_puts_the_definition_first_and_skips_private_files(project):
    found = lookup.search(project, "where is next_dimming implemented?")
    assert found[0].path == "src/schedule.py" and "return now + 3600" in found[0].text
    assert {item.path for item in found} == {"src/schedule.py", "src/main.py", "docs/notes.md"}
    assert lookup.search(project, "please explain how this works") == []


def test_mentions_read_named_files_and_nothing_private(project, tmp_path):
    root, found = lookup.mentioned("compare @src/main.py with @settings.ini. Mail me@src/main.py", project)
    assert root == project and [item.path for item in found] == ["src/main.py", "settings.ini"]
    assert found[0].complete and "SuperSecret123" not in found[1].text
    for hidden in ("@.env", "@credentials.txt", "@missing.py", "@../../outside"):
        assert lookup.mentioned(hidden, project) == (None, [])
    (project / "link.py").symlink_to("/etc/hostname")
    assert lookup.mentioned("@link.py", project) == (None, [])
    # From another folder, a full path still finds its own checkout.
    other = tmp_path / "other"
    other.mkdir()
    assert lookup.mentioned(f"@{project}/src/main.py", other)[0] == project


def test_attached_file_reaches_the_model_after_the_conversation(project, offline, monkeypatch):
    prompts = []

    def generate(_model, messages, *_args, **_kwargs):
        prompts.append(messages)
        yield {"event": "token", "text": "It adds an hour."}
        yield {"event": "usage", "prompt_tokens": 9, "completion_tokens": 4}

    monkeypatch.setattr(agent, "stream_coding_turn", generate)
    request = {"workspace_path": str(project), "session_id": str(uuid4())}
    first = client.post("/api/jarvis/chat", json={**request, "prompt": "what does @src/schedule.py do?"}).json()
    assert "attached file: src/schedule.py" in first["context_used"]
    client.post("/api/jarvis/chat", json={**request, "prompt": "and @src/main.py?"}).raise_for_status()
    assert "return now + 3600" in prompts[0][-2]["content"]
    assert "print(next_dimming(0))" in prompts[1][-2]["content"]
    # The instructions stay identical, so the model's cache survives the next turn.
    assert prompts[0][0] == prompts[1][0]
    assert [item["role"] for item in prompts[1]] == ["system", "user", "assistant", "system", "user"]


@pytest.mark.parametrize("prompt", [
    "understand the system - lanterna and give me the thoughts you have",
    "tell me about lanterna",
    "how does the lanterna schedule work?",
])
def test_naming_a_checkout_is_enough_to_read_it(project, monkeypatch, prompt):
    home = project.parent
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert repository.resolve(prompt, home, None).root == project
    assert repository.resolve("Buy lanterna oil tomorrow", home, None) is None
    assert repository.resolve("how much disk space does lanterna use", home, None) is None


def test_history_window_moves_in_steps():
    starts = [total - history.recent_window(total) for total in range(0, 32, 2)]
    assert starts == [0] * 9 + [6] * 3 + [12] * 3 + [18]
    assert max(history.recent_window(total) for total in range(200)) == 17


def stream(*parts, tool_calls=None):
    for part in parts:
        yield json.dumps({"message": {"content": part}})
    yield json.dumps({"message": {"tool_calls": tool_calls or []}, "done": True, "prompt_eval_count": 1, "eval_count": 1})


def test_project_answers_stream_and_text_tool_calls_stay_hidden(project, monkeypatch):
    turns = [stream('{"name": "filesystem.read", ', '"arguments": {"path": "src/main.py"}}'),
             stream("It ", "prints ", "a time.")]
    monkeypatch.setattr(runtime_manager, "chat_stream", lambda *_a, **_k: turns.pop(0))
    events = list(agent.stream_coding_turn("general", [{"role": "user", "content": "hi"}], 100, str(project)))
    assert [event["event"] for event in events] == ["tool", "token", "token", "token", "usage"]
    assert "".join(event["text"] for event in events if event["event"] == "token") == "It prints a time."


def test_grounded_answer_streams_but_replaces_a_false_denial(project):
    evidence = repository.inspect(project)

    def events(*texts):
        for text in texts:
            yield {"event": "token", "text": text}
        yield {"event": "usage", "prompt_tokens": 1, "completion_tokens": 1}

    long = ["Lanterna dims lamps. " * 13, "More. ", "End."]
    shown = [event for event in repository.grounded_events(events(*long), evidence, overview=True)]
    assert [event.get("text") for event in shown[:3]] == long
    assert "Local files inspected" in shown[3]["text"] and shown[4]["event"] == "usage"
    text = "".join(event.get("text", "") for event in repository.grounded_events(
        events("I cannot ", "access your local repository. ", "x" * 300, "Try GitHub."), evidence))
    assert text == evidence.summary()

    def broken():
        yield {"event": "token", "text": "Half an answer"}
        raise RuntimeUnavailable("stopped")

    text = "".join(event.get("text", "") for event in repository.grounded_events(broken(), evidence))
    assert text.startswith("Half an answer\n\nThe local model couldn’t complete") and "Lanterna" in text
