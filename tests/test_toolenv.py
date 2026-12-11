"""Per-tool install sandbox: every tool command runs from ~/.hackingtool/tools with
that tool's own venv (and the shared bin dir) on PATH, so installs work on distros
whose system Python refuses pip (PEP 668) and never land in the launch directory."""
import os
import re
import subprocess

import pytest

import hackingtool.core as core
from hackingtool import toolenv


class _Tool:
    TITLE = "Ghauri SQLi"


def _make_venv(home, slug="ghauri-sqli"):
    b = home / "envs" / slug / "bin"
    b.mkdir(parents=True)
    (b / "python").write_text("")
    return b


# ── layout ───────────────────────────────────────────────────────────────────

def test_env_dir_is_per_tool_under_envs(_isolated_tool_home):
    assert toolenv.env_dir(_Tool()) == _isolated_tool_home / "envs" / "ghauri-sqli"


def test_bin_dir_is_shared(_isolated_tool_home):
    assert toolenv.bin_dir() == _isolated_tool_home / "bin"


# ── which commands need a venv ───────────────────────────────────────────────

@pytest.mark.parametrize("cmd", [
    "pip install ghauri",
    "pip3 install -r requirements.txt",
    "cd x && python3 -m pip install .",
    "cd x;python setup.py install",
])
def test_needs_python_true(cmd):
    assert toolenv.needs_python([cmd]) is True


@pytest.mark.parametrize("cmd", [
    "git clone https://github.com/x/pipeline.git",
    "go install -v github.com/x/y@latest",
    "sudo apt-get install -y python3-pip",
    "pipx install ghauri",
])
def test_needs_python_false(cmd):
    assert toolenv.needs_python([cmd]) is False


# ── environment overrides ────────────────────────────────────────────────────

def test_overrides_without_venv_puts_shared_bin_before_system_path(
        _isolated_tool_home, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    env = toolenv.overrides(_Tool())
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == str(_isolated_tool_home / "bin")
    assert parts[-1] == "/usr/bin"
    assert "VIRTUAL_ENV" not in env


def test_overrides_with_venv_puts_venv_first(_isolated_tool_home, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    venv_bin = _make_venv(_isolated_tool_home)
    env = toolenv.overrides(_Tool())
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == str(venv_bin)
    assert parts[1] == str(_isolated_tool_home / "bin")
    assert env["VIRTUAL_ENV"] == str(venv_bin.parent)


def test_overrides_route_go_gem_cargo_pipx_into_sandbox(_isolated_tool_home):
    env = toolenv.overrides(_Tool())
    home = _isolated_tool_home
    assert env["GOBIN"] == str(home / "bin")
    assert env["PIPX_BIN_DIR"] == str(home / "bin")
    assert env["PIPX_HOME"] == str(home / "pipx")
    assert env["CARGO_INSTALL_ROOT"] == str(home)
    assert env["GEM_HOME"] == str(home / "gems")
    assert str(home / "gems" / "bin") in env["PATH"].split(os.pathsep)


# ── activation ───────────────────────────────────────────────────────────────

def test_activated_applies_then_restores_even_on_error(_isolated_tool_home, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("GOBIN", "/somewhere/else")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    _make_venv(_isolated_tool_home)
    with pytest.raises(RuntimeError):
        with toolenv.activated(_Tool()):
            assert os.environ["GOBIN"] == str(_isolated_tool_home / "bin")
            assert "VIRTUAL_ENV" in os.environ
            raise RuntimeError("tool blew up")
    assert os.environ["PATH"] == "/usr/bin"
    assert os.environ["GOBIN"] == "/somewhere/else"
    assert "VIRTUAL_ENV" not in os.environ


def test_which_finds_executable_inside_tool_venv(_isolated_tool_home, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    exe = _make_venv(_isolated_tool_home) / "ghauri"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert toolenv.which(_Tool(), "ghauri") == str(exe)
    assert toolenv.which(_Tool(), "definitely-not-a-binary") is None


# ── venv creation ────────────────────────────────────────────────────────────

def test_ensure_venv_creates_once(_isolated_tool_home, monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        _make_venv(_isolated_tool_home)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(toolenv.subprocess, "run", fake_run)
    assert toolenv.ensure_venv(_Tool()) is True
    assert toolenv.ensure_venv(_Tool()) is True          # second call: already there
    assert len(calls) == 1
    assert calls[0][1:3] == ["-m", "venv"]
    assert calls[0][-1] == str(_isolated_tool_home / "envs" / "ghauri-sqli")


def test_ensure_venv_reports_failure(monkeypatch):
    monkeypatch.setattr(toolenv.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 1))
    assert toolenv.ensure_venv(_Tool()) is False


# ── core wiring ──────────────────────────────────────────────────────────────

def _tool(cmds, title="Ghauri SQLi"):
    t = core.HackingTool(installable=True, runnable=False)
    t.TITLE = title
    t.INSTALL_COMMANDS = cmds
    t.SYSTEM_PKGS = {}
    return t


def test_run_shell_runs_in_tools_dir_not_launch_dir(_isolated_tool_home, tmp_path,
                                                    monkeypatch):
    launch = tmp_path / "launch"
    launch.mkdir()
    monkeypatch.chdir(launch)
    assert core._run_shell("touch marker") == 0
    assert (_isolated_tool_home / "tools" / "marker").exists()
    assert list(launch.iterdir()) == []


def test_install_creates_venv_only_for_python_commands(monkeypatch):
    made = []
    monkeypatch.setattr(toolenv, "ensure_venv", lambda t: made.append(t.TITLE) or True)
    monkeypatch.setattr(core, "_run_shell", lambda c, cwd=None: 0)
    _tool(["go install -v github.com/x/y@latest"], title="GoTool").install()
    assert made == []
    _tool(["pip install ghauri"]).install()
    assert made == ["Ghauri SQLi"]


def test_install_aborts_when_venv_cannot_be_created(monkeypatch):
    ran = []
    monkeypatch.setattr(toolenv, "ensure_venv", lambda t: False)
    monkeypatch.setattr(core, "_run_shell", lambda c, cwd=None: ran.append(c) or 0)
    t = _tool(["pip install ghauri"])
    after = []
    monkeypatch.setattr(t, "after_install", lambda: after.append(1))
    t.install()
    assert ran == []          # never fell back to the system pip
    assert after == []


def test_install_commands_see_the_tool_venv_on_path(_isolated_tool_home, monkeypatch):
    seen = []
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(toolenv, "ensure_venv",
                        lambda t: bool(_make_venv(_isolated_tool_home)))
    monkeypatch.setattr(core, "_run_shell",
                        lambda c, cwd=None: seen.append(os.environ["PATH"]) or 0)
    _tool(["pip install ghauri"]).install()
    first = seen[0].split(os.pathsep)[0]
    assert first == str(_isolated_tool_home / "envs" / "ghauri-sqli" / "bin")
    assert os.environ["PATH"] == "/usr/bin"       # restored afterwards


def test_clone_dir_honours_custom_target_under_tools_dir(_isolated_tool_home):
    t = _tool(["git clone --depth 1 https://github.com/sqlmapproject/sqlmap.git sqlmap-dev"])
    assert t._clone_dirs() == [_isolated_tool_home / "tools" / "sqlmap-dev"]


def test_clone_dir_ignores_shell_operators_after_url(_isolated_tool_home):
    t = _tool(["git clone https://github.com/x/HiddenEye.git && chmod -R 755 HiddenEye"])
    assert t._clone_dirs() == [_isolated_tool_home / "tools" / "HiddenEye"]
    t = _tool(["git clone https://github.com/x/websploit.git;cd websploit/Setup"])
    assert t._clone_dirs() == [_isolated_tool_home / "tools" / "websploit"]


def test_clone_in_tools_dir_counts_as_installed_from_any_cwd(_isolated_tool_home,
                                                            tmp_path, monkeypatch):
    t = _tool(["git clone --depth 1 https://github.com/sqlmapproject/sqlmap.git sqlmap-dev"])
    monkeypatch.chdir(tmp_path)
    assert t._already_present() is False
    assert t.is_installed is False
    (_isolated_tool_home / "tools" / "sqlmap-dev").mkdir()
    assert t._already_present() is True
    assert t.is_installed is True
    assert t._get_tool_dir() == str(_isolated_tool_home / "tools" / "sqlmap-dev")


def test_pip_installed_binary_in_venv_counts_as_installed(_isolated_tool_home,
                                                         monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    t = _tool(["pip install ghauri"])
    t.RUN_COMMANDS = ["ghauri --help"]
    assert t.is_installed is False
    exe = _make_venv(_isolated_tool_home) / "ghauri"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert t.is_installed is True


def test_update_pulls_the_clone_inside_tools_dir(_isolated_tool_home, monkeypatch):
    ran = []
    monkeypatch.setattr(core, "_run_shell", lambda c, cwd=None: ran.append(c) or 0)
    t = _tool(["git clone https://github.com/x/commix.git commix"])
    (_isolated_tool_home / "tools" / "commix").mkdir()
    t.update()
    assert ran == [f"git -C {_isolated_tool_home / 'tools' / 'commix'} pull"]


# ── shipped install commands must work inside a venv ─────────────────────────

def _all_tools():
    import hackingtool.cli as cli

    def walk(items):
        for item in items:
            if hasattr(item, "TOOLS"):
                yield from walk(item.TOOLS)
            else:
                yield item

    return list(walk(cli.all_tools))


_PIP = r"(?:pip3?|python3?\s+-m\s+pip)"
_ESCAPES_VENV = re.compile(rf"sudo\s+{_PIP}\b|{_PIP}\s+install\b[^&;|]*--user\b")


def test_no_shipped_pip_step_escapes_the_venv():
    # `--user` is rejected inside a venv and `sudo` runs the system pip instead.
    bad = [
        f"{t.TITLE}: {c}"
        for t in _all_tools()
        for c in (getattr(t, "INSTALL_COMMANDS", None) or [])
        if _ESCAPES_VENV.search(c)
    ]
    assert bad == []
