import asyncio
import json
import stat
from contextlib import asynccontextmanager

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Point, Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.input.vt100_parser import Vt100Parser
from prompt_toolkit.keys import Keys
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

from scripts import jarvis_cli, jarvis_composer, jarvis_tui
from scripts.jarvis_composer import PasteStore, PromptHistory
from scripts.jarvis_tui import JarvisTUI

UP, DOWN, ESC, CTRL_C, CTRL_R = "\x1b[A", "\x1b[B", "\x1b[27u", "\x03", "\x12"


class Screen(DummyOutput):
    def get_size(self):
        return Size(rows=40, columns=110)


@asynccontextmanager
async def running(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    with create_pipe_input() as keys, create_app_session(input=keys, output=Screen()):
        tui = JarvisTUI(jarvis_cli, fresh=True)
        tui.sent = []
        tui._ask = lambda text, mode, **_: tui.sent.append(text)
        task = asyncio.create_task(tui.app.run_async())

        async def press(data, until):
            keys.send_text(data)
            async with asyncio.timeout(3):
                while not until():
                    await asyncio.sleep(0.005)

        try:
            async with asyncio.timeout(3):
                while not tui.app.is_running:
                    await asyncio.sleep(0.005)
            yield tui, press
        finally:
            if tui.app.is_running:
                tui.app.exit()
            await task


@pytest.mark.parametrize("sequence,key", [
    ("\x1b[1;129D", Keys.Left), ("\x1b[1;65A", Keys.Up), ("\x1b[1;133C", Keys.ControlRight),
    ("\x1b[99;133u", Keys.ControlC), ("\x1b[13;129u", Keys.ControlM), ("\x1b[13;130u", Keys.ControlJ),
    ("\x1b[27;129u", Keys.Escape), ("\x1b[3;129~", Keys.Delete), ("\x1b[57417u", Keys.Left),
    ("\x1b[98;3u", Keys.ControlLeft), ("\x1bb", Keys.ControlLeft), ("\x1b[127;5u", jarvis_composer.DELETE_WORD_BACK),
    ("\x1b[122;6u", jarvis_composer.REDO), ("\x1b[113;131u", Keys.Ignore), ("\x1b[1;9A", Keys.Ignore),
])
def test_modified_and_locked_keys_never_become_text(sequence, key):
    jarvis_composer.register_keys()
    pressed = []
    Vt100Parser(lambda press: pressed.append(press.key)).feed(sequence)
    assert pressed == [key]


def test_prompt_history_is_private_redacted_and_shared(tmp_path):
    path = tmp_path / "state/prompt-history.jsonl"
    history = PromptHistory(path)
    for text in ("first", "first", "two\nlines", "password=SuperSecret123", "  "):
        history.add(text)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "SuperSecret123" not in path.read_text()
    with path.open("a") as stream:
        stream.write('broken\n{"text": 4}\n[]\n')
    later = PromptHistory(path)
    assert later.entries[:2] == ["first", "two\nlines"] and len(later.entries) == 3
    assert later.older("draft") == later.entries[-1] and later.older("") == "two\nlines"
    assert later.newer() == later.entries[-1] and later.newer() == "draft" and later.newer() is None
    assert history.search("LINES two") == ["two\nlines"]


def test_long_prompt_history_is_trimmed(tmp_path, monkeypatch):
    monkeypatch.setattr(PromptHistory, "LIMIT", 5)
    path = tmp_path / "history.jsonl"
    path.write_text("".join(json.dumps({"text": f"p{number}"}) + "\n" for number in range(20)))
    assert PromptHistory(path).entries == [f"p{number}" for number in range(15, 20)]
    assert len(path.read_text().splitlines()) == 5


def test_pastes_with_similar_labels_expand_once():
    pastes = PasteStore()
    assert pastes.add("short\ntext\n") == "short\ntext"
    first, second = pastes.add("a\n" * 9), pastes.add("[paste 1 · 9 lines]\n" * 8)
    text = f"{first} and {second}"
    assert pastes.expand(text) == "a\n" * 9 + " and " + "[paste 1 · 9 lines]\n" * 8
    assert pastes.around(text, len(first) - 1, len(first)) == (0, len(first))


def test_file_matching_prefers_names():
    names = ["docs/launcher.md", "src/launcher.rs", "src/launch/other.rs", "src/lib.rs"]
    assert jarvis_composer.match_files(names, "launcher.rs")[0] == "src/launcher.rs"
    assert jarvis_composer.match_files(names, "srlib") == ["src/lib.rs"]
    assert jarvis_composer.file_token("see @src/l", 10) == (4, "src/l")
    assert jarvis_composer.file_token("mail me@host", 12) is None


async def test_arrows_recall_prompts_and_return_to_the_draft(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        await press("one\r", lambda: tui.sent == ["one"])
        await press("/two\nlines\r", lambda: not tui.buffer.text)
        await press("draft" + UP, lambda: tui.buffer.text == "/two\nlines")
        assert not tui._palette_visible()
        await press(UP, lambda: tui.buffer.document.cursor_position_row == 0)
        await press(UP, lambda: tui.buffer.text == "one")
        await press(DOWN, lambda: tui.buffer.text == "/two\nlines")
        await press(DOWN, lambda: tui.buffer.text == "draft")
        await press(CTRL_C, lambda: not tui.buffer.text)
        await press(UP, lambda: tui.buffer.text == "draft")


async def test_search_uses_a_prompt_or_restores_the_draft(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        for text in ("fix the camera", "fix the launcher", "hello"):
            tui.history.add(text)
        await press("draft" + CTRL_R + "fix", lambda: len(tui._palette_items) == 2)
        await press(ESC, lambda: tui.buffer.text == "draft" and not tui._palette_visible())
        await press(CTRL_R + "fix", lambda: len(tui._palette_items) == 2)
        await press(CTRL_R, lambda: tui._palette_index == 1)
        await press("\r", lambda: tui.buffer.text == "fix the camera")
        assert tui.sent == [] and tui._search_draft is None


async def test_messages_queue_while_busy_and_send_in_order(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        tui.busy = True
        await press("second\rthird\rfourth\r", lambda: len(tui.queued) == 3)
        await press(UP, lambda: tui.buffer.text == "fourth" and len(tui.queued) == 2)
        tui.busy = False
        async with asyncio.timeout(3):
            while tui.queued:
                await asyncio.sleep(0.005)
        assert tui.sent == ["second", "third"] and tui.buffer.text == "fourth"


async def test_stopping_a_reply_returns_queued_messages(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        tui.busy = True
        tui.chat_task = tui.app.create_background_task(asyncio.sleep(30))
        await press("next\rthen\rtyping", lambda: tui.buffer.text == "typing")
        await press(ESC, lambda: not tui.queued)
        assert tui.buffer.text == "next\n\nthen\n\ntyping"
        with pytest.raises(asyncio.CancelledError):
            await tui.chat_task


async def test_queue_waits_for_a_permission_answer(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        tui.busy = True
        await press("later\r", lambda: len(tui.queued) == 1)
        tui.pending_user_command = ["true"]
        tui.busy = False
        await asyncio.sleep(0.05)
        assert tui.pending_user_command == ["true"] and tui.sent == []
        await press("no\r", lambda: tui.sent == ["later"])
        assert tui.history.entries == ["later"]


async def test_paste_label_is_one_piece_and_survives_undo(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        body = "row\n" * 12
        label = "[paste 1 · 13 lines]"
        await press(f"see \x1b[200~{body}\x1b[201~", lambda: tui.buffer.text == "see " + label)
        await press("\x1b[D", lambda: tui.buffer.cursor_position == 4)
        await press("\x1b[C", lambda: tui.buffer.cursor_position == 4 + len(label))
        await press("\x7f", lambda: tui.buffer.text == "see ")
        await press("\x1a", lambda: tui.buffer.text == "see " + label)
        await press("\x05 ok\r", lambda: bool(tui.sent))
        assert body.strip() in tui.sent[0] and "[paste" not in tui.sent[0] and tui.sent[0].endswith("ok")
        assert body.strip() in tui.history.entries[-1]


async def test_word_editing_undo_and_redo(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        await press("open src/main.py", lambda: tui.buffer.text.endswith("main.py"))
        await press("\x1b[127;5u", lambda: tui.buffer.text == "open src/main.")
        await press("\x17", lambda: tui.buffer.text == "open ")
        await press("\x1a", lambda: tui.buffer.text == "open src/main.")
        await press("\x1b[122;6u", lambda: tui.buffer.text == "open ")


async def test_file_picker_inserts_a_path_and_ignores_plain_words(tmp_path, monkeypatch):
    names = ["src/main.py", "src/other.py"]
    monkeypatch.setattr("backend.jarvis.lookup.project_files", lambda _root: names)
    async with running(tmp_path, monkeypatch) as (tui, press):
        tui.workspace = str(tmp_path / "work")
        await press("explain @main", lambda: [item.command for item in tui._palette_items] == ["@src/main.py"])
        await press("\r", lambda: tui.buffer.text == "explain @src/main.py ")
        assert tui.sent == []
        await press("and tell @nobodyxyz\r", lambda: bool(tui.sent))
        assert tui.sent == ["explain @src/main.py and tell @nobodyxyz"]


async def test_ctrl_c_copies_a_selection_and_needs_two_presses_to_exit(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        copied = []
        tui._copy_text = lambda text, empty: copied.append(text)
        await press("hello world\x1b[1;6D" + CTRL_C, lambda: copied == ["world"])
        assert tui.buffer.text == "hello world"
        await press(CTRL_C, lambda: not tui.buffer.text)
        await press(CTRL_C, lambda: "again" in tui.status)
        assert tui.app.is_running
        await press(CTRL_C, lambda: not tui.app.is_running)


async def test_bang_previews_a_user_command(tmp_path, monkeypatch):
    async with running(tmp_path, monkeypatch) as (tui, press):
        await press("!uname -a\r", lambda: tui.pending_user_command == ["uname", "-a"])


async def test_clipboard_paste_falls_back_to_text(tmp_path, monkeypatch):
    async def no_image():
        raise ValueError("no image")

    async def text():
        return "from \x1bclipboard"

    monkeypatch.setattr(jarvis_tui, "clipboard_image", no_image)
    monkeypatch.setattr(jarvis_tui, "clipboard_text", text)
    async with running(tmp_path, monkeypatch) as (tui, press):
        await press("\x16", lambda: tui.buffer.text == "from clipboard")


def test_copied_text_has_no_margin_or_code_frame():
    with create_app_session(output=Screen()):
        tui = JarvisTUI(jarvis_cli)
        copied = []
        tui._copy_text = lambda text, empty: copied.append(text)
        tui.messages = [{"role": "assistant", "text": "Run it now:\n\n```python\nif ok:\n    go()\n```\nDone."}]
        tui.show_sidebar = False
        tui._transcript()
        assert tui._transcript_margin
        tui._selection_start = tui._transcript_text.index("Run")
        tui._selection_end = len(tui._transcript_text)
        assert tui._selected_text().split("\n") == ["Run it now:", "", "if ok:", "    go()", "Done."]

        def click(needle):
            offset = tui._transcript_text.index(needle)
            row = tui._transcript_text.count("\n", 0, offset)
            point = Point(offset - tui._transcript_offsets[row], row)
            for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
                tui._transcript_mouse(MouseEvent(point, kind, MouseButton.LEFT, frozenset()))

        for _ in range(3):
            click("go()")
        assert copied == ["go", "    go()"]


def test_transcript_redraws_only_changed_messages(monkeypatch):
    with create_app_session(output=Screen()):
        tui = JarvisTUI(jarvis_cli)
        tui.messages = [{"role": "user", "text": f"question {index}"} for index in range(6)]
        tui._transcript()
        drawn = []
        render = tui._render_message
        monkeypatch.setattr(tui, "_render_message", lambda message, *args: drawn.append(message) or render(message, *args))
        tui.messages[-1]["text"] += " more"
        frame = tui._transcript()
        assert drawn == [tui.messages[-1]]
        text = "".join(piece for _, piece in frame)
        assert text == tui._transcript_text and len(tui._transcript_lines) == text.count("\n") + 1
        assert [offset for offset in tui._transcript_offsets[1:]] == [i + 1 for i, char in enumerate(text) if char == "\n"]
