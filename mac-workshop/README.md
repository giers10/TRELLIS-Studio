# TRELLIS Workshop for Apple silicon

This branch preserves the Mac edition of Workshop, based on [TRELLIS Studio 3.22.0](https://github.com/yoslo59/TRELLIS-Studio/tree/50d091ebeceb7a6e5cf81f0be294078ec324f514). It combines a Tauri 2 window, TRELLIS.2 on Metal, editable ReQuad topology, four-view texture projection and UniRig CPU rigging. See the [user guide](USER-GUIDE.md) for the controls and the [desktop notes](desktop/README.md) for how the app starts the local backend.

## What is in this branch

The Studio Python and web sources live at repository root. This directory contains the desktop project, [Metal source patch and regression test](metal/), CPU inference adapters, verified dependency setup and the optional [Codex skill and CLI](trellis-workshop/SKILL.md). The installed layout places those components next to a `studio/` directory. The runtime can refer to an existing external model drive through one `models` symlink. The app bundle requires that runtime and Blender.

This is a source distribution. Generated assets, model weights, user libraries, virtual environments, compiled engines and build caches stay outside Git. Start with a new runtime directory. The script refuses to replace an existing installation. Keep your collection and settings backed up before updating.

## Prerequisites and model files

Use native arm64 macOS, Xcode Command Line Tools, Git, curl, CMake, Ninja, Node.js with npm, Python 3.11, uv, Rust with the nightly toolchain, cargo-tauri 2 and Blender 5.2 LTS in Applications. The tested host used Blender 5.2.2. Source setup, dependency installation and builds require network access. The model pipeline then runs locally.

Prepare an external directory containing these two folders. Review the model terms, including [DINOv3](../licenses/DINOv3-LICENSE.md), before obtaining weights.

- `trellis-studio/` holds the [TRELLIS.2 GGUF files](https://huggingface.co/ilintar/trellis2-gguf). For 512 textured output include ss_flow, ss_dec, dinov3, shape_flow_512, shape_dec, tex_flow_512 and tex_dec, each with a .gguf extension. Add shape_flow_1024 and tex_flow_1024 for higher resolutions and birefnet for optional background removal.
- `unirig/` holds [skeleton.safetensors and skin.safetensors](https://huggingface.co/apozz/UniRig-safetensors/tree/d0ba4ef9784eee71dd88b47d207f0c2c8f9dd623). Setup checks both against [weights.json](unirig-mac/weights.json).

## Prepare the runtime

Run from the root of a clean checkout of this branch. Set MODELS to the existing parent of both folders. The launcher and CLI look for the runtime at the path shown below. Use a different `--runtime` for detached setup tests.

```sh
export MODELS="/path/to/model-directory"
export RUNTIME="$HOME/.local/share/trellis-workshop"
export TRELLIS_BLENDER="/Applications/Blender.app/Contents/MacOS/Blender"
python3.11 mac-workshop/prepare.py --models "$MODELS" --runtime "$RUNTIME"
(
  cd "$RUNTIME/studio"
  python3.11 installer/setup.py --workshop-only --uv "$(command -v uv)"
  python3.11 installer/setup.py --workshop-only --verify-only
)
(
  cd "$RUNTIME/unirig-mac"
  uv venv --python 3.11 .venv
  uv pip install --python .venv/bin/python -r requirements-mac.lock
  .venv/bin/python -B -c 'from unirig import direct'
)
```

For the optional motion library run `python3.11 installer/setup.py --animations-only` from the runtime's studio directory. To reuse downloaded archives, pass `--requad-archive` and `--unirig-archive` to prepare.py. Both must match the pinned hashes. The setup downloads the [ReQuad 0.11.3 macOS arm64 extension](https://github.com/mlstr0m/requad/releases/tag/v0.11.3) and selected modules from [ComfyUI-UniRig](https://github.com/PozzettiAndrea/ComfyUI-UniRig/tree/69ee59dc459d2da7cb0291930c1f944886c31d7c). ReQuad runs in a separate Blender process. Its GPL and third-party notices accompany the installed extension. The [CPU changes](../installer/unirig-mac.patch) apply to the separately installed inference code under [GPL-3.0](../licenses/ComfyUI-UniRig-GPL-3.0.txt). See also the [UniRig license](../licenses/UniRig-MIT.txt) and [upstream notices](../THIRD_PARTY_NOTICES.md).

## Build Metal and the desktop app

Use a fresh build directory. The server source and its ggml submodule are pinned by commit. CMake fetches libwebp 1.5.0. If you have those sources locally, add `-DFETCHCONTENT_SOURCE_DIR_LIBWEBP=/absolute/path/to/libwebp`.

```sh
BUILD="$(mktemp -d)"
git clone https://github.com/pwilkin/trellis.cpp.git "$BUILD/engine"
git -C "$BUILD/engine" checkout --detach 6b9d57fb556641497e5b1e09a4b6b021e9c551c5
git -C "$BUILD/engine" submodule update --init --recursive
git -C "$BUILD/engine" apply "$RUNTIME/metal/workshop-exterior.patch"
cmake -S "$BUILD/engine" -B "$BUILD/bin" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF -DGGML_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON -DGGML_OPENMP=OFF
cmake --build "$BUILD/bin" --parallel 4 --target trellis-server post-replay
codesign --verify "$BUILD/bin/trellis-server"
install -m 755 "$BUILD/bin/trellis-server" "$RUNTIME/metal/trellis-server"
"$RUNTIME/studio/.venv/bin/python" -B "$RUNTIME/metal/test_exterior.py" "$BUILD/bin/post-replay"
"$RUNTIME/desktop/build.sh"
```

The build script runs the Rust tests and ad-hoc signs the resulting app. Copy `desktop/src-tauri/target/release/bundle/macos/TRELLIS Workshop.app` from the runtime into Applications. Apple notarization and a redistributable installer are outside this source build. The app owns the local service it starts on 127.0.0.1 port 17865. View the log at `macos/workshop.log` in the runtime.

## Verify the workflow

Use the helper directly from the source checkout or install the entire `mac-workshop/trellis-workshop` directory as a Codex skill.

```sh
tw="$PWD/mac-workshop/trellis-workshop/scripts/workshop"
"$tw" doctor
"$tw" make --front front.png --left left.png --back back.png --right right.png \
  --mode rigged --quality draft --name Character --out character-run
"$tw" review character-run/model --out character-review
```

Use a new output directory each time. Check the rig, silhouette, UVs and joints in Blender. The surface cleanup setting is on by default for solid objects. For intentional linings, use `--keep-shells`. See [the geometry notes](metal/README.md) for limits and the original engine behavior. This branch is tested for the Mac runtime. Follow the upstream project for Windows, Linux and Server builds.
