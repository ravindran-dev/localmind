"""Responsive full-screen JARVIS interface inspired by OpenCode's TUI."""

from __future__ import annotations

import html
import json
import re
import shlex
import textwrap
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.cursor_shapes import CursorShape, SimpleCursorShapeConfig
from prompt_toolkit.data_structures import Point
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Dimension, HSplit, Layout, VSplit, Window, WindowAlign
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame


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
        self.status = "Ready · local inference · no cloud fallback"
        self.busy = False
        self.messages: list[dict[str, str]] = []
        # Offset is measured in rendered transcript rows from the live bottom.
        # Keeping it in the view model lets keyboard and mouse scrolling work
        # while the prompt remains focused, as in OpenCode's session pane.
        self._follow_transcript = True
        self._transcript_cursor_line = 0
        self._rendered_line_count = 0
        self._state_lock = threading.Lock()
        self.pastes: list[tuple[str, str]] = []
        self.agents: list[dict[str, Any]] = []
        self.tools: list[dict[str, Any]] = []
        self._load_details()

        self.buffer = Buffer(multiline=True, complete_while_typing=False)
        control = BufferControl(
            buffer=self.buffer,
            input_processors=[ConditionalProcessor(
                AfterInput("Ask anything…", "class:placeholder"),
                Condition(lambda: not self.buffer.text),
            )],
        )
        self.input = Window(control, height=Dimension(min=1, preferred=1, max=4),
                            wrap_lines=True, style="class:composer.input")
        def composer_body(input_window):
            return HSplit([
                input_window,
                Window(FormattedTextControl(lambda: [("class:composer.hint",
                       ("  ↑↓ move cursor · PgUp/PgDn scroll · Enter send · Ctrl+J newline  "
                        if self.messages else
                        "  Enter send · Ctrl+J newline · Ctrl+C clear/exit  "))]),
                       height=1, dont_extend_height=True),
            ])
        self.home_composer = Frame(composer_body(self.input), style="class:composer",
                                   width=Dimension(min=12, max=75, preferred=75))
        self.session_input = Window(BufferControl(
            buffer=self.buffer,
            input_processors=[ConditionalProcessor(
                AfterInput("Ask anything…", "class:placeholder"),
                Condition(lambda: not self.buffer.text),
            )],
        ), height=Dimension(min=1, preferred=1, max=4), wrap_lines=True,
            style="class:composer.input")
        self.session_composer = Frame(composer_body(self.session_input), style="class:composer",
                                      width=Dimension(min=40, preferred=110, weight=1))

        home_logo = ConditionalContainer(
            Window(FormattedTextControl(self._logo), height=5, align=WindowAlign.CENTER),
            filter=Condition(lambda: self.app.output.get_size().rows >= 20),
        )
        compact_logo = ConditionalContainer(
            Window(FormattedTextControl(self._compact_logo), height=1,
                   align=WindowAlign.CENTER),
            filter=Condition(lambda: self.app.output.get_size().rows < 20),
        )
        home_details = ConditionalContainer(
            Window(FormattedTextControl(self._home_details), height=2,
                   align=WindowAlign.CENTER),
            filter=Condition(lambda: self.app.output.get_size().rows >= 18),
        )
        home_subtitle = ConditionalContainer(
            Window(FormattedTextControl(lambda: [("class:home.sub",
                   "LOCALMIND  ·  PRIVATE LOCAL ASSISTANT")]), height=1,
                   align=WindowAlign.CENTER),
            filter=Condition(lambda: self.app.output.get_size().rows >= 20),
        )
        home = HSplit([
            Window(height=Dimension(weight=1)),
            home_logo,
            compact_logo,
            home_subtitle,
            Window(height=1),
            self._center(self.home_composer),
            home_details,
            Window(height=Dimension(weight=1)),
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

        @keys.add("up", filter=can_scroll_up, eager=True)
        def wheel_or_arrow_up(event) -> None:
            scroll_transcript(-3)

        @keys.add("down", filter=can_scroll_down, eager=True)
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
                label = f"[pasted {len(content)} chars]"
                self.pastes.append((label, content))
                self.buffer.insert_text(label)

        @keys.add("c-c", eager=True)
        def cancel(event) -> None:
            if self.buffer.text:
                self.buffer.reset()
                self.status = "Input cleared"
                event.app.invalidate()
            else:
                event.app.exit()

        @keys.add("c-d", eager=True)
        def exit_app(event) -> None:
            event.app.exit()

        self.app: Application[None] = Application(
            layout=Layout(root, focused_element=self.input), key_bindings=keys,
            style=Style.from_dict({
                "": "bg:#080c14 #d7dce5",
                "app": "bg:#080c14 #d7dce5",
                "home.logo": "bg:#080c14 #a78bfa bold",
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
            full_screen=True, mouse_support=Condition(lambda: self.mouse_support), refresh_interval=0.12,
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
            self.status = self.cli.display_error(exc)

    def _logo(self):
        lines = tuple(" ".join(self.FONT[letter][row] for letter in "JARVIS") for row in range(5))
        return FormattedText([("class:home.logo", "\n".join(lines))])

    def _compact_logo(self):
        label = "J A R V I S" if self.app.output.get_size().columns >= 18 else "JARVIS"
        return FormattedText([("class:home.logo", label)])

    def _home_details(self):
        width = max(24, self.app.output.get_size().columns - 6)
        line1 = f"Ask · Plan · Build · Review   Agent · auto   Model · {self.model}   Local only"
        names = " · ".join(str(t.get("id", "")) for t in self.tools if t.get("id"))
        line2 = f"Agents · {len(self.agents)}   Tools · {names or '/tools'}"
        if width < 72:
            line1 = f"Mode · {self.mode}   Agent · auto   Model · local"
        elif width < 92:
            line1 = f"Ask · Plan · Build · Review   Agent · auto   Model · {self.model}"
        if len(line2) > width:
            line2 = "Agents · /agents   Tools · /tools   ·   /help"
        return FormattedText([("class:home.detail", line1 + "\n" + line2)])

    def _footer(self):
        cols = max(20, self.app.output.get_size().columns)
        path = self.workspace
        max_path = max(8, cols // (4 if cols < 82 else 3))
        if len(path) > max_path:
            path = "…" + path[-max_path + 1:]
        if self.busy:
            frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
            state = frames[int(time.monotonic() * 10) % len(frames)] + " " + self.status
        else:
            state = f"{self.mode.upper()} · {self.agent} · {self.model} · local"
        shortcuts = "/new /sidebar /agents /tools /help /exit" if cols >= 120 else "/agents /tools /help /exit"
        if cols < 82 and not self.busy:
            state = f"{self.mode.upper()} · {self.agent}"
        gap = max(0, cols - len(path) - len(state) - len(shortcuts) - 5)
        return FormattedText([
            ("class:footer.path", f" {path} "),
            ("class:footer", "·" + " " * gap),
            ("class:footer.state", f"{state} "),
            ("class:footer", f"{shortcuts} "),
        ])

    def _transcript(self):
        with self._state_lock:
            messages_snapshot = [dict(m) for m in self.messages]
        width = max(24, self.app.output.get_size().columns - 6 - (42 if self._sidebar_visible() else 0))
        result: list[tuple[str, str]] = []
        for index, message in enumerate(messages_snapshot):
            if index:
                result.append(("", "\n"))
            role = message.get("role")
            if role == "user":
                result.append(("class:message.user", "You  ›\n"))
            elif role == "error":
                result.append(("class:message.error", "JARVIS error\n"))
            elif role == "tool":
                result.append(("class:message.tool", "Workspace tool\n"))
            else:
                result.append(("class:message.assistant",
                               f"{message.get('agent', 'JARVIS')}  ·  {message.get('model', self.model)}\n"))
            result.extend(self._render_message_body(str(message.get("text", "")), width))
        self._rendered_line_count = sum(text.count("\n") for _, text in result)
        return FormattedText(result)

    def _render_message_body(self, body: str, width: int) -> list[tuple[str, str]]:
        body = self._summarize_file_payload(body)
        # Agent/tool payloads occasionally arrive as JSON strings rather than
        # rendered Markdown. Decode escaped newlines only when that is clearly
        # the dominant representation; leave ordinary backslashes untouched.
        if body.count("\\n") >= 3 and body.count("\\n") > body.count("\n"):
            body = body.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "    ")
        lines = body.splitlines()
        result: list[tuple[str, str]] = []
        in_code = False
        index = 0
        while index < len(lines):
            line = lines[index].rstrip("\r")
            fence = re.match(r"^\s*(```+|~~~+)(.*)$", line)
            if fence:
                if not in_code:
                    language = (fence.group(2).strip().split(maxsplit=1)[0]
                                if fence.group(2).strip() else "code")[:18]
                    border = "─" * max(4, min(24, width - len(language) - 8))
                    result.append(("class:message.code.label", f"\n  ╭─ {language.upper()} {border}\n"))
                    in_code = True
                else:
                    result.append(("class:message.code.border", "  ╰" + "─" * max(4, min(width - 4, 48)) + "\n"))
                    in_code = False
                index += 1
                continue
            if in_code:
                code = line.expandtabs(4)
                wrapped = textwrap.wrap(code, width=max(12, width - 4), break_long_words=True,
                                        break_on_hyphens=False, replace_whitespace=False,
                                        drop_whitespace=False) or [""]
                result.extend(("class:message.code", "  │ " + piece + "\n") for piece in wrapped)
                index += 1
                continue
            if line.strip().startswith("|"):
                rows: list[list[str]] = []
                while index < len(lines) and lines[index].strip().startswith("|"):
                    cells = [self._plain_markdown(cell.strip())
                             for cell in lines[index].strip().strip("|").split("|")]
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
                wrapped = textwrap.wrap(rendered_line, width=width, break_long_words=True,
                                        break_on_hyphens=False, subsequent_indent=continuation,
                                        replace_whitespace=False, drop_whitespace=True) or [""]
                for piece in wrapped:
                    result.extend(self._inline_segments(piece, style))
                    result.append((style, "\n"))
            index += 1
        if in_code:
            result.append(("class:message.code.border", "  ╰" + "─" * max(4, min(width - 4, 48)) + "\n"))
        return result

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
        widths = [min(max_cell, max(3, max(len(row[column]) for row in rows)))
                  for column in range(count)]
        output: list[tuple[str, str]] = [("", "\n")]
        for row_index, row in enumerate(rows):
            cells = [textwrap.wrap(cell, width=widths[column], break_long_words=True,
                                   break_on_hyphens=False) or [""]
                     for column, cell in enumerate(row)]
            for line_number in range(max(map(len, cells))):
                values = [(cells[column][line_number] if line_number < len(cells[column]) else "").ljust(widths[column])
                          for column in range(count)]
                output.append(("class:message.table.header" if row_index == 0 else "class:message.table",
                               "  " + " │ ".join(values).rstrip() + "\n"))
            if row_index == 0:
                border = "  " + "─┼─".join("─" * size for size in widths) + "\n"
                output.append(("class:message.table.border", border))
        output.append(("", "\n"))
        return output

    def _summarize_file_payload(self, body: str) -> str:
        match = None
        payload = None
        for candidate in re.finditer(r"```(?:json)?\s*\n([\s\S]*?)\n\s*```", body, re.I):
            try:
                decoded = json.loads(candidate.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, dict) and isinstance(decoded.get("files"), list):
                match, payload = candidate, decoded
                break
        if match is None or payload is None:
            return body
        files = payload.get("files") if isinstance(payload, dict) else None
        if not isinstance(files, list) or not files or not all(isinstance(item, dict) for item in files):
            return body
        summary = ["\n", "PROPOSED FILES", "─" * 32]
        for item in files[:20]:
            content = str(item.get("content", ""))
            name = str(item.get("path", "unnamed file"))
            summary.append(f"  {name}  ·  {len(content.splitlines())} lines")
        proposed = {Path(str(item.get("path", ""))).name for item in files}
        saved = {Path(str(name)).name for name in self.last_artifact.get("files", [])} if self.last_artifact else set()
        if self.last_artifact and proposed and proposed <= saved:
            summary.append(f"Saved to: {self.last_artifact.get('path', '')}")
        else:
            summary.append("Proposed content · no successful write for these files was reported.")
        return body[:match.start()] + "\n".join(summary) + body[match.end():]

    def _transcript_cursor(self) -> Point:
        return Point(x=0, y=max(0, min(self._transcript_cursor_line, self._rendered_line_count)))

    @staticmethod
    def _plain_markdown(value: str, *, preserve_code: bool = False) -> str:
        value = html.unescape(value)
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

    def _on_ui_thread(self, callback) -> None:
        loop = getattr(self.app, "loop", None)
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(callback)
        else:
            callback()

    def _sidebar_visible(self) -> bool:
        return (bool(self.messages) and self.show_sidebar
                and self.app.output.get_size().columns >= 120)

    def _session_tabs(self):
        title = self.session_title or "New session"
        cols = max(20, self.app.output.get_size().columns)
        title = textwrap.shorten(title, width=max(8, cols - 12), placeholder="…")
        return FormattedText([("class:tabs", f"  {title}   +")])

    def _sidebar(self):
        context = [
            ("class:sidebar.heading", " SESSION CONTEXT\n\n"),
            ("class:sidebar.label", "Workspace\n"),
            ("class:sidebar.value", f"{self.workspace}\n\n"),
            ("class:sidebar.label", "Branch\n"),
            ("class:sidebar.value", f"{self.branch}\n\n"),
            ("class:sidebar.label", "Mode · Agent\n"),
            ("class:sidebar.value", f"{self.mode.title()} · {self.agent}\n\n"),
            ("class:sidebar.label", "Model\n"),
            ("class:sidebar.value", f"{self.model}\n\n"),
            ("class:sidebar.label", "Runtime\n"),
            ("class:sidebar.value", "Local · cloud fallback disabled\n\n"),
            ("class:sidebar.label", "Evidence\n"),
            ("class:sidebar.value" if self.evidence_collected else "class:sidebar.muted",
             "Live local observations collected" if self.evidence_collected else
             "No system snapshot collected in this turn"),
            ("class:sidebar.label", "\n\nContext used\n"),
        ]
        sources = self.context_sources or ["Recent local conversation"]
        context.extend(("class:sidebar.value", f"  · {source}\n") for source in sources)
        context.extend([
            ("class:sidebar.label", "\nTools\n"),
            ("class:sidebar.value", "\n".join(
                f"  · {tool.get('id')}" for tool in self.tools if tool.get("id")
            ) or "  No tools registered"),
            ("class:sidebar.muted", "\n\n/sidebar to hide"),
        ])
        return FormattedText(context)

    @staticmethod
    def _is_artifact_followup(text: str) -> bool:
        value = text.lower()
        return bool(("where" in value and any(term in value for term in ("saved", "located", "file", "project", "it")))
                    or ("review" in value and any(term in value for term in ("it", "project", "file", "calculator", "app"))))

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

    def _submit(self) -> None:
        if self.busy:
            self.status = "Working · wait for the current request"
            self.app.invalidate()
            return
        text = self.buffer.text
        self.buffer.reset()
        for label, content in self.pastes:
            text = text.replace(label, "\n\n[Pasted content]\n" + content + "\n\n", 1)
        self.pastes.clear()
        text = self.cli.normalize_multiline_input(text).strip()
        if not text:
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
        elif text == "/copy":
            self._copy_last_response()
        elif text == "/help":
            self._append("assistant", "Commands: /mode ask|plan|build|review · /copy · /mouse · /sidebar · /agents · /tools · /context · /status · /memory · /remember NOTE · /run COMMAND · /command TASK · /install PACKAGE · /new · /exit\nDrag with mouse to select & copy text, or use /copy for the last reply. Ctrl+J inserts a newline.", agent="JARVIS help", model="local CLI")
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
        elif not text.startswith("/") and self._is_artifact_followup(text):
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
            self._run(lambda: self.cli.execute_command(shlex.split(text[5:])), "Root command")
        elif text.startswith("/command "):
            self._run(lambda: self.cli.propose_and_run_command(text[9:].strip()), "Command agent")
        elif text.startswith("/install "):
            package = self.cli.package_install_request("install " + text[9:].strip())
            action = (lambda: self.cli.install_with_archon(package)) if package else (lambda: self.cli.install_dependencies_with_agent(text[9:].strip()))
            self._run(action, "Archon install")
        elif text.startswith("/plan "):
            self._ask(text[6:].strip(), "plan")
        elif text.startswith("/review "):
            self._ask(text[8:].strip(), "review")
        elif text.startswith("/build "):
            self._run(lambda: self.cli.create_project(text[7:].strip()), "Build")
        elif text.startswith("/"):
            self._append("error", f"Unknown command {text.split()[0]} · use /help")
        else:
            if self.cli.is_software_build_request(text):
                self._run(lambda: self.cli.create_project(text), "Build project")
            else:
                package = self.cli.package_install_request(text)
                if package:
                    self._run(lambda: self.cli.install_with_archon(package), "Archon install")
                elif self.cli.is_install_request(text):
                    self._run(lambda: self.cli.install_dependencies_with_agent(text), "Dependency analysis")
                elif self.cli.is_script_request(text):
                    self._run(lambda: self.cli.create_script(text), "Script agent")
                elif self.cli.is_system_action_request(text):
                    self._run(lambda: self.cli.propose_and_run_command(text), "Command agent")
                elif self.mode == "build":
                    self._run(lambda: self.cli.create_project(text), "Build")
                else:
                    self._ask(text, {"ask": "chat", "plan": "plan", "review": "review"}.get(self.mode, "chat"))

    def _ask(self, prompt: str, mode: str) -> None:
        self._append("user", prompt)
        if self.session_title == "New session":
            self.session_title = textwrap.shorten(prompt, width=40, placeholder="…")
        self.app.layout.focus(self.session_input)
        answer = {"role": "assistant", "text": "", "agent": "JARVIS router", "model": self.model}
        self.messages.append(answer)
        self._keep_transcript_bottom()
        self.busy = True
        self.status = "Routing request"
        self.app.invalidate()
        threading.Thread(target=self._stream, args=(prompt, mode, answer), daemon=True).start()

    def _stream(self, prompt: str, mode: str, answer: dict[str, str]) -> None:
        def apply_ui(fn) -> None:
            def _run() -> None:
                with self._state_lock:
                    fn()
                self.app.invalidate()
            self._on_ui_thread(_run)

        try:
            payload = {"prompt": prompt, "session_id": self.session, "mode": mode,
                       "context": self.cli.git_context(),
                       "workspace_id": self.cli.current_workspace_id(),
                       "workspace_path": str(Path.cwd()), "stream": True,
                       "max_tokens": 1024 if mode in {"plan", "review"} else 768}
            req = urllib.request.Request(self.cli.API + "/api/jarvis/chat",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            event = ""
            with urllib.request.urlopen(req, timeout=600) as response:
                for raw in response:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data = line[6:]
                        if data == "[DONE]":
                            continue
                        value = json.loads(data)
                        if event == "meta":
                            def on_meta(v=value) -> None:
                                self.session = v.get("session_id", self.session)
                                self.cli.set_session(self.session)
                                self.agent = str(v.get("agent", "auto"))
                                self.model = str(v.get("model", self.model))
                                self.context_sources = [str(source) for source in v.get("context_used", [])]
                                self.evidence_collected = bool(v.get("evidence_collected"))
                                answer.update(agent=self.agent, model=self.model)
                                self.status = f"{self.agent} · {self.model}"
                            apply_ui(on_meta)
                        elif event == "agent":
                            detail = str(value.get("detail") or value.get("name") or "Working")
                            apply_ui(lambda d=detail: setattr(self, "status", d))
                        elif event == "thought":
                            apply_ui(lambda: setattr(self, "status", f"{self.agent} · thinking…"))
                        elif event == "token":
                            chunk = str(value.get("text", ""))
                            def on_token(c=chunk) -> None:
                                self._keep_transcript_bottom()
                                answer["text"] += c
                                self._keep_transcript_bottom()
                            apply_ui(on_token)
                        elif event == "tool":
                            def on_tool(v=value) -> None:
                                self._keep_transcript_bottom()
                                tool_name = str(v.get("name", "filesystem tool"))
                                tool_path = str(v.get("path", ""))
                                tool_status = str(v.get("status", "completed"))
                                marker = {"completed": "✓", "failed": "!",
                                          "permission_required": "?"}.get(tool_status, "·")
                                action_name = tool_name.rsplit(".", 1)[-1].replace("_", " ")
                                detail = f"{marker} {action_name} · {v.get('detail', tool_status)}"
                                if tool_path:
                                    detail += f"\n  {tool_path}"
                                self.messages.insert(-1, {"role": "tool", "text": detail})
                                if tool_name == "filesystem.write" and tool_path and v.get("status") == "completed":
                                    file_path = Path(tool_path)
                                    self.last_artifact = {"kind": "project", "path": str(file_path.parent),
                                                          "files": [file_path.name]}
                                self._keep_transcript_bottom()
                            apply_ui(on_tool)
                        elif event == "error":
                            err_msg = str(value.get("error", "Agent failed"))
                            apply_ui(lambda m=err_msg: answer.update(role="error", text=m))
                        elif event == "done":
                            def on_done(v=value) -> None:
                                self.session = v.get("session_id", self.session)
                                self.cli.set_session(self.session)
                            apply_ui(on_done)
        except Exception as exc:
            err_text = self.cli.display_error(exc)
            apply_ui(lambda m=err_text: answer.update(role="error", text=m))
        finally:
            def on_finish() -> None:
                self.busy = False
                self.status = "Ready · local inference · no cloud fallback"
            apply_ui(on_finish)

    def _run(self, action, label: str) -> None:
        self._append("user", label)
        self.busy = True
        self.status = f"{label} · active"

        async def invoke() -> None:
            try:
                result = await run_in_terminal(action, render_cli_done=True)
                if isinstance(result, dict) and result.get("kind") == "project":
                    self.last_artifact = result
                    report = self.cli.describe_project_artifact(result)
                    self._append("assistant", f"{label} finished.\n{report}",
                                 agent="JARVIS tools", model="Local filesystem")
                else:
                    self._append("assistant", f"{label} finished. Review the terminal output for its plan and result.",
                                 agent="JARVIS tools", model="LocalMind runtime")
            except Exception as exc:
                self._append("error", self.cli.display_error(exc))
            finally:
                self.busy = False
                self.status = "Ready · local inference · no cloud fallback"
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

    def _copy_last_response(self) -> None:
        import base64
        import shutil
        import subprocess
        import sys

        last = next((m.get("text", "") for m in reversed(self.messages) if m.get("role") == "assistant" and m.get("text")), "")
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
        self.app.run()

