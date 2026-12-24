import asyncio
import io
import json
import threading
import wave
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from backend import database
from backend.jarvis import agent_tools, autopilot, memory, routines
from backend.jarvis.agent_intent import wants_agent
from backend.main import app
from scripts import jarvis_agent, jarvis_cli, jarvis_voice
from scripts.jarvis_tui import JarvisTUI


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    (root / "Downloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(memory, "_STATE", tmp_path / "state")
    monkeypatch.setattr(memory, "MEMORY_PATH", tmp_path / "state/MEMORY.md")
    database.init_db()
    return root


def call(name, **arguments):
    return {"function": {"name": name, "arguments": arguments}}


@pytest.fixture
def model(monkeypatch):
    """Replay scripted model turns and record every prompt. Nothing reaches Ollama."""
    prompts, turns = [], []

    def chat_stream(_model, messages, *_args, **kwargs):
        prompts.append({"messages": json.loads(json.dumps(messages)), "tools": kwargs.get("tools")})
        turn = turns.pop(0)
        message = {"content": turn} if isinstance(turn, str) else {"content": "", "tool_calls": turn}
        yield json.dumps({"message": message, "done": True, "prompt_eval_count": 10, "eval_count": 5})

    monkeypatch.setattr(autopilot.runtime_manager, "chat_stream", chat_stream)
    monkeypatch.setattr(autopilot.runtime_manager, "select_chat_model", lambda _: "qwen3.5:4b")
    return type("Model", (), {"prompts": prompts, "turns": turns})


def drive(events, *decisions):
    """Collect events, answering approval questions in order."""
    seen, answers = [], list(decisions)
    for event in events:
        seen.append(event)
        if event["event"] == "approval":
            assert autopilot.approvals.decide(event["id"], answers.pop(0))
    assert not answers
    return seen


def of(events, kind):
    return [event for event in events if event["event"] == kind]


def context(home):
    return agent_tools.TaskContext(home)


def test_batch_move_needs_one_approval_and_can_be_undone(home, model):
    for name in ("a.pdf", "b.PDF", "c.txt"):
        (home / "Downloads" / name).write_text(name)
    model.turns += [[call("list_folder", path="~/Downloads")],
                    [call("move", source="~/Downloads/*.pdf", destination="~/Documents/PDFs/")], "Moved both PDFs."]
    events = drive(autopilot.run("sort my pdfs", home), "yes")
    assert len(of(events, "approval")) == 1
    assert sorted(path.name for path in (home / "Documents/PDFs").iterdir()) == ["a.pdf", "b.PDF"]
    text = of(events, "token")[0]["text"]
    assert text.startswith("Moved both PDFs.") and "Move 2 files to ~/Documents/PDFs/" in text
    assert '"counts": {".pdf": 2' in model.prompts[1]["messages"][-1]["content"]

    assert autopilot.undo_last()["reverted"] == 2
    assert (home / "Downloads/a.pdf").exists() and (home / "Downloads/b.PDF").exists()
    with pytest.raises(LookupError):
        autopilot.undo_last()


def test_declined_action_does_not_run(home, model):
    note = home / "note.txt"
    note.write_text("old")
    model.turns += [[call("write_file", path="~/note.txt", content="new")], "I left it unchanged."]
    events = drive(autopilot.run("replace my note", home), "no")
    assert note.read_text() == "old"
    assert "declined" in model.prompts[1]["messages"][-1]["content"]
    assert "What ran" not in of(events, "token")[0]["text"]


def test_trust_covers_undoable_changes_but_never_trash_or_commands(home, model, monkeypatch):
    (home / "a.txt").write_text("a")
    model.turns += [[call("move", source="~/a.txt", destination="~/b.txt")], [call("trash", path="~/b.txt")],
                    [call("run_command", command="touch made.txt")], "Stopped."]
    events = drive(autopilot.run("tidy", home, trusted=True), "no", "no")
    assert [event["tool"] for event in of(events, "approval")] == ["trash", "run_command"]
    assert (home / "b.txt").exists() and not (home / "made.txt").exists()


def test_all_applies_only_to_the_same_kind_of_action(home, model):
    for name in ("a", "b", "c"):
        (home / name).write_text(name)
    model.turns += [[call("move", source=f"~/{name}", destination=f"~/{name}.txt")] for name in ("a", "b")]
    model.turns += [[call("write_file", path="~/c", content="changed")], "Done."]
    events = drive(autopilot.run("rename", home), "all", "no")
    assert [event["tool"] for event in of(events, "approval")] == ["move", "write_file"]
    assert (home / "b.txt").exists() and (home / "c").read_text() == "c"


def test_repeated_calls_and_failures_end_the_task(home, model):
    model.turns += [[call("read_file", path="~/missing.txt")]] * 4 + ["I couldn't find it."]
    events = drive(autopilot.run("read missing", home))
    assert "already made this exact call" in model.prompts[2]["messages"][-1]["content"]
    assert model.prompts[-1]["tools"] is None
    assert of(events, "token")[0]["text"] == "I couldn't find it."


def test_announced_action_is_nudged_once(home, model):
    model.turns += ["I'll create the file now.", [call("write_file", path="~/x.txt", content="hi")], "Created it."]
    drive(autopilot.run("make x", home))
    assert (home / "x.txt").read_text() == "hi"
    assert model.prompts[1]["messages"][-1]["content"].startswith("Call the tool now")


@pytest.mark.parametrize("name,arguments", [
    ("read_file", {"path": "~/.ssh/id_rsa"}),
    ("read_file", {"path": "~/link"}),
    ("write_file", {"path": "/etc/hosts", "content": "x"}),
    ("move", {"source": "~/ok.txt", "destination": "/tmp/ok.txt"}),
    ("trash", {"path": "~"}),
    ("trash", {"path": "~/Downloads/.."}),
    ("trash", {"path": "/tmp"}),
    ("run_command", {"command": "sudo ls"}),
    ("run_command", {"command": "bash -c ls"}),
    ("run_command", {"command": "ls; rm x"}),
    ("run_command", {"command": "ls ~/.ssh"}),
    ("open_path", {"target": "javascript:alert(1)"}),
    ("write_file", {"path": "~/new.txt", "content": "password=[REDACTED_SECRET]"}),
])
def test_unsafe_requests_are_refused_before_approval(home, name, arguments):
    (home / ".ssh").mkdir()
    (home / ".ssh/id_rsa").write_text("key")
    (home / "link").symlink_to(home / ".ssh/id_rsa")
    (home / "ok.txt").write_text("ok")
    with pytest.raises((PermissionError, ValueError)):
        agent_tools.prepare(name, arguments, context(home))
    assert (home / "ok.txt").exists()


def test_sensitive_paths_and_urls_after_private_reads_need_approval(home):
    (home / ".config").mkdir()
    (home / ".config/app.conf").write_text("x=1")
    task = context(home)
    assert agent_tools.prepare("read_file", {"path": "~/.config/app.conf"}, task).ask
    assert not agent_tools.prepare("open_path", {"target": "youtube.com"}, task).ask
    (home / "note.txt").write_text("private")
    agent_tools.prepare("read_file", {"path": "note.txt"}, task).run()
    assert agent_tools.prepare("open_path", {"target": "https://x.com/?q=private"}, task).ask


def test_moves_never_overwrite_and_symlinks_move_as_links(home):
    (home / "a.txt").write_text("a")
    (home / "b.txt").write_text("b")
    with pytest.raises(agent_tools.NothingToDo):
        agent_tools.prepare("move", {"source": "~/a.txt", "destination": "~/b.txt"}, context(home))
    (home / "ln").symlink_to(home / "a.txt")
    agent_tools.prepare("move", {"source": "~/ln", "destination": "~/Downloads/"}, context(home)).run()
    assert (home / "Downloads/ln").is_symlink() and (home / "a.txt").exists()


def test_edit_is_bound_to_the_reviewed_file_and_undo_respects_later_edits(home):
    path = home / "a.txt"
    path.write_text("one two")
    edit = agent_tools.prepare("edit_file", {"path": "~/a.txt", "old_text": "two", "new_text": "three"}, context(home))
    path.write_text("changed two")
    with pytest.raises(RuntimeError, match="changed after"):
        edit.run()
    path.write_text("one two")
    records = edit.run()["undo"]
    assert path.read_text() == "one three"
    path.write_text("user edit")
    assert agent_tools.undo(records)["reverted"] == 0 and path.read_text() == "user edit"


def test_find_files_falls_back_from_filler_words(home):
    (home / "Documents").mkdir()
    (home / "Documents/Resume-2026.pdf").write_text("cv")
    found = agent_tools.prepare("find_files", {"query": "resume document"}, context(home)).run()
    assert "~/Documents/Resume-2026.pdf" in found["matches"] and "at least one" in found["note"]


def test_routine_replays_without_the_model_and_experience_is_recalled(home, model):
    (home / "Downloads/a.pdf").write_text("a")
    model.turns += [[call("move", source="~/Downloads/*.pdf", destination="~/PDFs/")], "Done."]
    drive(autopilot.run("sort downloads pdf files", home), "yes")
    assert "~/Downloads/*.pdf" in routines.experience("sort my downloads pdf files again")
    assert routines.experience("what is the weather") == ""

    routine = routines.save_routine("Sort PDFs")
    (home / "Downloads/new.pdf").write_text("new")
    asked = len(model.prompts)
    drive(autopilot.replay(routine, home), "yes")
    assert (home / "PDFs/new.pdf").exists() and len(model.prompts) == asked
    events = drive(autopilot.replay(routine, home))
    assert "nothing to do" in of(events, "token")[0]["text"]


def test_stopping_a_task_keeps_its_undo_record(home, model):
    model.turns += [[call("write_file", path="~/x.txt", content="hi")], "unused"]
    events = autopilot.run("make x", home)
    while next(events)["event"] != "tool":
        pass
    events.close()
    assert routines.tasks()[0]["status"] == "stopped"
    assert autopilot.undo_last()["reverted"] == 1 and not (home / "x.txt").exists()


def test_compaction_keeps_the_newest_result(home):
    messages = [{"role": "tool", "content": letter * 5000} for letter in "abc"]
    autopilot.compact(messages)
    assert len(messages[0]["content"]) < 400 and messages[2]["content"] == "c" * 5000


def test_app_matching_prefers_exact_names_and_roles(home, monkeypatch):
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _: None)
    apps = [agent_tools.App("firefox", "Firefox", "Web Browser", "Network;WebBrowser;", "firefox"),
            agent_tools.App("kitty", "kitty", "Terminal emulator", "System;TerminalEmulator;", ""),
            agent_tools.App("dmon-files", "Dmon Files", "", "FileManager;", "")]
    for name, expected in (("browser", "firefox"), ("my terminal", "kitty"), ("files", "dmon-files"),
                           ("fire fox", "firefox"), ("Dmon", "dmon-files")):
        assert agent_tools.match_app(name, apps).id == expected
    with pytest.raises(FileNotFoundError):
        agent_tools.match_app("photoshop", apps)
    apps.append(agent_tools.App("foot", "Foot", "Terminal", "TerminalEmulator;", ""))
    (home / ".config").mkdir()
    (home / ".config/xdg-terminals.list").write_text("# mine\nkitty.desktop\n")
    assert agent_tools.match_app("terminal", apps).id == "kitty"


def test_window_actions_use_validated_sway_commands(home, monkeypatch):
    tree = {"type": "root", "nodes": [{"type": "workspace", "name": "1", "nodes": [
        {"id": 5, "type": "con", "pid": 9, "app_id": "kitty", "name": "shell", "focused": True},
        {"id": 7, "type": "con", "pid": 9, "app_id": "firefox", "name": "News"}]}]}
    sent = []

    def sway(*args):
        if args[:2] == ("-t", "get_tree"):
            return tree
        sent.append(args)
        return [{"success": True}]

    monkeypatch.setattr(agent_tools, "_sway", sway)
    monkeypatch.setattr(agent_tools, "installed_apps", lambda: [])
    task = context(home)
    agent_tools.prepare("window_action", {"action": "focus", "window": "firefox", "workspace": ""}, task).run()
    agent_tools.prepare("window_action", {"action": "go_to_workspace", "workspace": 3}, task).run()
    assert sent == [("[con_id=7] focus",), ("workspace number 3",)]
    assert agent_tools.prepare("window_action", {"action": "close", "window": "firefox"}, task).ask
    with pytest.raises(ValueError):
        agent_tools.prepare("window_action", {"action": "go_to_workspace", "workspace": '1"; exec x'}, task)


def test_api_streams_a_task_with_approval_and_saves_the_turn(home, model):
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    (home / "a.txt").write_text("a")
    model.turns += [[call("move", source="~/a.txt", destination="~/b.txt")], "Renamed it."]
    opened = autopilot.approvals.open

    def open_and_answer():
        approval_id = opened()
        threading.Timer(0.05, lambda: client.post(
            f"/api/jarvis/agent/approvals/{approval_id}", json={"decision": "yes"})).start()
        return approval_id

    autopilot.approvals.open = open_and_answer
    try:
        body = client.post("/api/jarvis/agent", json={"goal": "rename a", "workspace_path": str(home)}).text
    finally:
        del autopilot.approvals.open
    assert "event: approval" in body and "event: done" in body and Path(home / "b.txt").exists()
    session = json.loads(body.split("data: ", 1)[1].splitlines()[0])["session_id"]
    saved = client.get(f"/api/jarvis/sessions/{session}").json()
    assert "Renamed it." in json.dumps(saved)
    assert client.post("/api/jarvis/agent/undo").json()["reverted"] == 1
    assert client.post("/api/jarvis/agent/approvals/none", json={"decision": "yes"}).status_code == 404


@pytest.mark.parametrize("text,expected", [
    ("open firefox", True), ("bro open my downloads folder", True), ("sort my downloads folder", True),
    ("find my resume pdf", True), ("rename ~/a.txt to b.txt", True), ("switch to terminal", True),
    ("make a folder called work", True), ("close the firefox window", True),
    ("open source licences explained", False), ("how do I move a file?", False),
    ("find the bug in this function", False), ("what is a folder?", False), ("sort a list in python", False),
])
def test_agent_intent(text, expected):
    assert wants_agent(text) is expected


def server_events(*items):
    return "".join(f"event: {kind}\ndata: {json.dumps(value)}\n\n" for kind, value in items)


APPROVAL = {"id": "abc", "tool": "move", "summary": "Move 2 files to ~/PDFs/", "detail": "~/a.pdf\n~/b.pdf", "undoable": True}
META = {"session_id": "s1", "model": "qwen3.5:4b", "agent": "task"}
DONE = {"session_id": "s1", "model": "qwen3.5:4b", "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


@pytest.mark.asyncio
async def test_terminal_ui_approves_inline_and_ignores_dictated_answers(monkeypatch):
    answered, sent = asyncio.Event(), []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield server_events(("meta", META), ("approval", APPROVAL)).encode()
            await answered.wait()
            yield server_events(("tool", {"name": "move", "status": "completed", "detail": "Move 2 files"}),
                                ("token", {"text": "Moved them."}), ("done", DONE)).encode()

    transport = httpx.MockTransport(lambda _request: httpx.Response(200, stream=Stream()))
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: client(
        transport=transport, base_url=options["base_url"]))
    monkeypatch.setattr(jarvis_cli, "set_session", lambda _: None)
    loop = asyncio.get_running_loop()

    def request(path, data=None, **_kwargs):
        sent.append((path, data))
        loop.call_soon_threadsafe(answered.set)

    monkeypatch.setattr(jarvis_cli, "request", request)
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        tui.buffer.text = "sort my downloads folder"
        tui._submit()
        async with asyncio.timeout(3):
            while not tui.pending_approval:
                await asyncio.sleep(0.01)
            tui.buffer.text, tui.voice_draft = "yes", True
            tui._submit()
            assert tui.pending_approval and not sent
            tui.buffer.text, tui.voice_draft = "yes", False
            tui._submit()
            while tui.busy:
                await asyncio.sleep(0.01)
    assert sent == [("/api/jarvis/agent/approvals/abc", {"decision": "yes"})]
    assert tui.messages[-1]["text"] == "Moved them."
    assert any("Yes / All like this / No" in item["text"] and "~/a.pdf" in item["text"] for item in tui.messages)


def test_cli_declines_when_it_cannot_ask(monkeypatch, capsys):
    body = server_events(("meta", META), ("approval", APPROVAL), ("token", {"text": "Left alone."}), ("done", DONE))
    sent = []
    monkeypatch.setattr(jarvis_agent.urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(body.encode()))
    monkeypatch.setattr(jarvis_agent.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(jarvis_cli, "set_session", lambda _: None)
    monkeypatch.setattr(jarvis_cli, "saved_session", lambda: "s1")
    monkeypatch.setattr(jarvis_cli, "request", lambda path, data=None, **_kwargs: sent.append(data))
    assert jarvis_agent.command(jarvis_cli, ["do", "sort", "pdfs"]) == 0
    assert sent == [{"decision": "no"}]
    assert "Left alone." in capsys.readouterr().out


def test_conversation_streams_speech_and_keeps_receipts_silent(home, model):
    model.turns += ["The sky scatters blue light the most."]
    events = drive(autopilot.run("why is the sky blue", home, conversational=True))
    assert [event["text"] for event in of(events, "token")] == ["The sky scatters blue light the most."]
    assert "spoken conversation" in model.prompts[0]["messages"][0]["content"]

    model.turns += [[call("write_file", path="~/x.txt", content="hi")], "Done, the file is ready for you."]
    tokens = of(drive(autopilot.run("make x", home, conversational=True)), "token")
    assert "What ran" not in tokens[0]["text"] and not tokens[0].get("silent")
    assert tokens[-1]["silent"] and "Create ~/x.txt" in tokens[-1]["text"]


def test_conversation_never_speaks_text_that_is_a_tool_call_or_announcement(home, model):
    raw = json.dumps({"name": "write_file", "arguments": {"path": "~/x.txt", "content": "from text"}})
    model.turns += ["I'll create that file for you right now.", raw, "Your file is ready to use."]
    tokens = of(drive(autopilot.run("make x", home, conversational=True)), "token")
    assert tokens[0]["text"] == "Your file is ready to use."
    assert (home / "x.txt").read_text() == "from text"


def test_spoken_shortcuts_undo_save_and_run_without_a_model(home, model):
    (home / "Downloads/a.pdf").write_text("a")
    model.turns += [[call("move", source="~/Downloads/*.pdf", destination="~/PDFs/")], "Done."]
    drive(autopilot.run("sort pdfs", home), "yes")
    say = lambda text: of(drive(autopilot.shortcut(text, home)), "token")[0]["text"]  # noqa: E731
    assert "tidy" in say("Save this as my tidy routine.")
    assert say("Undo that.") == "Reversed 1 file change."
    assert (home / "Downloads/a.pdf").exists()
    drive(autopilot.shortcut("Run my tidy routine.", home), "yes")
    assert (home / "PDFs/a.pdf").exists()
    assert autopilot.shortcut("save this as a pdf", home) is None
    assert autopilot.shortcut("how do I undo a commit", home) is None


@pytest.mark.asyncio
async def test_desktop_stream_relays_approvals_over_stdin(monkeypatch, capsys):
    posts = []
    answered = asyncio.Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield server_events(("meta", META), ("task", {"id": "t1"}), ("approval", APPROVAL)).encode()
            await answered.wait()
            yield server_events(("tool", {"name": "move", "status": "completed", "detail": "Move 2 files"}),
                                ("token", {"text": "Moved them."}), ("done", DONE)).encode()

    def handle(request):
        posts.append((request.url.path, json.loads(request.content)))
        if "approvals" in request.url.path:
            answered.set()
            return httpx.Response(200, json={})
        if request.url.path.endswith("/steer"):
            return httpx.Response(200, json={})
        return httpx.Response(200, stream=Stream())

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: client(
        transport=httpx.MockTransport(handle), base_url=options["base_url"]))
    reader = asyncio.StreamReader()
    reader.feed_data(b'noise\n{"steer": "only the big ones"}\n')

    async def answers():
        return reader

    monkeypatch.setattr(jarvis_cli, "approval_answers", answers)
    real_asked = jarvis_cli.AgentRelay.asked

    async def asked(self, approval_id):
        await real_asked(self, approval_id)
        reader.feed_data(b'{"id": "old", "decision": "yes"}\n{"id": "abc", "decision": "all"}\n')

    monkeypatch.setattr(jarvis_cli.AgentRelay, "asked", asked)
    payload = {"prompt": "sort", "session_id": "s1", "workspace_path": "/", "chat_model": "general"}
    async with asyncio.timeout(3):
        await jarvis_cli.stream_ask(payload, speak=False, create_shared=False, agent=True)
    assert posts[0] == ("/api/jarvis/agent", {"goal": "sort", "conversational": True, "session_id": "s1",
                                              "workspace_path": "/", "chat_model": "general"})
    assert sorted(posts[1:], key=str) == [("/api/jarvis/agent/approvals/abc", {"decision": "all"}),
                                          ("/api/jarvis/agent/tasks/t1/steer", {"text": "only the big ones"})]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [event["event"] for event in events] == ["approval", "tool", "token", "done"]


@pytest.mark.asyncio
async def test_closed_stdin_declines(monkeypatch):
    posts = []
    async with httpx.AsyncClient(base_url="http://localhost", transport=httpx.MockTransport(
        lambda request: posts.append(json.loads(request.content)) or httpx.Response(404))) as client:
        relay = jarvis_cli.AgentRelay(client, "/agent")
        await relay.run(None)
        await relay.asked("abc")
    assert posts == [{"decision": "no"}]


def test_voice_styles_shape_audio_and_levels_follow_loudness(tmp_path):
    np = pytest.importorskip("numpy")
    rate = 22050
    time = np.arange(rate) / rate
    tone = np.sin(2 * np.pi * 200 * time) * 0.5
    tone[:rate // 2] *= 0.05
    audio = tmp_path / "a.wav"
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes((tone * 32767).astype("<i2").tobytes())
    levels = jarvis_voice.audio_levels(audio)
    assert len(levels) == jarvis_voice.LEVEL_RATE and levels[3] < 0.4 < 0.9 < levels[20] <= 1

    jarvis_voice.style_wav(audio, "ultron")
    with wave.open(str(audio), "rb") as source:
        shaped = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    assert len(shaped) > rate * 1.15 and np.abs(shaped).max() < 32767
    spectrum = np.abs(np.fft.rfft(shaped[rate // 2 + 4000:rate + 2000] / 32768))
    assert abs(np.argmax(spectrum) * rate / (len(spectrum) * 2 - 2) - 200 * jarvis_voice.ULTRON_PITCH) < 6
    # The effect must not distort: a pure tone stays one, and is no louder.
    strongest = int(np.argmax(spectrum))
    voiced = shaped[rate // 2 + 4000:rate + 2000] / 32768
    clean = np.abs(np.fft.rfft(voiced * np.hanning(len(voiced)))) ** 2
    assert clean[max(0, strongest - 8):strongest + 9].sum() > 0.998 * clean.sum()
    assert np.sqrt((voiced ** 2).mean()) < 0.5
    assert jarvis_voice.audio_levels(tmp_path / "missing.wav") == []
