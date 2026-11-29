# Veyra desktop application

Veyra is the native desktop shell for the local AI Gateway. It runs the same dashboard served at `/dash`; the API and dashboard remain on the configured loopback address unless the operator changes the server bind setting.

## Windows

The Windows build produces `.local/dist/Veyra.exe`. The build script is self-bootstrapping: on a clean Windows x64 machine it checks for the required tools, downloads missing components from their official sources, verifies published SHA-256 hashes where available, and installs them locally for this project.

Run this from the repository root in **64-bit PowerShell**:

```powershell
.\scripts\build\windows.ps1 -Clean
```

The script automatically handles:

- **Python 3.13** — reuses a compatible installation or downloads the official Python 3.13.17 Windows installer, verifies its SHA-256, and installs it under `.local/tools`. Python 3.13.17 is the last 3.13 release with a Windows installer; later 3.13 security-only releases are source-only.
- **Python environment and packages** — creates `.venv`, installs/repairs pip, installs `requirements/windows.txt` and PyInstaller, and verifies the required imports. Python packages are installed only inside this project environment.
- **Bun 1.3.14** — reuses an exact matching installation or downloads the official x64 baseline archive, verifies its SHA-256, and stores it under `.local/tools`.
- **WebView2 Runtime** — checks the Windows per-user/per-machine registry entries and, when missing, downloads Microsoft's official Evergreen bootstrapper and installs the runtime for the current user.
- **Captcha helper** — synchronizes dependencies from `tools/captcha-mint/bun.lock` and rebuilds `captcha-mint.exe` on every build.

No global Python packages or machine-wide Bun install are required, and administrator rights are not normally needed. An internet connection is required the first time (and whenever a prerequisite needs updating). The tools and downloads are cached under the ignored `.local/` directory, so later builds reuse them. The `-Clean` switch clears only build outputs, not the cached toolchain.

On the first normal desktop launch, Veyra registers itself for the current Windows user at sign-in. The notification-area menu includes:

- **Open Veyra** — restore the dashboard.
- **Launch at system login** — enable or disable auto-start.
- **Exit Veyra** — stop the gateway and close the application.

Clicking the window close button hides Veyra in the tray; it does not stop the API. Use **Exit Veyra** to stop it cleanly.

The menu preference is saved per user. You can also manage startup from a terminal:

```powershell
Veyra.exe --install-startup
Veyra.exe --uninstall-startup
```

## Linux desktop

The desktop build uses pywebview with Qt WebEngine and Qt's native `QSystemTrayIcon`. It is separate from the headless VPS binary, so a server install does not need a graphical desktop or Qt libraries.

For Debian/Ubuntu desktop systems, install the common Qt display dependencies:

```bash
sudo apt update
sudo apt install python3 python3-venv libgl1 libegl1 libdbus-1-3 \
  libxkbcommon-x11-0 libxcb-cursor0 libnss3 libasound2
```

Run from a source checkout:

```bash
python3 -m venv .venv-desktop
.venv-desktop/bin/python -m pip install -r requirements/desktop-linux.txt
.venv-desktop/bin/python gui_main.py
```

Build a standalone desktop binary on Linux:

```bash
bash scripts/build/linux-desktop.sh
```

Output: `.local/dist/Veyra`. The build script also produces the existing headless `.local/dist/ZcodeGateway` for service/VPS use.

On first desktop launch, Veyra creates a per-user `~/.config/autostart/veyra.desktop` entry. Its tray menu lets you turn login startup on or off. Closing the window hides the dashboard while the gateway keeps running; **Exit Veyra** stops it. If the desktop session has no compatible system tray, Veyra leaves the window visible instead of hiding an inaccessible process. GNOME installations may require a StatusNotifier/AppIndicator tray extension, depending on the shell setup.

CLI controls:

```bash
.venv-desktop/bin/python gui_main.py --install-startup
.venv-desktop/bin/python gui_main.py --uninstall-startup
.venv-desktop/bin/python gui_main.py --background
.venv-desktop/bin/python gui_main.py --no-startup
```

## Headless servers

Keep using `scripts/build/linux.sh` and `install-linux.sh` for VPS deployments. They remain headless and do not install Qt, a tray icon, or desktop auto-start.

## User data

Desktop preferences live in the current user's configuration directory. Diagnostic logs are written to `%LOCALAPPDATA%/Veyra/veyra.log` on Windows and `$XDG_STATE_HOME/Veyra/veyra.log` (or `~/.local/state/Veyra/veyra.log`) on Linux. Startup entries are per-user; no administrator/root service is installed.
