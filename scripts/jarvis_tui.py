"""Full-screen terminal workspace for the LocalMind assistant."""

from __future__ import annotations

import asyncio
import base64
import bisect
import html
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import uuid
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit

from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.cursor_shapes import CursorShape, SimpleCursorShapeConfig
from prompt_toolkit.data_structures import Point
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText, fragment_list_to_text, split_lines
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    Dimension,
    HSplit,
    Layout,
    VSplit,
    Window,
    WindowAlign,
)
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor, TabsProcessor
from prompt_toolkit.layout.utils import explode_text_fragments
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth

from backend.dmon_theme import read_appearance
from backend.jarvis import calculator as local_calculator
from backend.jarvis.agent_intent import wants_agent
from backend.jarvis.image_prompt import requested_prompt
from backend.jarvis.paths import standalone_path, workspace_enabled
from scripts import jarvis_agent, jarvis_composer, jarvis_palette, jarvis_voice, jarvis_workflows
from scripts.jarvis_palette import EFFORT_LEVELS, MODES, PaletteItem

if TYPE_CHECKING:
    import httpx


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
TERMINAL_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# These only touch the screen or clipboard, so they need not wait for a reply.
IMMEDIATE_COMMANDS = {"/exit", "/quit", "/copy", "/copy code", "/copy conversation", "/copy selection",
                      "/mouse", "/sidebar"}
MULTI_CLICK_SECONDS = 0.4
CONFIRM_SECONDS = 2.0
FILE_LIST_SECONDS = 20.0
@dataclass(frozen=True)
class ClipboardImage:
    name: str
    data: bytes


async def read_clipboard_selection(argv: list[str], limit: int) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    assert process.stdout is not None
    try:
        async with asyncio.timeout(3):
            try:
                await process.stdout.readexactly(limit + 1)
            except asyncio.IncompleteReadError as exc:
                if await process.wait() == 0:
                    return exc.partial
                return b""
            raise ValueError("The clipboard selection exceeds the supported size.")
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def clipboard_image() -> ClipboardImage:
    formats = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
    if os.environ.get("WAYLAND_DISPLAY") and (tool := shutil.which("wl-paste")):
        target, prefix = [tool, "--list-types"], [tool, "--no-newline", "--type"]
    elif os.environ.get("DISPLAY") and (tool := shutil.which("xclip")):
        prefix = [tool, "-selection", "clipboard", "-out", "-t"]
        target = [*prefix, "TARGETS"]
    else:
        raise RuntimeError("Clipboard access needs wl-paste on Wayland or xclip on X11. You can also use /image PATH.")
    try:
        types = (await read_clipboard_selection(target, 65536)).decode(errors="replace").split()
        for mime, extension in formats.items():
            if mime in types:
                data = await read_clipboard_selection([*prefix, mime], MAX_IMAGE_BYTES)
                if data:
                    return ClipboardImage(f"clipboard.{extension}", data)
    except TimeoutError as exc:
        raise RuntimeError("The clipboard did not respond. Copy the image again or use /image PATH.") from exc
    raise ValueError("Copy an image to the clipboard first, or use /image PATH.")


async def clipboard_text() -> str:
    if os.environ.get("WAYLAND_DISPLAY") and (tool := shutil.which("wl-paste")):
        argv = [tool, "--no-newline", "--type", "text"]
    elif os.environ.get("DISPLAY") and (tool := shutil.which("xclip")):
        argv = [tool, "-selection", "clipboard", "-out"]
    else:
        return ""
    return (await read_clipboard_selection(argv, 1024 * 1024)).decode("utf-8", errors="replace")


class JarvisTerminalOutput(Vt100_Output):
    def enter_alternate_screen(self) -> None:
        super().enter_alternate_screen()
        self.write_raw("\x1b[>1u")

    def quit_alternate_screen(self) -> None:
        self.write_raw("\x1b[<u")
        super().quit_alternate_screen()


def wrap_cells(text: str, width: int):
    """Wrap without changing code indentation or splitting a double-width cell."""
    line = []
    used = 0
    for char in text:
        size = get_cwidth(char)
        if used + size > width and line:
            yield "".join(line)
            line, used = [], 0
        line.append(char)
        used += size
    yield "".join(line)


def wrap_words(text: str, width: int) -> list[str]:
    """Use terminal cell widths and split a word only if it cannot fit a row."""
    lines: list[str] = []
    line = ""
    occupied = 0
    for word in text.split():
        cells = get_cwidth(word)
        if line and occupied + 1 + cells > width:
            lines.append(line)
            line, occupied = "", 0
        if cells > width:
            pieces = list(wrap_cells(word, width))
            lines.extend(pieces[:-1])
            line, occupied = pieces[-1], get_cwidth(pieces[-1])
        elif line:
            line += " " + word
            occupied += 1 + cells
        else:
            line, occupied = word, cells
    return [*lines, line]


def clip_cells(text: str, width: int) -> str:
    if get_cwidth(text) <= width:
        return text
    used = 0
    for index, char in enumerate(text):
        used += get_cwidth(char)
        if used >= width:
            return text[:index] + "…"
    return text


def composer_spans(text: str, width: int):
    """Find visual row boundaries, leaving space for the insertion cursor."""
    start = column = last_space = cells = 0
    limit = max(1, width - 1)
    while column < len(text):
        char = text[column]
        size = get_cwidth(char)
        if column > start and cells + size > limit:
            if char == " ":
                end = column + 1 if cells < width else column
            else:
                end = last_space if last_space > start else column
            yield start, end
            start = column = last_space = end
            cells = 0
            continue
        cells += size
        column += 1
        if char.isspace():
            last_space = column
    yield start, len(text)


class ComposerControl(BufferControl):
    """Display soft rows while keeping cursor, selection, and edits in the buffer."""

    def __init__(self, buffer: Buffer, placeholder: str) -> None:
        super().__init__(buffer=buffer, input_processors=[
            TabsProcessor(tabstop=4, char1=" ", char2=" "),
            ConditionalProcessor(AfterInput(placeholder, "class:placeholder"), Condition(lambda: not buffer.text)),
        ])
        self._visual_rows: list[tuple[int, int, int]] = []
        self._width = 0

    def create_content(self, width: int, height: int, preview_search: bool = False) -> UIContent:
        original = super().create_content(width, height, preview_search)
        self._width = width
        visual_rows = []
        logical_lines = []
        cursor = Point(x=0, y=0)
        for row in range(original.line_count):
            # BufferControl appends a virtual blank after each logical line.
            fragments = original.get_line(row)[:-1]
            text = fragment_list_to_text(fragments)
            logical_lines.append(explode_text_fragments(fragments))
            for start, end in composer_spans(text, width):
                if row == original.cursor_position.y and start <= original.cursor_position.x:
                    cursor = Point(x=min(end, original.cursor_position.x) - start, y=len(visual_rows))
                visual_rows.append((row, start, end))
        self._visual_rows = visual_rows

        def line_at(index: int):
            row, start, end = visual_rows[index]
            return logical_lines[row][start:end] + [("", " ")]

        return UIContent(get_line=line_at, line_count=len(visual_rows), cursor_position=cursor)

    def mouse_handler(self, event: MouseEvent):
        if not 0 <= event.position.y < len(self._visual_rows):
            return NotImplemented
        row, start, end = self._visual_rows[event.position.y]
        logical = Point(x=min(end, start + event.position.x), y=row)
        result = super().mouse_handler(MouseEvent(logical, event.event_type, event.button, event.modifiers))
        if self.buffer.selection_state:
            # Typing then replaces the selection and arrow keys leave it, as in other editors.
            self.buffer.selection_state.enter_shift_mode()
        return result

    def move_cursor(self, delta: int) -> bool:
        """Move by a visual row. Return False at the first or last one."""
        if not self._width:
            before = self.buffer.cursor_position
            (self.buffer.cursor_up if delta < 0 else self.buffer.cursor_down)()
            return self.buffer.cursor_position != before
        content = self.create_content(self._width, 1)
        cursor = content.cursor_position
        target = cursor.y + delta
        if not 0 <= target < content.line_count:
            return False
        preferred = self.buffer.preferred_column
        if preferred is None:
            preferred = get_cwidth(fragment_list_to_text(content[cursor.y])[:cursor.x])
        column = preferred
        row, start, end = self._visual_rows[target]
        displayed = start
        for char in fragment_list_to_text(content[target])[:-1]:
            size = get_cwidth(char)
            if size > column:
                break
            displayed += 1
            column -= size
        if displayed == end and target + 1 < content.line_count and self._visual_rows[target + 1][0] == row:
            displayed = max(start, end - 1)
        assert self._last_get_processed_line is not None
        source = self._last_get_processed_line(row).display_to_source(displayed)
        self.buffer.cursor_position = self.buffer.document.translate_row_col_to_index(row, source)
        self.buffer.preferred_column = preferred
        return True


def rounded_panel(body, style: str, *, title=None, width=None):
    border = partial(Window, style=f"class:{style}.border")
    heading = [border(width=1, char="╭")]
    if title is not None:
        heading.extend([
            border(width=1, char="─"),
            Window(FormattedTextControl(lambda: f" {title()} "), dont_extend_width=True, style="class:picker.title"),
        ])
    heading.extend([border(char="─"), border(width=1, char="╮")])
    return HSplit([
        VSplit(heading, height=1),
        VSplit([border(width=1, char="│"), Window(width=1), body, Window(width=1),
                border(width=1, char="│")]),
        VSplit([border(width=1, char="╰"), border(char="─"), border(width=1, char="╯")], height=1),
    ], width=width, style=f"class:{style}")


class TranscriptControl(UIControl):
    def __init__(self, render, cursor, handle_mouse, prepared=lambda fragments: None) -> None:
        self.render = render
        self.prepared = prepared
        self.cursor = cursor
        self.handle_mouse = handle_mouse
        self.reset()

    def reset(self) -> None:
        self.fragments = None
        self.lines = []

    def create_content(self, width: int, height: int) -> UIContent:
        fragments = self.render()
        if fragments is not self.fragments:
            self.fragments = fragments
            self.lines = self.prepared(fragments) or list(split_lines(fragments))
        return UIContent(get_line=self.lines.__getitem__, line_count=len(self.lines),
                         cursor_position=self.cursor(), show_cursor=False)

    def mouse_handler(self, mouse_event: MouseEvent):
        return self.handle_mouse(mouse_event)


@dataclass(frozen=True)
class RenderedMessage:
    fragments: list[tuple[str, str]]
    lines: list[list[tuple[str, str]]]
    text: str
    line_ends: list[int]


class JarvisTUI:
    FONT = {
        "J": ("█████", "   █ ", "   █ ", "█  █ ", " ██  "),
        "A": (" ███ ", "█   █", "█████", "█   █", "█   █"),
        "R": ("████ ", "█   █", "████ ", "█ █  ", "█  ██"),
        "V": ("█   █", "█   █", "█   █", " █ █ ", "  █  "),
        "I": ("█████", "  █  ", "  █  ", "  █  ", "█████"),
        "S": (" ████", "█    ", " ███ ", "    █", "████ "),
    }

    def __init__(self, cli: Any, *, fresh: bool = False, voice: bool = False) -> None:
        self._busy = False
        self._busy_since = 0.0
        self.queued: list[tuple[str, bool]] = []
        self.history = jarvis_composer.PromptHistory(jarvis_workflows.state_root() / "prompt-history.jsonl")
        self.pastes = jarvis_composer.PasteStore()
        self._search_draft: tuple[str, int] | None = None
        self._composer_cursor = 0
        self._confirm_key = ("", 0.0)
        self._file_lists: dict[str, tuple[float, list[str]]] = {}
        self.talk_process: asyncio.subprocess.Process | None = None
        self.talk_task: asyncio.Task | None = None
        self.talk_phase = ""
        self.cli = cli
        self.fresh = fresh
        self.session = str(uuid.uuid4())
        self.has_saved_history = False
        self.history_ids: list[str] = []
        self.workspace = str(Path.cwd())
        self.repository_path: str | None = None
        self.branch = "not a Git repository"
        self.model = "local Ollama"
        self.model_override: str | None = None
        self.chat_models: list[dict[str, Any]] = []
        self.reasoning_effort: str | None = None
        self.runtime_options: dict[str, int] = {}
        self.agent = "auto"
        self.mode = "ask"
        self.session_title = "New session"
        self.last_artifact: dict[str, Any] | None = None
        self.context_sources: list[str] = []
        self.evidence_collected = False
        self.show_sidebar = True
        self.mouse_support = True
        self.status = "Ready"
        self.busy = False
        self.chat_task: asyncio.Task | None = None
        self.voice_enabled = voice
        self.voice_draft = False
        self.voice_stop: asyncio.Event | None = None
        self.voice_task: asyncio.Task | None = None
        self.speech_task: asyncio.Task | None = None
        self.attachments: list[Path | ClipboardImage] = []
        self.pending_launch: list[str] | None = None
        self.pending_admin: list[str] | None = None
        self.pending_user_command: list[str] | None = None
        self.pending_approval: str | None = None
        self.last_admin_result = ""
        self.last_usage = ""
        self.usage_by_model: dict[str, Counter[str]] = {}
        self.vision_model = ""
        self.messages: list[dict[str, str]] = []
        # Offset is measured in rendered transcript rows from the live bottom.
        # Keeping it in the view model lets keyboard and mouse scrolling work
        # while the prompt remains focused, as in OpenCode's session pane.
        self._follow_transcript = True
        self._transcript_cursor_line = 0
        self._rendered_line_count = 0
        self._transcript_text = ""
        self._transcript_offsets = [0]
        self._selection_start: int | None = None
        self._selection_end: int | None = None
        self._selection_tip: Point | None = None
        self._dragging = False
        self._selection_width = 0
        self.agents: list[dict[str, Any]] = []
        self.tools: list[dict[str, Any]] = []
        self._render_cache: dict[tuple, RenderedMessage] = {}
        self._transcript_lines: list[list[tuple[str, str]]] = []
        self._transcript_margin = 0
        self._clicks = (0.0, Point(0, 0), 0)
        self._transcript_key: tuple | None = None
        self._transcript_frame = FormattedText()
        self._palette_group: str | None = None
        self._palette_items: list[PaletteItem] = []
        self._palette_catalogs: dict[str, list[PaletteItem]] = {}
        self._palette_loads: set[str] = set()
        self._palette_errors: set[str] = set()
        self._palette_index = 0
        self._palette_offset = 0
        self._palette_dismissed = False
        jarvis_composer.register_keys()

        self.buffer = Buffer(multiline=True, on_text_changed=self._composer_changed,
                             on_cursor_position_changed=self._keep_cursor_off_labels)

        def editor(placeholder: str):
            return Window(ComposerControl(self.buffer, placeholder), height=Dimension(min=1, max=7),
                          dont_extend_height=True, style="class:composer.input")

        self.input = editor("Ask anything…")
        self.session_input = editor("Ask or type / for commands…")

        def composer(input_window, width):
            picker = rounded_panel(
                Window(FormattedTextControl(self._palette_text), height=self._palette_height, wrap_lines=False),
                "picker", title=self._palette_title, width=lambda: Dimension.exact(self._palette_width()),
            )
            body = HSplit([
                ConditionalContainer(Window(FormattedTextControl(self._queue_lines),
                                            height=lambda: min(3, len(self.queued)), wrap_lines=False),
                                     filter=Condition(lambda: bool(self.queued))),
                ConditionalContainer(Window(FormattedTextControl(self._attachment_line), height=1),
                                     filter=Condition(lambda: bool(self.attachments))),
                input_window,
                Window(FormattedTextControl(self._composer_hint), height=1),
            ])
            return HSplit([
                ConditionalContainer(
                    VSplit([picker, Window(width=Dimension(weight=1))]),
                    filter=Condition(self._palette_visible),
                ),
                rounded_panel(body, "composer"),
            ], width=width)

        self.home_composer = composer(self.input, Dimension(min=16, max=76, preferred=76))
        self.session_composer = composer(self.session_input, Dimension(min=16, weight=1))

        large_logo = Condition(self._show_large_logo)
        home_logo = ConditionalContainer(
            Window(FormattedTextControl(self._logo), height=5, align=WindowAlign.CENTER),
            filter=large_logo,
        )
        compact_logo = ConditionalContainer(
            Window(FormattedTextControl(lambda: [
                ("class:home.mark", " ◆ "), ("class:home.logo", "JARVIS"),
            ]), height=1, align=WindowAlign.CENTER),
            filter=~large_logo,
        )
        home = HSplit([
            Window(height=Dimension(weight=2)),
            home_logo,
            compact_logo,
            Window(FormattedTextControl(lambda: [
                ("class:home.sub", "LocalMind · Private workspace"),
            ]), height=1, align=WindowAlign.CENTER),
            Window(height=1),
            self._center(self.home_composer),
            Window(FormattedTextControl(self._home_details), height=1, align=WindowAlign.CENTER),
            Window(height=Dimension(weight=3)),
        ], style="class:app")
        self.transcript = Window(
            TranscriptControl(self._transcript, self._transcript_cursor, self._transcript_mouse,
                              lambda fragments: self._transcript_lines if fragments is self._transcript_frame else None),
            height=Dimension(weight=1), wrap_lines=False, style="class:transcript",
        )
        self.sidebar = Window(FormattedTextControl(self._sidebar),
                              width=Dimension(min=30, preferred=38, max=42),
                              wrap_lines=True, style="class:sidebar")
        self.session_tabs = Window(FormattedTextControl(self._session_tabs), height=1,
                                   style="class:tabs")
        conversation_main = HSplit([
            self.transcript,
            self.session_composer,
        ], style="class:app")
        conversation_body = VSplit([
            conversation_main,
            ConditionalContainer(
                Window(width=1, char="│", style="class:sidebar.divider"),
                filter=Condition(self._sidebar_visible),
            ),
            ConditionalContainer(self.sidebar, filter=Condition(self._sidebar_visible)),
        ], padding=1, style="class:app")
        conversation = HSplit([self.session_tabs, conversation_body], style="class:app")
        footer = Window(FormattedTextControl(self._footer), height=1, style="class:footer")
        root = HSplit([
            ConditionalContainer(home, filter=Condition(lambda: not self.messages)),
            ConditionalContainer(conversation, filter=Condition(lambda: bool(self.messages))),
            footer,
        ], style="class:app")

        keys = KeyBindings()
        palette_visible = Condition(self._palette_visible)

        @keys.add("escape", eager=True)
        def stop_or_dismiss(event) -> None:
            if self._search_draft is not None:
                self._end_search()
            elif self._palette_visible():
                self._palette_dismissed = True
            elif self._has_pending_action():
                self._cancel_action()
            elif self.chat_task and not self.chat_task.done():
                self._edit_queued(everything=True)
                self.chat_task.cancel()
                self._cancel_voice()
            elif self._cancel_voice():
                return
            elif self.talk_phase in {"thinking", "speaking", "held"}:
                self._send_talk({"interrupt": True})
            elif self._selection_start is not None:
                self._clear_selection()
                self.app.invalidate()
            elif self.buffer.selection_state:
                self.buffer.exit_selection()
            elif self.buffer.text and self._pressed_twice("Esc", "clear the draft"):
                self._clear_draft()

        @keys.add("f1", eager=True)
        def help_panel(event) -> None:
            self._show_help()

        @keys.add("f2", eager=True)
        @keys.add("s-tab", filter=~palette_visible, eager=True)
        def cycle_mode(event) -> None:
            self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
            event.app.invalidate()

        @keys.add("f3", eager=True)
        def paste_image(event) -> None:
            self._attach_clipboard()

        @keys.add("f4", eager=True)
        def copy_reply_or_selection(event) -> None:
            if text := self._composer_selection() or self._selected_text():
                self._copy_text(text, empty="")
            else:
                self._copy_last_response()

        @keys.add("f5", eager=True)
        def list_conversations(event) -> None:
            if not self.busy:
                if self.buffer.text:
                    self._history_action("list")
                else:
                    self._fill_composer("/history ")

        @keys.add("f6", eager=True)
        def list_models(event) -> None:
            if not self.busy:
                if self.buffer.text:
                    self._model_action()
                else:
                    self._fill_composer("/model ")

        @keys.add("f7", eager=True)
        def microphone(event) -> None:
            if self.voice_enabled or self.voice_stop is not None:
                self._toggle_listen()
            elif self.talk_task:
                self._stop_talk()
            else:
                self._start_talk()

        def scroll_transcript(rows: int) -> None:
            info = self.transcript.render_info
            if info is None:
                return
            maximum = max(0, info.content_height - info.window_height)
            new_scroll = max(0, min(maximum, info.vertical_scroll + rows))
            self.transcript.vertical_scroll = new_scroll
            max_line = max(0, self._rendered_line_count)
            self._transcript_cursor_line = max(
                new_scroll,
                min(max_line, new_scroll + info.window_height - 1, info.cursor_position.y + rows),
            )
            self._follow_transcript = new_scroll >= maximum
            if self._dragging and self._selection_tip is not None:
                tip = self._selection_tip
                self._selection_tip = Point(x=tip.x, y=tip.y + new_scroll - info.vertical_scroll)
                self._selection_end = self._transcript_offset(self._selection_tip)
            self.app.invalidate()

        # With mouse handling off, the wheel arrives as arrow keys and should scroll.
        wheel_arrows = Condition(lambda: bool(self.messages) and not self.buffer.text and not self.mouse_support)

        @keys.add("up", filter=wheel_arrows & ~palette_visible, eager=True)
        def wheel_up(event) -> None:
            scroll_transcript(-3)

        @keys.add("down", filter=wheel_arrows & ~palette_visible, eager=True)
        def wheel_down(event) -> None:
            scroll_transcript(3)

        @keys.add("pageup", filter=~palette_visible, eager=True)
        @keys.add("c-up", eager=True)
        def scroll_up(event) -> None:
            scroll_transcript(-max(1, (self.transcript.render_info.window_height if self.transcript.render_info else 10) - 2))

        @keys.add("pagedown", filter=~palette_visible, eager=True)
        @keys.add("c-down", eager=True)
        def scroll_down(event) -> None:
            scroll_transcript(max(1, (self.transcript.render_info.window_height if self.transcript.render_info else 10) - 2))

        self._scroll_transcript = scroll_transcript

        @keys.add(Keys.ScrollUp, eager=True)
        def mouse_scroll_up(event) -> None:
            scroll_transcript(-3)

        @keys.add(Keys.ScrollDown, eager=True)
        def mouse_scroll_down(event) -> None:
            scroll_transcript(3)

        @keys.add("enter", eager=True)
        def submit(event) -> None:
            # An unmatched @word is ordinary text, so it must not block sending.
            if self._palette_visible() and (self._palette_items or self._palette_group != "files"):
                if self._palette_items:
                    self._pick_palette(self._palette_index)
                return
            if self._search_draft is not None:
                self._end_search()
                return
            self._submit()

        @keys.add("tab", filter=palette_visible | Condition(lambda: self.buffer.text.startswith("/")), eager=True)
        def complete_command(event) -> None:
            if self._palette_dismissed:
                self._palette_group = None
                self._composer_changed(self.buffer)
            elif self._palette_visible() and self._palette_items:
                self._pick_palette(self._palette_index, insert_only=True)

        @keys.add("up", filter=palette_visible, eager=True)
        @keys.add("s-tab", filter=palette_visible, eager=True)
        def previous_option(event) -> None:
            self._move_palette(-1)

        @keys.add("down", filter=palette_visible, eager=True)
        def next_option(event) -> None:
            self._move_palette(1)

        @keys.add("up", filter=~palette_visible & ~wheel_arrows, eager=True)
        def move_up_or_recall(event) -> None:
            self.buffer.exit_selection()
            control = event.app.layout.current_control
            if self.buffer.text and isinstance(control, ComposerControl) and control.move_cursor(-1):
                return
            if self.queued and not self.buffer.text:
                self._edit_queued()
            else:
                self._recall(self.history.older(self._draft_text()))

        @keys.add("down", filter=~palette_visible & ~wheel_arrows, eager=True)
        def move_down_or_recall(event) -> None:
            self.buffer.exit_selection()
            control = event.app.layout.current_control
            if not (self.buffer.text and isinstance(control, ComposerControl) and control.move_cursor(1)):
                self._recall(self.history.newer())

        @keys.add("c-p", eager=True)
        def previous_prompt(event) -> None:
            if self._palette_visible():
                self._move_palette(-1)
            else:
                self._recall(self.history.older(self._draft_text()))

        @keys.add("c-n", eager=True)
        def next_prompt(event) -> None:
            if self._palette_visible():
                self._move_palette(1)
            else:
                self._recall(self.history.newer())

        @keys.add("c-r", eager=True)
        def search_prompts(event) -> None:
            if self._search_draft is not None:
                self._move_palette(1)
            elif self.voice_stop is None and not self.voice_draft and not self.pending_approval:
                self._search_draft = (self.buffer.text, self.buffer.cursor_position)
                self.buffer.text = ""
                self._composer_changed(self.buffer)

        def delete_back(start: int) -> None:
            cursor = self.buffer.cursor_position
            start, _ = self.pastes.around(self.buffer.text, start, cursor)
            if start < cursor:
                self.app.clipboard.set_text(self.buffer.delete_before_cursor(cursor - start))

        no_selection = Condition(lambda: self.buffer.selection_state is None)

        @keys.add("c-w", filter=no_selection, eager=True)
        def delete_big_word(event) -> None:
            before = self.buffer.document.text_before_cursor
            delete_back(len(re.sub(r"\S*\s*\Z", "", before)))

        @keys.add(jarvis_composer.DELETE_WORD_BACK, filter=no_selection, eager=True)
        def delete_word(event) -> None:
            delete_back(jarvis_composer.word_start(self.buffer.text, self.buffer.cursor_position))

        @keys.add(jarvis_composer.DELETE_WORD_FORWARD, filter=no_selection, eager=True)
        def delete_next_word(event) -> None:
            cursor = self.buffer.cursor_position
            _, end = self.pastes.around(self.buffer.text, cursor,
                                        jarvis_composer.word_end(self.buffer.text, cursor))
            self.buffer.delete(end - cursor)

        @keys.add("c-h", filter=no_selection, eager=True)
        def backspace(event) -> None:
            cursor = self.buffer.cursor_position
            start, _ = self.pastes.around(self.buffer.text, max(0, cursor - 1), cursor)
            self.buffer.delete_before_cursor(cursor - start)

        @keys.add("delete", filter=no_selection, eager=True)
        def delete_forward(event) -> None:
            cursor = self.buffer.cursor_position
            _, end = self.pastes.around(self.buffer.text, cursor, cursor + 1)
            self.buffer.delete(end - cursor)

        @keys.add("c-z", eager=True, save_before=lambda event: False)
        @keys.add("c-_", eager=True, save_before=lambda event: False)
        def undo(event) -> None:
            self.buffer.undo()

        @keys.add(jarvis_composer.REDO, eager=True, save_before=lambda event: False)
        def redo(event) -> None:
            self.buffer.redo()

        @keys.add("c-v", eager=True)
        def paste_clipboard(event) -> None:
            self._paste_clipboard()

        @keys.add("c-g", eager=True)
        def external_editor(event) -> None:
            self._open_editor()

        @keys.add("pageup", filter=palette_visible, eager=True)
        def previous_options(event) -> None:
            self._move_palette(-self._palette_capacity())

        @keys.add("pagedown", filter=palette_visible, eager=True)
        def next_options(event) -> None:
            self._move_palette(self._palette_capacity())

        @keys.add("c-j", eager=True)
        def newline(event) -> None:
            self.buffer.insert_text("\n")

        @keys.add(Keys.BracketedPaste, eager=True)
        def paste(event) -> None:
            self._insert_paste(event.data)

        @keys.add("c-c", eager=True)
        def cancel(event) -> None:
            if self._search_draft is not None:
                self._end_search()
            elif text := self._composer_selection():
                self._copy_text(text, empty="")
                self.buffer.exit_selection()
            elif self.buffer.text:
                self._clear_draft()
            elif self._cancel_voice():
                return
            elif (self.chat_task and not self.chat_task.done()) or self._has_pending_action():
                stop_or_dismiss(event)
            elif self._pressed_twice("Ctrl+C", "exit"):
                event.app.exit()

        @keys.add("c-d", eager=True)
        def exit_app(event) -> None:
            if self.buffer.text:
                delete_forward(event)
            else:
                event.app.exit()

        output = JarvisTerminalOutput.from_pty(sys.stdout, term=os.environ.get("TERM")) if sys.stdout.isatty() else None
        colors, reduced_motion = read_appearance()
        cursor = CursorShape.BEAM if reduced_motion else CursorShape.BLINKING_BEAM
        depth = ColorDepth.from_env()
        if depth is None and (os.environ.get("COLORTERM", "").lower() in {"truecolor", "24bit"}
                              or os.environ.get("TERM") == "xterm-kitty"):
            depth = ColorDepth.TRUE_COLOR
        self.app: Application[None] = Application(
            output=output,
            color_depth=depth,
            layout=Layout(root, focused_element=self.input), key_bindings=keys,
            style=Style.from_dict({
                "": f"bg:{colors['bg0']} {colors['fg']}",
                "app": f"bg:{colors['bg0']} {colors['fg']}",
                "home.logo": f"{colors['accent']} bold",
                "home.logo.block": f"{colors['accent']} bold",
                "home.mark": f"{colors['accent']} bold",
                "composer.queued": f"bg:{colors['surface']} {colors['fg2']} italic",
                "composer.attachment": f"bg:{colors['surface']} {colors['info']}",
                "message.meta": colors["fg2"],
                "message.selection": f"bg:{colors['elevated']} {colors['fg']}",
                "home.sub": f"bg:{colors['bg0']} {colors['fg2']}",
                "home.detail": f"bg:{colors['bg0']} {colors['fg2']}",
                "composer": f"bg:{colors['surface']} {colors['fg']}",
                "composer.border": f"bg:{colors['bg0']} {colors['faint']}",
                "composer.input": f"bg:{colors['surface']} {colors['fg']}",
                "cursor": f"bg:{colors['accent']} {colors['on_accent']} bold",
                "composer.hint": f"bg:{colors['surface']} {colors['fg2']}",
                "placeholder": f"{colors['fg2']} italic",
                "picker": f"bg:{colors['surface']} {colors['fg']}",
                "picker.border": f"bg:{colors['bg0']} {colors['faint']}",
                "picker.title": f"bg:{colors['bg0']} {colors['info']}",
                "picker.label": f"bg:{colors['surface']} {colors['fg']}",
                "picker.detail": f"bg:{colors['surface']} {colors['fg2']}",
                "picker.selected": f"bg:{colors['accent']} {colors['on_accent']}",
                "picker.hint": f"bg:{colors['surface']} {colors['fg2']}",
                "transcript": f"bg:{colors['bg0']} {colors['fg']}",
                "tabs": f"bg:{colors['bg1']} {colors['fg']}",
                "sidebar": f"bg:{colors['bg1']} {colors['fg2']}",
                "sidebar.divider": f"bg:{colors['bg0']} {colors['border']}",
                "sidebar.heading": f"bg:{colors['bg1']} {colors['fg']} bold",
                "sidebar.label": f"bg:{colors['bg1']} {colors['fg2']}",
                "sidebar.value": f"bg:{colors['bg1']} {colors['fg']}",
                "sidebar.muted": f"bg:{colors['bg1']} {colors['fg2']}",
                "message.user": f"bg:{colors['bg0']} {colors['fg']} bold",
                "message.assistant": f"bg:{colors['bg0']} {colors['accent']} bold",
                "message.error": f"bg:{colors['bg0']} {colors['error']}",
                "message.tool": f"bg:{colors['bg0']} {colors['warning']} italic",
                "message.heading": f"bg:{colors['bg0']} {colors['fg']} bold",
                "message.heading.1": f"bg:{colors['bg0']} {colors['fg']} bold",
                "message.heading.2": f"bg:{colors['bg0']} {colors['fg']} bold",
                "message.table": f"bg:{colors['bg0']} {colors['fg']}",
                "message.table.header": f"bg:{colors['surface']} {colors['fg']} bold",
                "message.table.border": f"bg:{colors['bg0']} {colors['faint']}",
                "message.code": f"bg:{colors['bg1']} {colors['fg']}",
                "message.code.label": f"bg:{colors['bg0']} {colors['info']}",
                "message.code.border": f"bg:{colors['bg1']} {colors['faint']}",
                "message.code.comment": colors["fg2"],
                "message.code.added": colors["success"],
                "message.code.removed": colors["error"],
                "message.quote": f"bg:{colors['bg0']} {colors['fg2']} italic",
                "message.rule": f"bg:{colors['bg0']} {colors['faint']}",
                "message.inline_code": f"bg:{colors['elevated']} {colors['info']}",
                "message.link": f"bg:{colors['bg0']} {colors['accent']} underline",
                "message.bold": "bold",
                "message.italic": "italic",
                "footer": f"bg:{colors['bg1']} {colors['fg2']}",
                "footer.path": f"bg:{colors['bg1']} {colors['fg']}",
                "footer.busy": f"bg:{colors['bg1']} {colors['accent']}",
                "footer.state": f"bg:{colors['bg1']} {colors['fg2']}",
            }),
            min_redraw_interval=0.025, full_screen=True, mouse_support=Condition(lambda: self.mouse_support),
            terminal_size_polling_interval=0.35, erase_when_done=False,
            cursor=SimpleCursorShapeConfig(cursor),
        )
        # Older terminals send a bare Esc byte. Half a second felt like a missed key.
        self.app.ttimeoutlen = 0.05

    @property
    def busy(self) -> bool:
        return self._busy

    @busy.setter
    def busy(self, value: bool) -> None:
        started = value and not self._busy
        self._busy = value
        if started:
            self._busy_since = time.monotonic()
            if self.app.is_running:
                self.app.create_background_task(self._show_elapsed())
        elif not value:
            self._send_next()

    async def _show_elapsed(self) -> None:
        since = self._busy_since
        while self._busy and self._busy_since == since:
            await asyncio.sleep(1)
            self.app.invalidate()

    def _send_next(self) -> None:
        """Send the next queued message once the current step has fully finished."""
        def send() -> None:
            if (self.queued and not self.busy and not self._has_pending_action()
                    and not self.pending_approval and self.app.is_running):
                self._dispatch(*self.queued.pop(0))
                # A command such as /mode finishes at once and frees the next one.
                self._send_next()

        if self.queued and self.app.is_running and self.app.loop:
            self.app.loop.call_soon(send)

    def _edit_queued(self, *, everything: bool = False) -> None:
        """Move queued messages back into the composer."""
        if not self.queued:
            return
        taken = self.queued[:] if everything else self.queued[-1:]
        del self.queued[-len(taken):]
        parts = [text for text, _ in taken]
        if self.buffer.text.strip():
            parts.append(self.buffer.text)
        self._fill_composer("\n\n".join(parts))
        self._palette_dismissed = True

    def _queue_lines(self):
        width = max(12, self._palette_width() - 6)
        lines = []
        for index, (text, _) in enumerate(self.queued[:3]):
            label = "Next   " if index == 0 else "Then   "
            more = f" (+{len(self.queued) - 3} more)" if index == 2 and len(self.queued) > 3 else ""
            text = " ".join(TERMINAL_CONTROLS.sub("", text).split())
            lines.append(clip_cells(label + text, width - len(more)) + more)
        return FormattedText([("class:composer.queued", "\n".join(lines))])

    def _pressed_twice(self, key: str, action: str) -> bool:
        now = time.monotonic()
        last, at = self._confirm_key
        if last == key and now - at <= CONFIRM_SECONDS:
            self._confirm_key = ("", 0.0)
            return True
        self._confirm_key = (key, now)
        self.status = f"Press {key} again to {action}"

        def forget() -> None:
            if self._confirm_key == (key, now):
                self._confirm_key = ("", 0.0)
                self.status = "Ready"
                self.app.invalidate()

        if self.app.loop:
            self.app.loop.call_later(CONFIRM_SECONDS, forget)
        self.app.invalidate()
        return False

    def _draft_text(self) -> str:
        return self.pastes.expand(self.buffer.text)

    def _composer_selection(self) -> str:
        if self.buffer.selection_state is None:
            return ""
        _, selected = self.buffer.document.cut_selection()
        return self.pastes.expand(selected.text)

    def _clear_draft(self) -> None:
        # Up brings a cleared draft back.
        self.history.add(self._draft_text())
        self.buffer.reset()
        self._composer_changed(self.buffer)
        self.voice_draft = False
        self.pastes.clear()
        self.status = "Draft cleared · ↑ brings it back"
        self.app.invalidate()

    def _recall(self, text: str | None) -> None:
        if text is None:
            return
        active, self.voice_draft = self.history.active, False
        position, draft = self.history._position, self.history._draft
        self._fill_composer(text)
        if active:
            self.history._position, self.history._draft = position, draft
        # A recalled /command must not open its menu and capture the arrow keys.
        self._palette_dismissed = True

    def _keep_cursor_off_labels(self, buffer: Buffer) -> None:
        """A paste label acts as one character, so the cursor steps over it."""
        cursor, before = buffer.cursor_position, self._composer_cursor
        for start, end in self.pastes.spans(buffer.text):
            if start < cursor < end:
                cursor = start if cursor < before else end
                buffer.cursor_position = cursor
                break
        self._composer_cursor = cursor

    def _insert_paste(self, data: str) -> None:
        content = data.replace("\r\n", "\n").replace("\r", "\n")
        content = TERMINAL_CONTROLS.sub("", content)
        if not content:
            return
        if self.buffer.selection_state:
            self.buffer.cut_selection()
        self.buffer.insert_text(self.pastes.add(content))

    def _paste_clipboard(self) -> None:
        async def paste() -> None:
            try:
                try:
                    self.attachments.append(await clipboard_image())
                    self.status = "Image attached"
                except (RuntimeError, ValueError):
                    text = await clipboard_text()
                    if text:
                        self._insert_paste(text)
                    else:
                        self.status = "The clipboard is empty"
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                self.status = str(exc) or "The clipboard did not respond"
            self.app.invalidate()

        if len(self.attachments) >= 2:
            self.status = "Two images are already attached"
            return
        self.app.create_background_task(paste())

    def _open_editor(self) -> None:
        """Write a long prompt in the user's own editor."""
        configured = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "")
        command = configured or [next((name for name in ("nvim", "vim", "nano", "vi") if shutil.which(name)), "")]
        if not shutil.which(command[0]):
            self.status = "Set EDITOR to write prompts in your editor"
            return

        async def edit() -> None:
            descriptor, name = tempfile.mkstemp(prefix="jarvis-prompt-", suffix=".md")
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    stream.write(self._draft_text())
                code = await run_in_terminal(lambda: subprocess.run([*command, name]).returncode,
                                             render_cli_done=True, in_executor=True)
                if code == 0:
                    self.pastes.clear()
                    self._fill_composer(Path(name).read_text(encoding="utf-8").rstrip("\n"))
                    self._palette_dismissed = True
                else:
                    self.status = f"The editor exited with status {code}. The draft is unchanged."
            except (OSError, UnicodeError) as exc:
                self.status = f"Couldn’t open the editor. {exc}"
            finally:
                Path(name).unlink(missing_ok=True)
                self.app.invalidate()

        self.app.create_background_task(edit())

    def _end_search(self, picked: str | None = None) -> None:
        if self._search_draft is None:
            return
        (text, cursor), self._search_draft = self._search_draft, None
        if picked is not None:
            text, cursor = picked, len(picked)
        self.buffer.text = text
        self.buffer.cursor_position = cursor
        self._composer_changed(self.buffer)
        self._palette_dismissed = True

    def _file_source(self, query: str) -> tuple[str, str]:
        """Return the folder to list and the prefix its files need in the prompt."""
        if match := re.match(r"~/([^/]+)/", query):
            if (Path.home() / match[1] / ".git").exists():
                return str(Path.home() / match[1]), match[0]
        if workspace_enabled(Path(self.workspace)):
            return self.workspace, ""
        return "", ""

    def _file_items(self, query: str) -> list[PaletteItem]:
        root, prefix = self._file_source(query)
        if not root:
            names = jarvis_composer.checkouts(Path.home())
        else:
            at, names = self._file_lists.get(root, (0.0, []))
            if time.monotonic() - at > FILE_LIST_SECONDS and "files" not in self._palette_loads and self.app.is_running:
                self._palette_loads.add("files")
                self.app.create_background_task(self._load_files(root))
        return [PaletteItem(f"@{prefix}{name}", "project" if name.endswith("/") else "", "text", label=prefix + name)
                for name in jarvis_composer.match_files(names, query[len(prefix):])]

    async def _load_files(self, root: str) -> None:
        from backend.jarvis.lookup import project_files

        names: list[str] = []
        try:
            names = await asyncio.to_thread(project_files, Path(root))
        finally:
            self._file_lists[root] = (time.monotonic(), names)
            self._palette_loads.discard("files")
            self._update_palette()
            self.app.invalidate()

    def _palette_query(self) -> tuple[str, str] | None:
        if self._search_draft is not None:
            return "prompts", self.buffer.text
        if token := jarvis_composer.file_token(self.buffer.text, self.buffer.cursor_position):
            return "files", token[1]
        return jarvis_palette.query(self.buffer.text)

    def _center(self, container):
        return VSplit([
            Window(width=Dimension(weight=1), style="class:app"),
            container,
            Window(width=Dimension(weight=1), style="class:app"),
        ], style="class:app")

    async def _load_details(self) -> None:
        try:
            context, catalog = await asyncio.gather(
                asyncio.to_thread(self.cli.git_context),
                asyncio.to_thread(self.cli.request, "/api/jarvis/agents", timeout=3),
            )
            self.branch = next((line.partition(": ")[2] for line in context.splitlines()
                                if line.startswith("Git branch:")), self.branch)
            self.agents = catalog.get("agents", [])
            self.tools = catalog.get("tools", [])
            general = next((agent for agent in self.agents
                            if agent.get("id") == "general" and agent.get("model_available")), None)
            if general and self.model == "local Ollama":
                self.model = str(general.get("model") or self.model)
        except (OSError, RuntimeError, ValueError):
            return
        finally:
            self.app.invalidate()

    def _attachment_line(self):
        names = "   ".join(f"[{index}] {path.name}" for index, path in enumerate(self.attachments, 1))
        return FormattedText([("class:composer.attachment", "Images   " + names)])

    def _composer_changed(self, buffer: Buffer) -> None:
        self._palette_dismissed = False
        self._palette_index = self._palette_offset = 0
        self.history.stop()
        if buffer.text and self.status.startswith("Draft cleared"):
            self.status = "Ready"
        current = self._palette_query()
        previous = self._palette_group
        self._palette_group = current[0] if current else None
        group = self._palette_group
        if (group != previous and group in jarvis_palette.DYNAMIC_GROUPS
                and group not in self._palette_loads and self.app.is_running):
            self._palette_loads.add(group)
            self._palette_errors.discard(group)
            self.app.create_background_task(self._load_palette(group))
        self._update_palette()

    def _update_palette(self) -> None:
        current = self._palette_query()
        if not current:
            self._palette_items = []
            return
        group, search = current
        if group in {"prompts", "files"}:
            self._palette_items = (self._file_items(search) if group == "files" else
                                   [PaletteItem(text, "", "text") for text in self.history.search(search)])
            self._move_palette(0)
            return
        if group:
            items = [*jarvis_palette.OPTIONS.get(group, ()), *self._palette_catalogs.get(group, ())]
        else:
            items = list(jarvis_palette.COMMANDS)
            if search:
                existing = {item.command for item in items}
                items.extend(item for options in jarvis_palette.OPTIONS.values()
                             for item in options if item.command not in existing)
        self._palette_items = jarvis_palette.matching(items, search, group)
        self._move_palette(0)

    def _palette_catalog(self, source: str) -> list[PaletteItem]:
        if source == "history":
            return [PaletteItem(f"/resume {row['id']}", row["id"][:8],
                                label=str(row.get("title") or "Untitled"))
                    for row in self._saved_conversations()]
        if source == "model":
            rows = self.cli.installed_chat_models(self.cli.request("/api/models", timeout=5))
            return [PaletteItem(f"/model {row['name']}", str(row.get("status", "installed")),
                                label=row["name"], keywords=str(row.get("id", ""))) for row in rows]
        if source == "skill":
            return [PaletteItem(f"/skill {skill.name}", skill.description, "insert", label=skill.name)
                    for skill in jarvis_workflows.list_skills()]
        return [PaletteItem(f"/schedule {row['name']}", str(row["category"]), label=row["name"],
                            keywords="enabled" if row["enabled"] else "paused")
                for row in jarvis_workflows.schedules()]

    async def _load_palette(self, source: str) -> None:
        try:
            self._palette_catalogs[source] = await asyncio.to_thread(self._palette_catalog, source)
        except Exception:
            self._palette_catalogs.pop(source, None)
            self._palette_errors.add(source)
        finally:
            self._palette_loads.discard(source)
            self._update_palette()
            self.app.invalidate()

    def _palette_visible(self) -> bool:
        return ((bool(self.buffer.text) or self._search_draft is not None)
                and self._palette_group is not None and not self._palette_dismissed
                and (self._palette_group != "files" or bool(self._palette_items) or "files" in self._palette_loads)
                and not self.pending_approval and not self.voice_draft and self.voice_stop is None
                and not self._has_pending_action()
                and self.app.output.get_size().rows >= (9 if self.messages else 14))

    def _palette_width(self) -> int:
        cols = self.app.output.get_size().columns
        if not self.messages:
            return min(cols, 76)
        return max(1, min(cols - 2 - (43 if self._sidebar_visible() else 0), 88))

    def _palette_capacity(self) -> int:
        rows = self.app.output.get_size().rows
        reserved = 10 if self.messages else 16 if self._show_large_logo() else 12
        return max(1, min(8, rows - reserved - bool(self.attachments)))

    def _palette_height(self) -> int:
        return min(self._palette_capacity(), max(1, len(self._palette_items))) + 1

    def _palette_title(self) -> str:
        title = {**jarvis_palette.GROUPS, "prompts": "Search your prompts", "files": "Files"}.get(
            self._palette_group or "", "Commands")
        if self._palette_items:
            return f"{title} · {self._palette_index + 1}/{len(self._palette_items)}"
        return title

    def _move_palette(self, delta: int) -> None:
        self._palette_index = max(0, min(self._palette_index + delta, len(self._palette_items) - 1))
        capacity = self._palette_capacity()
        self._palette_offset = min(self._palette_offset, self._palette_index)
        self._palette_offset = max(self._palette_offset, self._palette_index - capacity + 1)

    def _fill_composer(self, text: str) -> None:
        self.buffer.text = text
        self.buffer.cursor_position = len(text)

    def _pick_palette(self, index: int, *, insert_only: bool = False) -> None:
        if not self._palette_visible() or self.voice_stop is not None or index >= len(self._palette_items):
            return
        item = self._palette_items[index]
        if self._palette_group == "prompts":
            self._end_search(item.command)
            return
        if self._palette_group == "files":
            token = jarvis_composer.file_token(self.buffer.text, self.buffer.cursor_position)
            if token:
                self.buffer.delete_before_cursor(self.buffer.cursor_position - token[0])
                # A project stays open for its files. A file is complete.
                self.buffer.insert_text(item.command + ("" if item.command.endswith("/") else " "))
            return
        suffix = " " if item.action in {"group", "insert"} else ""
        self._fill_composer(item.command + suffix)
        if item.action == "group":
            return
        self._palette_dismissed = True
        if item.action == "run" and not insert_only:
            self._submit()

    def _palette_mouse(self, index: int, event: MouseEvent):
        if event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT:
            self._pick_palette(index)
        elif event.event_type == MouseEventType.SCROLL_UP:
            self._move_palette(-1)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self._move_palette(1)
        else:
            return NotImplemented
        self.app.invalidate()
        return None

    def _palette_text(self) -> FormattedText:
        width = max(1, self._palette_width() - 4)
        capacity = self._palette_capacity()
        start = min(self._palette_offset, max(0, len(self._palette_items) - capacity))
        start = max(start, self._palette_index - capacity + 1)
        fragments = []
        for index, item in enumerate(self._palette_items[start:start + capacity], start):
            active = index == self._palette_index
            label = " ".join(TERMINAL_CONTROLS.sub("", item.label or item.command).split())
            detail = " ".join(TERMINAL_CONTROLS.sub("", item.detail).split())
            marker = " › " if active else "   "
            style = "class:picker.selected" if active else "class:picker.label"
            handler = partial(self._palette_mouse, index)
            gap = 0
            if self._palette_group == "history" and width >= 30:
                gap = width - get_cwidth(detail) - 2
            elif width >= 46 and detail:
                gap = min(width // 2, get_cwidth(marker + label) + 2)
            rendered = clip_cells(marker + label, max(1, gap - 2) if gap else width)
            if gap:
                fragments.append((style, rendered + " " * (gap - get_cwidth(rendered)), handler))
                rendered = clip_cells(detail, width - gap)
                if not active:
                    style = "class:picker.detail"
            padding = width - gap - get_cwidth(rendered)
            fragments.append((style, rendered + " " * padding + "\n", handler))
        if not self._palette_items:
            empty = ("Loading local options…" if self._palette_group in self._palette_loads else
                     "Local options unavailable. Reopen the picker to retry." if self._palette_group in self._palette_errors else
                     "No matches")
            fragments.append(("class:picker.detail", clip_cells(empty, width) + "\n"))
        hint = "Type to search · Enter Use · Ctrl+R Older · Esc Back" if self._palette_group == "prompts" and width >= 54 else (
            "↑↓ Move · Enter Pick · Tab Insert · Esc Close") if width >= 46 else "↑↓ · Enter pick · Esc close"
        fragments.append(("class:picker.hint", clip_cells(hint, width)))
        return FormattedText(fragments)

    def _composer_hint(self):
        cols = self.app.output.get_size().columns
        if self.voice_stop is not None:
            hint = "Recording · F7 or Enter stop · Esc cancel"
        elif self.voice_draft and self.buffer.text:
            hint = "Voice draft · Enter send · Ctrl+C clear"
        elif self.speech_task is not None and not self.speech_task.done():
            hint = "Speaking · Esc stop"
        elif self.talk_phase:
            hint = {"starting": "Starting the microphone…", "speaking": "Speaking · Just talk over it · Esc stop",
                    "thinking": "Thinking · Keep talking or Esc stop", "held": "Paused · Say “go on”",
                    "asleep": "Say “Jarvis” to talk", "group": "Group · Say “Jarvis” to ask"}.get(
                        self.talk_phase, "Listening · Just talk") + " · F7 mic off"
        elif self._search_draft is not None:
            hint = "Searching earlier prompts · Esc back"
        elif self.busy:
            hint = "Enter queue" + (" · ↑ edit queued" if self.queued and not self.buffer.text else "") + " · Esc stop"
        else:
            hint = "Enter send · Shift+Enter newline"
            if cols >= 70:
                hint += " · F7 talk"
            if cols >= 100 and self.messages:
                hint += " · ↑ history · Ctrl+R search · @ file"
        return FormattedText([("class:composer.hint", hint)])

    def _show_large_logo(self) -> bool:
        rows, cols = self.app.output.get_size()
        return rows >= (24 if self._palette_visible() else 20) and cols >= 35

    def _logo(self):
        lines = [" ".join(self.FONT[letter][row] for letter in "JARVIS") for row in range(5)]
        return FormattedText([("class:home.logo.block", "\n".join(lines))])

    def _home_details(self):
        text = "F1 Help     ↑ Earlier prompts     Ctrl+R Search     @ File     F5 History" if self.app.output.get_size().columns >= 76 else "F1 Help     F2 Mode     F5 History" if self.app.output.get_size().columns >= 40 else "F1 Help  ·  F5 History"
        return FormattedText([("class:home.detail", text)])

    def _footer(self):
        cols = max(12, self.app.output.get_size().columns)
        folder = Path(self.workspace).name or self.workspace
        state = self.status if self.busy or self.status != "Ready" else (self.last_usage or "Ready")
        if self.busy and (elapsed := int(time.monotonic() - self._busy_since)) > 0:
            state += f" · {elapsed}s"
        left = f" {folder}  /  {self.mode.title()} "
        right = f" {state} "
        if cols >= 92:
            right += " · F1 help "
        available = max(0, cols - get_cwidth(left) - 1)
        right = next(wrap_cells(right, available)) if available > 0 else ""
        gap = " " * max(0, cols - get_cwidth(left) - get_cwidth(right))
        return FormattedText([
            ("class:footer.path", left),
            ("class:footer", gap),
            ("class:footer.busy" if self.busy else "class:footer.state", right),
        ])

    def _transcript(self):
        messages_snapshot = self.messages
        cols = self.app.output.get_size().columns
        available = max(12, cols - (42 if self._sidebar_visible() else 0))
        width = min(110, max(10, available - 4))
        margin = " " * min(4, max(0, (available - width) // 2))
        fields = ("role", "model", "usage", "elapsed", "text", "activity")
        messages_key = tuple(tuple(message.get(field) for field in fields) for message in messages_snapshot)
        key = (width, margin, self.model, messages_key)
        if key != self._transcript_key:
            self._rebuild_transcript(messages_snapshot, width, margin)
            self._transcript_key = key
        if self._follow_transcript:
            self._transcript_cursor_line = self._rendered_line_count
        if self._selection_bounds():
            return FormattedText(self._highlight_selection(self._transcript_frame))
        return self._transcript_frame

    def _rebuild_transcript(self, messages: list[dict[str, str]], width: int, margin: str) -> None:
        """Join rendered messages, drawing only the ones that changed since the last frame."""
        cache = {}
        frame, lines, texts, offsets = FormattedText(), [], [], [0]
        position = 0
        for index, message in enumerate(messages):
            model = message.get("model", self.model) if message.get("role") not in {"user", "error", "tool"} else ""
            key = (index > 0, message.get("role"), model, message.get("usage"), message.get("elapsed"),
                   message.get("activity"), str(message.get("text", "")), width, margin)
            block = self._render_cache.get(key) or cache.get(key) or self._render_message(message, width, margin, index > 0)
            cache[key] = block
            frame.extend(block.fragments)
            lines.extend(block.lines)
            texts.append(block.text)
            offsets.extend([position + end for end in block.line_ends])
            position += len(block.text)
        self._render_cache = cache
        if self._selection_width != width:
            self._clear_selection()
            self._selection_width = width
        self._transcript_frame = frame
        self._transcript_lines = [*lines, []]
        self._transcript_text = "".join(texts)
        self._transcript_offsets = offsets
        self._transcript_margin = len(margin)
        self._rendered_line_count = len(offsets) - 1

    def _render_message(self, message: dict[str, str], width: int, margin: str, separated: bool) -> RenderedMessage:
        result: list[tuple[str, str]] = [("", "\n")] if separated else []
        role = message.get("role")
        if role == "user":
            result.append(("class:message.user", "You\n"))
        elif role == "error":
            result.append(("class:message.error", "JARVIS · Needs attention\n"))
        elif role == "tool":
            result.append(("class:message.tool", "Activity\n"))
        else:
            result.append(("class:message.assistant", "JARVIS"))
            details = f"  ·  {message.get('model', self.model)}"
            if message.get("usage"):
                details += f"  ·  {message['usage']}"
            if message.get("elapsed"):
                details += f"  ·  {message['elapsed']}"
            result.append(("class:message.meta", next(wrap_cells(details, width - 6)) + "\n"))
        if message.get("activity"):
            result.extend(self._wrap_prose([("class:message.meta", message["activity"])], width, ""))
        result.extend(self._render_message_body(str(message.get("text", "")), width))
        if not result[-1][1].endswith("\n"):
            result.append(("", "\n"))
        indented = []
        line_start = True
        for style, text in result:
            for piece in text.splitlines(keepends=True):
                if margin and line_start and piece != "\n":
                    indented.append(("", margin))
                indented.append((style, piece))
                line_start = piece.endswith("\n")
        text = "".join(piece for _, piece in indented)
        return RenderedMessage(indented, list(split_lines(indented))[:-1], text,
                               [match.end() for match in re.finditer("\n", text)])

    def _render_message_body(self, body: str, width: int) -> list[tuple[str, str]]:
        body = TERMINAL_CONTROLS.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
        lines = body.splitlines()
        result: list[tuple[str, str]] = []
        code_marker = ""
        code_language = ""

        def paragraph_gap() -> None:
            if not result:
                return
            if len(result) >= 2 and result[-1][1] == "\n" and result[-2][1].endswith("\n"):
                return
            result.append(("", "\n"))

        index = 0
        while index < len(lines):
            line = lines[index]
            fence = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
            if fence and not code_marker:
                code_marker = fence[1]
                code_language = fence[2].strip().split(maxsplit=1)[0].lower() if fence[2].strip() else "code"
                label = clip_cells(code_language.upper(), max(3, width - 7))
                paragraph_gap()
                result.extend([
                    ("class:message.code.border", "╭─ "),
                    ("class:message.code.label", label),
                    ("class:message.code.border", " " + "─" * (width - 5 - get_cwidth(label)) + "╮\n"),
                ])
                index += 1
                continue
            if fence and code_marker and fence[1].startswith(code_marker) and not fence[2].strip():
                result.append(("class:message.code.border", "╰" + "─" * (width - 2) + "╯\n"))
                code_marker = ""
                index += 1
                continue
            if code_marker:
                style = "class:message.code"
                if line.lstrip().startswith(("# ", "//")):
                    style += ".comment"
                elif code_language == "diff" and line.startswith(("+", "-")):
                    style += ".added" if line[0] == "+" else ".removed"
                for piece in wrap_cells(line.expandtabs(4), width - 4):
                    result.extend([
                        ("class:message.code.border", "│ "),
                        (style, piece + " " * (width - 4 - get_cwidth(piece))),
                        ("class:message.code.border", " │\n"),
                    ])
                index += 1
                continue
            if line.strip().startswith("|"):
                rows: list[list[str]] = []
                while index < len(lines) and lines[index].strip().startswith("|"):
                    cells = [self._plain_markdown(cell.strip().replace(r"\|", "|"))
                             for cell in re.split(r"(?<!\\)\|", lines[index].strip().strip("|"))]
                    if not all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells):
                        rows.append(cells)
                    index += 1
                result.extend(self._render_table(rows, width))
                continue
            if not line.strip():
                paragraph_gap()
                index += 1
                continue

            heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if heading:
                paragraph_gap()
                heading_text = self._plain_markdown(heading.group(2))
                level = len(heading.group(1))
                heading_style = "class:message.heading.1" if level == 1 else (
                    "class:message.heading.2" if level == 2 else "class:message.heading")
                heading_prefix = "▌ " if level == 1 else ("  ▸ " if level == 2 else "    ")
                heading_width = max(8, width - len(heading_prefix))
                pieces = textwrap.wrap(heading_text, width=heading_width, break_long_words=True) or [""]
                for piece_index, piece in enumerate(pieces):
                    result.append((heading_style, heading_prefix if piece_index == 0 else "    "))
                    result.extend(self._inline_segments(piece, heading_style))
                    result.append((heading_style, "\n"))
            elif re.fullmatch(r"\s*(?:[-*_]\s*){3,}", line):
                result.append(("class:message.rule", "  " + "─" * max(8, min(width - 4, 48)) + "\n"))
            else:
                style = ""
                leading = continuation = ""
                quote = re.match(r"^\s*>\s?(.*)$", line)
                if quote:
                    line, style = quote.group(1), "class:message.quote"
                    leading = continuation = "  │ "
                else:
                    bullet = re.match(r"^(\s*)([-*+]\s+|\d+[.)]\s+|\[[ xX]\]\s+)(.*)$", line)
                    if bullet:
                        raw_marker = bullet.group(2).strip()
                        content = bullet.group(3)
                        task = re.match(r"^\[([ xX])\]\s+(.*)$", content)
                        if task:
                            raw_marker, content = "[" + task.group(1) + "]", task.group(2)
                        if raw_marker.startswith("["):
                            marker = "☑" if raw_marker.lower() == "[x]" else "☐"
                        else:
                            marker = "•" if raw_marker[0] in "-*+" else raw_marker
                        level = min(6, len(bullet.group(1).expandtabs(2)))
                        leading = " " * (2 + level) + marker + "  "
                        continuation = " " * get_cwidth(leading)
                        line = content
                rendered_line = self._plain_markdown(line, preserve_code=True)
                if not leading and line.startswith("    "):
                    continuation = "    "
                result.extend(self._wrap_prose(self._inline_segments(rendered_line, style), width,
                                               continuation, leading=leading, prefix_style=style))
            index += 1
        if code_marker:
            result.append(("class:message.code.border", "╰" + "─" * (width - 2) + "╯\n"))
        return result

    @staticmethod
    def _wrap_prose(fragments, width: int, continuation: str, *, leading: str = "", prefix_style: str = ""):
        line_width = get_cwidth(leading)
        indent = get_cwidth(continuation)
        has_text = False
        if leading:
            yield prefix_style, leading
        for style, fragment in fragments:
            for token in re.findall(r"\s+|\S+", fragment.expandtabs(4)):
                size = get_cwidth(token)
                if token.isspace():
                    if line_width + size <= width:
                        yield style, token
                        line_width += size
                    continue
                if has_text and line_width + size > width:
                    yield prefix_style, "\n" + continuation
                    line_width = indent
                while token:
                    piece = next(wrap_cells(token, max(1, width - line_width)))
                    yield style, piece
                    token = token[len(piece):]
                    line_width += get_cwidth(piece)
                    if token:
                        yield prefix_style, "\n" + continuation
                        line_width = indent
                has_text = True
        yield "", "\n"

    def _render_table(self, rows: list[list[str]], width: int) -> list[tuple[str, str]]:
        if not rows:
            return []
        count = max(len(row) for row in rows)
        rows = [row + [""] * (count - len(row)) for row in rows]
        available = width - 3 * (count - 1) - 2
        preferred = [max(3, max(get_cwidth(row[col]) for row in rows)) for col in range(count)]
        longest_words = [max((get_cwidth(word) for row in rows for word in row[col].split()), default=0)
                         for col in range(count)]
        widths = [min(target, max(3, min(24, word))) for target, word in zip(preferred, longest_words)]
        if sum(widths) > available or count > 4:
            output: list[tuple[str, str]] = [("", "\n")]
            headers = rows[0]
            for row_index, row in enumerate(rows[1:]):
                title = row[0] or f"Row {row_index + 1}"
                output.extend(("class:message.table.header", f"  {line}\n")
                              for line in wrap_words(title, width - 2))
                for header, value in zip(headers[1:], row[1:]):
                    output.extend(("class:message.table", "    " + line + "\n")
                                  for line in wrap_words(f"{header}: {value}", width - 4))
                output.append(("", "\n"))
            return output
        for _ in range(min(available, sum(preferred)) - sum(widths)):
            col = max(range(count), key=lambda i: preferred[i] - widths[i])
            widths[col] += 1
        output: list[tuple[str, str]] = [("", "\n")]
        for row_index, row in enumerate(rows):
            cells = [wrap_words(cell, widths[column])
                     for column, cell in enumerate(row)]
            for line_number in range(max(map(len, cells))):
                values = [cells[column][line_number] if line_number < len(cells[column]) else ""
                          for column in range(count)]
                values = [value + " " * (widths[column] - get_cwidth(value))
                          for column, value in enumerate(values)]
                output.append(("class:message.table.header" if row_index == 0 else "class:message.table",
                               "  " + " │ ".join(values).rstrip() + "\n"))
            if row_index == 0:
                border = "  " + "─┼─".join("─" * size for size in widths) + "\n"
                output.append(("class:message.table.border", border))
        output.append(("", "\n"))
        return output

    def _clear_selection(self) -> None:
        self._selection_start = self._selection_end = None
        self._selection_tip = None
        self._dragging = False

    def _transcript_offset(self, point: Point) -> int:
        row = min(max(0, point.y), len(self._transcript_offsets) - 1)
        start = self._transcript_offsets[row]
        end = self._transcript_offsets[row + 1] - 1 if row + 1 < len(self._transcript_offsets) else len(self._transcript_text)
        return min(start + max(point.x, 0), end)

    def _transcript_mouse(self, event: MouseEvent):
        if event.event_type in {MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN}:
            self._scroll_transcript(-3 if event.event_type == MouseEventType.SCROLL_UP else 3)
            return None
        if event.event_type == MouseEventType.MOUSE_DOWN and event.button == MouseButton.LEFT:
            self._dragging = True
            self._follow_transcript = False
            self._selection_start = self._selection_end = self._transcript_offset(event.position)
            self._selection_tip = event.position
            now = time.monotonic()
            at, where, count = self._clicks
            near = where.y == event.position.y and abs(where.x - event.position.x) <= 1
            count = count % 3 + 1 if near and now - at <= MULTI_CLICK_SECONDS else 1
            self._clicks = (now, event.position, count)
            if count > 1:
                self._select_around(event.position, whole_line=count == 3)
            return None
        if self._dragging and event.event_type in {MouseEventType.MOUSE_MOVE, MouseEventType.MOUSE_UP}:
            if self._clicks[2] > 1 and event.position == self._clicks[1]:
                # Releasing a double or triple click keeps the word or line it chose.
                if event.event_type == MouseEventType.MOUSE_UP:
                    self._dragging = False
                    self._copy_text(self._selected_text(), empty="")
                return None
            released_outside = event.event_type == MouseEventType.MOUSE_MOVE and event.button == MouseButton.NONE
            if not released_outside:
                self._selection_tip = event.position
                self._selection_end = self._transcript_offset(event.position)
            if event.event_type == MouseEventType.MOUSE_UP or released_outside:
                self._dragging = False
                if text := self._selected_text():
                    self._copy_text(text, empty="")
                else:
                    self._clear_selection()
            return None
        return NotImplemented

    def _selection_bounds(self) -> tuple[int, int] | None:
        start, end = self._selection_start, self._selection_end
        if start is None or end is None or start == end:
            return None
        return min(start, end), min(max(start, end) + 1, len(self._transcript_text))

    def _select_around(self, point: Point, *, whole_line: bool) -> None:
        row = min(max(0, point.y), len(self._transcript_offsets) - 1)
        start = self._transcript_offsets[row]
        line = self._transcript_text[start:].split("\n", 1)[0]
        if whole_line:
            left, right = 0, len(line.rstrip())
        else:
            word = next((match for match in re.finditer(r"[^\s`\"'()\[\]{}<>,;│]+", line)
                         if match.start() <= point.x < match.end()), None)
            left, right = word.span() if word else (0, 0)
        if right - left == 1:
            # The selection range needs two ends, so one letter is copied through its line.
            right = min(len(line), right + 1)
        if right > left:
            self._selection_start, self._selection_end = start + left, start + right - 1

    def _selected_text(self) -> str:
        """Copy what was written, without the margin or the frame around code."""
        bounds = self._selection_bounds()
        if not bounds:
            return ""
        begin, finish = bounds
        margin = self._transcript_margin
        copied = []
        first = max(0, bisect.bisect_right(self._transcript_offsets, begin) - 1)
        for row in range(first, len(self._transcript_offsets)):
            start = self._transcript_offsets[row]
            if start >= finish:
                break
            end = self._transcript_offsets[row + 1] - 1 if row + 1 < len(self._transcript_offsets) else len(self._transcript_text)
            line = self._transcript_text[start:end]
            left, right = margin, len(line)
            if line[margin:margin + 2] in {"╭─", "╰─"}:
                continue
            if line[margin:margin + 2] == "│ " and line.endswith(" │"):
                left, right = margin + 2, right - 2
            copied.append(line[max(left, begin - start):max(0, min(right, finish - start))].rstrip())
        return "\n".join(copied).strip("\n")

    def _highlight_selection(self, fragments):
        bounds = self._selection_bounds()
        if not bounds:
            yield from fragments
            return
        start, end = bounds
        position = 0
        for style, text in fragments:
            left = max(0, start - position)
            right = min(len(text), end - position)
            if right <= left:
                yield style, text
            else:
                yield style, text[:left]
                yield style + " class:message.selection", text[left:right]
                yield style, text[right:]
            position += len(text)

    def _transcript_cursor(self) -> Point:
        return Point(x=0, y=max(0, min(self._transcript_cursor_line, self._rendered_line_count)))

    @staticmethod
    def _plain_markdown(value: str, *, preserve_code: bool = False) -> str:
        value = TERMINAL_CONTROLS.sub("", html.unescape(value))
        value = re.sub(r"!\[([^]]*)\]\(([^)]+)\)", r"\1 ↗ \2", value)
        value = re.sub(r"\[([^]]+)\]\(([^)]+)\)", r"\1 ↗ \2", value)
        if not preserve_code:
            value = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), value)
            value = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)|(?<!_)_([^_]+)_(?!_)",
                           lambda m: m.group(1) or m.group(2), value)
        value = re.sub(r"~~(.+?)~~", r"\1", value)
        value = re.sub(r"<((?:https?://|mailto:)[^>]+)>", r"\1", value)
        if preserve_code:
            return value
        return re.sub(r"`([^`]+)`", r"\1", value)

    @staticmethod
    def _inline_segments(value: str, base_style: str = "") -> list[tuple[str, str]]:
        """Keep inline code and links visually distinct after prose wrapping."""
        result: list[tuple[str, str]] = []
        token_pattern = r"(\*\*.+?\*\*|__.+?__|`[^`]+`|(?<!\*)\*[^*]+\*(?!\*)|(?<!_)_[^_]+_(?!_)|https?://[^\s)]+|mailto:[^\s)]+)"
        for part in re.split(token_pattern, value):
            if not part:
                continue
            if part.startswith("`") and part.endswith("`"):
                result.append(("class:message.inline_code", part[1:-1]))
            elif (part.startswith("**") and part.endswith("**")) or (part.startswith("__") and part.endswith("__")):
                result.append(("class:message.bold", part[2:-2]))
            elif (part.startswith("*") and part.endswith("*")) or (part.startswith("_") and part.endswith("_")):
                result.append(("class:message.italic", part[1:-1]))
            elif part.startswith(("https://", "http://", "mailto:")):
                result.append(("class:message.link", part))
            else:
                result.append((base_style, part))
        return result

    def _transcript_row_count(self) -> int:
        # Count the actual rendered newlines, including headings, omitted table
        # separators, and paragraph spacing, so scroll bounds match the view.
        return self._rendered_line_count

    def _sidebar_visible(self) -> bool:
        return (bool(self.messages) and self.show_sidebar
                and self.app.output.get_size().columns >= 120)

    def _session_tabs(self):
        title = self.session_title or "New session"
        cols = self.app.output.get_size().columns
        title = next(wrap_cells(TERMINAL_CONTROLS.sub("", title), max(6, cols - 25)))
        return FormattedText([("class:home.mark", " ◆ "), ("class:tabs", f"  {title}"),
                              ("class:message.meta", "   /new")])

    def _sidebar(self):
        context = [
            ("class:sidebar.heading", "  Session\n\n"),
            ("class:sidebar.label", "  Workspace\n"),
            ("class:sidebar.value", f"  {self.workspace}\n"),
        ]
        if self.branch != "not a Git repository":
            context.append(("class:sidebar.muted", f"  {self.branch}\n"))
        if self.repository_path:
            context.extend([
                ("class:sidebar.label", "\n  Repository\n"),
                ("class:sidebar.value", f"  {self.repository_path}\n"),
            ])
        context.extend([
            ("class:sidebar.label", "\n  Local model\n"),
            ("class:sidebar.value", f"  {self.model}\n"),
        ])
        if self.vision_model:
            context.append(("class:sidebar.value", f"  Vision: {self.vision_model}\n"))
        if self.model_override:
            context.append(("class:sidebar.value", f"  Selected: {self.model_override}\n"))
        if self.reasoning_effort:
            context.append(("class:sidebar.value", f"  Reasoning: {self.reasoning_effort}\n"))
        if self.runtime_options:
            settings = ", ".join(f"{key}={value}" for key, value in self.runtime_options.items())
            context.append(("class:sidebar.value", f"  Runtime: {settings}\n"))
        if self.context_sources:
            context.append(("class:sidebar.label", "\n  Context used\n"))
            context.extend(("class:sidebar.value", f"  · {source}\n") for source in self.context_sources)
        context.append(("class:sidebar.muted", "\n  /context details · /sidebar hide"))
        width = self.sidebar.render_info.window_width if self.sidebar.render_info else 38
        wrapped = []
        for style, text in context:
            for index, line in enumerate(text.split("\n")):
                if index:
                    wrapped.append((style, "\n"))
                indent = " " * (len(line) - len(line.lstrip()))
                body = wrap_words(line, max(4, width - len(indent)))
                wrapped.append((style, ("\n" + indent).join([indent + body[0], *body[1:]]) if line else ""))
        return FormattedText(wrapped)

    @staticmethod
    def _is_artifact_followup(text: str) -> bool:
        value = text.lower()
        return bool(("where" in value and any(term in value for term in ("saved", "located", "file", "project", "it")))
                    or ("review" in value and any(term in value for term in ("it", "project", "file", "calculator", "app"))))

    def _calculator_followup(self, text: str) -> str | None:
        return local_calculator.followup_intent(text, self.messages[-12:])

    def _show_desktop_calculator(self, *, launch: bool, prompt: str = "installed calculator",
                                 history: list[dict[str, str]] | None = None) -> str:
        try:
            calculator = local_calculator.select_calculator(prompt, history or [])
            answer = local_calculator.calculator_answer(calculator, launch=launch)
            if launch and calculator:
                self._preview_launch(str(calculator.entry), label=calculator.label)
                return answer + "\n\nJARVIS displayed a Yes / No launch preview."
        except (OSError, RuntimeError, ValueError) as exc:
            answer = f"Couldn’t read or open the calculator. {exc}"
            self._append("error", answer)
            return answer
        self._append("assistant", answer, model="Local files")
        return answer

    async def _save_local_turn(self, prompt: str, answer: str) -> None:
        session = self.session
        try:
            await asyncio.to_thread(
                self.cli.request, f"/api/jarvis/sessions/{quote(session, safe='')}/local-turn",
                {"prompt": prompt[:64000], "response": answer[:8000]}, timeout=3,
            )
            self.cli.set_session(session)
            self.has_saved_history = True
        except (OSError, ValueError, RuntimeError):
            self._append("tool", "Saving this reply to conversation history failed.")

    def _answer_calculator(self, prompt: str, intent: str) -> None:
        history = self.messages[-12:]
        self._append("user", prompt)
        answer = self._show_desktop_calculator(launch=intent == "launch", prompt=prompt, history=history)
        if self.voice_enabled:
            spoken = answer.split("\n\nQML source:", 1)[0]
            if self.pending_launch:
                spoken += " Type yes to open it, or no to cancel."
            self._speak(spoken)
        self.busy = True

        async def save() -> None:
            try:
                await self._save_local_turn(prompt, answer)
            finally:
                self.busy = False
                self.app.invalidate()

        self.app.create_background_task(save())

    def _append(self, role: str, text: str, **meta: str) -> None:
        self._keep_transcript_bottom()
        self.messages.append({"role": role, "text": text, **meta})
        if role == "user" and self.session_title == "New session":
            self.session_title = textwrap.shorten(text, width=40, placeholder="…")
        # The home and session composers share a Buffer but are different
        # Controls. Once a response/tool is visible, focus the visible control
        # so the terminal cursor and arrow navigation stay with the session.
        if self.messages:
            self.app.layout.focus(self.session_input)
        self._keep_transcript_bottom()
        self.app.invalidate()

    def _keep_transcript_bottom(self) -> None:
        if self._dragging or self._selection_bounds():
            return
        info = self.transcript.render_info
        if info is None or info.vertical_scroll >= info.content_height - info.window_height:
            self._follow_transcript = True
        if self._follow_transcript:
            # The window clamps this to the real bottom after it measures new
            # content. This preserves sticky scrolling as streamed tokens land.
            self.transcript.vertical_scroll = 1_000_000
            self._transcript_cursor_line = self._transcript_row_count()

    def _show_help(self) -> None:
        self._append("assistant", (
            "### Composer\n"
            "- **Enter** sends · **Shift+Enter** inserts a newline · **Ctrl+J** works in legacy terminals.\n"
            "- **↑/↓** walk through earlier prompts once the cursor is on the first or last row. **Ctrl+R** searches them.\n"
            "- **@** attaches a project file by name. **!COMMAND** previews a command as your user.\n"
            "- Keep typing while JARVIS works. **Enter** queues the message and **↑** brings it back to edit.\n"
            "- **Ctrl+←/→** moves by word · **Ctrl+Backspace** deletes a word · **Ctrl+Z** undoes · **Ctrl+Shift+Z** redoes.\n"
            "- **Ctrl+V** pastes text or an image · **Ctrl+G** opens the draft in your editor · **Ctrl+C** copies a selection or clears the draft.\n"
            "- **Esc** stops the current reply or cancels a pending action · **Shift+Tab** or **F2** cycles modes.\n"
            "- **PgUp / PgDn** or the mouse wheel scroll. Drag, double-click or triple-click to copy transcript text. **F4** copies the selection or the last reply.\n"
            "- `/copy` copies the last reply · `/copy code` copies its last code block · `/copy conversation` copies the chat.\n"
            "- Type **/** to search commands. Use **↑/↓** to move, **Enter** to pick, **Tab** to insert, and **Esc** to close.\n"
            "- **F5** or `/history` opens saved conversations. Type a title or ID to filter. Use `/new` to start fresh.\n"
            "- `/fork [TITLE]` continues in a separate copy of the current conversation.\n"
            "- **F6** or `/model` lists installed chat models. Use `/model NUMBER`, `/model NAME`, or `/model auto`.\n"
            "- `/effort auto|off|low|medium|high` sets reasoning effort. `/usage` shows measured tokens. `/doctor` checks the runtime.\n"
            "- `/stats` compares local models by saved token counts and generation time.\n"
            "- `/runtime context N` and `/runtime gpu N` tune the current terminal. `/runtime reset` restores defaults.\n"
            "- `/skills` lists local skills. Use `/skill NAME TASK` to select one. `/schedule` lists scheduled checks.\n"
            "- `/nizho privacy` and `/nizho pulse` show live status on Nizho OS.\n"
            "- `/nizho audit` verifies the Nizho agent’s local audit chain.\n"
            "- `/archon status`, `/archon search QUERY`, and `/archon plan PACKAGE` inspect package support.\n"
            "- Jarvis talks and listens as soon as it opens, so just speak. **F7** turns the microphone off or on. `/voice off` keeps it quiet every time.\n"
            "### Tasks\n"
            "- `/do TASK` works on files, apps and windows step by step. Requests such as **open firefox** or **sort my downloads folder** start it too.\n"
            "- Answer **yes**, **all** or **no** when it asks. `/undo` reverses the last task’s file changes.\n"
            "- `/routine save NAME` keeps the last task. `/routine run NAME` replays it without the model.\n"
            "### Local actions\n"
            "- **F3** or `/image` attaches the clipboard image. `/image PATH` attaches a file. `/images clear` clears attachments.\n"
            "- `/draw DESCRIPTION` generates an image locally and returns its file.\n"
            "- `/calculator` previews opening the installed desktop calculator.\n"
            "- `/calculator redesign DESCRIPTION` asks the local model for a new look. Use `/open` to preview it.\n"
            "- `/open PATH` previews a Qt Quick launch. Reply **yes** to run the preview or **no** to cancel.\n"
            "- `/plan`, `/build`, `/review`, `/test` work with the current project.\n"
            "- `/context`, `/sidebar`, `/status`, `/agents`, `/tools`, `/memory`, `/remember`.\n"
            "- `/command TASK` proposes an administrator command. `/run COMMAND` previews the command you provide.\n"
            "- `/run-user COMMAND` previews a command as your user. Say **run that command** to review a single command from the latest reply.\n"
            "- `/install`, `/mouse`, `/new`, `/exit`."
        ), agent="Help", model="LocalMind")

    @staticmethod
    def _bare_continuation(text: str) -> bool:
        return bool(re.fullmatch(
            r"\s*(?:please\s+)?(?:continue|cotinue|resume|go on|keep going|carry on|"
            r"(?:continue|pick up) where we left off)(?:\s+please)?[.!?]*\s*",
            text, re.I,
        ))

    def _saved_conversations(self) -> list[dict[str, Any]]:
        rows = self.cli.request("/api/jarvis/sessions", timeout=5)
        return [
            row for row in rows if row.get("id") and row.get("message_count", 2) > 0
            and not (row.get("message_count", 2) <= 2 and self._bare_continuation(str(row.get("title", ""))))
        ]

    def _restore_conversation(self, payload: dict[str, Any]) -> bool:
        messages = [
            {"role": row["role"], "text": str(row["content"]), "model": str(row.get("model") or "LocalMind")}
            for row in payload["messages"] if row.get("role") in {"user", "assistant"} and row.get("content")
        ]
        if not messages:
            return False
        self._cancel_voice()
        session = payload["session"]
        self.cli.set_session(session["id"])
        self.session = session["id"]
        self.repository_path = session.get("repository_path") or None
        self.session_title = session.get("title") or "Resumed session"
        self.messages = messages
        self.has_saved_history = True
        self._clear_selection()
        self._follow_transcript = True
        self.context_sources = []
        self.evidence_collected = False
        self.last_artifact = None
        self.attachments.clear()
        self.last_admin_result = self.last_usage = self.vision_model = ""
        self.usage_by_model.clear()
        self.pending_admin = self.pending_launch = self.pending_user_command = None
        self.app.layout.focus(self.session_input)
        self._keep_transcript_bottom()
        return True

    def _history_action(self, action: str, selector: str = "", *, continuation: str = "") -> None:
        self.busy = True
        self.status = "Loading saved conversations"
        self.app.invalidate()

        async def load() -> None:
            restored = False
            try:
                rows = await asyncio.to_thread(self._saved_conversations)
                self.status = "Ready"
                if action == "list":
                    if selector:
                        query = selector.casefold()
                        rows = [row for row in rows if any(query in str(value).casefold()
                                for value in (row.get("title") or "", row["id"]))]
                    self.history_ids = [row["id"] for row in rows]
                    titles = [
                        " ".join(TERMINAL_CONTROLS.sub("", str(row.get("title") or "")).split()) or "Untitled"
                        for row in rows
                    ]
                    labels = [f"{i}. {title} · `{session_id[:8]}`"
                              for i, (title, session_id) in enumerate(zip(titles, self.history_ids), 1)]
                    if labels:
                        text = ("### Saved conversations\n\n" + "\n".join(labels)
                                + "\n\nOpen one with `/resume NUMBER` or `/resume ID`.")
                    elif selector:
                        text = "No saved conversations match that search."
                    else:
                        text = "There are no saved conversations yet."
                    self._append("tool", text)
                    return

                if selector:
                    ids = self.history_ids or [row["id"] for row in rows]
                    if selector.isdecimal() and len(selector) <= 3 and 1 <= int(selector) <= len(ids):
                        candidates = [ids[int(selector) - 1]]
                    else:
                        candidates = [row["id"] for row in rows if row["id"].startswith(selector)]
                    if len(candidates) != 1:
                        self._append("tool", "Choose a unique conversation number or ID from `/history`.")
                        return
                elif action == "startup":
                    saved = self.cli.saved_session()
                    candidates = [row["id"] for row in rows]
                    if saved in candidates:
                        candidates.remove(saved)
                        candidates.insert(0, saved)
                else:
                    candidates = [row["id"] for row in rows if row["id"] != self.session]

                for candidate in candidates:
                    try:
                        payload = await asyncio.to_thread(
                            self.cli.request, f"/api/jarvis/sessions/{quote(candidate, safe='')}", timeout=5,
                        )
                    except HTTPError as exc:
                        if exc.code == 404:
                            continue
                        raise
                    if self._restore_conversation(payload):
                        restored = True
                        self.status = "Conversation restored"
                        break
                if not restored and action != "startup":
                    self._append("tool", "I couldn’t find a saved conversation to resume. Use `/history` to check.")
            except Exception as exc:
                self.status = "Conversation history unavailable"
                if action != "startup":
                    self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.app.invalidate()
            if restored and continuation:
                if calculator := self._calculator_followup(continuation):
                    self._answer_calculator(continuation, calculator)
                else:
                    self._ask(continuation, "chat")

        self.app.create_background_task(load())

    def _fork_conversation(self, title: str) -> None:
        if not self.has_saved_history:
            self._append("tool", "Send a message or use `/history` to open a saved conversation first.")
            return
        if self.attachments:
            self._append("tool", "Send or clear the pending images before forking this conversation.")
            return
        source = self.session
        self.busy = True
        self.status = "Forking conversation"
        self.app.invalidate()

        async def fork() -> None:
            try:
                payload = await asyncio.to_thread(
                    self.cli.request, f"/api/jarvis/sessions/{quote(source, safe='')}/fork", {"title": title},
                )
                if not self._restore_conversation(payload):
                    raise RuntimeError("The fork returned no saved messages.")
                self.status = "Conversation forked"
            except Exception as exc:
                self.status = "Fork unavailable"
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.app.invalidate()

        self.app.create_background_task(fork())

    @property
    def session(self) -> str:
        return self._session

    @session.setter
    def session(self, value: str) -> None:
        self._session = value
        # Speech and typing share one conversation.
        self._send_talk({"session": value})

    def _send_talk(self, message: dict[str, Any]) -> bool:
        process = self.talk_process
        if process is None or process.returncode is not None:
            return False
        try:
            process.stdin.write(json.dumps(message).encode() + b"\n")
        except (OSError, RuntimeError):
            return False
        return True

    def _talk_off_file(self) -> Path:
        return self.cli.STATE / "talk-off"

    def _start_talk(self, *, greet: bool = False) -> None:
        """Open the microphone and hold a live conversation in this session."""
        if self.talk_task:
            return
        missing = [name for name, ready in jarvis_voice.readiness().items()
                   if not ready and name in {"microphone", "transcription", "playback", "speech"}]
        if missing:
            self._append("error", f"I can’t talk yet. Missing: {', '.join(missing)}. Run `@jarvis voice setup`.")
            return
        self.talk_phase = "starting"
        self.talk_task = self.app.create_background_task(self._talk(greet))
        self.app.invalidate()

    def _stop_talk(self) -> None:
        if self.talk_task:
            self.talk_task.cancel()

    async def _talk(self, greet: bool) -> None:
        process, answer = None, None

        def note(role: str, text: str) -> None:
            position = self.messages.index(answer) if answer in self.messages else len(self.messages)
            self.messages.insert(position, {"role": role, "text": text})
            self._keep_transcript_bottom()

        try:
            process = self.talk_process = await asyncio.create_subprocess_exec(
                sys.executable, str(Path(self.cli.__file__).resolve()), "--no-start", "talk", "--stream-json", "--stay",
                *(["--greet"] if greet else []), "--session", self.session, "--model", self.model_override or "general",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                cwd=self.workspace, start_new_session=True, limit=2**20,
            )
            async for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("event")
                if kind == "turn":
                    self._append("user", event["text"])
                    answer = {"role": "assistant", "text": "", "model": self.model}
                    self.messages.append(answer)
                elif kind == "token" and answer is not None:
                    answer["text"] += event["text"]
                    self._keep_transcript_bottom()
                elif kind == "reply":
                    if answer is None or answer["text"]:
                        answer = None if answer else self._append("assistant", event["text"], model="LocalMind")
                    else:
                        answer["text"], answer = event["text"], None
                elif kind == "model" and event.get("name"):
                    self.model = event["name"]
                    if answer:
                        answer["model"] = self.model
                elif kind in {"tool", "steered"}:
                    self.pending_approval = None
                    note("tool", f"{jarvis_agent.MARKS.get(event.get('status'), '·')} {event.get('detail') or event.get('text')}")
                elif kind == "approval":
                    self.pending_approval = event["id"]
                    detail = f"\n{event['detail']}" if event.get("detail") else ""
                    choices = "**Yes / All like this / No**" if event.get("undoable") else "**Yes / No**"
                    note("tool", f"{event['summary']}?{detail}\nType {choices}")
                elif kind in {"turn_error", "error"}:
                    self._append("error", event["text"])
                    answer = None
                elif kind in {"listening", "hearing", "thinking", "speaking", "held", "asleep"}:
                    self.talk_phase = "group" if event.get("group") else kind
                    if kind == "listening":
                        self.pending_approval = None
                        if self.messages:
                            self.has_saved_history = True
                            self.cli.set_session(self.session)
                        # An interrupted turn may leave no text at all.
                        self.messages[:] = [item for item in self.messages if item is not answer or item["text"]]
                self.app.invalidate()
        except OSError as error:
            self._append("error", f"I couldn’t start talking. {error}")
        finally:
            if process and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 3)
                except (TimeoutError, asyncio.CancelledError):
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
            self.talk_process = self.talk_task = None
            self.talk_phase = ""
            self.app.invalidate()

    def _voice_command(self, option: str) -> None:
        checks = jarvis_voice.readiness()
        if option in {"on", "off"}:
            with suppress(OSError):
                if option == "off":
                    self.cli.STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
                    self._talk_off_file().touch()
                else:
                    self._talk_off_file().unlink(missing_ok=True)
        if option == "on" and all(checks[name] for name in ("microphone", "transcription", "playback", "speech")):
            self.voice_enabled = False
            self._start_talk(greet=True)
            self._append("tool", "Live conversation **on**. Just talk. `/voice off` keeps Jarvis quiet, now and next time.")
            return
        if option == "on":
            if not (checks["playback"] and checks["speech"]):
                self._append("error", "Voice playback needs PipeWire and the local Piper voice. Run `@jarvis voice setup` for the voice model.")
                return
            self.voice_enabled = True
        elif option == "off":
            self.voice_enabled = False
            self._cancel_voice()
            self._stop_talk()
        elif option:
            self._append("error", "Use `/voice`, `/voice on`, or `/voice off`.")
            return
        status = "on" if self.voice_enabled or self.talk_task and option != "off" else "off"
        mic = "ready" if checks["microphone"] and checks["transcription"] else "setup needed"
        speech = "ready" if checks["playback"] and checks["speech"] else "setup needed"
        self._append("tool", f"Spoken replies **{status}** · Dictation {mic} · Playback {speech}\n"
                     "Press **F7** to start or stop talking. `/listen` dictates a draft and `/speak` reads the latest reply.")

    def _cancel_voice(self) -> bool:
        for task in (self.voice_task, self.speech_task):
            if task is not None and not task.done():
                task.cancel()
                return True
        return False

    def _toggle_listen(self) -> None:
        if self.voice_stop is not None:
            self.voice_stop.set()
            return
        if self.busy or self.voice_task is not None:
            return
        # Dictation needs the microphone to itself.
        self._stop_talk()
        if self._has_pending_action():
            self.status = "Finish the pending approval before recording"
            self.app.invalidate()
            return
        if self.buffer.text:
            self.status = "Send or clear the draft before recording"
            self.app.invalidate()
            return
        checks = jarvis_voice.readiness()
        if not checks["microphone"]:
            self._append("error", "Microphone input needs the PipeWire recorder `pw-record`.")
            return
        if not checks["transcription"]:
            self._append("error", "Run `@jarvis voice setup` to install local transcription.")
            return

        previous_speech = self.speech_task
        if previous_speech is not None:
            previous_speech.cancel()
        stop = self.voice_stop = asyncio.Event()
        self.busy = True
        self.status = "Listening"

        def transcribing() -> None:
            self.voice_stop = None
            self.status = "Transcribing locally"
            self.app.invalidate()

        async def listen() -> None:
            if previous_speech is not None:
                await asyncio.gather(previous_speech, return_exceptions=True)
            try:
                text = await jarvis_voice.record_and_transcribe(stop, transcribing)
                if text:
                    self.buffer.insert_text(text)
                    self.voice_draft = True
                    self.status = "Review the voice draft and press Enter"
                else:
                    self.status = "No speech detected"
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.status = "Voice input unavailable"
                self._append("error", f"Voice input failed. {str(exc) or 'Local audio processing timed out.'}")

        def finish(task: asyncio.Task) -> None:
            self.voice_task = self.voice_stop = None
            self.busy = False
            if task.cancelled():
                self.status = "Recording cancelled"
            self.app.invalidate()

        self.voice_task = self.app.create_background_task(listen())
        self.voice_task.add_done_callback(finish)
        self.app.invalidate()

    def _speak(self, text: str) -> None:
        if not text:
            self._append("tool", "There’s no reply to read aloud.")
            return
        if self._send_talk({"say": text}):
            return
        self._play_speech(lambda: jarvis_voice.speak(text))

    def _play_speech(self, playback) -> None:
        checks = jarvis_voice.readiness()
        if not (checks["playback"] and checks["speech"]):
            self._append("error", "Voice playback needs PipeWire and the Piper voice from `@jarvis voice setup`.")
            return
        previous = self.speech_task
        if previous is not None:
            previous.cancel()

        async def play() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            try:
                await playback()
            except (OSError, RuntimeError, TimeoutError) as exc:
                self._append("error", f"Couldn’t play the reply. {str(exc) or 'Local audio processing timed out.'}")

        def finish(task: asyncio.Task) -> None:
            if self.speech_task is task:
                self.speech_task = None
            self.app.invalidate()

        self.speech_task = self.app.create_background_task(play())
        self.speech_task.add_done_callback(finish)
        self.app.invalidate()

    def _add_image(self, name: str) -> None:
        if len(self.attachments) >= 2:
            raise ValueError("Attach up to two images. Use /images clear to remove them.")
        if name.startswith("file://"):
            uri = urlsplit(name)
            if uri.netloc not in {"", "localhost"}:
                raise ValueError("Choose an image from this computer.")
            name = unquote(uri.path)
        path = Path(name).expanduser().resolve(strict=True)
        if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
            raise ValueError("Choose a local PNG, JPEG, or WebP file.")
        if path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("Each image must be 5 MiB or smaller.")
        if path not in self.attachments:
            self.attachments.append(path)
        self.status = "Image attached · enter your question"
        self.app.invalidate()

    def _attach_clipboard(self) -> None:
        if self.busy:
            return
        if len(self.attachments) >= 2:
            self.status = "Two images attached · /images clear to remove them"
            self.app.invalidate()
            return
        self.busy = True
        self.status = "Reading a clipboard image"
        self.pending_launch = self.pending_admin = self.pending_user_command = None
        self.app.invalidate()

        async def attach() -> None:
            try:
                self.attachments.append(await clipboard_image())
                self.status = "Image attached · enter your question"
            except (OSError, RuntimeError, ValueError) as exc:
                self.status = "Clipboard image unavailable"
                self._append("assistant", str(exc), model="Clipboard")
            finally:
                self.busy = False
                self.app.invalidate()

        self.app.create_background_task(attach())

    def _preview_launch(self, name: str, *, label: str = "this Qt Quick application") -> None:
        self.pending_launch = None
        path = Path(name).expanduser().resolve(strict=True)
        if path.suffix.lower() != ".qml" or not path.is_file():
            raise ValueError("Choose a local .qml file to open.")
        runner = self.cli.qt_quick_runner()
        self.pending_launch = [runner, str(path)]
        self.status = "Waiting for Yes / No"
        self._append("tool", f"Open {label} as your user?\n"
                     f"```sh\n{shlex.join(self.pending_launch)}\n```\n"
                     "Launch it? **Yes / No**")

    async def _launch(self, argv: list[str]) -> None:
        name = Path(argv[1]).name
        opening = f"Opening {name}"
        self.status = opening
        self.app.invalidate()
        try:
            with tempfile.TemporaryFile() as log:
                process = await asyncio.create_subprocess_exec(
                    *argv, cwd=str(Path(argv[1]).parent), start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                )
                try:
                    code = await asyncio.wait_for(process.wait(), timeout=0.6)
                except TimeoutError:
                    self._append("tool", f"Launched **{name}** (PID {process.pid}).")
                else:
                    log.seek(0)
                    detail = log.read(2000).decode(errors="replace").strip()
                    self._append("error" if code else "tool",
                                 f"Qt Quick exited with status {code}." + ("\n" + detail if detail else ""))
        except (OSError, ValueError) as exc:
            self._append("error", str(exc))
        finally:
            if self.status == opening:
                self.status = "Ready"
                self.app.invalidate()

    def _preview_admin(self, argv: list[str], activity: dict[str, str] | None = None) -> None:
        self.pending_admin = argv
        self.status = "Waiting for Yes / No"
        preview = shlex.join(["sudo", "--", *argv])
        text = (
            f"Here’s the command I’m ready to run as administrator in `{self.workspace}`.\n"
            f"```sh\n{preview}\n```\n"
            "Run this command? **Yes / No**"
        )
        if activity is None:
            self._append("assistant", text, model="Command preview")
        else:
            activity.pop("activity", None)
            activity["text"] = text

    def _request_admin(self, text: str, *, direct: bool = False) -> None:
        self._append("user", text)
        task = text.removeprefix("/run ").removeprefix("/command ").strip()
        if direct:
            try:
                self._preview_admin(self.cli.parse_admin_command(task))
            except ValueError as exc:
                self._append("error", str(exc))
            return

        activity = {"role": "assistant", "text": "", "model": "Command preview",
                    "activity": "I’m preparing a command for your review."}
        self.messages.append(activity)
        self.busy = True
        self.status = "Preparing a command"
        self.app.invalidate()

        async def propose() -> None:
            try:
                argv = await asyncio.to_thread(self.cli.propose_command, task, self.session)
                self._preview_admin(argv, activity)
            except Exception as exc:
                activity.update(role="error", text=(
                    f"I couldn’t prepare the command. {self.cli.display_error(exc)}"
                ))
                activity.pop("activity", None)
                self.status = "Ready"
            finally:
                self.busy = False
                self._keep_transcript_bottom()
                self.app.invalidate()

        self.app.create_background_task(propose())

    def _execute_approved_admin(self, argv: list[str]) -> None:
        self.busy = True
        self.status = "Running the approved command"
        self._append("tool", "You approved the command. I’ll run it in the terminal.")

        async def run() -> None:
            output: list[str] = []
            try:
                code = await run_in_terminal(
                    lambda: self.cli.execute_command(argv, requested_by="JARVIS", confirm=False, captured=output),
                    render_cli_done=True,
                )
                program = Path(argv[0]).name
                self.last_admin_result = f"Last approved administrator program: {program}. Exit status: {code}."
                text = "The command completed successfully." if code == 0 else f"The command exited with status {code}."
                if output and output[0]:
                    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", output[0])), default=0))
                    text += f"\n\n{fence}text\n{output[0]}\n{fence}"
                self._append("assistant" if code == 0 else "error", text, model="Command result")
                await self._save_command_result(["sudo", "--", program], code, "")
            except Exception as exc:
                self._append("error", f"I couldn’t complete the command. {self.cli.display_error(exc)}")
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.create_background_task(run())

    async def _save_command_result(self, argv: list[str], code: int, output: str) -> None:
        try:
            await asyncio.to_thread(
                self.cli.request, f"/api/jarvis/sessions/{quote(self.session, safe='')}/command-result",
                {"command": shlex.join(argv)[:4000], "exit_status": code, "output": output[-12000:]},
                timeout=5,
            )
            self.has_saved_history = True
            self.cli.set_session(self.session)
        except (OSError, ValueError, RuntimeError):
            self._append("tool", "The command result is visible here. Saving it to conversation history failed.")

    def _has_pending_action(self) -> bool:
        return bool(self.pending_admin or self.pending_launch or self.pending_user_command)

    def _cancel_action(self) -> None:
        self.pending_admin = self.pending_launch = self.pending_user_command = None
        self.status = "Ready"
        self._append("tool", "Cancelled. No command ran.")
        self._send_next()

    def _confirm_action(self, answer: str) -> bool:
        yes = answer in {"y", "yes", "/approve"}
        if not self._has_pending_action():
            if answer in {"/approve", "/cancel"}:
                self._append("tool", "There is no command waiting for permission.")
                return True
            return False
        if not yes and answer not in {"n", "no", "/cancel"}:
            return False
        if not yes:
            self._cancel_action()
            return True

        admin, launch, user = self.pending_admin, self.pending_launch, self.pending_user_command
        self.pending_admin = self.pending_launch = self.pending_user_command = None
        self.status = "Ready"
        if admin is not None:
            self._execute_approved_admin(admin)
        elif launch is not None:
            self.app.create_background_task(self._launch(launch))
        elif user is not None:
            self._execute_approved_user(user)
        self._send_next()
        return True

    def _preview_suggested_command(self, explicit: str | None = None) -> None:
        try:
            if explicit is None:
                latest = next((entry["text"] for entry in reversed(self.messages)
                               if entry["role"] == "assistant" and entry.get("text")), "")
                shells = re.findall(r"(?ms)^ {0,3}```(?:bash|sh|shell|zsh)[ \t]*\n(.*?)^ {0,3}```[ \t]*$", latest)
                if len(shells) != 1:
                    raise ValueError("Paste one command with `/run-user COMMAND` to review it before running.")
                lines = [line.strip() for line in shells[0].splitlines() if line.strip() and not line.lstrip().startswith("#")]
                if len(lines) != 1:
                    raise ValueError("Choose one command from the reply and paste it with `/run-user COMMAND`.")
                command = lines[0]
            else:
                command = explicit
            argv = self.cli.parse_admin_command(command, from_model=explicit is None)
            if Path(shlex.split(command)[0]).name.lower() == "sudo":
                if explicit is not None:
                    raise ValueError("Use `/run COMMAND` when you want administrator permissions.")
                self._preview_admin(argv)
                return
            self.pending_user_command = argv
            self.status = "Waiting for Yes / No"
            self._append("tool", f"Run this command as your user in `{self.workspace}`?\n"
                         f"```sh\n{shlex.join(argv)}\n```\n**Yes / No**")
        except (OSError, ValueError) as exc:
            self._append("error", str(exc))

    def _execute_approved_user(self, argv: list[str]) -> None:
        self.busy = True
        self.status = "Running the approved command"
        self.app.invalidate()

        async def run() -> None:
            try:
                with tempfile.TemporaryFile() as log:
                    process = await asyncio.create_subprocess_exec(
                        *argv, cwd=self.workspace, start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    )
                    try:
                        code = await asyncio.wait_for(process.wait(), timeout=60)
                    except TimeoutError:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                        await process.wait()
                        self._append("error", "The command exceeded 60 seconds and was stopped.")
                        return
                    log.seek(max(0, log.tell() - 12_000))
                    from backend.security.trust import trust_layer

                    output, _ = trust_layer.redact_secrets(log.read().decode(errors="replace"))
                detail = f"The command exited with status {code}."
                if output.strip():
                    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", output)), default=0))
                    detail += f"\n\n{fence}text\n{output.rstrip()}\n{fence}"
                self.last_admin_result = f"Last approved user command: {shlex.join(argv)}. Exit status: {code}."
                self._append("assistant" if code == 0 else "error", detail, model="Command result")
                await self._save_command_result(argv, code, output.strip())
            except (OSError, ValueError) as exc:
                self._append("error", f"I couldn’t run the command. {exc}")
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.create_background_task(run())

    def _local_input(self, text: str) -> bool:
        """Handle explicit image and GUI actions before sending a prompt."""
        if text.lower() in {"/image", "/image clipboard"}:
            self._attach_clipboard()
            return True
        if text == "/calculator":
            self._show_desktop_calculator(launch=True)
            return True
        if re.fullmatch(r"python(?:3)?\s+-m\s+tkinter\.Tk\(\)(?:\s*[+&])?", text):
            self._append("user", text)
            self._append("assistant", "Python’s `-m` expects a module name. `tkinter.Tk()` is a Python class call.",
                         model="Local help")
            self._show_desktop_calculator(launch=False)
            return True
        if text == "/images clear":
            self.attachments.clear()
            self.status = "Attachments cleared"
            self.app.invalidate()
            return True
        if "\n" in text:
            return False
        command, _, value = text.partition(" ")
        qml_command = command in {"qml", "qml6", "qml-qt6", "/usr/lib/qt6/bin/qml", "/usr/lib64/qt6/bin/qml"}
        direct_image = Path(text.strip("'\"")).suffix.lower() in IMAGE_SUFFIXES and (
            text.startswith(("/", "./", "../", "~/", "file://", "'", '"')) or Path(text).is_file()
        )
        if command not in {"/image", "/open"} and not qml_command and not direct_image:
            return False
        try:
            if command == "/image" or direct_image:
                name = (value if command == "/image" else text).strip()
                if not name:
                    raise ValueError("Use /image PATH or paste an image file path.")
                if not Path(name).expanduser().is_file():
                    parts = shlex.split(name)
                    if len(parts) == 1:
                        name = parts[0]
                self._add_image(name)
            else:
                arguments = shlex.split(value)
                if command == "/open" and not arguments and self.last_artifact:
                    files = [name for name in self.last_artifact["files"] if Path(name).suffix.lower() == ".qml"]
                    if len(files) == 1:
                        arguments = [str(Path(self.last_artifact["path"]) / files[0])]
                if len(arguments) != 1:
                    raise ValueError("Use /open PATH with one .qml file. Put paths containing spaces in quotes.")
                self._preview_launch(arguments[0])
        except (OSError, RuntimeError, ValueError) as exc:
            self._append("error", str(exc))
        return True

    def _submit(self) -> None:
        if self.voice_stop is not None:
            self.voice_stop.set()
            return
        if self.pending_approval:
            self._answer_approval()
            return
        voice_draft = self.voice_draft
        written = self._draft_text().strip()
        text = self.cli.normalize_multiline_input(self.pastes.expand(self.buffer.text, marked=True)).strip()
        if self.busy and not text:
            self.status = "Working · Esc stops the reply" if self.chat_task else "Working"
            self.app.invalidate()
            return
        self.voice_draft = False
        self.buffer.reset()
        self._composer_changed(self.buffer)
        self.pastes.clear()
        if not text:
            if self.attachments:
                self.status = "Enter a question about the attached images"
                self.app.invalidate()
            elif self.voice_enabled and not self._has_pending_action():
                self._toggle_listen()
            return
        if not (self._has_pending_action() and text.lower().rstrip(".!?") in {"y", "yes", "n", "no"}):
            self.history.add(written)
        if not voice_draft and text.startswith("!") and text[1:].strip():
            text = "/run-user " + text[1:].strip()
        if self.busy and text not in IMMEDIATE_COMMANDS:
            self.queued.append((text, voice_draft))
            self.app.invalidate()
            return
        self._dispatch(text, voice_draft)

    def _dispatch(self, text: str, voice_draft: bool = False) -> None:
        """Act on one complete message, whether just typed or taken from the queue."""
        if not voice_draft and self._confirm_action(text.lower().rstrip(".!?")):
            return
        if self._has_pending_action():
            self.pending_launch = self.pending_admin = self.pending_user_command = None
            self.status = "Ready"
        calculator = self._calculator_followup(text) if not self.attachments and not text.startswith("/") else None
        if calculator:
            self._answer_calculator(text, calculator)
            return
        if voice_draft:
            if not self.attachments and not self.has_saved_history and self._bare_continuation(text):
                self._history_action("resume", continuation=text)
            else:
                self._ask(text, {"plan": "plan", "review": "review"}.get(self.mode, "chat"))
            return
        if self._local_input(text):
            return
        if not self.attachments and requested_prompt(text):
            self._ask(text, "chat")
            return
        redesign = re.match(
            r"^(?:/calculator\s+redesign|(?:please\s+)?redesign\s+"
            r"(?:(?:the|our|my|existing|installed|desktop|qt|gui|localmind)\s+)*calculator)\b",
            text, re.I,
        )
        if text in {"/exit", "/quit"}:
            self.app.exit()
        elif text in {"/new", "/clear"}:
            self._cancel_voice()
            self.session = str(uuid.uuid4())
            self.has_saved_history = False
            self.messages.clear()
            self._clear_selection()
            self._rebuild_transcript([], self._selection_width, "")
            self._transcript_key = None
            self.transcript.reset()
            self.session_title = "New session"
            self.repository_path = None
            self.context_sources = []
            self.evidence_collected = False
            self.last_artifact = None
            self.attachments.clear()
            self.pending_launch = None
            self.last_admin_result = ""
            self.last_usage = self.vision_model = ""
            self.usage_by_model.clear()
            self.status = "New local session"
            self.app.layout.focus(self.input)
            self.app.invalidate()
        elif text == "/history" or text.startswith("/history "):
            self._history_action("list", text[8:].strip())
        elif text == "/resume" or text.startswith("/resume "):
            self._history_action("resume", text[7:].strip())
        elif text == "/fork" or text.startswith("/fork "):
            self._fork_conversation(text[5:].strip())
        elif redesign and not self.attachments:
            brief = text[redesign.end():].lstrip(" .,:-")
            self._run(lambda: self.cli.redesign_desktop_calculator(brief), "Calculator redesign", text)
        elif not self.attachments and not self.has_saved_history and self._bare_continuation(text):
            self._history_action("resume", continuation=text)
        elif text == "/sidebar":
            self.show_sidebar = not self.show_sidebar
            self.status = "Context sidebar " + ("shown" if self.show_sidebar else "hidden")
            self.app.invalidate()
        elif text == "/mouse":
            self.mouse_support = not self.mouse_support
            self._clear_selection()
            self.status = ("Transcript mouse on · drag to select, F4 to copy" if self.mouse_support
                           else "Terminal-native mouse selection")
            self.app.invalidate()
        elif text == "/copy selection":
            self._copy_text(self._selected_text(), empty="Drag over transcript text first.")
        elif text == "/copy conversation":
            self._copy_conversation()
        elif text in {"/copy", "/copy code"}:
            self._copy_last_response(code_only=text.endswith(" code"))
        elif text == "/help":
            self._show_help()
        elif text == "/model" or text.startswith("/model "):
            self._model_action(text[6:].strip())
        elif text == "/effort" or text.startswith("/effort "):
            effort = text[7:].strip().lower()
            if effort and effort not in EFFORT_LEVELS:
                self._append("error", "Choose an effort level with `/effort auto|off|low|medium|high`.")
            else:
                if effort:
                    self.reasoning_effort = None if effort == "auto" else effort
                self._append("tool", f"Reasoning effort · **{self.reasoning_effort or 'auto'}**")
        elif text == "/usage":
            self._show_usage()
        elif text == "/stats":
            self._show_model_stats()
        elif text == "/doctor":
            self._show_doctor()
        elif text == "/runtime" or text.startswith("/runtime "):
            self._set_runtime(text[8:].split())
        elif text == "/skills":
            skills = jarvis_workflows.list_skills()
            self._append("tool", "\n".join(f"- **{skill.name}** · {skill.description}" for skill in skills)
                         or "No local skills are installed. Use `@jarvis skills add PATH`.")
        elif text.startswith("/skill "):
            name, _, task = text[7:].strip().partition(" ")
            if not task.strip():
                self._append("error", "Use `/skill NAME TASK`.")
            else:
                try:
                    instructions = jarvis_workflows.skill_context(jarvis_workflows.get_skill(name))
                    self._ask(task.strip(), "chat", skill=instructions)
                except (OSError, ValueError) as exc:
                    self._append("error", str(exc))
        elif text == "/schedule" or text.startswith("/schedule "):
            self._show_schedules(text[9:].strip())
        elif text == "/listen":
            self._toggle_listen()
        elif text == "/voice" or text.startswith("/voice "):
            self._voice_command(text[6:].strip())
        elif text == "/speak":
            reply = next((message["text"] for message in reversed(self.messages)
                          if message["role"] == "assistant" and message.get("text")
                          and message.get("model") not in {"Command result", "Command preview", "Local command"}), "")
            self._speak(reply)
        elif text == "/test" or text.startswith("/test "):
            self._run(lambda: self.cli.run_approved_test(text[5:].strip() or None), "Project tests", text)
        elif text.startswith("/mode "):
            mode = text[6:].strip().lower()
            if mode in MODES:
                self.mode = mode
                self.status = f"Mode · {mode}"
                self.app.invalidate()
            else:
                self._append("error", "Choose ask, plan, build, or review.")
        elif text == "/agents":
            self._show_catalog()
        elif text == "/tools":
            self._show_catalog(tools=True)
        elif text == "/context":
            self._append("assistant", f"Workspace: {self.workspace}\nBranch: {self.branch}\nSession: {self.session}\nMode: {self.mode}\nAgent: selected per request\nModel: {self.model}\nTools: " + ", ".join(str(t.get("id")) for t in self.tools), agent="JARVIS context", model="local runtime")
        elif not self.attachments and not text.startswith("/") and self._is_artifact_followup(text):
            self._append("user", text)
            try:
                artifact = self.last_artifact or self.cli.find_recent_project(self.workspace)
                if not artifact:
                    self._append("assistant", f"No recent project directory was found under {self.workspace}.",
                                 agent="Local filesystem", model="read-only lookup")
                else:
                    self.last_artifact = artifact
                    report = self.cli.describe_project_artifact(artifact, review="review" in text.lower())
                    self._append("assistant", report, agent="Local filesystem", model="local filesystem")
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
        elif text == "/status":
            self._show_status()
        elif text == "/archon" or text.startswith("/archon "):
            self._show_archon(text.split()[1:])
        elif text in {"/nizho privacy", "/nizho pulse", "/nizho audit"}:
            prompt = {
                "/nizho privacy": "Show my Nizho privacy status.",
                "/nizho pulse": "Show my Nizho Pulse health.",
                "/nizho audit": "Verify the Nizho agent audit chain.",
            }[text]
            if self.attachments:
                self._append("error", "Send or clear the pending images before running a Nizho check.")
            else:
                self._ask(prompt, "system")
        elif text == "/memory":
            self._show_memory()
        elif text.startswith("/remember "):
            self._remember(text[len("/remember "):])
        elif text.startswith("/run "):
            self._request_admin(text, direct=True)
        elif text.startswith("/run-user "):
            self._append("user", text)
            self._preview_suggested_command(text[10:].strip())
        elif not self.attachments and re.fullmatch(r"(?:please\s+)?(?:run|execute)\s+(?:that|the (?:last|suggested))\s+command[.!]?", text, re.I):
            self._append("user", text)
            self._preview_suggested_command()
        elif text.startswith("/command "):
            self._request_admin(text)
        elif text.startswith("/install "):
            package = self.cli.package_install_request("install " + text[9:].strip())
            action = ((lambda: self.cli.install_with_archon(package, session_id=self.session)) if package
                      else (lambda: self.cli.install_dependencies_with_agent(text[9:].strip(), session_id=self.session)))
            self._run(action, "Archon install", text)
        elif text.startswith("/do "):
            self._start_task(text, jarvis_agent.AGENT, {"goal": text[4:].strip()})
        elif text == "/undo" or text == "/routine" or text.startswith("/routine "):
            self._routine_command(text)
        elif text.startswith("/plan "):
            self._ask(text[6:].strip(), "plan")
        elif text.startswith("/review "):
            self._ask(text[8:].strip(), "review")
        elif text.startswith("/build "):
            self._run(lambda: self.cli.create_project(text[7:].strip()), "Build", text)
        elif standalone_path(text):
            self._ask(text, {"plan": "plan", "review": "review"}.get(self.mode, "chat"))
        elif text.startswith("/"):
            self._append("error", f"Unknown command {text.split()[0]} · use /help")
        else:
            if self.attachments:
                self._ask(text, {"ask": "chat", "plan": "plan", "review": "review"}.get(self.mode, "chat"))
            elif self.cli.is_software_build_request(text):
                self._run(lambda: self.cli.create_project(text), "Build project", text)
            else:
                package = self.cli.package_install_request(text)
                if package:
                    self._run(lambda: self.cli.install_with_archon(package, session_id=self.session), "Archon install", text)
                elif self.cli.is_install_request(text):
                    self._run(lambda: self.cli.install_dependencies_with_agent(text, session_id=self.session), "Dependency analysis", text)
                elif self.cli.is_script_request(text):
                    self._run(lambda: self.cli.create_script(text), "Script agent", text)
                elif self.cli.is_system_action_request(text):
                    self._request_admin(text)
                elif self.mode == "ask" and self._send_talk({"steer": text}):
                    # While talking, typed words join the same conversation.
                    pass
                elif self.mode == "ask" and wants_agent(text):
                    self._start_task(text, jarvis_agent.AGENT, {"goal": text})
                elif self.mode == "build":
                    self._run(lambda: self.cli.create_project(text), "Build", text)
                else:
                    self._ask(text, {"ask": "chat", "plan": "plan", "review": "review"}.get(self.mode, "chat"))

    def _start_task(self, prompt: str, path: str, payload: dict[str, Any]) -> None:
        """Run a task-agent request in the transcript, with inline approvals."""
        self._cancel_voice()
        self._clear_selection()
        self._follow_transcript = True
        self._append("user", prompt)
        answer = {"role": "assistant", "text": "", "model": self.model, "activity": "I’m looking at what this needs."}
        self.messages.append(answer)
        self._keep_transcript_bottom()
        self.busy = True
        self.status = "Starting the task"
        self.app.invalidate()
        self.chat_task = self.app.create_background_task(self._stream_task(path, payload, answer))

    def _answer_approval(self) -> None:
        text = self.buffer.text.strip().lower().rstrip(".!?")
        decision = {"y": "yes", "yes": "yes", "a": "all", "all": "all", "n": "no", "no": "no"}.get(text)
        # A dictated "yes" may be a mishearing, so approval has to be typed.
        if decision is None or self.voice_draft:
            self.status = "Type yes, all or no · Esc stops the task"
            self.app.invalidate()
            return
        approval, self.pending_approval = self.pending_approval, None
        self.buffer.reset()
        self._composer_changed(self.buffer)
        self.status = "Working"
        self.app.invalidate()
        if self.chat_task is None and self._send_talk({"id": approval, "decision": decision}):
            self.status = "Ready"
            return

        async def send() -> None:
            try:
                await asyncio.to_thread(self.cli.request, f"{jarvis_agent.AGENT}/approvals/{approval}", {"decision": decision})
            except (OSError, RuntimeError, ValueError) as exc:
                self._append("error", f"I couldn’t send that answer, so nothing was approved. {exc}")
                self.app.invalidate()

        self.app.create_background_task(send())

    def _routine_command(self, text: str) -> None:
        _, _, rest = text.partition(" ")
        action, _, name = rest.strip().partition(" ")
        name = name.strip()
        if action == "run" and name:
            self._start_task(text, jarvis_agent.routine_path(name) + "/run", {})
            return

        async def invoke() -> None:
            try:
                if text == "/undo":
                    reply = jarvis_agent.describe_undo(
                        await asyncio.to_thread(self.cli.request, f"{jarvis_agent.AGENT}/undo", {}))
                elif action in {"", "list"}:
                    reply = jarvis_agent.describe_routines(
                        await asyncio.to_thread(self.cli.request, f"{jarvis_agent.AGENT}/routines"))
                elif action == "save" and name:
                    saved = await asyncio.to_thread(self.cli.request, f"{jarvis_agent.AGENT}/routines", {"name": name})
                    reply = f"Saved **{saved['name']}**. Replay it with `/routine run {saved['name']}`."
                elif action == "delete" and name:
                    await asyncio.to_thread(self.cli.request, jarvis_agent.routine_path(name), method="DELETE")
                    reply = f"Deleted **{name}**."
                else:
                    raise ValueError("Use `/routine`, `/routine save NAME`, `/routine run NAME`, or `/routine delete NAME`.")
                self._append("assistant", reply, model="LocalMind")
            except (OSError, RuntimeError, ValueError) as exc:
                self._append("error", self.cli.display_error(exc))
            self.app.invalidate()

        self._append("user", text)
        self.app.create_background_task(invoke())

    async def _stream_task(self, path: str, body: dict[str, Any], answer: dict[str, str]) -> None:
        import httpx

        started, event, done = time.monotonic(), "", False
        payload = {"session_id": self.session, "workspace_path": self.workspace, **body}
        if "goal" in body:
            if self.model_override:
                payload["chat_model"] = self.model_override
            if self.runtime_options:
                payload["runtime_options"] = self.runtime_options.copy()

        def note(role: str, text: str) -> None:
            self.messages.insert(self.messages.index(answer), {"role": role, "text": text})
            self._keep_transcript_bottom()

        try:
            async with (
                httpx.AsyncClient(base_url=self.cli.API, timeout=600, trust_env=False) as client,
                client.stream("POST", path, json=payload) as response,
            ):
                if response.is_error:
                    await response.aread()
                    self._http_error(response)
                async for line in response.aiter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                        continue
                    if not line.startswith("data: "):
                        continue
                    value = json.loads(line[6:])
                    if event == "meta":
                        self.session = value["session_id"]
                        self.model = answer["model"] = value["model"]
                        self.agent = value["agent"]
                    elif event == "agent":
                        self.status = answer["activity"] = value["detail"]
                    elif event == "tool":
                        # An unanswered question that timed out is no longer open.
                        self.pending_approval = None
                        note("tool", f"{jarvis_agent.MARKS.get(value['status'], '·')} {value['detail']}")
                    elif event == "approval":
                        self.pending_approval = value["id"]
                        detail = value["detail"]
                        if detail:
                            fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", detail)), default=0))
                            detail = f"\n{fence}text\n{detail}\n{fence}"
                        choices = "**Yes / All like this / No**" if value["undoable"] else "**Yes / No**"
                        note("tool", f"{value['summary']}?{detail}\n{choices}")
                        self.status = answer["activity"] = "Waiting for your answer"
                    elif event == "token":
                        answer.pop("activity", None)
                        answer["text"] += value["text"]
                        self._keep_transcript_bottom()
                    elif event == "error":
                        raise RuntimeError(value["error"])
                    elif event == "done":
                        done = True
                        answer["elapsed"] = f"{time.monotonic() - started:.1f}s"
                        self.has_saved_history = True
                        self.cli.set_session(self.session)
                        self._record_usage(self.model, value["usage"])
                    self.app.invalidate()
            if not done:
                raise RuntimeError("The task ended before JARVIS reported completion.")
            if self.voice_enabled and answer["text"]:
                self._speak(answer["text"].partition("\n\n**What ran**")[0])
        except asyncio.CancelledError:
            answer["text"] += "Stopped. Changes that already ran are kept; `/undo` reverses file changes."
        except Exception as exc:
            answer.update(role="error", text=str(exc) or exc.__class__.__name__)
        finally:
            answer.pop("activity", None)
            self.pending_approval = None
            self.busy = False
            self.chat_task = None
            self.status = "Ready"
            self._keep_transcript_bottom()
            self.app.invalidate()

    def _ask(self, prompt: str, mode: str, *, skill: str | None = None) -> None:
        self._cancel_voice()
        self._clear_selection()
        self._follow_transcript = True
        images = tuple(self.attachments)
        self.attachments.clear()
        self.vision_model = ""
        self._append("user", prompt + ("\n\nImages: " + ", ".join(path.name for path in images) if images else ""))
        answer = {
            "role": "assistant", "text": "", "model": self.model,
            "activity": "I’m reading the attached images." if images else "I’m preparing a local reply.",
        }
        self.messages.append(answer)
        self._keep_transcript_bottom()
        self.busy = True
        self.status = "Analyzing images locally" if images else "Routing request"
        self.app.invalidate()
        self.chat_task = self.app.create_background_task(self._stream(prompt, mode, answer, images, skill=skill))

    @staticmethod
    def _read_images(paths: tuple[Path | ClipboardImage, ...]) -> list[str]:
        encoded = []
        for path in paths:
            if isinstance(path, ClipboardImage):
                data = path.data
            else:
                with path.open("rb") as stream:
                    data = stream.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError(f"{path.name} exceeds the 5 MiB limit.")
            encoded.append(base64.b64encode(data).decode("ascii"))
        return encoded

    @staticmethod
    def _http_error(response: httpx.Response) -> None:
        if response.is_error:
            try:
                detail = response.json()["detail"]
            except (ValueError, KeyError):
                detail = response.reason_phrase
            raise RuntimeError(str(detail))

    async def _stream(self, prompt: str, mode: str, answer: dict[str, str],
                      images: tuple[Path | ClipboardImage, ...] = (), *, skill: str | None = None) -> None:
        import httpx

        payload: dict[str, Any] = {}
        started = time.monotonic()
        speech = jarvis_voice.SpeechBuffer() if self.voice_enabled else None
        speech_queue: asyncio.Queue[str | None] | None = None

        def offer_speech(text: str, *, final: bool = False) -> None:
            nonlocal speech_queue
            if speech is None or self.model == "Archon CLI":
                return
            sentences = speech.feed(text, final=final)
            if not sentences:
                return
            if speech_queue is None:
                queue: asyncio.Queue[str | None] = asyncio.Queue()
                speech_queue = queue

                async def utterances():
                    while (part := await queue.get()) is not None:
                        yield part

                self._play_speech(lambda: jarvis_voice.speak_stream(utterances()))
            for sentence in sentences:
                speech_queue.put_nowait(sentence)

        try:
            context = await asyncio.to_thread(self.cli.git_context)
            if self.last_admin_result:
                context = f"{context}\n\n{self.last_admin_result}"
            payload = {"prompt": prompt, "session_id": self.session, "mode": mode,
                       "context": context,
                       "workspace_id": self.cli.current_workspace_id(),
                       "workspace_path": self.workspace, "stream": True}
            if self.model_override:
                payload["chat_model"] = self.model_override
            if self.reasoning_effort:
                payload["reasoning_scale"] = self.reasoning_effort
            if self.runtime_options:
                payload["runtime_options"] = self.runtime_options.copy()
            if skill:
                payload["skill_instructions"] = skill
            vision_usage: dict[str, int] = {}
            async with httpx.AsyncClient(base_url=self.cli.API, timeout=600, trust_env=False) as client:
                if images:
                    encoded = await asyncio.to_thread(self._read_images, images)
                    analysis = await client.post("/api/jarvis/vision", json={"prompt": prompt, "images": encoded})
                    self._http_error(analysis)
                    observations = analysis.json()
                    payload["image_context"] = observations["observations"]
                    self.vision_model = observations["model"]
                    vision_usage = observations.get("usage", {})
                    self.status = "Image analysis ready · generating answer"
                    answer["activity"] = "I’ve read the images. I’m using those observations in the reply."
                    self.app.invalidate()
                done = False
                async with client.stream("POST", "/api/jarvis/chat", json=payload) as response:
                    if response.is_error:
                        await response.aread()
                        self._http_error(response)
                    event = ""
                    async for line in response.aiter_lines():
                        if line.startswith("event: "):
                            event = line[7:]
                            continue
                        if not line.startswith("data: ") or line[6:] == "[DONE]":
                            continue
                        value = json.loads(line[6:])
                        if event == "meta":
                            self.session = value.get("session_id", self.session)
                            self.agent = str(value.get("agent", "auto"))
                            self.model = str(value.get("model", self.model))
                            self.context_sources = [str(source) for source in value.get("context_used", [])]
                            if "repository_path" in value:
                                self.repository_path = value["repository_path"]
                            self.evidence_collected = bool(value.get("evidence_collected"))
                            answer["model"] = self.model
                        elif event == "agent":
                            self.status = str(value.get("detail") or value.get("name") or "Working")
                            if not answer["text"] and value.get("status") == "active":
                                detail = value.get("detail") or ""
                                if detail.startswith("Generating with"):
                                    answer["activity"] = "I’m drafting the reply."
                                elif detail:
                                    answer["activity"] = str(detail)
                        elif event == "thought":
                            self.status = "Reasoning locally"
                            if not answer["text"]:
                                answer["activity"] = "I’m working through the details."
                        elif event == "token":
                            self._keep_transcript_bottom()
                            answer.pop("activity", None)
                            chunk = str(value.get("text", ""))
                            answer["text"] += chunk
                            offer_speech(chunk)
                        elif event == "tool":
                            self._keep_transcript_bottom()
                            detail = f"{value.get('name', 'Tool')} · {value.get('detail') or value.get('status', '')}"
                            if value.get("path"):
                                detail += f"\n  {value['path']}"
                            self.messages.insert(-1, {"role": "tool", "text": detail})
                        elif event == "error":
                            raise RuntimeError(str(value.get("error", "Agent failed.")))
                        elif event == "done":
                            done = True
                            answer["elapsed"] = f"{time.monotonic() - started:.1f}s"
                            self.session = value.get("session_id", self.session)
                            self.has_saved_history = True
                            self.cli.set_session(self.session)
                            usage = value.get("usage", {})
                            self._record_usage(self.model, usage)
                            self._record_usage(self.vision_model, vision_usage)
                            if usage or vision_usage:
                                input_tokens = usage.get("prompt_tokens", 0) + vision_usage.get("prompt_tokens", 0)
                                output_tokens = usage.get("completion_tokens", 0) + vision_usage.get("completion_tokens", 0)
                                self.last_usage = f"{input_tokens:,} in · {output_tokens:,} out"
                                answer["usage"] = self.last_usage
                        self.app.invalidate()
                if not done:
                    raise RuntimeError("The response ended before JARVIS reported completion.")
                offer_speech("", final=True)
        except asyncio.CancelledError:
            if images and "image_context" not in payload:
                self.attachments[:] = images
            answer["text"] += ("\n\n" if answer["text"] else "") + "Reply stopped."
        except Exception as exc:
            if images and "image_context" not in payload:
                self.attachments[:] = images
            detail = str(exc) or exc.__class__.__name__
            if answer["text"]:
                answer["text"] += "\n\n**Interrupted:** " + detail
            else:
                answer.update(role="error", text=detail)
        finally:
            if speech_queue is not None:
                speech_queue.put_nowait(None)
            answer.pop("activity", None)
            self.busy = False
            self.chat_task = None
            self.status = "Ready"
            self._keep_transcript_bottom()
            self.app.invalidate()

    def _run(self, action, label: str, prompt: str) -> None:
        self._append("user", prompt)
        self.busy = True
        self.status = f"{label} · active"

        async def invoke() -> None:
            try:
                result = await run_in_terminal(action, render_cli_done=True, in_executor=True)
                if isinstance(result, dict) and result.get("kind") == "project":
                    self.last_artifact = result
                    if label == "Calculator redesign":
                        preview = local_calculator.select_calculator("", [], entry=Path(result["path"]) / "Main.qml")
                        if preview:
                            report = preview.describe() + f"\n\nGenerated by **{result['model']}**. Use `/open` to preview it."
                            self._append("assistant", report, model="Local files")
                            await self._save_local_turn(prompt, report)
                            return
                    report = self.cli.describe_project_artifact(result)
                    if any(Path(name).suffix.lower() == ".qml" for name in result.get("files", [])):
                        report += "\n\nUse `/open` to preview launching the Qt Quick app."
                    self._append("assistant", f"Here’s the project and its files.\n\n{report}",
                                 agent="JARVIS tools", model=result.get("model") or "Local filesystem")
                elif isinstance(result, int) and result != 0:
                    self._append("error", f"{label} exited with status {result}.")
                else:
                    self._append("assistant", f"I’ve returned to the chat. The {label.lower()} result is in the terminal output.",
                                 agent="JARVIS tools", model="LocalMind runtime")
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.invalidate()
        self.app.create_background_task(invoke())

    def _show_catalog(self, *, tools: bool = False) -> None:
        def display(catalog):
            self.agents, self.tools = catalog.get("agents", []), catalog.get("tools", [])
            if tools:
                text = "\n\n".join(
                    f"{tool.get('id')} · {tool.get('permission')} · agents: {', '.join(tool.get('agents', []))}\n"
                    f"{tool.get('description', '')}" for tool in self.tools
                )
                self._append("assistant", text or "No tools registered.", model="LocalMind registry")
            else:
                text = "\n".join(f"{agent.get('name', agent.get('id'))} · {agent.get('model') or 'local tools'}"
                                 for agent in self.agents)
                self._append("assistant", text or "No agents registered.", model="LocalMind")

        self._request_panel("/api/jarvis/agents", "Loading tools" if tools else "Loading agents", display)

    def _model_action(self, selector: str = "") -> None:
        if selector.lower() == "auto":
            self.model_override = None
            self._append("tool", "Model selection · **Automatic**")
            return
        self.busy = True
        self.status = "Checking installed models"

        async def choose() -> None:
            try:
                numbered = selector.isascii() and selector.isdecimal() and len(selector) <= 3
                if not numbered or not self.chat_models:
                    data = await asyncio.to_thread(self.cli.request, "/api/models", timeout=5)
                    self.chat_models = self.cli.installed_chat_models(data)
                if not selector:
                    selection = self.model_override or "Automatic"
                    if not self.chat_models:
                        self._append("tool", "Ollama reported no installed local chat models. Check `/doctor`.")
                        return
                    lines = [
                        f"{i}. **{row['name']}** · {row.get('status', 'installed')}"
                        for i, row in enumerate(self.chat_models, 1)
                    ]
                    self._append("tool", f"### Local chat models\n\nSelected · **{selection}**\n\n"
                                 + "\n".join(lines) + "\n\nUse `/model NUMBER` or `/model auto`.")
                    return

                selected = None
                if numbered and 1 <= int(selector) <= len(self.chat_models):
                    selected = self.chat_models[int(selector) - 1]
                elif not numbered:
                    selected = next((row for row in self.chat_models
                                     if selector in {row.get("id"), row["name"]}), None)
                if selected is None:
                    self._append("error", "Choose an installed chat model from `/model`.")
                    return
                self.model_override = selected["name"]
                self._append("tool", f"Selected **{self.model_override}** for chat replies. Use `/model auto` to reset.")
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.invalidate()
        self.app.create_background_task(choose())

    def _record_usage(self, model: str, usage: dict[str, int]) -> None:
        prompt = usage.get("prompt_tokens", 0)
        completion = usage.get("completion_tokens", 0)
        if model and (prompt or completion):
            self.usage_by_model.setdefault(model, Counter()).update(prompt=prompt, completion=completion)

    def _set_runtime(self, arguments: list[str]) -> None:
        if arguments == ["reset"]:
            self.runtime_options.clear()
        elif arguments:
            fields = {"context": "num_ctx", "gpu": "num_gpu"}
            if len(arguments) != 2 or arguments[0] not in fields:
                self._append("error", "Use `/runtime context N|auto`, `/runtime gpu N|auto`, or `/runtime reset`.")
                return
            field = fields[arguments[0]]
            value = arguments[1]
            from backend.runtime.manager import RuntimeOptions

            try:
                proposed = RuntimeOptions(**{
                    **self.runtime_options,
                    field: None if value == "auto" else int(value),
                })
            except ValueError:
                self._append("error", "Choose 1,024–32,768 context tokens or -1–256 GPU layers. Use auto for defaults.")
                return
            self.runtime_options = proposed.model_dump(exclude_none=True)
        context = self.runtime_options.get("num_ctx", "auto")
        gpu = self.runtime_options.get("num_gpu", "auto")
        self._append("tool", f"Ollama runtime · context **{context}** · GPU layers **{gpu}**")

    def _show_schedules(self, name: str) -> None:
        try:
            if name:
                data = jarvis_workflows.show_schedule(name)
                latest = data["last_result"]
                if latest:
                    summary = latest.get("summary") or latest.get("error") or latest.get("summary_error")
                    text = summary or json.dumps(latest["evidence"], indent=2, ensure_ascii=False)
                else:
                    text = "This schedule has not run yet."
                self._append("tool", f"### {name}\n\n{text}")
                return
            rows = jarvis_workflows.schedules()
            lines = [
                f"- **{row['name']}** · {row['category']} · every {row['interval'] // 60}m"
                + (" · paused" if not row["enabled"] else "")
                for row in rows
            ]
            self._append("tool", "\n".join(lines) or "No schedules saved. Use `@jarvis schedule add --help`.")
        except (OSError, ValueError, RuntimeError) as exc:
            self._append("error", str(exc))

    def _show_usage(self) -> None:
        if not self.usage_by_model:
            self._append("tool", "There is no measured token usage in this conversation since you opened it.")
            return
        counts = sum(self.usage_by_model.values(), Counter())
        lines = [
            f"- **{model}** · {usage['prompt']:,} in · {usage['completion']:,} out"
            for model, usage in self.usage_by_model.items()
        ]
        self._append("tool", "### Tokens since opening this conversation\n\n" + "\n".join(lines)
                     + f"\n\n**Total** · {counts['prompt']:,} in · {counts['completion']:,} out")

    def _show_doctor(self) -> None:
        self.busy = True
        self.status = "Checking the local runtime"

        async def probe() -> None:
            try:
                report = await asyncio.to_thread(self.cli.doctor_report)
                self._append("tool", "### Local runtime checks\n\n" + self.cli.format_doctor(report))
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.invalidate()
        self.app.create_background_task(probe())

    def _show_model_stats(self) -> None:
        from backend.jarvis.presentation import model_stats_markdown

        try:
            report = self.cli.request("/api/jarvis/stats", timeout=5)
            self._append("tool", model_stats_markdown(report["models"]))
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _show_archon(self, arguments: list[str]) -> None:
        self.busy = True
        self.status = "Reading Archon package data"

        async def read_report() -> None:
            try:
                report = await asyncio.to_thread(self.cli.archon_report, arguments)
                output = self.cli.format_archon_report(report)
                self._append("tool", "### Archon\n\n" + "\n".join("    " + line for line in output.splitlines()))
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.create_background_task(read_report())

    def _request_panel(self, endpoint: str, label: str, render, data: dict | None = None) -> None:
        self.busy = True
        self.status = label
        self.app.invalidate()

        async def load() -> None:
            try:
                args = (endpoint,) if data is None else (endpoint, data)
                result = await asyncio.to_thread(self.cli.request, *args, timeout=5)
                render(result)
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready"
                self.app.invalidate()

        self.app.create_background_task(load())

    def _show_status(self) -> None:
        def display(data):
            runtime = data.get("runtime", {})
            availability = "online" if runtime.get("ollamaAvailable") else "offline"
            models = ", ".join(runtime.get("loadedModels", [])) or "none"
            text = (f"Ollama: {availability}\nCloud fallback: disabled\nLoaded models: {models}\n"
                    f"Agents: {len(self.agents)} · tools: {len(self.tools)}")
            self._append("assistant", text, model="LocalMind")

        self._request_panel("/api/jarvis/status", "Checking runtime status", display)

    def _show_memory(self) -> None:
        self._request_panel("/api/jarvis/memory", "Reading memory", lambda data:
                            self._append("assistant", data.get("content") or "No saved memory.",
                                         model="MEMORY.md"))

    def _remember(self, note: str) -> None:
        self._request_panel("/api/jarvis/memory/notes", "Saving memory", lambda data:
                            self._append("assistant", f"Saved to {data['path']}", model="MEMORY.md"),
                            {"note": note[:2000]})

    def _copy_last_response(self, *, code_only: bool = False) -> None:
        last = next((m.get("text", "") for m in reversed(self.messages) if m.get("role") == "assistant" and m.get("text")), "")
        if code_only:
            blocks = re.findall(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n(.*?)^ {0,3}\1[ \t]*$", last)
            last = blocks[-1][1] if blocks else ""
        self._copy_text(last, empty="Nothing to copy yet")

    def _copy_conversation(self) -> None:
        turns = [
            ("You" if entry["role"] == "user" else "JARVIS") + "\n" + entry["text"]
            for entry in self.messages if entry["role"] in {"user", "assistant"} and entry.get("text")
        ]
        self._copy_text("\n\n".join(turns), empty="No conversation to copy yet.")

    def _copy_text(self, text: str, *, empty: str) -> None:
        if not text:
            self.status = empty
            self.app.invalidate()
            return
        commands = []
        if os.environ.get("WAYLAND_DISPLAY"):
            commands.append(["wl-copy", "--type", "text/plain;charset=utf-8"])
        if os.environ.get("DISPLAY"):
            commands.extend([["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]])
        for cmd in commands:
            exe = shutil.which(cmd[0])
            if exe:
                try:
                    subprocess.run([exe, *cmd[1:]], input=text, text=True, timeout=3,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                    self.status = f"Copied {len(text)} chars to clipboard ({cmd[0]})"
                    self.app.invalidate()
                    return
                except (OSError, subprocess.SubprocessError):
                    pass
        # Fallback: OSC 52 terminal clipboard sequence
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        try:
            self.app.output.write_raw(f"\x1b]52;c;{encoded}\x07")
            self.app.output.flush()
            self.status = f"Sent {len(text)} chars to terminal clipboard (OSC 52)"
        except OSError:
            self.status = "Clipboard tool unavailable (install wl-clipboard or xclip)"
        self.app.invalidate()

    def run(self, *, prepare=None, talk: bool = False) -> None:
        async def initialize() -> None:
            if prepare is not None:
                try:
                    await asyncio.to_thread(prepare)
                except Exception as exc:
                    self.busy = False
                    self.status = "Local runtime unavailable"
                    self._append("error", self.cli.display_error(exc))
                    return
            self.busy = False
            self.status = "Ready"
            if not self.fresh:
                self._history_action("startup")
            self.app.create_background_task(self._load_details())
            if talk and not self._talk_off_file().exists():
                self._start_talk(greet=True)
            self.app.invalidate()

        def start() -> None:
            if prepare is not None:
                self.busy = True
                self.status = "Connecting to LocalMind"
            self.app.create_background_task(initialize())

        self.app.run(pre_run=start)

