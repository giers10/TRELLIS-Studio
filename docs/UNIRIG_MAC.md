# Optional UniRig CPU rigging on Apple silicon

Use this source install to rig local GLB models in an existing Studio Workshop.
The worker uses CPU PyTorch for both skeleton and skin prediction. It uses
Blender for geometry, binding and export. Image-to-3D generation and the
Windows and Linux CUDA installers are outside this setup.

## Set up the runtime

Use native arm64 Python 3.11, Git, curl, uv with relocatable environment
support and a local Blender installation. The tested versions were Python
3.11.12, uv 0.11.7 and Blender 5.2.2. The two checkpoints need 2.90 GB.
Allow additional space for the Python environment, cached wheels and job files.

Run these commands from the Studio source directory. Use the same environment
when starting Studio. Set `TRELLIS_BLENDER` to an absolute executable path if
Blender is absent from PATH and Studio's runtime configuration.

```sh
export TRELLIS_BLENDER="/Applications/Blender.app/Contents/MacOS/Blender"
python3.11 installer/install_unirig_mac.py --download-weights
python3.11 installer/install_unirig_mac.py --check
```

By default the runtime lives under
`~/Library/Application Support/TRELLIS Studio/UniRig` with checkpoints in
its `weights` subdirectory. Override `TRELLIS_UNIRIG_HOME` and
`TRELLIS_UNIRIG_WEIGHTS` with absolute paths outside this source tree to
keep the runtime and checkpoints on different volumes. Set overrides before
setup. Mount external storage before starting the installer or rigging jobs.
To reuse existing files, place both pinned checkpoints in the weights directory
and omit `--download-weights`. Setup rejects incomplete or mismatched files.
It leaves existing files in place.

The installer verifies the source archive, copies only inference modules,
applies a CPU patch and installs pinned binary wheels into a separate
environment. The directory name includes a digest of the source revision,
patch and requirements. Run setup again after those inputs change. The
`--check` option rehashes the models and imports the inference package.
Studio polls availability using only the installation marker, local files
and weight sizes. Polling does not load PyTorch or read checkpoint contents.

For offline setup, supply the existing checkpoints, cache uv's Python 3.11
and wheels first, and provide the [pinned source tarball](https://codeload.github.com/PozzettiAndrea/ComfyUI-UniRig/tar.gz/69ee59dc459d2da7cb0291930c1f944886c31d7c).

```sh
python3.11 installer/install_unirig_mac.py --offline --source-archive /path/to/source.tar.gz
```

## Rig and verify a model

Open an unrigged GLB in Workshop and use its existing rigging controls.
A humanoid can use the normal orientation, height and landmark setup.
For a creature, review the predicted skeleton before confirming skinning.
The subprocess uses the local OPT configuration and both safetensors
checkpoints in offline mode. It preserves the original mesh for export.
If most of the surface looks double-walled, it attempts to reconstruct the
outer shell for skin inference only. Inspect the result in Blender, especially
hands, held props and thin surfaces.

For a lightweight check, run `python3.11 -S -B tests/unirig_mac.py`.
For a full offline test with your own unrigged fixtures, run these commands
using the Studio Python environment with NumPy and Pillow. Each command
works in a temporary job directory.

```sh
python tests/unirig_mac_inference.py /path/to/standing-human.glb
python tests/unirig_mac_inference.py /path/to/standing-animal.glb --creature
```

## Source and notices

The optional subprocess uses selected modules from
[PozzettiAndrea/ComfyUI-UniRig](https://github.com/PozzettiAndrea/ComfyUI-UniRig/tree/69ee59dc459d2da7cb0291930c1f944886c31d7c/nodes/unirig),
based on [VAST-AI-Research/UniRig](https://github.com/VAST-AI-Research/UniRig).
The [CPU patch](../installer/unirig-mac.patch) replaces the ComfyUI loader,
attention dispatch, sampling, sparse convolutions and segment reductions for
CPU inference. See the [GPLv3 text](../licenses/ComfyUI-UniRig-GPL-3.0.txt)
and [UniRig MIT notice](../licenses/UniRig-MIT.txt). The external package
keeps both files. The Studio API and Blender processes never import the
patched inference package.

The [apozz safetensors conversion](https://huggingface.co/apozz/UniRig-safetensors/tree/d0ba4ef9784eee71dd88b47d207f0c2c8f9dd623)
has its [own license file](https://huggingface.co/apozz/UniRig-safetensors/blob/d0ba4ef9784eee71dd88b47d207f0c2c8f9dd623/LICENSE).
Both files are verified against the sizes and SHA-256 values in
[mac_unirig.py](../mac_unirig.py). Model files and the external runtime
are excluded from the Studio source tree.
