import json
import time

import pytest

from backend.jarvis import agent_tools, autopilot, routines, screen
from backend.tests.test_jarvis_autopilot import call, drive, home, model, of  # noqa: F401


def control(number, role, name, **extra):
    return {"id": number, "role": role, "name": name, "rect": [10 * number, 20, 80, 30], "page": True, **extra}


@pytest.fixture
def desktop(monkeypatch):
    """A mail app whose accessibility helper records what it is asked to do."""
    state = type("Desktop", (), {})()
    state.app, state.focused, state.asked, state.keys, state.locked = "thunderbird", False, [], [], False
    state.controls = [control(1, "field", "Search mail", value=""), control(2, "field", "Message", value=""),
                      control(3, "button", "Send"), control(4, "button", "Next"), control(5, "password", "Password"),
                      control(6, "button", "")]

    def tree(*args):
        if args[:2] != ("-t", "get_tree"):
            state.focused = state.focused or "focus" in args[0]
            return [{"success": True}]
        return {"type": "root", "nodes": [{"type": "workspace", "name": "1", "nodes": [
            {"id": 7, "type": "con", "pid": 99, "app_id": state.app, "name": "Inbox", "focused": state.focused,
             "rect": {"x": 100, "y": 50, "width": 800, "height": 600},
             "window_rect": {"x": 2, "y": 2, "width": 796, "height": 596}}]}]}

    def ask(operation, **fields):
        state.asked.append((operation, fields))
        if operation == "read":
            return {"title": f"Inbox {len(state.asked)}", "controls": state.controls, "texts": [], "partial": False}
        if operation == "type":
            state.controls[fields["id"] - 1]["value"] = fields["text"]
        return {"done": True, "focused": True}

    monkeypatch.setattr(screen, "_sway", tree)
    monkeypatch.setattr(agent_tools, "_sway", tree)
    monkeypatch.setattr(agent_tools, "installed_apps", lambda: [])
    monkeypatch.setattr(screen.helper, "ask", ask)
    monkeypatch.setattr(screen, "session_locked", lambda: state.locked)
    monkeypatch.setattr(screen, "_keyboard", lambda _context, *args, text=None: state.keys.append((args, text)))
    monkeypatch.setattr(screen.time, "sleep", lambda _: None)
    monkeypatch.setattr(screen.InputWatch, "_open", staticmethod(list))
    return state


def used(desktop):
    return [(name, fields.get("id")) for name, fields in desktop.asked if name != "read"]


def test_app_is_approved_once_and_risky_buttons_every_time(home, model, desktop):  # noqa: F811
    model.turns += [[call("read_app", app="thunderbird")], [call("click", element=4)],
                    [call("type_text", element=2, text="hello")], [call("click", element=3)], "I left it unsent."]
    events = drive(autopilot.run("write a mail", home), "yes", "no")
    asked = [event["summary"] for event in of(events, "approval")]
    assert asked == ["See and control thunderbird for this task", "Press “Send” in thunderbird"]
    assert used(desktop) == [("click", 4), ("type", 2)]
    pointer = of(events, "pointer")[-1]
    assert pointer == {"event": "pointer", "x": 132, "y": 72, "w": 80, "h": 30, "label": "Send"}
    # Only the newest screen keeps its numbers.
    screens = [item["content"] for item in model.prompts[-1]["messages"] if '"screen"' in item["content"]]
    assert sum("Controls:" in item for item in screens) == 1 and "Controls:" in screens[-1]
    # In-app steps can't be replayed later.
    assert routines.tasks() == []


def test_risky_approval_never_extends_to_other_buttons(home, model, desktop):  # noqa: F811
    desktop.controls.append(control(7, "button", "Delete"))
    model.turns += [[call("read_app")], "Done here."]
    desktop.focused = True
    task = agent_tools.TaskContext(home)
    agent_tools.prepare("read_app", {}, task).run()
    for number in (3, 6, 7):
        action = agent_tools.prepare("click", {"element": number}, task)
        assert action.ask and not action.undoable
    assert not agent_tools.prepare("click", {"element": 4}, task).ask


def test_refuses_passwords_terminals_locked_screens_and_global_keys(home, desktop):  # noqa: F811
    task = agent_tools.TaskContext(home)
    with pytest.raises(ValueError, match="read_app first"):
        agent_tools.prepare("click", {"element": 1}, task)
    agent_tools.prepare("read_app", {"app": "thunderbird"}, task).run()
    with pytest.raises(PermissionError, match="password"):
        agent_tools.prepare("type_text", {"element": 5, "text": "x"}, task)
    for keys in ("super+l", "ctrl+alt+delete"):
        with pytest.raises((PermissionError, ValueError)):
            agent_tools.prepare("press_keys", {"keys": keys}, task)
    assert agent_tools.prepare("press_keys", {"keys": "enter"}, task).ask
    assert not agent_tools.prepare("press_keys", {"keys": "Page Down"}, task).ask

    press = agent_tools.prepare("click", {"element": 4}, task)
    desktop.locked = True
    with pytest.raises(PermissionError, match="locked"):
        press.run()
    desktop.locked = False
    for app in ("kitty", "org.keepassxc.KeePassXC", "hyprpolkitagent"):
        desktop.app = app
        with pytest.raises(PermissionError):
            agent_tools.prepare("read_app", {"app": app}, task)
    assert used(desktop) == []


def test_submitting_a_search_asks_only_after_other_private_reads(home, desktop):  # noqa: F811
    task = agent_tools.TaskContext(home)
    agent_tools.prepare("read_app", {"app": "thunderbird"}, task).run()
    search = {"element": 1, "text": "invoices", "submit": True}
    assert not agent_tools.prepare("type_text", search, task).ask
    assert agent_tools.prepare("type_text", {**search, "element": 2}, task).ask
    (home / "diary.txt").write_text("private")
    agent_tools.prepare("read_file", {"path": "~/diary.txt"}, task).run()
    assert agent_tools.prepare("type_text", search, task).ask


def test_pointing_shows_a_control_without_pressing_it(home, desktop):  # noqa: F811
    task = agent_tools.TaskContext(home)
    agent_tools.prepare("read_app", {"app": "thunderbird"}, task).run()
    point = agent_tools.prepare("point_at", {"element": 3, "note": "Press this to send"}, task)
    assert point.target["hold"] == 8 and point.target["label"] == "Press this to send" and not point.ask
    point.run()
    assert used(desktop) == []


def test_correction_changes_the_plan_and_declines_the_waiting_action(home, model, desktop):  # noqa: F811
    model.turns += [[call("read_app", app="thunderbird")], [call("click", element=3)], [call("click", element=4)], "Went next."]
    events, count = autopilot.run("send it", home), 0
    for event in events:
        if event["event"] == "task":
            task_id = event["id"]
        if event["event"] == "approval":
            count += 1
            if count == 1:
                autopilot.approvals.decide(event["id"], "yes")
            else:
                assert autopilot.running.steer(task_id, "No, press next instead")
    assert used(desktop) == [("click", 4)]
    assert any("Correction, follow this now: No, press next" in item["content"] for item in model.prompts[2]["messages"])
    assert not autopilot.running.steer(task_id, "too late")


def test_stopping_ends_the_task_before_the_next_action(home, model, desktop):  # noqa: F811
    model.turns += [[call("read_app", app="thunderbird")], [call("click", element=3)], "unused"]
    seen = []
    for event in autopilot.run("send it", home):
        seen.append(event)
        if event["event"] == "task":
            task_id = event["id"]
        if event["event"] == "approval":
            if "control" in event["summary"]:
                autopilot.approvals.decide(event["id"], "yes")
            else:
                assert autopilot.running.stop(task_id)
    assert used(desktop) == [] and of(seen, "token")[0]["text"].startswith("Stopped.")
    assert model.turns == ["unused"]


def test_two_quick_escapes_stop_and_the_mouse_is_noticed(monkeypatch):
    monkeypatch.setattr(screen.InputWatch, "_open", staticmethod(list))
    stops = []
    watch = screen.InputWatch(lambda: stops.append(1))
    watch.feed(1, 1, 1, 10.0)
    watch.feed(1, 1, 1, 11.5)
    assert not stops
    watch.feed(1, 30, 1, 11.6)
    watch.feed(1, 1, 1, 11.7)
    assert not stops
    watch.feed(1, 1, 1, 12.0)
    assert stops == [1]
    watch.feed(2, 0, 3, 20.0)
    assert watch.pointer_used == 20.0


def test_actions_that_need_the_mouse_wait_for_the_user(home, monkeypatch):  # noqa: F811
    task = agent_tools.TaskContext(home)
    task.watch = type("Watch", (), {"pointer_used": time.monotonic() + 60})()
    task.stopped.set()
    with pytest.raises(RuntimeError, match="using the mouse"):
        screen._wait_for_free_pointer(task)


def test_screen_text_puts_matches_first_and_stays_small():
    controls = [control(number, "link", f"Story number {number} with a fairly long headline") for number in range(1, 200)]
    text = screen.describe({"title": "News", "controls": controls, "texts": []}, "177")
    assert "177 link" in text and "more controls" in text and len(text) < screen.SCREEN_CHARS + 300
    assert json.dumps(text)
