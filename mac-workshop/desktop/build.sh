#!/bin/bash
# Rebuild the local app bundle, leaving the installed app and its runtime alone.
set -euo pipefail
cd "$(dirname "$0")/src-tauri"
export RUSTUP_TOOLCHAIN="${WORKSHOP_RUST_TOOLCHAIN:-nightly}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-6}"
cargo test --release --locked
cargo tauri build --ci --no-sign --bundles app -- --locked
app="target/release/bundle/macos/TRELLIS Workshop.app"
test -x "$app/Contents/MacOS/Workshop"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")" = Workshop
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
printf 'Built %s/%s\n' "$PWD" "$app"
