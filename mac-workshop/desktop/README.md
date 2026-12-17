# TRELLIS Workshop for Apple silicon

This directory contains the local Tauri 2 desktop build of Workshop 3.22.2. The underlying Studio version is 3.22.0 with local Mac adaptations. The main user guide is in the parent directory.

## Build

Run `./build.sh` here. It uses the installed Rust nightly toolchain for this command only, the pinned Cargo dependencies, cargo-tauri, and the macOS command line tools. Override WORKSHOP_RUST_TOOLCHAIN for a compatible alternative. It runs the Rust tests, builds the release app for the current machine, then ad-hoc signs and verifies it.

The result is `src-tauri/target/release/bundle/macos/TRELLIS Workshop.app`. To install a newer build, wait until the current app has finished its tasks and quit. Preserve a copy of the previous release before replacing the bundle in Applications.

## Runtime

The app uses the existing runtime in `~/.local/share/trellis-workshop`. It expects studio/.venv/bin/python, studio/app.py, the local metal/trellis-server, ReQuad and UniRig installations and Blender in Applications. Keep the SD drive attached for the weights. This app bundle alone is specific to this installation.

* The bundled start screen connects to the private loopback service on port 17865. A process started by Workshop receives TRELLIS_DESKTOP=tauri and uses Blender for uncached collection thumbnails. Log output goes to macos/workshop.log.
* The main macOS WebKit window loads the local workspace. Desktop controls live in src-tauri/src/desktop.js. The Python service serves the other UI files. The Tauri window grants no native IPC permissions to page content.
* The native menu exposes Image to 3D (⌘N), import, ReQuad, animation, export and Finder actions. Downloads go to the macOS Downloads folder with a numbered suffix for duplicate names. Explicit external documentation links can open the system browser.
* Quitting checks active downloads and the queue, then uses the service's idle-only shutdown endpoint. Workshop leaves a compatible independently started service running when the app exits.

## Metal generation

The installed engine copy and its licenses are in the adjacent metal/ directory. The worker starts one loopback-only process per job, checks the listener PID, submits normalized reference images, and releases the engine when the final GLB has been validated. Server weights stay in the external models/trellis-studio directory. The UI reads /api/status under generation_methods.metal. The root ready flag still describes the upstream CUDA runtime.

The private Mac endpoint POST /api/mac/generate accepts multipart image, optional left, back and right images, name and a JSON options field. See studio/mac_metal.py for defaults. Job status, logs, cancellation and exports use the common Workshop job endpoints. The desktop form and styles live in studio/web/metal-generator.js and studio/web/metal-generator.css.

## Integration test

The optional integration-test build starts on port 17873. It requires TRELLIS_WORKSHOP_QA to name an absolute disposable test folder with a .isolated marker and the three synthetic source, remesh and animated fixtures in output/. Always start with fresh copies. It checks the 3D viewport, controls and downloads, then creates a new ReQuad copy and UniRig result in that test library. Results appear in desktop.log there. The integration-test feature is disabled for release bundles.

Use the .metal-test marker in a separate isolated directory with the generated test figure fixture to select the Metal smoke test. This test cancels a two-view job, restores its images, submits a real single-view Draft render and downloads its Blender package.
