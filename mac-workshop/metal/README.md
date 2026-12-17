# Workshop Metal surface extraction

The local Apple Silicon server is built from pwilkin/trellis.cpp v0.9.1 with the matching ggml submodule and libwebp 1.5.0. Keep workshop-exterior.patch alongside the binary. The original MIT, ggml and WebP notices are in this directory.

## Rebuilding

From a clean source checkout with its submodules, run the following. An existing WebP checkout can be supplied with `-DFETCHCONTENT_SOURCE_DIR_LIBWEBP=/absolute/path/to/libwebp`.

    patch -p1 < "$HOME/.local/share/trellis-workshop/metal/workshop-exterior.patch"
    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON -DGGML_OPENMP=OFF
    cmake --build build --parallel 4 --target trellis-server post-replay
    codesign --verify build/trellis-server

The installed server is the executable in this directory. The Tauri window uses the local Python backend. No changes to the launcher or model weights are required.

## Operation

The stock textured path extracts both sides of an unsigned distance band. The worker sets `TRELLIS_WORKSHOP_EXTERIOR=1` and `TRELLIS_QEM_PRESERVE_TOPOLOGY=1` for textured jobs with inner-wall removal enabled. The patch identifies enclosed air on a sparse grid, seals pinhole leaks around pockets, resolves ambiguous grid corners and keeps the original distance samples facing the exterior. It runs before simplification, UV mapping and texture baking. Geometry-only jobs skip this path. Unset both variables for the original textured path.

For small intentional cavities or very thin surfaces use the opt-out. The extraction cannot infer which enclosed spaces are intentional. The job log records the number of updated corners. The Python fallback is restricted to high-confidence trellis.cpp Metal double walls and accepts only a closed exterior with the same bounds and limited patch area. It preserves the input GLB on a fallback job. ReQuad runs a separate local check on the output of a closed input before the material transfer.

To check against the same decoded geometry, use the upstream TRELLIS_DUMP_POST capture and compare two post-replay runs, one with both variables set. Check the visor or another solid region in cross-section, boundary and non-manifold edges, intersections, UVs, winding and preserved through-holes. Count coincident points across split GLB UV indices as one vertex for geometric audits. The Blender companion stores UVs on face corners.
