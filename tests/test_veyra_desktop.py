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
