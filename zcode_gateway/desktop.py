"""Cross-platform desktop integration for Veyra (startup + system tray)."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable


APP_NAME = "Veyra"
_RUN_VALUE = "Veyra"


def config_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "veyra"


def settings_path() -> Path:
    return config_dir() / "desktop.json"


def startup_entry_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Microsoft/Windows/Start Menu/Programs/Startup" / "Veyra.lnk"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "veyra.desktop"


def _launch_argv() -> list[str]:
    if getattr(sys, "frozen", False):
        argv = [str(Path(sys.executable).resolve())]
    else:
        script = Path(sys.argv[0]).resolve()
        argv = [str(Path(sys.executable).resolve()), str(script)]
    configured = os.environ.get("ZCODE_GATEWAY_CONFIG", "").strip()
    if configured:
        argv.extend(["--config", str(Path(configured).expanduser().resolve())])
    argv.append("--background")
    return argv


def _desktop_quote(value: str) -> str:
    # Desktop Entry Exec uses its own quoting rules, not shell parsing.
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return '"' + escaped + '"'


def _write_settings(enabled: bool) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="desktop.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"startup_enabled": bool(enabled)}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, path)
    finally:
        try:
            Path(temp_name).unlink(missing_ok=True)
        except OSError:
            pass


def startup_enabled() -> bool:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("startup_enabled"), bool):
            return data["startup_enabled"]
    except (OSError, ValueError):
        pass
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\\Microsoft\\Windows\\CurrentVersion\\Run") as key:
                winreg.QueryValueEx(key, _RUN_VALUE)
            return True
        except (OSError, ImportError):
            return False
    return startup_entry_path().is_file()


def set_startup_enabled(enabled: bool) -> bool:
    """Enable/disable login launch for the current desktop user only."""
    enabled = bool(enabled)
    path = startup_entry_path()
    try:
        if os.name == "nt":
            import winreg
            key_path = r"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                                    winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
                if enabled:
                    command = subprocess.list2cmdline(_launch_argv())
                    winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, command)
                else:
                    try:
                        winreg.DeleteValue(key, _RUN_VALUE)
                    except FileNotFoundError:
                        pass
        else:
            if enabled:
                path.parent.mkdir(parents=True, exist_ok=True)
                argv = _launch_argv()
                lines = [
                    "[Desktop Entry]", "Type=Application", "Version=1.0",
                    "Name=Veyra", "Comment=Veyra AI Gateway",
                    "Exec=" + " ".join(_desktop_quote(value) for value in argv),
                    "Terminal=false", "X-GNOME-Autostart-enabled=true",
                    "StartupNotify=false",
                ]
                temp = path.with_suffix(".desktop.tmp")
                temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                os.chmod(temp, 0o644)
                os.replace(temp, path)
            else:
                path.unlink(missing_ok=True)
        _write_settings(enabled)
        return True
    except (OSError, ImportError, PermissionError):
        return False


def initialize_startup(*, disabled_for_this_launch: bool = False) -> bool:
    """First desktop launch opts in; a saved user opt-out always wins."""
    if disabled_for_this_launch:
        set_startup_enabled(False)
        return False
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        configured = isinstance(data, dict) and isinstance(data.get("startup_enabled"), bool)
    except (OSError, ValueError):
        configured = False
    if not configured:
        return set_startup_enabled(True)
    return set_startup_enabled(True) if startup_enabled() else False


def tray_image():
    """Generate an app icon locally; no external image/font dependency."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (8, 15, 11, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 61, 61), radius=16,
                           fill=(12, 24, 16, 255), outline=(55, 96, 65, 255), width=2)
    draw.polygon([(32, 8), (52, 22), (56, 38), (32, 57), (8, 38), (12, 22)],
                 fill=(13, 69, 43, 255), outline=(203, 164, 87, 255))
    draw.line([(16, 22), (32, 49), (48, 22)], fill=(229, 248, 227, 255), width=7, joint="curve")
    draw.line([(16, 18), (32, 28), (48, 18)], fill=(90, 230, 143, 255), width=4, joint="curve")
    return image


def create_tray_icon(on_show: Callable[[], None], on_exit: Callable[[], None]):
    import pystray

    def toggle_startup(_icon, _item):
        set_startup_enabled(not startup_enabled())

    menu = pystray.Menu(
        pystray.MenuItem("Open Veyra", lambda _icon, _item: on_show(), default=True),
        pystray.MenuItem("Launch at system login", toggle_startup,
                         checked=lambda _item: startup_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit Veyra", lambda _icon, _item: on_exit()),
    )
    return pystray.Icon("veyra", tray_image(), "Veyra AI Gateway", menu=menu)
