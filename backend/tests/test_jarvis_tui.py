import asyncio
import base64
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Point, Size
from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth

from backend.jarvis import calculator, repository
from backend.main import _ensure_jarvis_session, _save_jarvis_turn, _session_messages, app
from backend.runtime.manager import runtime_manager
from scripts import jarvis_cli, jarvis_voice
from scripts.jarvis_tui import ClipboardImage, JarvisTUI, clipboard_image


def test_packaged_cli_starts_and_stops_the_user_service(monkeypatch):
    monkeypatch.setattr(jarvis_cli, "PACKAGED_RUNTIME", True)
    calls = []

    def request(path, **kwargs):
        assert path == "/api/health"
        if not calls:
            raise ConnectionError("service not running")
        return {"status": "healthy"}

    def run(argv, **kwargs):
        assert kwargs["timeout"] == 20
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(jarvis_cli, "request", request)
    monkeypatch.setattr(jarvis_cli.subprocess, "run", run)
    jarvis_cli.ensure_backend()
    jarvis_cli.stop_backend()
    assert calls == [["/usr/bin/systemctl", "--user", action, "localmind-jarvis.service"]
                     for action in ("start", "stop")]


@pytest.mark.asyncio
async def test_fork_switches_the_tui_and_copies_only_saved_context(tmp_path, monkeypatch):
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    source = str(uuid.uuid4())
    path = f"/api/jarvis/sessions/{source}"
    assert client.post(f"{path}/fork", json={}).status_code == 404
    _ensure_jarvis_session(source, "Initial chat")
    assert client.post(f"{path}/fork", json={}).status_code == 409
    _save_jarvis_turn(source, "Look at this screenshot", "Visible labels", "local model",
                      image_context="A screenshot of the original calculator.")
    repository.remember(source, repository.Repository(tmp_path, "Check the calculator"))
    original = client.get(path).json()
    active = []

    def request(route, data=None, **_kwargs):
        response = client.post(route, json=data) if data is not None else client.get(route)
        return response.raise_for_status().json()

    monkeypatch.setattr(jarvis_cli, "request", request)
    monkeypatch.setattr(jarvis_cli, "set_session", active.append)
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        assert tui._restore_conversation(original)
        tui.buffer.text = "/fork A different design"
        tui._submit()
        async with asyncio.timeout(3):
            while tui.busy:
                await asyncio.sleep(0.01)
        assert tui.status == "Conversation forked"
        branch = tui.session
        assert branch != source and active == [source, branch]
        assert tui.session_title == "A different design"
        assert tui.pending_admin is None and tui.pending_launch is None

    branch_url = f"/api/jarvis/sessions/{branch}"
    assert _session_messages(branch) == _session_messages(source)
    assert client.get(branch_url).json()["messages"] == original["messages"]
    assert repository.recalled(branch) == repository.recalled(source)
    client.post(f"{branch_url}/local-turn", json={"prompt": "Try another style", "response": "A new style"})
    assert client.get(path).json() == original
    assert client.get(branch_url).json()["messages"][-1]["content"] == "A new style"
    assert client.delete(branch_url).json()["deleted"]
    assert client.delete(path).json()["deleted"]


@pytest.mark.asyncio
async def test_shift_enter_inserts_a_line_and_plain_enter_submits():
    with create_pipe_input() as keys:
        with create_app_session(input=keys, output=DummyOutput()):
            tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: ""))
            submitted = []

            def submit():
                submitted.append(tui.buffer.text)
                tui.app.exit()

            tui._submit = submit
            keys.send_bytes(b"hello\x1b[13;2uworld\r")
            await asyncio.wait_for(tui.app.run_async(), 5)
            assert submitted == ["hello\nworld"]


@pytest.mark.asyncio
async def test_composer_wraps_words_at_window_width_and_keeps_real_line_breaks():
    class NarrowTerminal(DummyOutput):
        def get_size(self):
            return Size(rows=19, columns=32)

    with create_pipe_input() as keys, create_app_session(input=keys, output=NarrowTerminal()):
        tui = JarvisTUI(jarvis_cli)
        submitted = []

        def submit():
            submitted.append(tui.buffer.text)
            tui.app.exit()

        tui._submit = submit
        task = asyncio.create_task(tui.app.run_async())
        draft = "A short sentence has remarkable wording."
        async with asyncio.timeout(5):
            keys.send_text(draft)
            while not (tui.input.render_info and tui.input.render_info.ui_content.line_count == 2
                       and tui.buffer.text == draft):
                await asyncio.sleep(0.01)
            content = tui.input.render_info.ui_content
            assert fragment_list_to_text(content[0]).strip() == "A short sentence has"
            assert fragment_list_to_text(content[1]).strip() == "remarkable wording."
            assert tui.input.render_info.window_height == 2
            keys.send_bytes(b"\x1b[A")
            while tui.buffer.cursor_position >= draft.index("remarkable"):
                await asyncio.sleep(0.01)
            assert tui.buffer.text == draft
            keys.send_bytes(b"\x1b[B\x05\x1b[13;2u  Keep this indent\r")
            await task
        assert submitted == [draft + "\n  Keep this indent"]


@pytest.mark.asyncio
async def test_slash_search_and_tab_insert_before_enter_submits():
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        calls = []

        def submit():
            calls.append(tui.buffer.text)
            tui.app.exit()

        tui._submit = submit
        running = asyncio.create_task(tui.app.run_async())
        keys.send_text("/effort lo")
        async with asyncio.timeout(5):
            while not tui._palette_items:
                await asyncio.sleep(0.01)
            assert [entry.command for entry in tui._palette_items] == ["/effort low"]
            keys.send_text("\t")
            while tui._palette_visible():
                await asyncio.sleep(0.01)
            assert tui.buffer.text == "/effort low"
            assert not calls
            keys.send_text("\r")
            await running
        assert calls == ["/effort low"]


@pytest.mark.asyncio
async def test_pasted_checkout_path_reaches_chat_from_the_composer():
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        submitted = []

        def ask(prompt, mode):
            submitted.append((prompt, mode))
            tui.app.exit()

        tui._ask = ask
        keys.send_bytes(b"\x1b[200~/home/ravi/keynix\x1b[201~\r")
        await asyncio.wait_for(tui.app.run_async(), 5)
        assert submitted == [("/home/ravi/keynix", "chat")]


@pytest.mark.asyncio
async def test_slash_menu_keyboard_navigation_and_free_text_arguments():
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        tui._request_admin = lambda *_a, **_k: pytest.fail("The picker must only insert this command")
        running = asyncio.create_task(tui.app.run_async())
        async with asyncio.timeout(5):
            keys.send_text("/")
            while not tui._palette_visible():
                await asyncio.sleep(0.01)
            assert "Commands" in tui._palette_title()
            keys.send_text("mode\r")
            while tui._palette_group != "mode":
                await asyncio.sleep(0.01)
            keys.send_bytes(b"\x1b[B\r")
            while tui.mode != "plan":
                await asyncio.sleep(0.01)
            assert not tui._palette_visible()
            keys.send_text("/run-user\r")
            while tui.buffer.text != "/run-user ":
                await asyncio.sleep(0.01)
            keys.send_text("printf 'test'")
            while not tui.buffer.text.endswith("'test'"):
                await asyncio.sleep(0.01)
            assert not tui._palette_visible()
            assert tui.buffer.text == "/run-user printf 'test'"
            tui.app.exit()
            await running


@pytest.mark.asyncio
async def test_history_picker_search_uses_one_catalog_fetch_and_picks_by_full_id(monkeypatch):
    history_requests = []
    ids = ["683a0a4b-ff55-43cb-928b-40cc77fec317", "58ed6127-bb8a-4316-bdae-eb9c20f520db"]

    def request(path, **kwargs):
        history_requests.append(path)
        return [
            {"id": ids[0], "title": "Local Qt calculator", "message_count": 5},
            {"id": ids[1], "title": "Nizho privacy follow-up", "message_count": 3},
        ]

    monkeypatch.setattr(jarvis_cli, "request", request)
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        picked = []
        tui._history_action = lambda action, selector="": picked.append((action, selector))
        running = asyncio.create_task(tui.app.run_async())
        async with asyncio.timeout(5):
            keys.send_bytes(b"\x1b[15~")
            while len(tui._palette_items) != 2:
                await asyncio.sleep(0.01)
            keys.send_text("qt calc")
            while len(tui._palette_items) != 1:
                await asyncio.sleep(0.01)
            assert tui._palette_items[0].label == "Local Qt calculator"
            keys.send_text("\r")
            while not picked:
                await asyncio.sleep(0.01)
            assert picked == [("resume", ids[0])]
            assert history_requests == ["/api/jarvis/sessions"]
            tui.app.exit()
            await running


@pytest.mark.asyncio
async def test_escape_closes_the_picker_and_preserves_the_draft():
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        running = asyncio.create_task(tui.app.run_async())
        async with asyncio.timeout(5):
            keys.send_text("/runtime")
            while not tui._palette_visible():
                await asyncio.sleep(0.01)
            keys.send_bytes(b"\x1b")
            while tui._palette_visible():
                await asyncio.sleep(0.01)
            assert tui.buffer.text == "/runtime"
            keys.send_text("\t")
            while not tui._palette_visible():
                await asyncio.sleep(0.01)
            tui.app.exit()
            await running


@pytest.mark.asyncio
async def test_model_picker_filters_installed_chat_models_and_picks_by_mouse(monkeypatch):
    requested = []

    def request(path, **kwargs):
        requested.append(path)
        return [
            {"id": "general", "name": "qwen3.5:4b", "modelType": "chat", "installed": True},
            {"id": "fast", "name": "qwen3.5:2b", "modelType": "chat", "installed": True},
            {"id": "embedding", "name": "qwen3-embedding", "modelType": "embedding", "installed": True},
            {"id": "missing", "name": "other-chat", "modelType": "chat", "installed": False},
        ]

    monkeypatch.setattr(jarvis_cli, "request", request)
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        picked = []
        tui._model_action = picked.append
        running = asyncio.create_task(tui.app.run_async())
        async with asyncio.timeout(5):
            keys.send_bytes(b"\x1b[17~")
            while len(tui._palette_items) < 3:
                await asyncio.sleep(0.01)
            assert [entry.label for entry in tui._palette_items] == ["Automatic", "qwen3.5:4b", "qwen3.5:2b"]
            keys.send_text("fast")
            while len(tui._palette_items) != 1:
                await asyncio.sleep(0.01)
            assert tui._palette_items[0].label == "qwen3.5:2b"
            tui._palette_mouse(0, MouseEvent(Point(0, 0), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset()))
            assert picked == ["qwen3.5:2b"]
            assert requested == ["/api/models"]
            tui.app.exit()
            await running


def test_doctor_reports_unknown_checks_when_api_is_unavailable(monkeypatch):
    requested = []

    def request(path, **kwargs):
        requested.append(path)
        raise ConnectionRefusedError("Local listener unavailable")

    monkeypatch.setattr(jarvis_cli, "request", request)
    report = jarvis_cli.doctor_report()
    assert requested == ["/api/health"]
    assert report["ok"] is False
    assert [check["status"] for check in report["checks"]] == ["unavailable", "unknown", "unknown"]


@pytest.mark.asyncio
@pytest.mark.parametrize("transcript", ["yes", "/run id -u"])
async def test_dictation_is_reviewed_and_submitted_as_chat(transcript, monkeypatch):
    async def record(stop, on_transcribing):
        await stop.wait()
        on_transcribing()
        return transcript

    monkeypatch.setattr(jarvis_voice, "readiness", lambda: {"microphone": True, "transcription": True})
    monkeypatch.setattr(jarvis_voice, "record_and_transcribe", record)
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        submitted = []
        tui._ask = lambda text, mode: submitted.append((text, mode))
        tui._execute_approved_admin = lambda _: pytest.fail("Dictation approved an administrator command")
        tui._request_admin = lambda *_args, **_kwargs: pytest.fail("Dictation entered administrator routing")

        tui._toggle_listen()
        assert tui.busy and tui.voice_stop is not None
        tui._submit()
        async with asyncio.timeout(2):
            while tui.busy:
                await asyncio.sleep(0.01)
        assert tui.buffer.text == transcript and tui.voice_draft
        assert submitted == []

        tui.pending_admin = ["id", "-u"]
        tui._submit()
        assert submitted == [(transcript, "chat")]
        assert tui.pending_admin is None


def test_speech_skips_code_blocks_and_reads_link_labels():
    text = "## Ready\nUse [the launcher](http://localhost).\n```sh\nqml6 Main.qml\n```\nStart when ready."
    assert jarvis_voice.speech_text(text) == "Ready Use the launcher. Start when ready."
    assert jarvis_voice.speech_text("Here is the command.\n```sh\nqml6 Main.qml") == "Here is the command."


def test_code_panels_align_and_preserve_shell_source():
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: ""))
    source = '\n'.join([
        '## Example', '```bash', r'    printf "%s\n" "路徑 is long enough to wrap"',
        r'    printf "%s\n" "$HOME"', '', '```', 'Done.',
    ])
    rendered = tui._render_message_body(source, 32)
    lines = "".join(text for _, text in rendered).splitlines()
    panel = lines[lines.index(next(line for line in lines if line.startswith("╭"))):]
    panel = panel[:next(i for i, line in enumerate(panel) if line.startswith("╰")) + 1]
    assert all(get_cwidth(line) == 32 for line in panel)
    assert all(line.startswith("│") and line.endswith("│") for line in panel[1:-1])
    assert any(r'printf "%s\n"' in line for line in panel)
    assert any('    printf' in line for line in panel)
    assert "Done." in lines


def test_reply_spacing_and_list_indentation_stay_consistent_when_wrapped():
    tui = JarvisTUI(jarvis_cli)
    source = (
        "Verified the local files.\n\n\n## Findings\n"
        "1. The daemon serves the local API and handles the connection lifecycle.\n"
        "   - The frontend uses a shared renderer across the editor and overview.\n\n"
        "```python\nif ready:\n    start()\n\n    render()\n```"
    )
    rendered = "".join(text for _, text in tui._render_message_body(source, 37)).splitlines()
    assert rendered[1] == "" and rendered[2].strip().endswith("Findings")
    numbered = next(i for i, line in enumerate(rendered) if line.startswith("  1."))
    nested = next(i for i, line in enumerate(rendered) if line.startswith("     •"))
    assert rendered[numbered + 1].startswith("      and")
    assert rendered[nested + 1].startswith("        renderer")
    assert any(line.startswith("│     start()") for line in rendered)
    assert any(line.startswith("│     render()") for line in rendered)


def test_table_gives_long_purpose_column_room_and_wraps_at_words():
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: ""))
    rows = [
        ["Layer", "Component", "Purpose & Key Tech"],
        ["1", "UI Terminal", "Python 3.12+ and prompt_toolkit handle terminal input and rendering."],
        ["2", "Calculator", "Qt 6 and QML"],
    ]
    wide = "".join(text for _, text in tui._render_table(rows, 110)).splitlines()
    assert any(rows[1][2] in line for line in wide)
    compact = "".join(text for _, text in tui._render_table(rows, 46)).splitlines()
    assert any("prompt_toolkit" in line for line in compact)
    assert all(get_cwidth(line) <= 46 for line in compact)


def test_transcript_drag_selects_rendered_rows_after_scroll():
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: ""))
    copied = []
    tui._copy_text = lambda text, **_: copied.append(text)
    tui._append("assistant", "\n".join(f"Record {row:02} in transcript." for row in range(60)))
    tui._transcript()
    tui.transcript.render_info = SimpleNamespace(content_height=61, window_height=10,
                                                 vertical_scroll=37, cursor_position=Point(x=0, y=37))
    tui._scroll_transcript(-5)
    point = Point(x=4, y=32)
    tui.transcript.content.mouse_handler(MouseEvent(point, MouseEventType.MOUSE_DOWN, MouseButton.LEFT, frozenset()))
    tui.transcript.content.mouse_handler(
        MouseEvent(Point(x=12, y=33), MouseEventType.MOUSE_MOVE, MouseButton.LEFT, frozenset())
    )
    tui.transcript.content.mouse_handler(
        MouseEvent(Point(x=12, y=33), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset())
    )
    assert "Record 32" in tui._selected_text()
    assert copied == [tui._selected_text()]
    assert "Record 00" not in tui._selected_text()
    assert any("class:message.selection" in style for style, _ in tui._transcript())
    assert not tui._follow_transcript


def test_approved_qml_and_image_paths_do_not_enter_model_chat(tmp_path):
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: "",
                                    qt_quick_runner=lambda: "/test/qml6"))
    qml = tmp_path / "Main Screen.qml"
    qml.write_text("import QtQuick")
    screenshot = tmp_path / "Screenshot 1.png"
    screenshot.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
    assert tui._local_input(f'"{screenshot}"')
    assert tui.attachments == [screenshot]
    assert tui._local_input(f'qml6 "{qml}"')
    assert tui.pending_launch == ["/test/qml6", str(qml)]
    assert "Yes / No" in tui.messages[-1]["text"]
    assert tui._local_input(f'qml6 "{qml}" && printf extra')
    assert tui.messages[-1]["role"] == "error"


@pytest.mark.asyncio
async def test_clipboard_image_uses_an_image_target_and_keeps_bytes_in_memory(monkeypatch):
    data = b"\x89PNG\r\n\x1a\nfixture"
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    monkeypatch.setattr("scripts.jarvis_tui.shutil.which", lambda _: "/test/wl-paste")

    async def selection(argv, _limit):
        if argv[-1] == "--list-types":
            return b"text/plain\nimage/png\n"
        assert argv == ["/test/wl-paste", "--no-newline", "--type", "image/png"]
        return data

    monkeypatch.setattr("scripts.jarvis_tui.read_clipboard_selection", selection)
    attached = await clipboard_image()
    assert attached == ClipboardImage("clipboard.png", data)
    assert base64.b64decode(JarvisTUI._read_images((attached,))[0]) == data


def test_calculator_is_a_desktop_app_and_followups_use_installed_files(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "User Data"))
    monkeypatch.setattr(jarvis_cli, "qt_quick_runner", lambda: "/test/qml6")
    entry, launcher = jarvis_cli.install_desktop_calculator()
    assert launcher.name == "org.localmind.Calculator.desktop"
    assert "Terminal=false" in launcher.read_text()
    assert f'Exec="/test/qml6" "{entry}"' in launcher.read_text()
    assert jarvis_cli.install_desktop_calculator() == (entry, launcher)

    tui = JarvisTUI(SimpleNamespace(
        set_session=lambda _: None, git_context=lambda: "",
        desktop_calculator_paths=jarvis_cli.desktop_calculator_paths,
        qt_quick_runner=jarvis_cli.qt_quick_runner,
    ))
    assert tui._calculator_followup("is the calculator new UI gui ready?")
    tui._append("user", "is the calculator new UI gui ready?")
    assert tui._calculator_followup("not the terminal one - i need a app")
    tui._show_desktop_calculator(launch=False)
    assert "is installed as a Qt Quick desktop app" in tui.messages[-1]["text"]
    assert tui._local_input("/calculator")
    assert tui.pending_launch == ["/test/qml6", str(entry)]
    templates = jarvis_cli.ROOT / "scripts/templates"
    assert entry.read_bytes() == (templates / "desktop-calculator.qml").read_bytes()
    entry.write_bytes((templates / "nizho-calculator.qml").read_bytes())
    assert jarvis_cli.install_desktop_calculator(update=True) == (entry, launcher)
    assert entry.read_bytes() == (templates / "desktop-calculator.qml").read_bytes()
    entry.write_text("local edits")
    with pytest.raises(RuntimeError, match="overwritten"):
        jarvis_cli.install_desktop_calculator()
    with pytest.raises(RuntimeError, match="overwritten"):
        jarvis_cli.install_desktop_calculator(update=True)
    assert entry.read_text() == "local edits"


@pytest.mark.asyncio
async def test_calculator_conversation_survives_resume_and_launch_requires_permission(tmp_path, monkeypatch):
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    saved_sessions = []
    launches = []

    def request(path, data=None, **_):
        response = client.get(path) if data is None else client.post(path, json=data)
        response.raise_for_status()
        return response.json()

    def unexpected_model_call(*_):
        pytest.fail("An installed calculator request reached the language model")

    async def launch(argv):
        launches.append(argv)

    async def submit(tui, text, *, dictated=False):
        tui.buffer.text = text
        tui.voice_draft = dictated
        tui._submit()
        async with asyncio.timeout(3):
            while tui.busy:
                await asyncio.sleep(0.01)

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(jarvis_cli, "qt_quick_runner", lambda: "/test/qml6")
    monkeypatch.setattr(jarvis_cli, "git_context", lambda: "")
    monkeypatch.setattr(jarvis_cli, "request", request)
    monkeypatch.setattr(jarvis_cli, "set_session", saved_sessions.append)
    entry, _ = jarvis_cli.install_desktop_calculator()

    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(jarvis_cli)
        tui._ask = unexpected_model_call
        first = "ok then do remember our calculator - send me the improved UI of the calucutor"
        await submit(tui, first)
        assert str(entry) in tui.messages[-1]["text"]
        await submit(tui, "qt", dictated=True)

        session = tui.session
        path = f"/api/jarvis/sessions/{session}"
        saved = request(path)
        assert [row["content"] for row in saved["messages"] if row["role"] == "user"] == [first, "qt"]
        resumed = JarvisTUI(jarvis_cli)
        resumed._ask = unexpected_model_call
        resumed._launch = launch
        assert resumed._restore_conversation(saved)
        await submit(resumed, "cotinue", dictated=True)
        assert str(entry) in resumed.messages[-1]["text"]
        await submit(resumed, "You can explain me about the Calculator", dictated=True)
        assert "Enter calculates" in resumed.messages[-1]["text"]
        assert str(entry) in resumed.messages[-1]["text"]
        assert not resumed._calculator_followup("build a scientific desktop calculator")
        assert not resumed._calculator_followup("run the calculator.py file")

        await submit(resumed, "run the new GUI caluctor", dictated=True)
        assert "Yes / No" in resumed.messages[-1]["text"]
        assert resumed.pending_launch == ["/test/qml6", str(entry)]
        assert not launches
        await submit(resumed, "No")
        assert resumed.pending_launch is None and not launches
        await submit(resumed, "run it")
        await submit(resumed, "Yes")
        await asyncio.sleep(0)
        assert launches == [["/test/qml6", str(entry)]]
        assert saved_sessions[-1] == session
        assert client.delete(path).status_code == 200


def test_calculator_redesign_uses_local_model_and_keeps_existing_app(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(jarvis_cli, "qt_quick_runner", lambda: "/test/qml6")
    installed, _ = jarvis_cli.install_desktop_calculator()
    original = installed.read_text()
    response = ('{"background":"#211d18","display":"#33271c","digits":"#514434",'
                '"utility":"#695744","operators":"#795020","accent":"#ffa840",'
                '"spacing":7,"radius":3,"numberSize":54}')

    def request(path, payload, **_):
        assert path == "/api/jarvis/chat"
        assert payload["mode"] == "code"
        assert "amber instrument panel" in payload["prompt"]
        assert "package" not in payload["response_format"]["properties"]
        return {"model": "qwen2.5-coder:3b", "response": response}

    monkeypatch.setattr(jarvis_cli, "request", request)
    result = jarvis_cli.redesign_desktop_calculator("amber instrument panel")
    preview = jarvis_cli.Path(result["path"]) / "Main.qml"
    assert result["model"] == "qwen2.5-coder:3b"
    assert '"accent": "#ffa840"' in preview.read_text()
    assert "function press(key)" in preview.read_text()
    assert original == installed.read_text()

    response = response.replace('"#ffa840"', '"Qt.openUrlExternally()"')
    with pytest.raises(RuntimeError, match="invalid value for accent"):
        jarvis_cli.redesign_desktop_calculator("amber instrument panel")
    assert list(preview.parent.parent.iterdir()) == [preview.parent]


def test_calculator_api_recovers_from_legacy_reply_and_retains_selected_preview(tmp_path, monkeypatch):
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    first = calculator.preview_root() / "calculator-existing/Main.qml"
    first.parent.mkdir(parents=True)
    first.write_text('import QtQuick\nApplicationWindow { title: "LocalMind Calculator" }')
    session = "legacy-calculator-fixture"
    session_path = f"/api/jarvis/sessions/{session}"
    client.post(f"{session_path}/local-turn", json={
        "prompt": "run the new GUI caluctor", "response": "An earlier reply suggested PySide6.",
    }).raise_for_status()

    def unexpected_model(*args, **kwargs):
        pytest.fail("A grounded calculator request reached the language model")

    monkeypatch.setattr(runtime_manager, "chat", unexpected_model)
    response = client.post("/api/jarvis/chat", json={
        "session_id": session, "prompt": "You can explain me about the Calculator",
    }).json()
    assert response["model"] == "Local files"
    assert str(first) in response["response"] and "PySide6" not in response["response"]

    other = calculator.preview_root() / "calculator-later/Main.qml"
    other.parent.mkdir()
    other.write_text(first.read_text())
    streamed = client.post("/api/jarvis/chat", json={
        "session_id": session, "prompt": "Tell me about it", "stream": True,
    })
    assert streamed.status_code == 200
    assert str(first) in streamed.text and str(other) not in streamed.text
    assert client.delete(session_path).status_code == 200


def test_vision_context_handoff_uses_image_only_for_local_analysis(monkeypatch):
    captured = []

    def chat(model, messages, *_args, **_kwargs):
        captured.append((model, messages))
        image_turn = bool(messages[-1].get("images"))
        return {
            "response": "Visible label: BASH." if image_turn else "BASH",
            "model": "qwen3.5:4b", "promptTokens": 9, "completionTokens": 3,
        }

    monkeypatch.setattr(runtime_manager, "chat", chat)
    monkeypatch.setattr(runtime_manager, "_tags", lambda: {"qwen3.5:4b": {"name": "qwen3.5:4b"}})
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    question = "Read the code panel language."
    image = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()
    assert client.post("/api/jarvis/vision", json={"prompt": question, "images": ["!!!"]}).status_code == 422
    response = client.post("/api/jarvis/vision", json={"prompt": question, "images": [image]})
    assert response.status_code == 200
    result = client.post("/api/jarvis/chat", json={
        "prompt": question, "image_context": response.json()["observations"],
    })
    assert result.status_code == 200
    assert result.json()["response"] == "BASH"
    assert "local image analysis" in result.json()["context_used"]
    assert captured[0][1][-1]["images"] == [image]
    assert captured[1][0] == "general"
    assert all("images" not in message for message in captured[1][1])
    assert "Visible label: BASH." in captured[1][1][-1]["content"]


def test_readable_screenshot_preserves_last_row_and_skips_speculative_setup(monkeypatch):
    from backend.jarvis import vision

    captured = {}
    transcription = "Layer | Tech stack\nLocal AI | Ollama\nCalculator app | Qt 6 and QML"
    monkeypatch.setattr(vision, "read_screenshot_text", lambda _: transcription)
    monkeypatch.setattr(runtime_manager, "_tags", lambda: {"qwen3.5:4b": {"name": "qwen3.5:4b"}})
    monkeypatch.setattr(runtime_manager, "_processes", lambda: {})

    def chat(model, messages, max_tokens, *_args, **kwargs):
        captured.update(model=model, messages=messages, max_tokens=max_tokens, **kwargs)
        return {"response": "The desktop calculator uses Qt 6 and QML.", "model": "qwen3.5:4b",
                "promptTokens": 9, "completionTokens": 3}

    monkeypatch.setattr(runtime_manager, "chat", chat)
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    question = "bro can you explain me the content in this"
    image = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()
    capture = client.post("/api/jarvis/vision", json={"prompt": question, "images": [image]}).json()
    assert capture["model"] == "Tesseract OCR"
    assert capture["usage"]["completion_tokens"] == 0
    assert not captured
    answer = client.post("/api/jarvis/chat", json={"prompt": question, "image_context": capture["observations"]})
    assert answer.status_code == 200
    assert "Calculator app | Qt 6 and QML" in captured["messages"][-1]["content"]
    assert "Only include setup steps or shell commands when the user explicitly asks" in captured["messages"][0]["content"]
    assert "observed platform and requested target" not in answer.json()["context_used"]
    assert captured["reasoning_scale"] == "off"

    session_id = answer.json()["session_id"]
    followup = client.post("/api/jarvis/chat", json={"prompt": "Continue", "session_id": session_id})
    assert followup.status_code == 200
    assert any("Calculator app | Qt 6 and QML" in m["content"] for m in captured["messages"][1:-1])
    history = client.get(f"/api/jarvis/sessions/{session_id}").json()
    assert history["messages"][0]["content"] == question


@pytest.mark.parametrize("text", [
    "sudo -u another systemctl status ollama",
    "sudo sudo systemctl status ollama",
    "doas systemctl status ollama",
    "systemctl status ollama | cat",
    "systemctl status ollama; date",
    "bash -c 'systemctl status ollama'",
])
def test_admin_proposals_reject_wrappers_and_shell_syntax(text):
    with pytest.raises(ValueError):
        jarvis_cli.parse_admin_command(text, from_model=True)


def test_command_proposal_preserves_user_intent_and_waits_for_confirmation(monkeypatch):
    monkeypatch.setattr(jarvis_cli, "request", lambda *args, **kwargs: {
        "response": "```bash\nsudo -- systemctl restart sample.service\n```",
    })
    command = jarvis_cli.propose_command("restart sample.service", "test-session")
    assert command == ["systemctl", "restart", "sample.service"]
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: "",
                                    parse_admin_command=jarvis_cli.parse_admin_command))
    tui._request_admin("/run sudo systemctl restart sample.service", direct=True)
    assert tui.pending_admin == command
    assert tui.messages[0]["text"] == "/run sudo systemctl restart sample.service"
    assert "sudo -- systemctl restart sample.service" in tui.messages[-1]["text"]
    assert "Yes / No" in tui.messages[-1]["text"]


def test_direct_cli_run_accepts_flags_and_waits_for_confirmation(monkeypatch):
    from backend.security import executables

    sent = []
    monkeypatch.setattr(jarvis_cli.sys, "argv", ["@jarvis", "run", "id", "-u"])
    monkeypatch.setattr(jarvis_cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(jarvis_cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(jarvis_cli, "ensure_backend", lambda: None)
    monkeypatch.setattr(jarvis_cli, "audit_command_decision", lambda *args, **kwargs: None)
    monkeypatch.setattr(jarvis_cli, "read_stdin", lambda: "")
    monkeypatch.setattr(jarvis_cli, "remember_turn", lambda *args: None)
    monkeypatch.setattr(jarvis_cli, "saved_session", lambda: None)
    monkeypatch.setattr(executables, "trusted_system_executable", lambda name: "/usr/bin/" + name)

    def run(command, **kwargs):
        sent.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(jarvis_cli.subprocess, "run", run)
    monkeypatch.setattr("builtins.input", lambda prompt: "No")
    assert jarvis_cli.main() == 0 and not sent
    monkeypatch.setattr("builtins.input", lambda prompt: "Yes")
    assert jarvis_cli.main() == 0 and len(sent) == 1
    assert sent[0][0] == "/usr/bin/sudo" and sent[0][-3:] == ["--", "id", "-u"]


def test_command_requires_a_yes_and_a_no_discards_the_preview():
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: "",
                                    parse_admin_command=jarvis_cli.parse_admin_command))
    executed = []
    tui._execute_approved_user = lambda args: executed.append(args)
    tui._append("assistant", "Try this\n```sh\nprintf '%s\\n' hello\n```", model="fixture")
    tui._preview_suggested_command()
    assert tui.pending_user_command == ["printf", "%s\\n", "hello"]
    assert "Yes / No" in tui.messages[-1]["text"] and not executed
    assert tui._confirm_action("no") and tui.pending_user_command is None
    assert not tui._confirm_action("yes")
    assert not executed
    tui._preview_suggested_command()
    assert tui._confirm_action("yes")
    assert executed == [["printf", "%s\\n", "hello"]]
    assert not tui._confirm_action("yes")


def test_approved_command_result_is_saved_as_followup_context():
    import uuid

    from backend.main import _session_messages

    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    session_id = str(uuid.uuid4())
    saved = client.post(f"/api/jarvis/sessions/{session_id}/command-result", json={
        "command": "/usr/bin/printf '%s' ready",
        "exit_status": 0,
        "output": "ready\npassword=example-secret",
    })
    assert saved.status_code == 200
    messages = _session_messages(session_id)
    assert "Approved command" in messages[0]["content"]
    assert "exit status 0" in messages[1]["content"]
    assert "ready" in messages[1]["content"]
    assert "example-secret" not in messages[1]["content"]
    assert client.delete(f"/api/jarvis/sessions/{session_id}").json()["deleted"]


@pytest.mark.asyncio
async def test_resume_restores_substantive_thread_and_reuses_id_for_continue():
    old_id = "7d3bc9f1-d3cf-41fe-9b9c-be6fedb64cb7"
    orphan_id = "ff3345e7-00bf-49fe-a680-21965e8ebc00"
    chosen = []
    continued = []
    responded = asyncio.Event()

    def request(path, **_):
        if path.endswith("/sessions"):
            return [
                {"id": orphan_id, "title": "continue", "message_count": 2},
                {"id": old_id, "title": "Project plan", "message_count": 2},
            ]
        assert path.endswith(old_id)
        return {"session": {"id": old_id, "title": "Project plan"}, "messages": [
            {"role": "user", "content": "Outline two steps."},
            {"role": "assistant", "content": "First, check the configuration.", "model": "Qwen"},
        ]}

    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(SimpleNamespace(
            set_session=chosen.append, saved_session=lambda: orphan_id, git_context=lambda: "",
            request=request, display_error=str,
        ))

        def continue_chat(prompt, mode):
            continued.append((tui.session, prompt, mode))
            responded.set()

        tui._ask = continue_chat
        tui._history_action("startup", continuation="continue")
        await asyncio.wait_for(responded.wait(), 3)
        assert tui.has_saved_history and tui.session_title == "Project plan"
        assert chosen == [old_id]
        assert continued == [(old_id, "continue", "chat")]
        copied = []
        tui._copy_text = lambda text, **_: copied.append(text)
        tui._copy_last_response()
        tui._copy_conversation()
        assert copied == [
            "First, check the configuration.",
            "You\nOutline two steps.\n\nJARVIS\nFirst, check the configuration.",
        ]


def test_conversational_requests_do_not_route_to_administrator_commands():
    for text in ("Update me on that", "Start by explaining the issue", "Format this answer",
                 "Stop responding in bullets", "Start the calculator", "Update the code"):
        assert not jarvis_cli.is_system_action_request(text)
    assert not jarvis_cli.is_install_request("Add a sentence about the risk")
    assert jarvis_cli.is_install_request("Set up the system packages")
    assert jarvis_cli.is_system_action_request("Restart the Ollama service")


@pytest.mark.asyncio
async def test_opening_the_app_starts_a_live_conversation(tmp_path, monkeypatch):
    program = tmp_path / "talk.py"
    program.write_text('''
import json, sys
def emit(event, **fields): print(json.dumps({"event": event, **fields}), flush=True)
emit("args", args=sys.argv[1:]); emit("listening", group=False)
emit("turn", id=1, text="Hi there"); emit("token", text="Hello."); emit("reply", text="Hello.")
emit("turn", id=2, text="Sort it"); emit("approval", id="a1", summary="Move 3 files", detail="", undoable=True)
for line in sys.stdin:
    message = json.loads(line)
    emit("steered", detail=json.dumps(message))
''')
    fake = SimpleNamespace(**{name: getattr(jarvis_cli, name) for name in dir(jarvis_cli) if not name.startswith("__")})
    fake.__file__, fake.STATE, fake.set_session = str(program), tmp_path, lambda _: None
    monkeypatch.setattr(jarvis_voice, "readiness", lambda: dict.fromkeys(
        ("microphone", "transcription", "playback", "speech"), True))

    async def until(check):
        async with asyncio.timeout(5):
            while not check():
                await asyncio.sleep(0.01)

    def shown(text):
        return any(text in item["text"] for item in tui.messages)

    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        tui = JarvisTUI(fake)
        tui._start_talk(greet=True)
        await until(lambda: tui.pending_approval == "a1")
        assert [(item["role"], item["text"]) for item in tui.messages[:3]] == [
            ("user", "Hi there"), ("assistant", "Hello."), ("user", "Sort it")]
        tui.buffer.text = "yes"
        tui._submit()
        await until(lambda: shown('"decision": "yes"'))
        tui.buffer.text = "tell me a joke"
        tui._submit()
        await until(lambda: shown('"steer": "tell me a joke"'))
        assert tui.chat_task is None
        process = tui.talk_process
        tui._voice_command("off")
        await until(lambda: tui.talk_task is None)
        assert process.returncode is not None and tui.talk_phase == "" and tui._talk_off_file().exists()
