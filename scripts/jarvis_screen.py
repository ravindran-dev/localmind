#!/usr/bin/python3
"""Read and operate app controls through Linux accessibility (AT-SPI).

Runs under the system Python, which has the GObject bindings, and answers one
JSON request per line. It performs what it is told: the LocalMind backend
decides what is allowed and asks the user.
"""

import json
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

CONTROLS = {
    "push button": "button", "button": "button", "toggle button": "toggle", "check box": "checkbox",
    "radio button": "radio", "link": "link", "menu item": "menu item", "check menu item": "menu item",
    "radio menu item": "menu item", "menu": "menu", "page tab": "tab", "combo box": "dropdown",
    "entry": "field", "text": "field", "password text": "password", "spin button": "field",
    "slider": "slider", "list item": "item", "tree item": "item", "table cell": "cell", "icon": "icon",
    "switch": "toggle",
}
TEXT = {"heading", "label", "static", "paragraph", "status bar", "alert", "notification", "dialog", "caption"}
MAX_NODES = 4000
MAX_SECONDS = 2.5
State = Atspi.StateType


def rect_of(node):
    box = node.get_component_iface() and node.get_extents(Atspi.CoordType.WINDOW)
    return [box.x, box.y, box.width, box.height] if box and box.width > 0 and box.height > 0 else None


def text_of(node, limit=200):
    if not node.get_text_iface():
        return ""
    return Atspi.Text.get_text(node, 0, min(Atspi.Text.get_character_count(node), limit)).replace("\ufffc", " ").strip()


def label_of(node):
    name = (node.get_name() or "").strip()
    if not name:
        for relation in node.get_relation_set() or []:
            if relation.get_relation_type() == Atspi.RelationType.LABELLED_BY and relation.get_n_targets():
                name = (relation.get_target(0).get_name() or "").strip()
                break
    return " ".join((name or node.get_description() or "").split())[:120]


class Screen:
    def __init__(self):
        self.elements = {}

    def window(self, pid, title):
        desktop = Atspi.get_desktop(0)
        best, best_score = None, 0
        for index in range(desktop.get_child_count()):
            try:
                app = desktop.get_child_at_index(index)
                if app is None or not app.get_child_count():
                    continue
                same_app = app.get_process_id() == pid
                for child in range(app.get_child_count()):
                    frame = app.get_child_at_index(child)
                    if frame is None:
                        continue
                    same_title = bool(title) and (frame.get_name() or "").strip() == title.strip()
                    # Sandboxed apps report another pid, so an exact title may stand in for it.
                    score = 4 * same_app + 3 * same_title + frame.get_state_set().contains(State.ACTIVE)
                    if (same_app or same_title) and score > best_score:
                        best, best_score = frame, score
            except GLib.Error:
                continue
        return best

    def read(self, request):
        frame = self.window(request["pid"], request.get("title", ""))
        if frame is None:
            return {"error": "no_accessibility"}
        self.elements = {}
        controls, texts, seen_text = [], [], set()
        stack, visited, retried = [(frame, False)], 0, set()
        deadline = time.monotonic() + MAX_SECONDS
        while stack and visited < MAX_NODES and time.monotonic() < deadline:
            node, in_page = stack.pop()
            visited += 1
            try:
                role = node.get_role_name()
                states = node.get_state_set()
                if node is not frame and not states.contains(State.SHOWING):
                    continue
                in_page = in_page or role.startswith("document")
                kind = CONTROLS.get(role)
                if kind == "field" and not states.contains(State.EDITABLE):
                    kind = None
                if role in {"list item", "table cell", "tree item"} and not (
                    states.contains(State.SELECTABLE) or states.contains(State.FOCUSABLE)
                ):
                    kind = None
                if kind:
                    entry = {"role": kind, "name": label_of(node), "rect": rect_of(node), "page": in_page}
                    if kind == "field":
                        entry["value"] = text_of(node, 120)
                    if kind in {"checkbox", "radio", "toggle", "menu item"} and states.contains(State.CHECKED):
                        entry["on"] = True
                    if kind == "tab" and states.contains(State.SELECTED):
                        entry["on"] = True
                    if not states.contains(State.SENSITIVE) and not states.contains(State.ENABLED):
                        entry["disabled"] = True
                    controls.append((entry, node))
                elif role in TEXT:
                    text = " ".join((node.get_name() or text_of(node)).split())[:200]
                    if text and text not in seen_text:
                        seen_text.add(text)
                        texts.append({"role": "heading" if role == "heading" else "text", "name": text, "page": in_page})
                if kind not in {"button", "link", "field", "password", "slider"}:
                    count = min(node.get_child_count(), 400)
                    children = [node.get_child_at_index(index) for index in range(count)]
                    stack.extend((child, in_page) for child in reversed(children) if child is not None)
            except GLib.Error:
                # Busy apps drop a request now and then. Missing a control matters more than the delay.
                if id(node) not in retried:
                    retried.add(id(node))
                    stack.append((node, in_page))
                continue
        # Firefox answers the first position request on a page with an empty box, so ask again at the end.
        for entry, node in controls:
            if entry["rect"] is None:
                try:
                    node.clear_cache_single()
                    entry["rect"] = rect_of(node)
                except GLib.Error:
                    continue
        controls = [item for item in controls if item[0]["rect"]]
        found = []
        for number, (entry, node) in enumerate(controls, 1):
            self.elements[number] = (node, entry)
            found.append({"id": number, **entry})
        return {"title": frame.get_name() or "", "controls": found, "texts": texts,
                "partial": bool(stack), "nodes": visited}

    def target(self, request):
        node, entry = self.elements.get(request["id"], (None, None))
        if node is None:
            raise LookupError("That element is not on the current screen.")
        states = node.get_state_set()
        if not states.contains(State.SHOWING) or label_of(node) != entry["name"]:
            raise LookupError("The screen changed, and that element is gone.")
        return node, entry

    def click(self, request):
        node, entry = self.target(request)
        actions = node.get_action_iface()
        if actions and Atspi.Action.get_n_actions(node):
            names = [(Atspi.Action.get_action_name(node, index) or "").lower()
                     for index in range(Atspi.Action.get_n_actions(node))]
            wanted = ("click", "press", "activate", "jump", "toggle", "select", "dodefault", "open", "check", "uncheck")
            index = next((names.index(name) for name in wanted if name in names), 0)
            if Atspi.Action.do_action(node, index):
                return {"done": True}
        parent = node.get_parent()
        if entry["role"] in {"item", "tab", "cell"} and parent and parent.get_selection_iface():
            if Atspi.Selection.select_child(parent, node.get_index_in_parent()):
                return {"done": True}
        return {"done": False, "rect": rect_of(node)}

    def type(self, request):
        node, entry = self.target(request)
        if entry["role"] != "field":
            raise ValueError("That element is not a text field.")
        text = request["text"]
        if node.get_component_iface():
            node.grab_focus()
        if node.get_editable_text_iface():
            Atspi.EditableText.set_text_contents(node, text)
            time.sleep(0.05)
            if text_of(node, len(text) + 50) == text.strip():
                return {"done": True}
        return {"done": False, "focused": node.get_state_set().contains(State.FOCUSED), "rect": rect_of(node)}

    def focus(self, request):
        node, _entry = self.target(request)
        node.grab_focus()
        time.sleep(0.05)
        return {"focused": node.get_state_set().contains(State.FOCUSED)}

    def value(self, request):
        node, _entry = self.target(request)
        return {"value": text_of(node, 4000)}


def main():
    Atspi.init()
    Atspi.set_timeout(800, 3000)
    screen = Screen()
    operations = {name: getattr(screen, name) for name in ("read", "click", "type", "focus", "value")}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            # Results are cached per process. Drop them so each request sees the live app.
            Atspi.get_desktop(0).clear_cache()
            reply = operations[request["op"]](request)
        except (GLib.Error, LookupError, ValueError, TypeError, AttributeError) as error:
            reply = {"error": getattr(error, "message", None) or str(error)}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
