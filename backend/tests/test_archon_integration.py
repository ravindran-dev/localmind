import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from backend.jarvis import package_actions
from backend.main import app
from scripts import jarvis_cli

client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def test_user_installed_archon_is_for_previews_and_native_terminal_only(tmp_path, monkeypatch):
    binary = tmp_path / ".local/bin/archon"
    binary.parent.mkdir(parents=True)
    binary.write_text("fixture")
    binary.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(package_actions, "host_backend", lambda: "arch")

    def missing(_name):
        raise RuntimeError("not in system path")

    monkeypatch.setattr(package_actions, "trusted_system_executable", missing)
    assert package_actions._client() == str(binary)
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        assert argv[0] == str(binary) and kwargs["env"]["PATH"] == "/usr/local/bin:/usr/bin:/bin"
        if argv[1] != "install":
            assert kwargs["stdin"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(argv, 0, stdout="Archon report", stderr="")

    monkeypatch.setattr(package_actions.subprocess, "run", run)
    assert client.get("/api/jarvis/archon").json()["localmind_install"] == "archon-terminal"
    assert client.post("/api/jarvis/archon/plan", json={"packages": ["ripgrep"]}).json()["output"] == "Archon report"
    result = client.post("/api/jarvis/tools/package.install/invoke", json={
        "arguments": {"package": "ripgrep"}, "agent_id": "package_manager",
    }).json()
    assert result["status"] == "terminal_required"
    assert result["result"]["command"] == ["@jarvis", "install", "ripgrep"]
    assert "plan_hash" not in result["result"]
    assert package_actions.terminal_install(["ripgrep"]) == 0
    assert commands[-1] == [str(binary), "install", "ripgrep"]
    assert not any("--yes" in command for command in commands)
    with pytest.raises(ValueError, match="Invalid Arch package name"):
        package_actions.read_command("plan", ["--refresh"])


def test_nizho_preview_and_native_install_use_only_flatpak_contract(monkeypatch):
    monkeypatch.setattr(package_actions, "host_backend", lambda: "nizho")
    monkeypatch.setattr(package_actions, "trusted_system_executable", lambda name: f"/usr/bin/{name}")
    operations = [["flatpak-system", "discover,details,installed,updates,plan,commit"]]
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        assert kwargs["env"].get("DBUS_SYSTEM_BUS_ADDRESS") is None
        if argv[1] == "capabilities":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(operations), stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="Resolved Flatpak app", stderr="")

    monkeypatch.setattr(package_actions.subprocess, "run", run)
    app_id = "app/org.mozilla.firefox/x86_64/stable"
    assert package_actions.capabilities()["localmind_install"] == "archon-terminal"
    response = client.post("/api/jarvis/chat", json={"prompt": f"Install {app_id} with Archon.", "stream": True})
    assert "Archon package preview" in response.text and "Nizho system Flatpak" in response.text
    assert "event: tool_request" not in response.text and "event: done" in response.text
    assert package_actions.terminal_install([app_id]) == 0
    assert commands[-1] == ["/usr/bin/archon", "install", app_id]
    for bad in (["gcc"], ["app/org.mozilla.firefox", "org.gimp.GIMP"]):
        with pytest.raises(ValueError, match="exact Flatpak"):
            package_actions.terminal_install(bad)
    operations.clear()
    with pytest.raises(RuntimeError, match="unavailable or incompatible"):
        package_actions.terminal_install([app_id])


def test_dependency_evidence_uses_repository_selected_in_active_conversation(tmp_path, monkeypatch):
    selected = tmp_path / "selected"
    selected.mkdir()
    (selected / ".git").mkdir()
    (selected / "pyproject.toml").write_text("[project]\nname='sample'\n" + "# Padding\n" * 2000)
    (selected / "Cargo.toml").write_text('[dependencies]\nopenssl = "0.10"\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jarvis_cli, "request", lambda path, **kwargs: {"session": {"repository_path": str(selected)}})
    root, evidence = jarvis_cli.dependency_evidence("active")
    assert root == selected
    assert len(evidence) <= 6000 and 'openssl = "0.10"' in evidence
    assert "Available tool executables" in evidence


@pytest.mark.parametrize("output", [
    "│  1 package · 0 official · 1 AUR\n│    ripgrep  1.2.0",
    "│  1 package · 1 official · 0 AUR\n│  ✓ Official · all 1 already up to date",
    "ripgrep 1.2.0",
])
def test_unverified_official_or_aur_plans_remain_native_terminal_only(monkeypatch, output):
    monkeypatch.setattr(package_actions, "host_backend", lambda: "arch")
    monkeypatch.setattr(package_actions, "available", lambda: True)
    monkeypatch.setattr(package_actions, "_plan", lambda names: (output, "/usr/bin/archon", names))
    plan = package_actions.prepare(["ripgrep"])
    assert not plan["approval_required"] and "plan_hash" not in plan
