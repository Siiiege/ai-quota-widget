#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Darwin ]] || { echo "Build on macOS" >&2; exit 1; }
arch="$(python -c 'import platform; print(platform.machine())')"
name=AI-Quota-Widget
python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name "$name" --osx-bundle-identifier com.github.siiiege.ai-quota-widget \
  --add-data 'ui:ui' --hidden-import webview.platforms.cocoa \
  --collect-data webview --collect-data certifi app.py
bundle="dist/$name.app"
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
ditto -c -k --keepParent "$bundle" "dist/$name-macOS-$arch.zip"
