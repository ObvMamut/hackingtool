"""Per-tool install sandbox under ``~/.hackingtool``.

Tool commands used to run in whatever directory hackingtool was launched from and
against the system Python, so ``pip install`` died with PEP 668's
``externally-managed-environment`` on Void, Debian 12+, Fedora, Arch and Kali.

Layout::

    ~/.hackingtool/tools/<RepoName>/   git clones (the working dir for commands)
    ~/.hackingtool/envs/<tool-slug>/   that tool's own venv, built on first install
    ~/.hackingtool/bin/                shared binaries: go install, cargo, pipx
    ~/.hackingtool/gems/, pipx/        GEM_HOME, PIPX_HOME

One venv per tool, so one tool's requirements.txt can't downgrade another's.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from hackingtool import constants

# `pip`/`python` as a command word — not inside a path, URL or package name
# (python3-pip, pipx, pipeline.git).
_PYTHON_RE = re.compile(r"(?<![\w./-])(?:pip|python)3?(?![\w-])")


def slug(title: str) -> str:
    """Tool title → filesystem/tmux-safe name: lowercase, non-alnum → '-'."""
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-") or "tool"


def _root() -> Path:
    return constants.USER_CONFIG_DIR


def env_dir(tool) -> Path:
    """The tool's own venv directory (may not exist yet)."""
    return _root() / "envs" / slug(getattr(tool, "TITLE", ""))


def bin_dir() -> Path:
    """Shared directory for non-Python binaries (go install, cargo, pipx apps)."""
    return _root() / "bin"


def needs_python(commands) -> bool:
    """True if any command invokes pip or python, i.e. the tool needs a venv."""
    return any(_PYTHON_RE.search(c) for c in commands or [])


def ensure_venv(tool) -> bool:
    """Create the tool's venv if it is missing. False if it could not be created."""
    venv = env_dir(tool)
    if (venv / "bin" / "python").exists():
        return True
    venv.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.run([sys.executable, "-m", "venv", str(venv)]).returncode == 0


def overrides(tool) -> dict[str, str]:
    """Environment variables that point a tool's commands at the sandbox."""
    root = _root()
    shared = bin_dir()
    env = {
        "GOBIN": str(shared),
        "CARGO_INSTALL_ROOT": str(root),      # cargo installs into <root>/bin
        "PIPX_HOME": str(root / "pipx"),
        "PIPX_BIN_DIR": str(shared),
        "GEM_HOME": str(root / "gems"),
    }
    path = [str(shared), str(root / "gems" / "bin")]
    venv = env_dir(tool)
    if (venv / "bin").is_dir():
        path.insert(0, str(venv / "bin"))
        env["VIRTUAL_ENV"] = str(venv)
    env["PATH"] = os.pathsep.join(path + [os.environ.get("PATH", "")])
    return env


@contextlib.contextmanager
def activated(tool):
    """Apply ``overrides(tool)`` to ``os.environ`` for the duration, then restore.

    Mutating the process env (rather than passing ``env=`` everywhere) is what
    lets one mechanism cover ``_run_shell``, ``os.system`` and the direct
    ``subprocess.run`` calls in tools/*.py.
    """
    new = overrides(tool)
    old = {k: os.environ.get(k) for k in new}
    os.environ.update(new)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def which(tool, binary: str) -> str | None:
    """``shutil.which`` that also looks in the tool's venv and the shared bin dir."""
    return shutil.which(binary, path=overrides(tool)["PATH"])
