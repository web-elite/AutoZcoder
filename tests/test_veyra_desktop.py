from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from zcode_gateway import desktop


@pytest.mark.skipif(__import__("os").name == "nt", reason="Linux desktop-entry behavior")
def test_linux_startup_entry_is_installed_and_removed(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ZCODE_GATEWAY_CONFIG", raising=False)
    monkeypatch.setattr(desktop.sys, "argv", [str(tmp_path / "Veyra App" / "gui_main.py")])
    monkeypatch.setattr(desktop.sys, "frozen", False, raising=False)

    assert desktop.set_startup_enabled(True)
    entry = desktop.startup_entry_path()
    assert entry.is_file()
    body = entry.read_text(encoding="utf-8")
    assert "Name=Veyra" in body
    assert "Comment=Veyra AI Gateway" in body
    assert "--background" in body
    assert "Veyra App" in body
    assert desktop.startup_enabled() is True
    assert json.loads(desktop.settings_path().read_text())["startup_enabled"] is True

    assert desktop.set_startup_enabled(False)
    assert not entry.exists()
    assert desktop.startup_enabled() is False
    assert json.loads(desktop.settings_path().read_text())["startup_enabled"] is False


@pytest.mark.skipif(__import__("os").name == "nt", reason="Linux startup preference behavior")
def test_first_run_enables_login_startup_but_saved_opt_out_is_respected(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(desktop.sys, "argv", [str(tmp_path / "veyra" / "gui_main.py")])
    monkeypatch.setattr(desktop.sys, "frozen", False, raising=False)

    assert desktop.initialize_startup() is True
    assert desktop.startup_enabled() is True
    assert desktop.set_startup_enabled(False)
    assert desktop.initialize_startup() is False
    assert desktop.startup_enabled() is False


def test_tray_image_is_a_square_rgba_asset():
    pytest.importorskip("PIL")
    image = desktop.tray_image()
    assert image.mode == "RGBA"
    assert image.size == (64, 64)


def test_add_account_schedules_an_initial_quota_refresh():
    from zcode_gateway.api_admin import add_account

    refreshed = []

    class Pool:
        async def all(self):
            return []

        async def find(self, account_id):
            return getattr(self, "account", None) if getattr(self, "account", None) and self.account.id == account_id else None

        async def upsert(self, account):
            self.account = account

        async def enable(self, account_id):
            return True

    class Tokens:
        async def check_account(self, account):
            refreshed.append(account.id)

    state = SimpleNamespace(pool=Pool(), tokens=Tokens())
    request = SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(app_state=state)))

    async def exercise():
        result = await add_account(request, {
            "id": "quota-on-add",
            "access_token": "fixture-access-token",
            "email": "quota-on-add@example.invalid",
        }, key="admin")
        await asyncio.sleep(0)
        return result

    result = asyncio.run(exercise())
    assert result["added"]["id"] == "quota-on-add"
    assert result["quota_refresh_scheduled"] is True
    assert refreshed == ["quota-on-add"]
    assert state._quota_refresh_tasks == set()


@pytest.mark.skipif(__import__("os").name == "nt", reason="POSIX data-directory migration")
def test_legacy_zcodegateway_user_data_is_preserved(tmp_path, monkeypatch):
    from zcode_gateway.paths import _per_user_dir

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    legacy = tmp_path / "data" / "ZcodeGateway"
    current = tmp_path / "data" / "Veyra"
    legacy.mkdir(parents=True)
    (legacy / "config.yaml").write_text("server: {}\\n", encoding="utf-8")
    (current / "logs").mkdir(parents=True)

    assert _per_user_dir() == legacy

    (current / "config.yaml").write_text("server: {}\\n", encoding="utf-8")
    assert _per_user_dir() == current



def test_windows_webview_profile_and_safe_gpu_defaults(monkeypatch, tmp_path):
    import gui_main

    monkeypatch.delenv("WEBVIEW2_USER_DATA_FOLDER", raising=False)
    monkeypatch.delenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", raising=False)
    profile = tmp_path / "Veyra" / "WebView2"

    gui_main._configure_webview2_environment(
        disable_gpu=True, is_windows=True, user_data_dir=profile,
    )

    assert profile.is_dir()
    assert __import__("os").environ["WEBVIEW2_USER_DATA_FOLDER"] == str(profile)
    assert "--disable-gpu" in __import__("os").environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]


def test_webview_gpu_opt_in_preserves_other_browser_arguments(monkeypatch, tmp_path):
    import gui_main

    monkeypatch.setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                       "--disable-gpu --disable-features=RendererCodeIntegrity")
    gui_main._configure_webview2_environment(
        disable_gpu=False, is_windows=True, user_data_dir=tmp_path / "profile",
    )

    args = __import__("os").environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]
    assert "--disable-gpu" not in args
    assert "--disable-features=RendererCodeIntegrity" in args


def test_webview_environment_is_unchanged_on_non_windows(monkeypatch, tmp_path):
    import gui_main

    monkeypatch.delenv("WEBVIEW2_USER_DATA_FOLDER", raising=False)
    monkeypatch.delenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", raising=False)
    gui_main._configure_webview2_environment(
        disable_gpu=True, is_windows=False, user_data_dir=tmp_path / "profile",
    )
    assert "WEBVIEW2_USER_DATA_FOLDER" not in __import__("os").environ
    assert "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS" not in __import__("os").environ


def test_dashboard_has_static_visible_startup_and_error_fallback():
    root = Path(__file__).resolve().parents[1]
    html = (root / "zcode_gateway/dashboard/index.html").read_text(encoding="utf-8")
    css = (root / "zcode_gateway/dashboard/assets/css/layout.css").read_text(encoding="utf-8")
    boot = (root / "zcode_gateway/dashboard/assets/js/boot.js").read_text(encoding="utf-8")
    api = (root / "zcode_gateway/dashboard/assets/js/core/api.js").read_text(encoding="utf-8")

    assert 'id="startup-screen"' in html
    assert 'id="startup-browser-link"' in html
    assert 'id="startup-browser-link" href="/dash" target="_blank" rel="noopener">' in html
    assert "window.__veyraStartup" in html
    assert ".startup-screen {" in css
    assert 'window.__veyraStartup?.ready()' in boot
    assert 'window.__veyraStartup?.fail(' in boot
    assert "controller.abort()" in api
    assert "8000" in api and "AbortController" in api
