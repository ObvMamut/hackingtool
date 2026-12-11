"""System-package steps on non-apt distros: Void (xbps) is detected, and install
steps written for apt are rewritten for the package manager that is actually there."""
import shutil

import pytest

from hackingtool import os_detect
from hackingtool.os_detect import OSInfo


def _os(mgr, system="linux", root=False):
    return OSInfo(system=system, pkg_manager=mgr, is_root=root)


def test_detects_xbps_on_void(monkeypatch):
    monkeypatch.setattr(shutil, "which",
                        lambda b: "/usr/bin/xbps-install" if b == "xbps-install" else None)
    assert os_detect.detect().pkg_manager == "xbps-install"


def test_install_command_for_xbps_uses_privilege_prefix(monkeypatch):
    monkeypatch.setattr("hackingtool.constants.PRIV_CMD", "sudo")
    assert os_detect.install_command(["nmap", "masscan"], _os("xbps-install")) == \
        "sudo xbps-install -Sy nmap masscan"
    assert os_detect.install_command(["nmap"], _os("xbps-install", root=True)) == \
        "xbps-install -Sy nmap"


def test_install_command_unknown_manager_is_none():
    assert os_detect.install_command(["nmap"], _os("")) is None


@pytest.mark.parametrize("cmd", [
    "sudo apt-get install -y nmap",
    "git clone https://x/y.git && sudo apt install -y python3 python3-pip",
])
def test_translate_apt_is_a_noop_where_apt_exists(cmd):
    assert os_detect.translate_apt(cmd, _os("apt-get")) == cmd


def test_translate_apt_is_a_noop_for_unknown_manager():
    cmd = "sudo apt-get install -y nmap"
    assert os_detect.translate_apt(cmd, _os("")) == cmd


def test_translate_apt_leaves_non_apt_commands_alone():
    cmd = "git clone https://github.com/x/apt-install-helper.git && cd y && pip install ."
    assert os_detect.translate_apt(cmd, _os("xbps-install")) == cmd


@pytest.fixture
def sudo(monkeypatch):
    monkeypatch.setattr("hackingtool.constants.PRIV_CMD", "sudo")


@pytest.mark.parametrize("cmd,expected", [
    ("sudo apt-get install -y nmap", "sudo xbps-install -Sy nmap"),
    ("sudo apt install -y nmap masscan", "sudo xbps-install -Sy nmap masscan"),
    ("apt-get -y install build-essential", "sudo xbps-install -Sy build-essential"),
    ("sudo apt -y install scrot", "sudo xbps-install -Sy scrot"),
    # flags after the package list (SocialFish)
    ("sudo apt-get install python3 python3-pip python3-dev -y",
     "sudo xbps-install -Sy python3 python3-pip python3-dev"),
])
def test_translate_apt_rewrites_for_xbps(sudo, cmd, expected):
    assert os_detect.translate_apt(cmd, _os("xbps-install")) == expected


def test_translate_apt_keeps_the_rest_of_the_chain(sudo):
    cmd = "sudo apt install -y python3 python3-pip && cd reconspider && pip install ."
    assert os_detect.translate_apt(cmd, _os("xbps-install")) == \
        "sudo xbps-install -Sy python3 python3-pip && cd reconspider && pip install ."
    cmd = "git clone https://x/pixiewps.git && apt-get -y install build-essential;cd pixiewps"
    assert os_detect.translate_apt(cmd, _os("xbps-install")) == \
        "git clone https://x/pixiewps.git && sudo xbps-install -Sy build-essential;cd pixiewps"


def test_translate_apt_for_brew_has_no_sudo():
    assert os_detect.translate_apt("sudo apt-get install -y nmap",
                                   _os("brew", system="macos")) == "brew install nmap"


def test_search_hint_names_the_native_search_command():
    assert os_detect.search_hint(_os("xbps-install")) == "xbps-query -Rs <name>"
    assert os_detect.search_hint(_os("")) is None
