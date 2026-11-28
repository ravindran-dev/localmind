"""Full-screen terminal workspace for the LocalMind assistant."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.cursor_shapes import CursorShape, SimpleCursorShapeConfig
from prompt_toolkit.data_structures import Point
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Dimension, HSplit, Layout, VSplit, Window, WindowAlign
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import Frame

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
TERMINAL_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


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


def register_extended_keys() -> None:
    """Decode Shift+Enter and disambiguated control keys in prompt_toolkit."""
    keys = {
        "\x1b[13;2u": Keys.ControlJ,
        "\x1b[57414;2u": Keys.ControlJ,
        "\x1b[27;2;13~": Keys.ControlJ,
        "\x1b[13u": Keys.ControlM,
        "\x1b[57414u": Keys.ControlM,
        "\x1b[27u": Keys.Escape,
    }
    keys.update({f"\x1b[{ord(letter)};5u": Keys(f"c-{letter}")
                 for letter in "abcdefghijklmnopqrstuvwxyz"})
    for sequence, key in keys.items():
        ANSI_SEQUENCES.setdefault(sequence, key)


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


class JarvisTUI:
    FONT = {
        "J": ("█████", "   █ ", "   █ ", "█  █ ", " ██  "),
        "A": (" ███ ", "█   █", "█████", "█   █", "█   █"),
        "R": ("████ ", "█   █", "████ ", "█ █  ", "█  ██"),
        "V": ("█   █", "█   █", "█   █", " █ █ ", "  █  "),
        "I": ("█████", "  █  ", "  █  ", "  █  ", "█████"),
        "S": (" ████", "█    ", " ███ ", "    █", "████ "),
    }

    def __init__(self, cli: Any) -> None:
        self.cli = cli
        # Match OpenCode's home-first launch: persisted sessions stay in local
        # history, while this TUI starts a clean session unless a session is
        # selected explicitly in a future resume flow.
        self.session = str(uuid.uuid4())
        cli.set_session(self.session)
        self.workspace = str(Path.cwd())
        context = cli.git_context().splitlines()
        self.branch = next((x.partition(": ")[2] for x in context if x.startswith("Git branch:")),
                           "not a Git repository")
        self.model = "local Ollama"
        self.agent = "auto"
        self.mode = "ask"
        self.session_title = "New session"
        self.last_artifact: dict[str, Any] | None = None
        self.context_sources: list[str] = []
        self.evidence_collected = False
        self.show_sidebar = True
        self.mouse_support = False
        self.status = "Ready"
        self.busy = False
        self.chat_task: asyncio.Task | None = None
        self.attachments: list[Path | ClipboardImage] = []
        self.pending_launch: list[str] | None = None
        self.pending_admin: list[str] | None = None
        self.last_admin_result = ""
        self.last_usage = ""
        self.vision_model = ""
        self.messages: list[dict[str, str]] = []
        # Offset is measured in rendered transcript rows from the live bottom.
        # Keeping it in the view model lets keyboard and mouse scrolling work
        # while the prompt remains focused, as in OpenCode's session pane.
        self._follow_transcript = True
        self._transcript_cursor_line = 0
        self._rendered_line_count = 0
        self.pastes: list[tuple[str, str]] = []
        self.agents: list[dict[str, Any]] = []
        self.tools: list[dict[str, Any]] = []
        self._render_cache: dict[tuple[int, str, int], list[tuple[str, str]]] = {}
        register_extended_keys()

        self.buffer = Buffer(multiline=True, complete_while_typing=False)
        control = BufferControl(
            buffer=self.buffer,
            input_processors=[ConditionalProcessor(
                AfterInput("Ask anything…", "class:placeholder"),
                Condition(lambda: not self.buffer.text),
            )],
        )
        self.input = Window(control, height=self._input_height, wrap_lines=True,
                            style="class:composer.input")

        def composer(input_window, width):
            body = HSplit([
                ConditionalContainer(Window(FormattedTextControl(self._attachment_line), height=1),
                                     filter=Condition(lambda: bool(self.attachments))),
                input_window,
                Window(FormattedTextControl(self._composer_hint), height=1),
            ])
            return Frame(body, style="class:composer", width=width)

        self.home_composer = composer(self.input, Dimension(min=16, max=76, preferred=76))
        self.session_input = Window(BufferControl(
            buffer=self.buffer,
            input_processors=[ConditionalProcessor(
                AfterInput("Ask or type / for commands…", "class:placeholder"),
                Condition(lambda: not self.buffer.text),
            )],
        ), height=self._input_height, wrap_lines=True, style="class:composer.input")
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
            FormattedTextControl(self._transcript, focusable=False, show_cursor=False,
                                 get_cursor_position=self._transcript_cursor),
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

        @keys.add("escape", eager=True)
        def stop_or_dismiss(event) -> None:
            if self.pending_admin is not None:
                self.pending_admin = None
                self.status = "Ready"
                self._append("assistant", "I cancelled the preview. No command ran.", model="Local action")
            elif self.pending_launch is not None:
                self.pending_launch = None
                self._append("tool", "Launch cancelled.")
            elif self.chat_task and not self.chat_task.done():
                self.chat_task.cancel()

        @keys.add("f1", eager=True)
        def help_panel(event) -> None:
            self._show_help()

        @keys.add("f2", eager=True)
        def cycle_mode(event) -> None:
            modes = ("ask", "plan", "build", "review")
            self.mode = modes[(modes.index(self.mode) + 1) % len(modes)]
            event.app.invalidate()

        @keys.add("f3", eager=True)
        def paste_image(event) -> None:
            self._attach_clipboard()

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
            self.app.invalidate()

        can_scroll_up = Condition(
            lambda: bool(self.messages) and self.buffer.document.cursor_position_row == 0
        )
        can_scroll_down = Condition(
            lambda: bool(self.messages) and self.buffer.document.cursor_position_row >= self.buffer.document.line_count - 1
        )

        @keys.add("up", filter=can_scroll_up & Condition(lambda: not self.buffer.text), eager=True)
        def wheel_or_arrow_up(event) -> None:
            scroll_transcript(-3)

        @keys.add("down", filter=can_scroll_down & Condition(lambda: not self.buffer.text), eager=True)
        def wheel_or_arrow_down(event) -> None:
            scroll_transcript(3)

        @keys.add("pageup", eager=True)
        @keys.add("c-up", eager=True)
        def scroll_up(event) -> None:
            scroll_transcript(-max(1, (self.transcript.render_info.window_height if self.transcript.render_info else 10) - 2))

        @keys.add("pagedown", eager=True)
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
            self._submit()

        @keys.add("c-j", eager=True)
        def newline(event) -> None:
            self.buffer.insert_text("\n")

        @keys.add(Keys.BracketedPaste, eager=True)
        def paste(event) -> None:
            content = event.data.replace("\r\n", "\n").replace("\r", "\n")
            if content:
                if "\n" not in content.strip("\n") and len(content) <= 200:
                    self.buffer.insert_text(content.rstrip("\n"))
                else:
                    label = f"[paste {len(self.pastes) + 1} · {len(content)} chars]"
                    self.pastes.append((label, content))
                    self.buffer.insert_text(label)

        @keys.add("c-c", eager=True)
        def cancel(event) -> None:
            if self.buffer.text:
                self.buffer.reset()
                self.pastes.clear()
                self.status = "Draft cleared"
                event.app.invalidate()
            elif self.chat_task and not self.chat_task.done():
                self.chat_task.cancel()
            elif self.pending_launch or self.pending_admin:
                stop_or_dismiss(event)
            else:
                event.app.exit()

        @keys.add("c-d", eager=True)
        def exit_app(event) -> None:
            event.app.exit()

        output = JarvisTerminalOutput.from_pty(sys.stdout, term=os.environ.get("TERM")) if sys.stdout.isatty() else None
        self.app: Application[None] = Application(
            output=output,
            layout=Layout(root, focused_element=self.input), key_bindings=keys,
            style=Style.from_dict({
                "": "bg:#080c14 #d7dce5",
                "app": "bg:#080c14 #d7dce5",
                "home.logo": "#e9ebff bold",
                "home.logo.block": "#a78bfa bold",
                "home.mark": "#9eafff bold",
                "composer.attachment": "bg:#20232b #b8c5ff bold",
                "message.meta": "#8693aa",
                "home.sub": "bg:#080c14 #8b93a4",
                "home.detail": "bg:#080c14 #b8c0ce",
                "composer": "bg:#20232b #d7dce5",
                "composer.border": "bg:#20232b #697b95",
                "composer.input": "bg:#20232b #f0f2f5",
                "cursor": "bg:#f4c97b #10131a bold",
                "composer.hint": "bg:#20232b #8b93a4",
                "placeholder": "#777f90 italic",
                "transcript": "bg:#080c14 #d7dce5",
                "tabs": "bg:#17191f #d7dce5",
                "sidebar": "bg:#17191f #b7bdc9",
                "sidebar.divider": "bg:#080c14 #303541",
                "sidebar.heading": "bg:#17191f #8be9fd bold",
                "sidebar.label": "bg:#17191f #858d9c",
                "sidebar.value": "bg:#17191f #d7dce5",
                "sidebar.muted": "bg:#17191f #858d9c",
                "message.user": "bg:#080c14 #8be9fd bold",
                "message.assistant": "bg:#080c14 #a78bfa bold",
                "message.error": "bg:#080c14 #ff6b7a",
                "message.tool": "bg:#080c14 #f4c97b italic",
                "message.heading": "bg:#080c14 #f0f2f5 bold",
                "message.heading.1": "bg:#080c14 #8be9fd bold",
                "message.heading.2": "bg:#080c14 #f4c97b bold",
                "message.table": "bg:#080c14 #c8ced9",
                "message.table.header": "bg:#171d29 #8be9fd bold",
                "message.table.border": "bg:#080c14 #596579",
                "message.code": "bg:#151923 #e0e6f0",
                "message.code.label": "bg:#222936 #f4c97b bold",
                "message.code.border": "bg:#151923 #596579",
                "message.code.comment": "#94a4bc",
                "message.code.added": "#8ed2ad",
                "message.code.removed": "#ff9caa",
                "message.quote": "bg:#080c14 #9aa6bd italic",
                "message.rule": "bg:#080c14 #596579",
                "message.inline_code": "bg:#222936 #8be9fd",
                "message.link": "bg:#080c14 #8be9fd underline",
                "message.bold": "bold",
                "message.italic": "italic",
                "footer": "bg:#151923 #8b93a4",
                "footer.path": "bg:#151923 #8be9fd",
                "footer.state": "bg:#151923 #f4c97b",
            }),
            min_redraw_interval=0.025, full_screen=True, mouse_support=Condition(lambda: self.mouse_support), refresh_interval=0.12,
            terminal_size_polling_interval=0.35, erase_when_done=False,
            cursor=SimpleCursorShapeConfig(CursorShape.BLINKING_BEAM),
        )

    def _center(self, container):
        return VSplit([
            Window(width=Dimension(weight=1), style="class:app"),
            container,
            Window(width=Dimension(weight=1), style="class:app"),
        ], style="class:app")

    def _load_details(self) -> None:
        try:
            status = self.cli.request("/api/jarvis/status", timeout=3)
            catalog = self.cli.request("/api/jarvis/agents", timeout=3)
            self.agents = catalog.get("agents", [])
            self.tools = catalog.get("tools", [])
            general = next((m for m in status.get("models", [])
                            if m.get("id") == "general" and m.get("installed")), None)
            self.model = str((general or {}).get("name") or "local Ollama")
        except Exception as exc:
            if not self.busy:
                self.status = self.cli.display_error(exc)
        self.app.invalidate()

    def _input_height(self):
        rows, cols = self.app.output.get_size()
        width = min(74, cols - 2) if not self.messages else cols - 2 - (42 if self._sidebar_visible() else 0)
        width = max(12, width)
        lines = sum(max(1, (get_cwidth(line) + width - 1) // width)
                    for line in self.buffer.text.split("\n"))
        return Dimension.exact(min(lines, 7, max(1, rows - 8)))

    def _attachment_line(self):
        names = "   ".join(f"[{index}] {path.name}" for index, path in enumerate(self.attachments, 1))
        return FormattedText([("class:composer.attachment", "  Images   " + names)])

    def _composer_hint(self):
        cols = self.app.output.get_size().columns
        hint = "  Enter send  ·  Shift+Enter newline"
        if cols >= 70:
            hint += "  ·  F3 paste image"
        return FormattedText([("class:composer.hint", hint)])

    def _show_large_logo(self) -> bool:
        rows, cols = self.app.output.get_size()
        return rows >= 20 and cols >= 35

    def _logo(self):
        lines = [" ".join(self.FONT[letter][row] for letter in "JARVIS") for row in range(5)]
        return FormattedText([("class:home.logo.block", "\n".join(lines))])

    def _home_details(self):
        text = "F1 Help     F2 Mode     /open preview" if self.app.output.get_size().columns >= 40 else "F1 Help  ·  F2 Mode"
        return FormattedText([("class:home.detail", text)])

    def _footer(self):
        cols = max(12, self.app.output.get_size().columns)
        folder = Path(self.workspace).name or self.workspace
        if self.busy:
            frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
            state = frames[int(time.monotonic() * 10) % len(frames)] + " " + self.status
        else:
            state = self.status if self.status != "Ready" else (self.last_usage or "Ready")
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
            ("class:footer.state", right),
        ])

    def _transcript(self):
        messages_snapshot = self.messages
        cols = self.app.output.get_size().columns
        available = max(12, cols - (42 if self._sidebar_visible() else 0))
        width = min(110, max(10, available - 4))
        margin = " " * min(4, max(0, (available - width) // 2))
        result: list[tuple[str, str]] = []
        cache = {}
        for index, message in enumerate(messages_snapshot):
            if index:
                result.append(("", "\n"))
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
            body = str(message.get("text", ""))
            if message.get("activity"):
                result.extend(self._wrap_prose([("class:message.meta", message["activity"])], width, ""))
            key = (index, body, width)
            rendered = self._render_cache.get(key)
            if rendered is None:
                rendered = self._render_message_body(body, width)
            cache[key] = rendered
            result.extend(rendered)
        self._render_cache = cache
        indented = []
        line_start = True
        for style, text in result:
            for piece in text.splitlines(keepends=True):
                if line_start and piece != "\n":
                    indented.append(("", margin))
                indented.append((style, piece))
                line_start = piece.endswith("\n")
        result = indented
        self._rendered_line_count = sum(text.count("\n") for _, text in result)
        if self._follow_transcript:
            self._transcript_cursor_line = self._rendered_line_count
        return FormattedText(result)

    def _render_message_body(self, body: str, width: int) -> list[tuple[str, str]]:
        body = TERMINAL_CONTROLS.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
        lines = body.splitlines()
        result: list[tuple[str, str]] = []
        code_marker = ""
        code_language = ""
        index = 0
        while index < len(lines):
            line = lines[index]
            fence = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
            if fence and not code_marker:
                code_marker = fence[1]
                code_language = fence[2].strip().split(maxsplit=1)[0].lower() if fence[2].strip() else "code"
                label = "─ " + next(wrap_cells(code_language.upper(), max(3, width - 7))) + " "
                result.append(("", "\n"))
                result.append(("class:message.code.label",
                               "┌" + label + "─" * (width - 2 - get_cwidth(label)) + "┐\n"))
                index += 1
                continue
            if fence and code_marker and fence[1].startswith(code_marker) and not fence[2].strip():
                result.append(("class:message.code.border", "└" + "─" * (width - 2) + "┘\n"))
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
                result.append(("", "\n"))
                index += 1
                continue

            heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if heading:
                result.append(("", "\n"))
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
                quote = re.match(r"^\s*>\s?(.*)$", line)
                is_quote = bool(quote)
                if quote:
                    line, style = "  │ " + quote.group(1), "class:message.quote"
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
                        line = ("  " if not bullet.group(1) else "    ") + marker + "  " + content
                rendered_line = self._plain_markdown(line, preserve_code=True)
                continuation = "    " if line.startswith(("  • ", "  ☐ ", "  ☑ ")) else (
                    "    " if line.startswith("    ") else "")
                if is_quote:
                    continuation = "  │ "
                result.extend(self._wrap_prose(self._inline_segments(rendered_line, style), width, continuation))
            index += 1
        if code_marker:
            result.append(("class:message.code.border", "└" + "─" * (width - 2) + "┘\n"))
        return result

    @staticmethod
    def _wrap_prose(fragments, width: int, continuation: str):
        line_width = 0
        for style, fragment in fragments:
            for token in re.findall(r"\s+|\S+", fragment.expandtabs(4)):
                size = get_cwidth(token)
                if not token.isspace() and line_width and line_width + size > width:
                    yield "", "\n" + continuation
                    line_width = get_cwidth(continuation)
                if token.isspace() and line_width + size > width:
                    continue
                for index, piece in enumerate(wrap_cells(token, max(1, width - line_width))):
                    if index:
                        yield "", "\n"
                        line_width = 0
                    yield style, piece
                    line_width += get_cwidth(piece)
        yield "", "\n"

    def _render_table(self, rows: list[list[str]], width: int) -> list[tuple[str, str]]:
        if not rows:
            return []
        count = max(len(row) for row in rows)
        rows = [row + [""] * (count - len(row)) for row in rows]
        if count > 3 or count * 5 + (count - 1) * 3 + 2 > width:
            output: list[tuple[str, str]] = [("", "\n")]
            headers = rows[0]
            for row_index, row in enumerate(rows[1:]):
                title = row[0] or f"Row {row_index + 1}"
                output.append(("class:message.table.header", f"  {title}\n"))
                for header, value in zip(headers[1:], row[1:]):
                    label = f"    {header}: "
                    wrapped = textwrap.wrap(value, width=max(8, width - len(label) - 2),
                                            break_long_words=True) or [""]
                    output.append(("class:message.table", label + wrapped[0] + "\n"))
                    output.extend(("class:message.table", "      " + piece + "\n")
                                  for piece in wrapped[1:])
                output.append(("class:message.table.border", "  " + "─" * min(width - 4, 32) + "\n"))
            return output
        max_cell = max(5, min(28, (width - 3 * (count - 1) - 2) // count))
        widths = [min(max_cell, max(3, max(get_cwidth(row[column]) for row in rows)))
                  for column in range(count)]
        output: list[tuple[str, str]] = [("", "\n")]
        for row_index, row in enumerate(rows):
            cells = [list(wrap_cells(cell, widths[column]))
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
        context.extend([
            ("class:sidebar.label", "\n  Local model\n"),
            ("class:sidebar.value", f"  {self.model}\n"),
        ])
        if self.vision_model:
            context.append(("class:sidebar.value", f"  Vision: {self.vision_model}\n"))
        if self.context_sources:
            context.append(("class:sidebar.label", "\n  Context used\n"))
            context.extend(("class:sidebar.value", f"  · {source}\n") for source in self.context_sources)
        context.append(("class:sidebar.muted", "\n  /context details · /sidebar hide"))
        return FormattedText(context)

    @staticmethod
    def _is_artifact_followup(text: str) -> bool:
        value = text.lower()
        return bool(("where" in value and any(term in value for term in ("saved", "located", "file", "project", "it")))
                    or ("review" in value and any(term in value for term in ("it", "project", "file", "calculator", "app"))))

    def _calculator_followup(self, text: str) -> bool:
        value = text.lower()
        if re.search(r"\b(?:create|build|design|write|implement|redesign)\b", value):
            return False
        if re.search(r"\bcalculator\b", value):
            return bool(re.search(r"\b(?:ready|installed|open|launch|start|run|find)\b", value))
        if re.search(r"\b(?:desktop app|standalone app|terminal one|need an? app)\b", value) or (
            re.search(r"\b(?:ready|installed|open|launch|start|run)\b", value)
            and re.search(r"\b(?:it|the app|the application)\b", value)
        ):
            recent = [item["text"] for item in self.messages[-8:] if item["role"] == "user"]
            return any(re.search(r"\bcalculator\b", item, re.I) for item in recent)
        return False

    def _show_desktop_calculator(self, *, launch: bool) -> None:
        entry, launcher = self.cli.desktop_calculator_paths()
        if not entry.is_file() or not launcher.is_file():
            self._append("assistant", (
                "I couldn’t find an installed LocalMind Calculator. Run "
                "`@jarvis calculator install` in your shell to add it to the app menu."
            ), model="Local files")
            return
        if launch:
            try:
                self._preview_launch(str(entry))
            except (OSError, RuntimeError, ValueError) as exc:
                self._append("error", str(exc))
            return
        self._append("assistant", (
            "**LocalMind Calculator** is installed as a Qt Quick desktop app. Open it from your "
            "app menu, or type `/calculator` here and approve the launch."
        ), model="Local files")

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
        del self.messages[:-80]
        self._keep_transcript_bottom()
        self.app.invalidate()

    def _keep_transcript_bottom(self) -> None:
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
            "- **Esc** stops the current reply or cancels a pending action · **F2** cycles modes.\n"
            "- **PgUp / PgDn** scroll · `/copy` copies the last reply · `/copy code` copies its last code block.\n"
            "### Local actions\n"
            "- **F3** or `/image` attaches the clipboard image. `/image PATH` attaches a file. `/images clear` clears attachments.\n"
            "- `/calculator` previews opening the installed desktop calculator.\n"
            "- `/open PATH` previews a Qt Quick launch. `/approve` runs the displayed command as your user.\n"
            "- `/plan`, `/build`, `/review`, `/test` work with the current project.\n"
            "- `/context`, `/sidebar`, `/status`, `/agents`, `/tools`, `/memory`, `/remember`.\n"
            "- `/command TASK` proposes an administrator command. `/run COMMAND` previews the command you provide.\n"
            "- `/install`, `/mouse`, `/new`, `/exit`."
        ), agent="Help", model="LocalMind")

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
        self.pending_launch = self.pending_admin = None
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

    def _preview_launch(self, name: str) -> None:
        self.pending_launch = None
        path = Path(name).expanduser().resolve(strict=True)
        if path.suffix.lower() != ".qml" or not path.is_file():
            raise ValueError("Choose a local .qml file to open.")
        runner = self.cli.qt_quick_runner()
        self.pending_launch = [runner, str(path)]
        self._append("tool", f"Open this Qt Quick application as your user?\n"
                     f"```sh\n{shlex.join(self.pending_launch)}\n```\n"
                     "`/approve` launches it · **Esc** cancels.")

    async def _launch(self, argv: list[str]) -> None:
        try:
            with tempfile.TemporaryFile() as log:
                process = await asyncio.create_subprocess_exec(
                    *argv, cwd=str(Path(argv[1]).parent), start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                )
                try:
                    code = await asyncio.wait_for(process.wait(), timeout=0.6)
                except TimeoutError:
                    self._append("tool", f"Launched **{Path(argv[1]).name}** (PID {process.pid}).")
                else:
                    log.seek(0)
                    detail = log.read(2000).decode(errors="replace").strip()
                    self._append("error" if code else "tool",
                                 f"Qt Quick exited with status {code}." + ("\n" + detail if detail else ""))
        except (OSError, ValueError) as exc:
            self._append("error", str(exc))

    def _preview_admin(self, argv: list[str], activity: dict[str, str] | None = None) -> None:
        self.pending_admin = argv
        self.status = "Waiting for approval"
        preview = shlex.join(["sudo", "--", *argv])
        text = (
            f"Here’s the command I’m ready to run as administrator in `{self.workspace}`.\n"
            f"```sh\n{preview}\n```\n"
            "Type `/approve` to continue or press **Esc** to cancel."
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
                    lambda: self.cli.execute_command(argv, requested_by="JARVIS", captured=output),
                    render_cli_done=True,
                )
                self.last_admin_result = f"Last approved administrator command: {shlex.join(argv)}. Exit status: {code}."
                text = "The command completed successfully." if code == 0 else f"The command exited with status {code}."
                if output and output[0]:
                    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", output[0])), default=0))
                    text += f"\n\n{fence}text\n{output[0]}\n{fence}"
                self._append("assistant" if code == 0 else "error", text, model="Command result")
            except Exception as exc:
                self._append("error", f"I couldn’t complete the command. {self.cli.display_error(exc)}")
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
        if text == "/approve":
            if self.pending_admin:
                argv, self.pending_admin = self.pending_admin, None
                self._execute_approved_admin(argv)
            elif self.pending_launch:
                argv, self.pending_launch = self.pending_launch, None
                self.app.create_background_task(self._launch(argv))
            else:
                self._append("assistant", "There’s no action waiting for approval.", model="Local action")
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
        if self.busy:
            self.status = "Working · Esc stops the reply" if self.chat_task else "Working"
            self.app.invalidate()
            return
        text = self.buffer.text
        self.buffer.reset()
        for label, content in self.pastes:
            text = text.replace(label, "\n\n[Pasted content]\n" + content + "\n\n", 1)
        self.pastes.clear()
        text = self.cli.normalize_multiline_input(text).strip()
        if not text:
            if self.attachments:
                self.status = "Enter a question about the attached images"
                self.app.invalidate()
            return
        if text != "/approve":
            self.pending_launch = None
            self.pending_admin = None
            if self.status == "Waiting for approval":
                self.status = "Ready"
        if self._local_input(text):
            return
        if text in {"/exit", "/quit"}:
            self.app.exit()
        elif text == "/new":
            self.session = str(uuid.uuid4())
            self.cli.set_session(self.session)
            self.messages.clear()
            self.session_title = "New session"
            self.context_sources = []
            self.evidence_collected = False
            self.last_artifact = None
            self.attachments.clear()
            self.pending_launch = None
            self.last_admin_result = ""
            self.last_usage = self.vision_model = ""
            self.status = "New local session"
            self.app.layout.focus(self.input)
            self.app.invalidate()
        elif text == "/sidebar":
            self.show_sidebar = not self.show_sidebar
            self.status = "Context sidebar " + ("shown" if self.show_sidebar else "hidden")
            self.app.invalidate()
        elif text == "/mouse":
            self.mouse_support = not self.mouse_support
            self.status = "TUI mouse wheel " + ("enabled (hold Shift to select)" if self.mouse_support else "disabled (drag-select enabled)")
            self.app.invalidate()
        elif text in {"/copy", "/copy code"}:
            self._copy_last_response(code_only=text.endswith(" code"))
        elif text == "/help":
            self._show_help()
        elif text == "/test" or text.startswith("/test "):
            self._run(lambda: self.cli.run_approved_test(text[5:].strip() or None), "Project tests", text)
        elif text.startswith("/mode "):
            mode = text[6:].strip().lower()
            if mode in {"ask", "plan", "build", "review"}:
                self.mode = mode
                self.status = f"Mode · {mode}"
                self.app.invalidate()
            else:
                self._append("error", "Choose ask, plan, build, or review.")
        elif text == "/agents":
            self._show_agents()
        elif text == "/tools":
            self._show_tools()
        elif text == "/context":
            self._append("assistant", f"Workspace: {self.workspace}\nBranch: {self.branch}\nSession: {self.session}\nMode: {self.mode}\nAgent: selected per request\nModel: {self.model}\nTools: " + ", ".join(str(t.get("id")) for t in self.tools), agent="JARVIS context", model="local runtime")
        elif not self.attachments and not text.startswith("/") and self._calculator_followup(text):
            self._append("user", text)
            self._show_desktop_calculator(
                launch=bool(re.match(r"^(?:please\s+)?(?:open|launch|start|run)\b", text, re.I)),
            )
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
        elif text == "/memory":
            self._show_memory()
        elif text.startswith("/remember "):
            self._remember(text[len("/remember "):])
        elif text.startswith("/run "):
            self._request_admin(text, direct=True)
        elif text.startswith("/command "):
            self._request_admin(text)
        elif text.startswith("/install "):
            package = self.cli.package_install_request("install " + text[9:].strip())
            action = (lambda: self.cli.install_with_archon(package)) if package else (lambda: self.cli.install_dependencies_with_agent(text[9:].strip()))
            self._run(action, "Archon install", text)
        elif text.startswith("/plan "):
            self._ask(text[6:].strip(), "plan")
        elif text.startswith("/review "):
            self._ask(text[8:].strip(), "review")
        elif text.startswith("/build "):
            self._run(lambda: self.cli.create_project(text[7:].strip()), "Build", text)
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
                    self._run(lambda: self.cli.install_with_archon(package), "Archon install", text)
                elif self.cli.is_install_request(text):
                    self._run(lambda: self.cli.install_dependencies_with_agent(text), "Dependency analysis", text)
                elif self.cli.is_script_request(text):
                    self._run(lambda: self.cli.create_script(text), "Script agent", text)
                elif self.cli.is_system_action_request(text):
                    self._request_admin(text)
                elif self.mode == "build":
                    self._run(lambda: self.cli.create_project(text), "Build", text)
                else:
                    self._ask(text, {"ask": "chat", "plan": "plan", "review": "review"}.get(self.mode, "chat"))

    def _ask(self, prompt: str, mode: str) -> None:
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
        self.chat_task = self.app.create_background_task(self._stream(prompt, mode, answer, images))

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
                      images: tuple[Path | ClipboardImage, ...] = ()) -> None:
        payload: dict[str, Any] = {}
        started = time.monotonic()
        try:
            context = self.cli.git_context()
            if self.last_admin_result:
                context = f"{context}\n\n{self.last_admin_result}"
            payload = {"prompt": prompt, "session_id": self.session, "mode": mode,
                       "context": context,
                       "workspace_id": self.cli.current_workspace_id(),
                       "workspace_path": self.workspace, "stream": True}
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
                            self.cli.set_session(self.session)
                            self.agent = str(value.get("agent", "auto"))
                            self.model = str(value.get("model", self.model))
                            self.context_sources = [str(source) for source in value.get("context_used", [])]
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
                            answer["text"] += str(value.get("text", ""))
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
                            self.cli.set_session(self.session)
                            usage = value.get("usage", {})
                            if usage or vision_usage:
                                input_tokens = usage.get("prompt_tokens", 0) + vision_usage.get("prompt_tokens", 0)
                                output_tokens = usage.get("completion_tokens", 0) + vision_usage.get("completion_tokens", 0)
                                self.last_usage = f"{input_tokens:,} in · {output_tokens:,} out"
                                answer["usage"] = self.last_usage
                        self.app.invalidate()
                if not done:
                    raise RuntimeError("The response ended before JARVIS reported completion.")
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
                result = await run_in_terminal(action, render_cli_done=True)
                if isinstance(result, dict) and result.get("kind") == "project":
                    self.last_artifact = result
                    report = self.cli.describe_project_artifact(result)
                    if any(Path(name).suffix.lower() == ".qml" for name in result.get("files", [])):
                        report += "\n\nUse `/open` to preview launching the Qt Quick app."
                    self._append("assistant", f"Here’s the project and its files.\n\n{report}",
                                 agent="JARVIS tools", model="Local filesystem")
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

    def _show_agents(self) -> None:
        try:
            catalog = self.cli.request("/api/jarvis/agents", timeout=5)
            self.agents, self.tools = catalog.get("agents", []), catalog.get("tools", [])
            text = "\n".join(f"{x.get('name', x.get('id'))} · {x.get('model') or 'local tools'}"
                             for x in self.agents)
            self._append("assistant", text or "No agents registered.", agent="JARVIS agents", model="LocalMind")
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _show_tools(self) -> None:
        try:
            catalog = self.cli.request("/api/jarvis/agents", timeout=5)
            self.tools = catalog.get("tools", [])
            text = "\n\n".join(f"{x.get('id')} · {x.get('permission')} · agents: {', '.join(x.get('agents', []))}\n{x.get('description', '')}"
                               for x in self.tools)
            self._append("assistant", text or "No tools registered.", agent="JARVIS tools", model="Shared LocalMind registry")
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _show_status(self) -> None:
        try:
            data = self.cli.request("/api/jarvis/status", timeout=5)
            runtime = data.get("runtime", {})
            text = f"Ollama: {'online' if runtime.get('ollamaAvailable') else 'offline'}\nCloud fallback: disabled\nLoaded models: {', '.join(runtime.get('loadedModels', [])) or 'none'}\nAgents: {len(self.agents)} · tools: {len(self.tools)}"
            self._append("assistant", text, agent="JARVIS status", model="LocalMind")
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _show_memory(self) -> None:
        try:
            data = self.cli.request("/api/jarvis/memory", timeout=5)
            self._append("assistant", data.get("content") or "No saved memory.", agent="JARVIS memory", model="MEMORY.md")
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _remember(self, note: str) -> None:
        try:
            data = self.cli.request("/api/jarvis/memory/notes", {"note": note[:2000]}, timeout=5)
            self._append("assistant", f"Saved to {data['path']}", agent="JARVIS memory", model="MEMORY.md")
        except Exception as exc:
            self._append("error", self.cli.display_error(exc))

    def _copy_last_response(self, *, code_only: bool = False) -> None:
        last = next((m.get("text", "") for m in reversed(self.messages) if m.get("role") == "assistant" and m.get("text")), "")
        if code_only:
            blocks = re.findall(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n(.*?)^ {0,3}\1[ \t]*$", last)
            last = blocks[-1][1] if blocks else ""
        if not last:
            self.status = "Nothing to copy yet"
            self.app.invalidate()
            return
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            exe = shutil.which(cmd[0])
            if exe:
                try:
                    subprocess.run([exe, *cmd[1:]], input=last, text=True, timeout=3, check=True)
                    self.status = f"Copied {len(last)} chars to clipboard ({cmd[0]})"
                    self.app.invalidate()
                    return
                except (OSError, subprocess.SubprocessError):
                    pass
        # Fallback: OSC 52 terminal clipboard sequence
        encoded = base64.b64encode(last.encode("utf-8")).decode("ascii")
        try:
            sys.stdout.write(f"\x1b]52;c;{encoded}\x07")
            sys.stdout.flush()
            self.status = f"Sent {len(last)} chars to terminal clipboard (OSC 52)"
        except OSError:
            self.status = "Clipboard tool unavailable (install wl-clipboard or xclip)"
        self.app.invalidate()

    def run(self) -> None:
        def start() -> None:
            self.app.create_background_task(asyncio.to_thread(self._load_details))

        self.app.run(pre_run=start)

