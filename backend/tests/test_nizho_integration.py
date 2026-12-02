import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from backend.jarvis import nizho, system
from backend.main import app
from backend.router.engine import router_engine
from backend.runtime.manager import runtime_manager
from scripts import jarvis_cli, jarvis_workflows

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def dbus_value(signature, value):
    return {"type": signature, "data": value}


def serve_properties(monkeypatch, snapshots, *, timestamps=None):
    monkeypatch.setattr(system, "is_nizho_host", lambda *args: True)
    monkeypatch.setattr(nizho, "trusted_system_executable", lambda name: "/usr/bin/" + name)
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/untrusted")
    calls = []

    def run(argv, **kwargs):
        assert "DBUS_SYSTEM_BUS_ADDRESS" not in kwargs["env"]
        assert argv[0] == "/usr/bin/busctl"
        assert argv[1:7] == ["--system", "--no-pager", "--json=short", "--timeout=2s",
                             "--auto-start=no", "--allow-interactive-authorization=no"]
        operation, service, path, interface, *args = argv[7:]
        calls.append(operation)
        assert path == "/" + service.replace(".", "/")
        if operation == "call":
            assert interface == "org.freedesktop.DBus.Properties"
            assert args == ["GetAll", "s", service]
            payload = dbus_value("a{sv}", [snapshots[service]])
        else:
            assert operation == "get-property" and interface == service
            assert args in (["LastCheck"], ["SampledAt"])
            payload = (dbus_value("t", next(timestamps)) if timestamps is not None
                       else snapshots[service][args[0]])
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload).encode())

    monkeypatch.setattr(nizho.subprocess, "run", run)
    return calls


def test_nizho_chat_and_api_render_the_same_typed_facts_without_a_model(monkeypatch):
    now = int(time.time())
    calls = serve_properties(monkeypatch, {
        "org.nizho.nizhod": {
            "LastCheck": dbus_value("t", now),
            "DnsStatus": dbus_value("s", "Encrypted"),
            "PrivacyScore": dbus_value("y", 82),
            "MacRandomization": dbus_value("b", False),
            "FirefoxProfile": dbus_value("s", "ignored"),
        },
        "org.nizho.pulse": {
            "SampledAt": dbus_value("t", now),
            "Health": dbus_value("s", "WARN"),
            "Summary": dbus_value("s", "Memory pressure detected"),
            "CpuUtil": dbus_value("d", -1.0),
            "MemPct": dbus_value("d", 92.5),
            "Findings": dbus_value("a(sss)", [["WARN", "Memory", "Swap is under pressure"]]),
        },
    })
    monkeypatch.setattr(router_engine, "resolve_route", lambda *a, **k: pytest.fail("Ollama lookup"))
    monkeypatch.setattr(runtime_manager, "select_chat_model", lambda *a, **k: pytest.fail("Ollama lookup"))
    privacy = client.get("/api/jarvis/system/privacy").json()
    assert privacy["facts"]["DnsOverTls"] is True
    assert "FirefoxProfile" not in privacy["facts"]
    assert privacy["facts"]["Firewall"] is None

    response = client.post("/api/jarvis/chat", json={"prompt": "Check DNS-over-TLS and system health"})
    assert response.status_code == 200
    answer = response.json()
    assert answer["usage"] == {"prompt_tokens": 0, "completion_tokens": 0}
    assert answer["evidence_collected"] is True
    for text in ("**DNS-over-TLS** Enabled", "82/100", "**Firewall** Unknown",
                 "**WARN**", "Memory 92.5%", "Swap is under pressure"):
        assert text in answer["response"]
    assert "CPU -1" not in answer["response"]
    assert calls == ["get-property", "call", "get-property"] * 3

    streamed = client.post("/api/jarvis/chat", json={
        "prompt": "Show Nizho Pulse health", "stream": True, "chat_model": "general",
    })
    assert '"evidence_collected": true' in streamed.text
    assert "event: done" in streamed.text and "Memory pressure detected" in streamed.text
    assert '"prompt_tokens": 0, "completion_tokens": 0' in streamed.text


@pytest.mark.parametrize(("age", "moved", "error"), [
    (31, False, "stale"),
    (-60, False, "timestamp"),
    (0, True, "refreshed"),
])
def test_nizho_pulse_rejects_old_or_mixed_observations(monkeypatch, age, moved, error):
    now = int(time.time()) - age
    serve_properties(monkeypatch, {
        "org.nizho.pulse": {"SampledAt": dbus_value("t", now), "Health": dbus_value("s", "OK")},
    }, timestamps=iter([now, now + int(moved)]))
    result = client.get("/api/jarvis/system/pulse").json()
    assert result["available"] is False and error in result["error"] and "facts" not in result


def test_unavailable_native_checks_do_not_use_a_model_or_mark_a_schedule_successful(
    monkeypatch, tmp_path, capsys,
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(system, "is_nizho_host", lambda *args: False)
    monkeypatch.setattr(nizho, "trusted_system_executable", lambda *a: pytest.fail("D-Bus access"))
    monkeypatch.setattr(router_engine, "resolve_route", lambda *a, **k: pytest.fail("Ollama lookup"))
    response = client.post("/api/jarvis/chat", json={"prompt": "Show Nizho privacy status"})
    assert response.json()["evidence_collected"] is False
    assert "requires a running Nizho OS host" in response.json()["response"]
    jarvis_workflows.create_schedule("pulse-check", 300, "pulse", "Summarize")
    result = jarvis_workflows.run_schedule("pulse-check", summarize=lambda *a: pytest.fail("LLM summary"))
    assert result["ok"] is False and "requires a running Nizho OS host" in result["error"]

    def request(path, payload, timeout):
        return client.post(path, json=payload).json()

    monkeypatch.setattr(jarvis_cli, "request", request)
    assert jarvis_cli.print_system("privacy", as_json=True) == 1
    assert json.loads(capsys.readouterr().out)["available"] is False


@pytest.mark.parametrize(("payload", "exit_code", "available", "summary"), [
    ({"schema_version": 1, "status": "verified", "entries": 5}, 0, True, "across 5 entries"),
    ({"schema_version": 1, "status": "empty"}, 0, True, "no entries"),
    ({"schema_version": 1, "status": "invalid", "line": 3}, 1, True, "failed** at line 3"),
    ({"schema_version": 1, "status": "unavailable"}, 1, False, "could not read"),
    ({"schema_version": 2, "status": "verified", "entries": 8}, 0, False, "supported audit report"),
])
def test_nizho_agent_audit_is_read_only_and_works_without_ollama(monkeypatch, payload, exit_code, available, summary):
    monkeypatch.setattr(system, "is_nizho_host", lambda *args: False)
    monkeypatch.setattr(nizho, "trusted_system_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(router_engine, "resolve_route", lambda *a, **k: pytest.fail("Ollama lookup"))

    def run(argv, **kwargs):
        assert argv == ["/usr/bin/nizho-agent", "log", "verify", "--json"]
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["timeout"] == 5
        return subprocess.CompletedProcess(argv, exit_code, stdout=json.dumps(payload).encode(),
                                           stderr=b"untrusted diagnostic")

    monkeypatch.setattr(nizho.subprocess, "run", run)
    audit = client.get("/api/jarvis/system/agent_audit").raise_for_status().json()
    assert audit["available"] == available
    answer = client.post("/api/jarvis/chat", json={"prompt": "Verify the Nizho agent audit chain."}).json()
    assert answer["evidence_collected"] == available
    assert summary in answer["response"] and "untrusted diagnostic" not in answer["response"]
    assert answer["usage"] == {"prompt_tokens": 0, "completion_tokens": 0}
