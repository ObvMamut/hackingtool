import platform
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class OSInfo:
    system: str                    # "linux", "macos", "windows", "unknown"
    distro_id: str        = ""     # "kali", "ubuntu", "arch", "fedora", etc.
    distro_like: str      = ""     # "debian", "rhel", etc. (from ID_LIKE)
    distro_version: str   = ""     # "2024.1", "22.04", etc.
    pkg_manager: str      = ""     # "apt-get", "pacman", "dnf", "brew", etc.
    is_root: bool         = False
    home_dir: Path        = field(default_factory=Path.home)
    is_wsl: bool          = False  # Windows Subsystem for Linux
    arch: str             = ""     # "x86_64", "aarch64", "arm64"


def detect() -> OSInfo:
    """
    Fully detect the current OS, distro, and available package manager.
    Never asks the user — entirely automatic.
    """
    import os

    system_raw = platform.system()
    system = system_raw.lower()
    if system == "darwin":
        system = "macos"

    info = OSInfo(
        system  = system,
        is_root = (os.geteuid() == 0) if hasattr(os, "geteuid") else False,
        home_dir = Path.home(),
        arch    = platform.machine(),
    )

    # ── Linux-specific ─────────────────────────────────────────────────────────
    if system == "linux":
        # Detect WSL
        try:
            info.is_wsl = "microsoft" in Path("/proc/version").read_text().lower()
        except (FileNotFoundError, PermissionError):
            pass

        # Read /etc/os-release (standard on all modern distros)
        os_release: dict[str, str] = {}
        for path in ("/etc/os-release", "/usr/lib/os-release"):
            try:
                for line in Path(path).read_text().splitlines():
                    k, _, v = line.partition("=")
                    os_release[k.strip()] = v.strip().strip('"')
                break
            except FileNotFoundError:
                continue

        info.distro_id      = os_release.get("ID", "").lower()
        info.distro_like    = os_release.get("ID_LIKE", "").lower()
        info.distro_version = os_release.get("VERSION_ID", "")

    # ── Package manager detection (in priority order) ──────────────────────────
    for mgr in ("apt-get", "pacman", "dnf", "zypper", "apk", "xbps-install", "brew", "pkg"):
        if shutil.which(mgr):
            info.pkg_manager = mgr
            break

    return info


# Module-level singleton — computed once on import
CURRENT_OS: OSInfo = detect()


# ── Per-OS package manager commands ────────────────────────────────────────────
PACKAGE_INSTALL_CMDS: dict[str, str] = {
    "apt-get": "apt-get install -y {packages}",
    "pacman":  "pacman -S --noconfirm {packages}",
    "dnf":     "dnf install -y {packages}",
    "zypper":  "zypper install -y {packages}",
    "apk":     "apk add {packages}",
    "xbps-install": "xbps-install -Sy {packages}",
    "brew":    "brew install {packages}",
    "pkg":     "pkg install -y {packages}",
}

PACKAGE_UPDATE_CMDS: dict[str, str] = {
    "apt-get": "apt-get update -qq && apt-get upgrade -y",
    "pacman":  "pacman -Syu --noconfirm",
    "dnf":     "dnf upgrade -y",
    "zypper":  "zypper update -y",
    "apk":     "apk update && apk upgrade",
    "xbps-install": "xbps-install -Syu",
    "brew":    "brew update && brew upgrade",
    "pkg":     "pkg update && pkg upgrade -y",
}

# Core system packages needed per package manager
REQUIRED_PACKAGES: dict[str, list[str]] = {
    "apt-get": ["git", "python3-pip", "python3-venv", "curl", "wget",
                "ruby", "ruby-dev", "golang-go", "php", "default-jre-headless"],
    "pacman":  ["git", "python-pip", "curl", "wget",
                "ruby", "go", "php", "jre-openjdk-headless"],
    "dnf":     ["git", "python3-pip", "curl", "wget",
                "ruby", "golang", "php", "java-17-openjdk-headless"],
    "zypper":  ["git", "python3-pip", "curl", "wget", "ruby", "go", "php"],
    "brew":    ["git", "python3", "curl", "wget", "ruby", "go", "php"],
    "pkg":     ["git", "python3", "py39-pip", "curl", "wget", "ruby", "go", "php83"],
}


# How to look a package name up, per manager — shown when a translated step fails.
PACKAGE_SEARCH_CMDS: dict[str, str] = {
    "pacman":  "pacman -Ss <name>",
    "dnf":     "dnf search <name>",
    "zypper":  "zypper search <name>",
    "apk":     "apk search <name>",
    "xbps-install": "xbps-query -Rs <name>",
    "brew":    "brew search <name>",
    "pkg":     "pkg search <name>",
}


def install_command(packages: list[str], os_info: OSInfo | None = None) -> str | None:
    """Shell command that installs ``packages`` with the detected package manager,
    or None when the manager is unknown."""
    if os_info is None:
        os_info = CURRENT_OS

    template = PACKAGE_INSTALL_CMDS.get(os_info.pkg_manager)
    if template is None:
        return None
    cmd = template.format(packages=" ".join(packages))

    # Prepend privilege escalation only on Linux (brew on macOS doesn't need sudo)
    if os_info.system == "linux" and not os_info.is_root:
        from hackingtool.constants import PRIV_CMD
        cmd = f"{PRIV_CMD} {cmd}"
    return cmd


def install_packages(packages: list[str], os_info: OSInfo | None = None) -> bool:
    """Install system packages using the detected package manager."""
    import subprocess

    cmd = install_command(packages, os_info)
    if cmd is None:
        print(f"[warning] Unknown package manager. Install manually: {packages}")
        return False

    result = subprocess.run(cmd, shell=True, check=False)
    return result.returncode == 0


# `[sudo] apt[-get] [flags] install <packages and flags>` up to the next shell
# operator. The lookbehind keeps URLs/paths like ".../apt-install-helper" out.
_APT_INSTALL_RE = re.compile(
    r"(?<![\w./-])(?:sudo\s+)?apt(?:-get)?(?:\s+-\S+)*\s+install\b([^&;|]*)"
)


def translate_apt(cmd: str, os_info: OSInfo | None = None) -> str:
    """Rewrite apt install steps in a tool command for this system's package manager.

    Most catalog installs are written for Debian. Where apt exists (or the manager
    is unknown) the command is returned untouched; elsewhere each
    ``apt install <pkgs>`` segment becomes the native equivalent with the same
    package names, and the rest of the ``&&`` / ``;`` chain is left as is. Names
    are NOT mapped: a package called something else here fails in the native
    manager, which names it.
    """
    if os_info is None:
        os_info = CURRENT_OS
    if os_info.pkg_manager == "apt-get" or os_info.pkg_manager not in PACKAGE_INSTALL_CMDS:
        return cmd

    def native(match: re.Match) -> str:
        rest = match.group(1)
        packages = [w for w in rest.split() if not w.startswith("-")]
        if not packages:
            return match.group(0)
        trailing = rest[len(rest.rstrip()):]      # keep the gap before `&&`
        return install_command(packages, os_info) + trailing

    return _APT_INSTALL_RE.sub(native, cmd)


def search_hint(os_info: OSInfo | None = None) -> str | None:
    """The native "find this package" command, or None if unknown."""
    if os_info is None:
        os_info = CURRENT_OS
    return PACKAGE_SEARCH_CMDS.get(os_info.pkg_manager)
