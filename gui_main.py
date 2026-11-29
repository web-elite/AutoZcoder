"""Veyra desktop entry: local AI gateway with a native web dashboard and tray."""

from __future__ import annotations

import ctypes
import logging
import os
import re
import secrets
import subprocess
import ssl
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

# Same name the Tkinter build used, so the old and new exe are mutually
# exclusive (they share the port). Session-local: no Local\ prefix needed.
MUTEX_NAME = "ZcodeGatewayByB3hnamR-SingleInstance"
DASH_PATH = "/dash"

_mutex_handle = None
_mutex_fd = None


def _exe_dir() -> Path:
    """Folder the tool lives in (the exe's folder when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _brand_icon_path() -> str:
    """Resolve the bundled Veyra SVG for native Linux window managers."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    icon = root / "zcode_gateway" / "dashboard" / "assets" / "brand" / "veyra.svg"
    return str(icon) if icon.is_file() else ""


def _bootstrap_config() -> Path:
    """First-run config for a standalone, portable install.

    Thin wrapper over the canonical tkinter-free implementation in
    zcode_gateway.paths — kept so existing callers/imports still resolve.
    """
    from zcode_gateway.paths import bootstrap_config
    return bootstrap_config()


def _already_running() -> bool:
    """One desktop instance per user/session on Windows and Linux."""
    global _mutex_handle, _mutex_fd
    if os.name == "nt":
        ERROR_ALREADY_EXISTS = 183
        _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, True, MUTEX_NAME)
        return ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS
    import fcntl
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache")
    runtime.mkdir(parents=True, exist_ok=True)
    lock = runtime / "veyra-desktop.lock"
    _mutex_fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(_mutex_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        os.close(_mutex_fd)
        _mutex_fd = None
        return True


def _notify(message: str) -> None:
    """Show a native notification without taking a GUI dependency."""
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, "Veyra", 0x40)
            return
        except Exception:
            pass
    else:
        try:
            subprocess.run(["notify-send", "Veyra", message], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=3)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    sys.stderr.write(message + "\n")

# origin of the running gateway (host:port from config); remembered so the
# window-close cleanup stops workers on CUSTOM-port installs too
_last_gateway_origin: str | None = None
_last_gateway_context: ssl.SSLContext | None = None
_server = None
_server_failed = threading.Event()
_server_error: BaseException | None = None
_desktop_log = logging.getLogger("zcode_gateway.desktop")


def _fix_streams() -> None:
    """Give frozen/windowed builds a per-user Veyra diagnostic log."""
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    log_dir = root / "Veyra"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = str(log_dir / "veyra.log")
        for name in ("stdout", "stderr"):
            try:
                setattr(sys, name, open(path, "a", encoding="utf-8", buffering=1))
            except OSError:
                pass
        if not any(isinstance(handler, logging.FileHandler)
                   and getattr(handler, "baseFilename", "") == str(Path(path).resolve())
                   for handler in _desktop_log.handlers):
            handler = logging.FileHandler(path, encoding="utf-8")
            handler.setFormatter(logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s"))
            _desktop_log.addHandler(handler)
        _desktop_log.setLevel(logging.INFO)
        _desktop_log.propagate = False
        _desktop_log.info("Desktop launcher starting; diagnostic log: %s", path)
    except Exception:
        # Logging must never prevent the gateway itself from starting.
        pass


def _gateway_urlopen(request, *, timeout: float, context: ssl.SSLContext | None = None):
    """Open our own listener directly; system HTTP proxies must not intercept loopback probes."""
    handlers = [urllib.request.ProxyHandler({})]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    return opener.open(request, timeout=timeout)


def _gateway_context(ca_file: str) -> ssl.SSLContext:
    """Trust the listener certificate only in this GUI's HTTPS requests."""
    context = ssl.create_default_context()
    if ca_file:
        context.load_verify_locations(cafile=ca_file)
    return context


def _wait_for(url: str, timeout: float = 30.0, *,
              context: ssl.SSLContext | None = None) -> bool:
    """Poll the dashboard itself; /health may be local-only on a TLS SAN origin."""
    deadline = time.monotonic() + timeout
    nonce = os.environ.get("ZCODE_GATEWAY_UPDATE_NONCE", "")
    if nonce:
        url = url.rsplit("/", 1)[0] + "/health"
    attempts = 0
    last_error: BaseException | None = None
    _desktop_log.info("Waiting for gateway readiness: url=%s timeout=%.1fs nonce_check=%s",
                      url, timeout, bool(nonce))
    while time.monotonic() < deadline:
        if _server_failed.is_set():
            _desktop_log.error("Gateway worker terminated before readiness; error=%r", _server_error)
            return False
        try:
            # A different listener on the configured port is not our server.
            if _server is not None and _server.started:
                attempts += 1
                probe = urllib.request.Request(url, headers={"X-AutoZCoder-Update": nonce}) if nonce else url
                with _gateway_urlopen(probe, timeout=2, context=context) as r:
                    if (r.status == 200 and not _server_failed.is_set()
                            and (not nonce or r.headers.get("X-AutoZCoder-Update") == nonce)):
                        _desktop_log.info("Gateway readiness confirmed after %d probe(s): HTTP %s",
                                          attempts, r.status)
                        return True
                    last_error = RuntimeError(
                        f"unexpected readiness response: HTTP {r.status}, "
                        f"nonce_match={not nonce or r.headers.get('X-AutoZCoder-Update') == nonce}")
        except Exception as exc:
            last_error = exc
            if attempts == 1 or attempts % 10 == 0:
                _desktop_log.warning("Readiness probe %d failed for %s: %s: %s",
                                     attempts, url, type(exc).__name__, exc)
        _server_failed.wait(0.4)
    _desktop_log.error(
        "Gateway readiness timed out after %.1fs (%d probe(s)); url=%s; "
        "server_started=%s; worker_failed=%s; last_error=%s: %s",
        timeout, attempts, url, bool(_server is not None and _server.started),
        _server_failed.is_set(), type(last_error).__name__ if last_error else "none",
        last_error or "no HTTP response received")
    return False


def _run_server() -> None:
    global _server
    import uvicorn
    from zcode_gateway.app import create_app
    from zcode_gateway.config import load_config

    # watchdog: if the gateway thread dies, rebuild and restart it (max 5
    # attempts / 10 minutes) instead of leaving a dead UI behind
    import datetime as _dt
    attempts = 0
    first_start = time.time()
    while True:
        try:
            _server = None
            cfg = load_config(os.environ.get("ZCODE_GATEWAY_CONFIG") or None)
            global _shutdown_admin_key
            _shutdown_admin_key = cfg.server.admin_key
            app = create_app(cfg)
            config = uvicorn.Config(
                app, host=cfg.server.host, port=cfg.server.port,
                log_level="info", access_log=False, log_config=None,
                timeout_graceful_shutdown=30, **cfg.server.ssl_kwargs())
            server = uvicorn.Server(config)
            exit_requested = threading.Event()

            def request_shutdown():
                exit_requested.set()
                server.should_exit = True

            app.state.request_shutdown = request_shutdown
            _server = server
            server.run()
            if exit_requested.is_set():
                os._exit(0)
            if not server.started:
                raise RuntimeError("Gateway exited before opening its listener")
            return  # clean shutdown
        except SystemExit as exc:
            # uvicorn's startup failure (port already in use is the common
            # one) raises SystemExit, which `except Exception` never caught —
            # the thread died silently and the UI opened a dead URL. Treat it
            # like any other crash so the watchdog retries / reports.
            print(f"[watchdog] uvicorn exited with {exc!r} "
                  f"(port in use?)", file=sys.stderr, flush=True)
            raise SystemExit(1) from exc
        except Exception:
            if _server is None or not _server.started:
                raise
        attempts += 1
        now = time.time()
        print(f"[watchdog] gateway crashed ({_dt.datetime.now():%H:%M:%S}) "
              f"attempt {attempts}", file=sys.stderr, flush=True)
        if attempts >= 5 or now - first_start > 600:
            print("[watchdog] giving up", file=sys.stderr, flush=True)
            raise RuntimeError("Gateway restart limit reached")
        time.sleep(min(2 ** attempts, 15))


def _server_worker() -> None:
    global _server_error
    try:
        _run_server()
        _server_error = RuntimeError("Gateway stopped")
    except BaseException as exc:
        _server_error = exc
        _desktop_log.error("Gateway server worker crashed: %s: %s",
                           type(exc).__name__, exc,
                           exc_info=(type(exc), exc, exc.__traceback__))
    finally:
        if _server_error is None:
            _server_error = RuntimeError("Gateway worker exited unexpectedly")
            _desktop_log.error("Gateway server worker exited without an exception")
        _server_failed.set()


def _webview2_available() -> bool:
    """True when the WebView2 runtime this exe needs is installed.

    Checks the registry keys the WebView2 Evergreen runtime writes, plus
    the folder-based install. pywebview's edgechromium GUI hard-crashes on
    machines without it (clean Windows, Server, LTSC) — we detect it up
    front and offer the browser dashboard instead of a crash.
    """
    try:
        import winreg
    except ImportError:
        return True          # not Windows: let webview decide
    probes = (
        (winreg.HKEY_LOCAL_MACHINE,
         r"Software\WOW6432Node\Microsoft\EdgeUpdate\Clients" + "\\" +
         "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"Software\Microsoft\EdgeUpdate\Clients" + "\\" +
         "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
        (winreg.HKEY_CURRENT_USER,
         r"Software\Microsoft\EdgeUpdate\Clients" + "\\" +
         "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
    )
    for hive, path in probes:
        try:
            with winreg.OpenKey(hive, path) as k:
                winreg.QueryValueEx(k, "pv")
                return True
        except OSError:
            continue
    # folder-based per-app install next to the exe
    try:
        if any((Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft" / "EdgeWebView" / "Application").glob("*")):
            return True
    except Exception:
        pass
    return False


def _configure_webview2_environment(
    *,
    disable_gpu: bool = True,
    is_windows: bool | None = None,
    user_data_dir: Path | None = None,
) -> None:
    """Prepare a writable WebView2 profile and optional GPU compatibility mode.

    The default Veyra dashboard is a conventional 2D admin UI; software
    rendering is a safer default on Windows systems whose GPU driver leaves
    WebView2 with a blank/black surface. Pass --enable-webview-gpu to opt back
    into hardware acceleration. Set these before pywebview initializes CLR.
    """
    if is_windows is None:
        is_windows = os.name == "nt"
    if not is_windows:
        return

    if not os.environ.get("WEBVIEW2_USER_DATA_FOLDER"):
        if user_data_dir is None:
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
            user_data_dir = base / "Veyra" / "WebView2"
        try:
            user_data_dir.mkdir(parents=True, exist_ok=True)
            os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(user_data_dir)
            _desktop_log.info("WebView2 user data folder: %s", user_data_dir)
        except OSError:
            _desktop_log.exception(
                "Could not create the per-user WebView2 profile at %s; "
                "WebView2 will choose its default profile location",
                user_data_dir)

    # Preserve caller-supplied flags. Only add/remove the exact GPU switch;
    # never replace unrelated enterprise or debugging arguments.
    current = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    has_disable_gpu = re.search(r"(?<!\S)--disable-gpu(?=\s|$)", current) is not None
    if disable_gpu and not has_disable_gpu:
        current = (current + " --disable-gpu").strip()
    elif not disable_gpu and has_disable_gpu:
        current = re.sub(r"(?<!\S)--disable-gpu(?=\s|$)\s*", "", current).strip()

    if current:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = current
    else:
        os.environ.pop("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", None)

    _desktop_log.info(
        "WebView2 rendering mode: %s; browser arguments: %s",
        "software (GPU disabled)" if disable_gpu else "hardware (GPU enabled)",
        os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "(default)"),
    )


def _offer_webview2_or_browser(url: str) -> bool:
    """WebView2 missing: offer to install it; otherwise use the browser.

    Returns True when the caller should keep going (browser mode)."""
    rc = ctypes.windll.user32.MessageBoxW(
        0,
        "This window needs the Microsoft WebView2 runtime, which is not installed.\n\n"
        "Yes — download & install WebView2 now (recommended, ~2 MB, one time).\n"
        "No  — open the dashboard in your web browser instead.",
        "Veyra — WebView2 missing", 0x24)      # MB_ICONWARNING|YESNO
    if rc == 6:                                        # IDYES
        import subprocess
        try:
            # winget is present on Win11 / updated Win10; falls back to
            # direct download when missing
            subprocess.Popen(
                ["winget", "install", "--id", "Microsoft.EdgeWebView2Runtime",
                 "--silent", "--accept-package-agreements",
                 "--accept-source-agreements"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _notify("WebView2 install started.\n\n"
                    "Once it finishes, run Zcode Gateway again for the "
                    "native window.\nFalling back to your browser now.")
        except FileNotFoundError:
            webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")
            _notify("Download 'Evergreen Bootstrapper' from the page that just "
                    "opened, run it, then start Zcode Gateway again.\n"
                    "Falling back to your browser now.")
    webbrowser.open(url)
    return True


def main() -> None:
    global _server, _server_error
    _server = None
    _server_error = None
    _server_failed.clear()
    _fix_streams()

    import argparse
    from zcode_gateway.desktop import initialize_startup, set_startup_enabled

    parser = argparse.ArgumentParser(description="Veyra AI Gateway desktop or headless server")
    parser.add_argument("--headless", action="store_true", help="run the API gateway without a desktop window")
    parser.add_argument("--background", action="store_true", help="start directly in the system tray")
    parser.add_argument("--config", help="path to config.yaml")
    parser.add_argument("--install-startup", action="store_true", help="enable launch at Windows/Linux login")
    parser.add_argument("--uninstall-startup", action="store_true", help="disable launch at Windows/Linux login")
    parser.add_argument("--no-startup", action="store_true", help="do not enable login launch on this first run")
    parser.add_argument(
        "--enable-webview-gpu", action="store_true",
        help="enable WebView2 hardware acceleration (use if the default software renderer is slower)",
    )
    parser.add_argument(
        "--debug-webview", action="store_true",
        help="enable WebView2/JavaScript diagnostics and remote debugging on port 9222",
    )
    args = parser.parse_args()

    if args.install_startup or args.uninstall_startup:
        ok = set_startup_enabled(args.install_startup)
        if not ok:
            _notify("Veyra could not update the current user's startup entry.")
            raise SystemExit(1)
        _notify("Veyra will start at system login." if args.install_startup
                else "Veyra has been removed from system startup.")
        return

    if os.name == "nt" and not args.headless:
        _configure_webview2_environment(disable_gpu=not args.enable_webview_gpu)

    configured = args.config or os.environ.get("ZCODE_GATEWAY_CONFIG")
    if configured:
        cfg_path = Path(configured).expanduser().resolve()
        os.environ["ZCODE_GATEWAY_CONFIG"] = str(cfg_path)
    else:
        cfg_path = _bootstrap_config()

    if args.headless:
        try:
            _run_server()
        except BaseException as exc:
            raise SystemExit(1) from exc
        return

    # First desktop launch enables login startup by default. An explicit tray
    # opt-out is persisted, so a later manual launch does not silently re-enable it.
    startup_ok = initialize_startup(disabled_for_this_launch=args.no_startup)
    if args.no_startup:
        _desktop_log.info("System startup integration disabled by command line")
    elif not startup_ok:
        _desktop_log.warning("Could not register the Veyra startup entry")

    from zcode_gateway.config import load_config
    cfg = load_config(cfg_path)
    origin, ca_file = cfg.server.child_connection()
    context = _gateway_context(ca_file) if origin.startswith("https://") else None
    url = origin + DASH_PATH
    global _last_gateway_origin, _last_gateway_context
    _last_gateway_origin = origin
    _last_gateway_context = context

    if _already_running():
        if os.environ.get("ZCODE_GATEWAY_UPDATE_NONCE"):
            raise SystemExit(1)
        try:
            with _gateway_urlopen(url, timeout=3, context=context) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            pass
        _notify("Veyra is already running.\n\nThe active desktop instance could not be contacted.")
        return

    threading.Thread(target=_server_worker, daemon=True, name="veyra-gateway").start()
    browser_fallback = False
    _desktop_log.info("Veyra gateway launched; expected dashboard origin=%s", origin)
    if not _wait_for(url, context=context):
        if _server is not None:
            _server.should_exit = True
        _desktop_log.error("Veyra startup aborted because dashboard readiness was not confirmed; "
                           "worker_error=%r", _server_error)
        _notify("Veyra could not start. Check the diagnostic log in your user data folder.")
        raise SystemExit(1) from _server_error
    elif os.name == "nt" and not _webview2_available():
        browser_fallback = _offer_webview2_or_browser(url)

    if browser_fallback:
        webbrowser.open(url)
        _notify("Veyra is running in your browser.\n\nKeep this process open; closing it stops the gateway.")
        _server_failed.wait()
        raise SystemExit(1) from _server_error

    import webview
    webview_settings = getattr(webview, "settings", None)
    if isinstance(webview_settings, dict):
        webview_settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        if args.debug_webview and os.name == "nt":
            webview_settings["REMOTE_DEBUGGING_PORT"] = 9222
    window_ref = {}
    exit_requested = threading.Event()
    tray = None

    def show_window() -> None:
        window = window_ref.get("window")
        if window is not None:
            try:
                window.show()
                window.restore()
            except Exception:
                _desktop_log.exception("could not restore the Veyra window")

    def exit_from_tray() -> None:
        exit_requested.set()
        if tray is not None:
            try:
                if hasattr(tray, "stop"):
                    tray.stop()
                else:
                    tray.hide()
            except Exception:
                pass
        window = window_ref.get("window")
        if window is not None:
            try:
                window.destroy()
            except Exception:
                if _server is not None:
                    _server.should_exit = True

    if os.name == "nt":
        # pystray uses the native Windows notification-area API.
        try:
            from zcode_gateway.desktop import create_tray_icon
            tray = create_tray_icon(show_window, exit_from_tray)
            tray.run_detached()
        except Exception as exc:
            tray = None
            _desktop_log.warning("Windows system tray unavailable: %s: %s",
                                 type(exc).__name__, exc)
    else:
        # Create Qt's application object before pywebview starts its Qt loop.
        # QSystemTrayIcon shares that same event loop and supports StatusNotifier
        # desktops as well as X11 tray hosts.
        try:
            from PyQt6.QtWidgets import QApplication, QSystemTrayIcon
            qt_app = QApplication.instance() or QApplication([sys.argv[0]])
            if qt_app is None:
                raise RuntimeError("Qt application could not be initialized")
            if QSystemTrayIcon.isSystemTrayAvailable():
                from zcode_gateway.desktop import create_qt_tray_icon
                tray = create_qt_tray_icon(show_window, exit_from_tray)
            else:
                _desktop_log.info("No compatible Linux system tray detected; keeping the window visible")
        except Exception as exc:
            tray = None
            _desktop_log.warning("Linux Qt system tray unavailable: %s: %s",
                                 type(exc).__name__, exc)

    window = webview.create_window(
        "Veyra AI Gateway", url,
        width=1360, height=880, min_size=(1024, 680),
        background_color="#090F0C", text_select=True,
        hidden=bool(args.background and tray is not None))
    window_ref["window"] = window

    def on_webview_loaded(*_event_args) -> None:
        try:
            state = window.evaluate_js(
                "JSON.stringify({ready:document.readyState,title:document.title,"
                "appHidden:!!document.querySelector('#app')?.hidden,"
                "loginHidden:!!document.querySelector('#login-overlay')?.hidden,"
                "startupVisible:!!document.querySelector('#startup-screen') && "
                "!document.querySelector('#startup-screen').hidden,"
                "bodyText:(document.body?.innerText || '').slice(0,240)})"
            )
            _desktop_log.info("WebView page loaded: %s", state)
        except Exception:
            _desktop_log.exception("WebView loaded event fired, but DOM inspection failed")

    window_events = getattr(window, "events", None)
    if window_events is not None and getattr(window_events, "loaded", None) is not None:
        window_events.loaded += on_webview_loaded

    def on_window_closing() -> bool:
        if exit_requested.is_set():
            return True
        if tray is not None:
            try:
                window.hide()
                _desktop_log.info("Veyra window hidden to system tray")
                return False
            except Exception:
                _desktop_log.exception("could not hide Veyra to tray; closing instead")
        return True

    if window_events is not None and getattr(window_events, "closing", None) is not None:
        window_events.closing += on_window_closing
    gui_backend = "edgechromium" if os.name == "nt" else "qt"
    _desktop_log.info("Starting pywebview: backend=%s url=%s", gui_backend, url)
    webview.start(
        gui=gui_backend,
        icon=_brand_icon_path() if os.name != "nt" else None,
        debug=bool(args.debug_webview),
    )
    _desktop_log.info("pywebview event loop exited")

    if tray is not None:
        try:
            if hasattr(tray, "stop"):
                tray.stop()
            else:
                tray.hide()
        except Exception:
            pass
    if _server is not None:
        _server.should_exit = True
        _server_failed.wait()
    else:
        _shutdown_generator()

    # pythonnet/WebView2 can leave non-daemon native threads on Windows;
    # release the process after the gateway lifespan has completed.
    if os.name == "nt":
        os._exit(0)


def _shutdown_generator() -> None:
    """Best-effort: stop generator workers (kills their Chromium children)
    before the hard exit. Runs from the MAIN thread after the window closed —
    use the HTTP surface, not the gateway's event loop."""
    try:
        # same origin the window was served from (config host:port), not a
        # hardcoded 8788 — custom-port installs used to leak browsers on exit
        base = _last_gateway_origin or "http://127.0.0.1:8788"
        import urllib.request as _ur
        key = globals().get("_shutdown_admin_key", "")
        if not key:
            return
        req = _ur.Request(base + "/admin/dash/generator/shutdown",
                          data=b"{}", method="POST",
                          headers={"Authorization": "Bearer " + key,
                                   "Content-Type": "application/json"})
        with _gateway_urlopen(req, timeout=90, context=_last_gateway_context) as _:
            pass
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        import traceback
        try:
            sys.stderr.write("\n[FATAL] Desktop launcher terminated: "
                             f"{type(exc).__name__}: {exc}\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
            sys.stderr.flush()
        except Exception:
            pass
        raise SystemExit(1) from exc
