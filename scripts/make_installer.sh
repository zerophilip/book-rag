#!/usr/bin/env bash
# 製作安裝包（§13.1 / TASKS 6.4）
#
#   macOS   → BookRAG_x.y.z.dmg
#   Windows → 叫 Inno Setup 編 installer/bookrag.iss（要喺 Windows 上面跑）
#
# ⚠️ PyInstaller 唔可以交叉編譯 → 一定要各自平台 build（用 GitHub Actions matrix）。
#
# 用法：
#   ./scripts/make_installer.sh            # 先跑 scripts/build_app.py，再出安裝包

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
VERSION="$("$PYTHON_BIN" -c "import re,pathlib;print(re.search(r'version = \"([^\"]+)\"', pathlib.Path('pyproject.toml').read_text()).group(1))")"
APP="BookRAG"
DIST="$ROOT/dist"
OS="$(uname -s)"

echo "▶ 製作安裝包 $APP ${VERSION}（${OS}）"

if [ ! -d "$DIST/$APP" ] && [ ! -d "$DIST/$APP.app" ]; then
  echo "▶ 未打包，先跑 build_app.py …"
  python3 scripts/build_app.py --clean
fi

case "$OS" in
  Darwin)
    APP_BUNDLE="$DIST/$APP.app"
    if [ ! -d "$APP_BUNDLE" ]; then
      echo "⚠️ 冇 .app bundle（PyInstaller 冇加 --windowed）。改用 dist/$APP 整個資料夾做 dmg。"
      APP_BUNDLE="$DIST/$APP"
    fi

    OUT="$DIST/${APP}_${VERSION}.dmg"
    rm -f "$OUT"

    # 用 create-dmg（brew install create-dmg）優先；冇就用 hdiutil
    if command -v create-dmg >/dev/null 2>&1; then
      create-dmg \
        --volname "$APP" \
        --window-size 640 400 \
        --icon-size 110 \
        --app-drop-link 480 190 \
        "$OUT" "$APP_BUNDLE" || true
    fi

    if [ ! -f "$OUT" ]; then
      echo "▶ 用 hdiutil 整 dmg …"
      STAGE="$(mktemp -d)"
      cp -R "$APP_BUNDLE" "$STAGE/"
      ln -s /Applications "$STAGE/Applications"
      hdiutil create -volname "$APP" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
      rm -rf "$STAGE"
    fi

    echo "✅ 出咗：$OUT"
    echo
    echo "▶ 簽名 + 公證（只有買咗 Apple Developer 帳號先做 —— 陷阱 20）"
    cat <<'EOS'
    # 1. 簽名（要 Developer ID Application 憑證）
    codesign --deep --force --options runtime --timestamp \
      --sign "Developer ID Application: <你嘅名> (TEAMID)" "dist/BookRAG.app"

    # 2. 打包成 dmg 之後再簽 dmg
    codesign --force --timestamp --sign "Developer ID Application: <你嘅名字> (TEAMID)" \
      "dist/BookRAG_x.y.z.dmg"

    # 3. 公證
    xcrun notarytool submit "dist/BookRAG_x.y.z.dmg" \
      --apple-id "<Apple ID>" --team-id "<TEAMID>" --password "<app 專用密碼>" --wait

    # 4. 裝訂
    xcrun stapler staple "dist/BookRAG_x.y.z.dmg"
EOS
    echo
    echo "▶ 未簽名嘅替代方案（TASKS 6.6）："
    echo "   用 USB / scp / cp 複製整個 dist/BookRAG.app 去另一部機，"
    echo "   雙擊即開、完全冇 Gatekeeper 警告（因為檔案冇 quarantine 屬性）。"
    echo "   ⚠️ 由瀏覽器下載就會帶 quarantine 屬性 → 一定會被攔。"
    echo "   ⚠️ 本機 build 出嘅係 arm64（Apple Silicon）。Intel Mac 要喺 Intel 機上面 build。"
    ;;

  MINGW*|MSYS*|CYGWIN*)
    echo "▶ Windows：叫 Inno Setup 編 installer/bookrag.iss …"
    ISCC="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
    if [ ! -f "$ISCC" ]; then
      echo "✗ 搵唔到 Inno Setup。請安裝：https://jrsoftware.org/isdl.php" >&2
      exit 1
    fi
    "$ISCC" "/DMyAppVersion=$VERSION" "installer/bookrag.iss"
    echo "✅ 出咗：$DIST/${APP}_${VERSION}_setup.exe"
    ;;

  *)
    echo "✗ 唔支援嘅平台：${OS}（PyInstaller 唔可以交叉編譯）" >&2
    exit 1
    ;;
esac
