#!/usr/bin/env bash
# Build the Veyra Linux desktop application (Qt WebView + native Qt tray).
# The separate linux.sh build remains the small headless VPS gateway.
set -euo pipefail

SCRIPT_PATH="$(realpath -- "${BASH_SOURCE[0]}")"
ROOT="$(cd -- "$(dirname -- "$SCRIPT_PATH")/../.." && pwd -P)"
cd "$ROOT"

[[ "$(uname -s)" == "Linux" ]] || { echo "linux-desktop.sh must run on Linux" >&2; exit 1; }

if [[ "${1:-}" == "--clean" ]]; then
    rm -rf .local/build .local/build-veyra-linux .local/dist .venv .venv-desktop
    ./scripts/build/linux.sh --clean
else
    ./scripts/build/linux.sh
fi

DESKTOP_PY=".venv-desktop/bin/python"
if [[ ! -x "$DESKTOP_PY" ]]; then
    python3 -m venv .venv-desktop
    "$DESKTOP_PY" -m pip install --upgrade pip
fi
"$DESKTOP_PY" -m pip install -r requirements/desktop-linux.txt pyinstaller

"$DESKTOP_PY" - <<'PY'
import PyQt6.QtCore
import PyQt6.QtWebEngineWidgets
import PIL
import pystray
import webview
print("Veyra desktop dependencies are ready")
PY

GEN_STAGE="$(mktemp -d -t veyra-generator-XXXXXX)"
MAIL_STAGE="$(mktemp -d -t veyra-mail-XXXXXX)"
trap 'rm -rf "$GEN_STAGE" "$MAIL_STAGE"' EXIT
cp generator/*.py "$GEN_STAGE/"
for file in README.md requirements.txt; do
    [[ -f "generator/$file" ]] && cp "generator/$file" "$GEN_STAGE/"
done
".venv/bin/python" scripts/packaging/stage_mail_worker.py mail-worker "$MAIL_STAGE"

MINT_BIN="$ROOT/tools/captcha-mint/captcha-mint"
[[ -x "$MINT_BIN" ]] || { echo "Missing native captcha-mint sidecar; linux.sh should have built it." >&2; exit 1; }

VPN_ARGS=()
case "$(uname -m)" in
    x86_64|amd64)
        VPN_ARGS+=(
            --add-binary "$ROOT/vendor/psiphon/psiphon-tunnel-core-linux-amd64:psiphon"
            --add-data "$ROOT/vendor/psiphon/psiphon.json:psiphon"
            --add-data "$ROOT/vendor/psiphon/server-list.dat:psiphon"
            --add-data "$ROOT/vendor/psiphon/LICENSE:psiphon"
        )
        WIREPROXY="wireproxy-linux-amd64" ;;
    aarch64|arm64)
        WIREPROXY="wireproxy-linux-arm64" ;;
    *)
        echo "Unsupported desktop architecture: $(uname -m)" >&2
        exit 1 ;;
esac
VPN_ARGS+=(
    --add-binary "$ROOT/vendor/surfshark/$WIREPROXY:surfshark"
    --add-data "$ROOT/vendor/surfshark/LICENSE:surfshark"
)

"$DESKTOP_PY" -m PyInstaller \
    --noconfirm --clean --onefile --windowed \
    --name Veyra \
    --collect-submodules uvicorn \
    --collect-submodules webview \
    --collect-submodules pystray \
    --collect-submodules PIL \
    --collect-all PyQt6.QtWebEngineCore \
    --collect-all PyQt6.QtWebEngineWidgets \
    --collect-all PyQt6.QtWebChannel \
    --hidden-import PyQt6.QtCore \
    --hidden-import PyQt6.QtGui \
    --hidden-import PyQt6.QtWidgets \
    --hidden-import PyQt6.QtWebEngineCore \
    --hidden-import PyQt6.QtWebEngineWidgets \
    --hidden-import PyQt6.QtWebChannel \
    --hidden-import gi \
    --hidden-import requests --hidden-import urllib3 \
    --hidden-import urllib3.contrib.socks --hidden-import socks \
    --hidden-import socksio --hidden-import socksio._async_socks5 --hidden-import certifi \
    --hidden-import httpcore --hidden-import h11 --hidden-import yaml \
    --hidden-import fastapi.staticfiles \
    --hidden-import zcode_gateway.generator \
    --hidden-import zcode_gateway.accounts_dir_bridge \
    --add-data "$ROOT/config.example.yaml:." \
    --add-data "$ROOT/assets:assets" \
    --add-data "$ROOT/zcode_gateway/dashboard:zcode_gateway/dashboard" \
    --add-data "$MAIL_STAGE:mail-worker" \
    --add-data "$GEN_STAGE:generator" \
    --add-binary "$MINT_BIN:captcha-mint" \
    "${VPN_ARGS[@]}" \
    --paths "$ROOT" \
    --workpath .local/build-veyra-linux \
    --distpath .local/dist \
    --specpath .local/build-veyra-linux/specs \
    "$ROOT/gui_main.py"

[[ -x .local/dist/Veyra ]] || { echo "Veyra desktop executable was not produced" >&2; exit 1; }
echo
echo "  desktop app : .local/dist/Veyra"
echo "  headless API: .local/dist/ZcodeGateway"
echo "  first launch installs a per-user autostart entry; turn it off in the tray menu."
