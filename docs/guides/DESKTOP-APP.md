# Veyra desktop application

Veyra is the native desktop shell for the local AI Gateway. It runs the same dashboard served at `/dash`; the API and dashboard remain on the configured loopback address unless the operator changes the server bind setting.

## Windows

The Windows build produces `.local/dist/Veyra.exe`. The build script bootstraps the Python toolchain automatically and does not require the user to install Python or Bun manually.

Run this from the repository root in **64-bit PowerShell**:

```powershell
.\scripts\build\windows.ps1 -Clean
```

The script:

- Checks for an existing, working Python 3.12, 3.13, 3.14 or 3.15 interpreter, including a Python installed through Windows App Execution Aliases. It runs a real version probe before accepting an alias; merely finding `python.exe` is not enough.
- Reuses the project's compatible `.venv`, or creates it from the detected interpreter.
- If no compatible Python runtime exists, downloads CPython's official build/CI NuGet package, verifies it against NuGet's published SHA-512 checksum, and extracts it under `.local/tools`. This avoids relying on the Python Install Manager or legacy `py.exe` launcher exit codes.
- Installs/repairs pip, installs `requirements/windows.txt` and PyInstaller, and verifies the required imports. Python packages are installed only inside this project's `.venv`.
- Downloads Bun 1.3.14 from the official release archive, verifies its SHA-256, and keeps it under `.local/tools`.
- Checks for WebView2 Runtime and downloads Microsoft's official bootstrapper if it is missing.
- Synchronizes captcha helper dependencies from `tools/captcha-mint/bun.lock` and rebuilds `captcha-mint.exe`.

Python and Bun downloads are cached under the ignored `.local/` directory, so later builds reuse them. An internet connection is required when a missing tool or package must be downloaded. No global Python packages or machine-wide Bun install are required. WebView2 is installed per user when possible.

On Windows, Veyra stores the WebView2 browser profile under `%LOCALAPPDATA%/Veyra/WebView2`. It defaults to software rendering (`--disable-gpu`) because some Windows/GPU-driver combinations can show a blank WebView2 surface. This dashboard is a 2D admin UI, so software rendering is a compatibility-first default. To opt back into hardware acceleration:

```powershell
Veyra.exe --enable-webview-gpu
```

For WebView2/JavaScript diagnostics (remote debugging on port 9222):

```powershell
Veyra.exe --debug-webview
```

The desktop log is written to `%LOCALAPPDATA%/Veyra/veyra.log`. If the native window cannot initialize its dashboard, Veyra keeps a visible startup/error screen with a link to open the local dashboard in the default browser instead of leaving a blank dark window.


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
