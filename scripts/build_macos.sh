#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Darwin ]] || { echo "Build on macOS" >&2; exit 1; }

name=AI-Quota-Widget
python -m PyInstaller --noconfirm --clean --windowed --onedir --target-arch universal2 \
  --name "$name" --osx-bundle-identifier com.github.siiiege.ai-quota-widget \
  --add-data 'ui:ui' --hidden-import webview.platforms.cocoa \
  --collect-data webview --collect-data certifi app.py
bundle="dist/$name.app"
# Check every native dependency, not just the launcher.
while IFS= read -r -d '' file; do
  if file -b "$file" | grep 'Mach-O' > /dev/null; then
    lipo "$file" -verify_arch arm64 x86_64 || { echo "Missing architecture in $file"; exit 1; }
  fi
done < <(find "$bundle" -type f -print0)
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
ditto -c -k --keepParent "$bundle" "dist/$name-macOS-universal.zip"
