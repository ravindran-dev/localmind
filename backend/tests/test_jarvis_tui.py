import asyncio
import base64
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth

from backend.main import app
from backend.runtime.manager import runtime_manager
from scripts import jarvis_cli
from scripts.jarvis_tui import ClipboardImage, JarvisTUI, clipboard_image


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


def test_code_panels_align_and_preserve_shell_source():
    tui = JarvisTUI(SimpleNamespace(set_session=lambda _: None, git_context=lambda: ""))
    source = '\n'.join([
        '## Example', '```bash', r'    printf "%s\n" "路徑 is long enough to wrap"',
        r'    printf "%s\n" "$HOME"', '', '```', 'Done.',
    ])
    rendered = tui._render_message_body(source, 32)
    lines = "".join(text for _, text in rendered).splitlines()
    panel = lines[lines.index(next(line for line in lines if line.startswith("┌"))):]
    panel = panel[:next(i for i, line in enumerate(panel) if line.startswith("└")) + 1]
    assert all(get_cwidth(line) == 32 for line in panel)
    assert all(line.startswith("│") and line.endswith("│") for line in panel[1:-1])
    assert any(r'printf "%s\n"' in line for line in panel)
    assert any('    printf' in line for line in panel)
    assert "Done." in lines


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
    assert "/approve" in tui.messages[-1]["text"]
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
    entry.write_text("local edits")
    with pytest.raises(RuntimeError, match="overwritten"):
        jarvis_cli.install_desktop_calculator()
    assert entry.read_text() == "local edits"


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
    client = TestClient(app)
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
    assert "/approve" in tui.messages[-1]["text"]


def test_conversational_requests_do_not_route_to_administrator_commands():
    for text in ("Update me on that", "Start by explaining the issue", "Format this answer",
                 "Stop responding in bullets", "Start the calculator", "Update the code"):
        assert not jarvis_cli.is_system_action_request(text)
    assert not jarvis_cli.is_install_request("Add a sentence about the risk")
    assert jarvis_cli.is_install_request("Set up the system packages")
    assert jarvis_cli.is_system_action_request("Restart the Ollama service")
