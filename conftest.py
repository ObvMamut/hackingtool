import pytest


@pytest.fixture(autouse=True)
def _isolated_tool_home(tmp_path, monkeypatch):
    """Point the tool sandbox (~/.hackingtool: tools/, envs/, bin/) at a temp dir,
    so no test clones, creates a venv, or runs a command in the real home."""
    from hackingtool import config, constants

    home = tmp_path / "hackingtool-home"
    tools = home / "tools"
    tools.mkdir(parents=True)
    monkeypatch.setattr(constants, "USER_CONFIG_DIR", home)
    monkeypatch.setattr(config, "get_tools_dir", lambda: tools)
    return home
