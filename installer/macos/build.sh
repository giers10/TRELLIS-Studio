#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
checkout="$(cd ../.. && pwd -P)"
source_icon="../windows/trellis-studio.ico"
if [[ ! -x "$checkout/.venv/bin/python" || ! -f "$checkout/app.py" ]]; then
    echo "Install Workshop before building the launcher. See INSTALLATION.md." >&2
    exit 1
fi
version="$(cd "$checkout" && .venv/bin/python -B -c 'from studio_version import VERSION; print(VERSION)')"
test -r "$source_icon"
plutil -lint Info.plist
work="$(mktemp -d "$PWD/.build.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
export TMPDIR="$work"
export CLANG_MODULE_CACHE_PATH="$work/clang-cache"
app="$work/TRELLIS Workshop.app"
icons="$work/Trellis.iconset"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$icons"
cp Info.plist "$app/Contents/"
plutil -insert CFBundleShortVersionString -string "$version" "$app/Contents/Info.plist"
plutil -insert WorkshopCheckout -string "$checkout" "$app/Contents/Info.plist"
xcrun swiftc -parse-as-library -swift-version 5 -target arm64-apple-macosx13.0 -O -module-cache-path "$work/swift-cache" \
    -framework AppKit Workshop.swift -o "$app/Contents/MacOS/Workshop"
sips -s format png "$source_icon" --out "$work/icon.png" >/dev/null
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$work/icon.png" --out "$icons/icon_${size}x${size}.png" >/dev/null
    sips -z "$((size*2))" "$((size*2))" "$work/icon.png" --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$app/Contents/Resources/Trellis.icns"
codesign --force --sign - --timestamp=none "$app"
codesign --verify --deep --strict --verbose=2 "$app"
if [[ -e "TRELLIS Workshop.app" ]]; then
    mv "TRELLIS Workshop.app" "TRELLIS Workshop-$(date +%Y%m%d-%H%M%S).app"
fi
mv "$app" "TRELLIS Workshop.app"
