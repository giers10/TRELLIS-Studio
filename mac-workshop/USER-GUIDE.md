# TRELLIS Workshop on Apple Silicon

Connect the **SD** drive and open **TRELLIS Workshop** in Applications. Workshop 3.22.2 generates models on your Mac using Apple Metal. You can go from a reference image to an editable, rigged Blender model in one window.

## Ask Codex to make a model

With **SD** connected, start a Codex chat on this Mac and describe the subject. For example, try this request.

> $trellis-workshop Make a small orange courier robot with a navy visor and a backpack. Create matching front, left, back and right views, aim for 5,000 quads, rig it and give me a preview, a Blender file and a GLB.

Codex can start Workshop in the background. You can leave the desktop app closed. Codex generates new reference artwork online. To keep the image inputs local, attach your existing views and ask Codex to use those directly. The front image is required when you supply separate pictures. Additional angles help define the sides and back.

Workshop generates the mesh and textures on this Mac, then runs ReQuad and UniRig for rigged requests. Codex can inspect the export and test several joints in background Blender. Check the joint placement before animating. Request a static object to skip remeshing and rigging, or ask Codex to render or export a saved version by name.

## Generate a model

1. Press **⌘N**, choose **File → Image to 3D…** or click **Image to 3D**.
2. Drop a PNG, JPEG or WebP into the main image area, click to choose a file or paste an image with **⌘V**. Use the front view as the main reference. You can add left, back and right views of the same subject. For characters, leave clear space between the limbs and torso to help with rigging.
3. Name the model and choose a preset. Start with **Standard** for a first pass. Leave **Remove duplicate inner walls** on for solid objects and characters. During textured generation, Workshop keeps the exterior before simplification and UV baking. Turn it off for a deliberate inner lining or if a very small opening disappears. Geometry-only generation skips the textured surface extraction.
4. Choose how far Workshop should take the model.
   - **Generate only.** Leave **Run ReQuad and UniRig** unchecked (the default) and click **Generate model**. Workshop adds the result to your collection and opens it for inspection.
   - **Generate and rig automatically.** Check **Run ReQuad and UniRig**. Choose a target quad count (default **5,000**). Click **Generate & rig**. Workshop saves the generated original, the ReQuad copy and the rigged copy in your collection, then opens the rigged model. Press **⌘3** and preview a motion to check how the mesh deforms at the joints.
5. To try a variation, select the generated original and choose **Use as starting point**. Workshop restores the input images and generation settings.

Use the job’s cancel control to stop a run. If you cancel or a stage fails, Workshop skips the remaining stages and keeps every completed version in your collection.

| Preset | Resolution | Steps | Target faces |
|---|---:|---:|---:|
| Draft | 512 | 6 | 50,000 |
| Standard (default) | 512 | 12 | 150,000 |
| High | 1024 | 12 | 300,000 |

Use the advanced controls to adjust resolution, steps, seed, target faces, background removal, UV mapping, texture atlas size and normal maps. Leave **PBR textures** enabled for a textured model or turn them off to inspect the shape alone.

**Already have a 3D model?** Press **⌘O** to import it into your collection.

## Improve topology and rig the model manually

1. Select the unrigged model and press **⌘2** to open **ReQuad**. Start with **5,000** target quads and raise the count for finer limbs, faces or thin objects. ReQuad makes a separate copy. Its actual count varies with the geometry. Leave **Remove duplicate inner walls** on to check an older Metal original for joined inner and outer walls before remeshing. For other models, the wall check only handles two nearly identical closed surfaces with opposite winding. Turn it off to keep an intentional lining.
2. Select the ReQuad copy and toggle **Wireframe** to see its native edges without the GLB diagonals. Inspect seams, thin parts, fingers and the overall silhouette. Model details include the quad count, vertex valence and boundary and non-manifold edge counts. Check **Materials** in the model details to see how Workshop transferred the textures. With cleanup enabled and a closed source, Workshop checks for small gaps and overlaps after ReQuad. It keeps repairs only if they pass local shape and topology checks. **Check mesh for defects** means the repair could not pass these checks. Inspect the result, try a higher quad target or repair the source in Blender. An intentionally open surface can have boundary edges.
3. On the chosen copy, press **⌘3** for **Animate** and choose **Auto-rig with UniRig**. A new copy appears with predicted bones and skin weights. This preserves orientation and scale. For a frontal humanoid in an A-pose or T-pose, **Guided rig setup** lets you place markers. For an animal the creature setup also lets you review the skeleton first.
4. Inspect elbows, knees, hands, props and clothing in motion. Use **Edit rig** if available. Compatibility with the humanoid clips depends on the hierarchy and proportions.
5. For editable quads use the **Blender** download on the ReQuad copy or its rigged result. Press **⇧⌘D** to open Downloads, extract the ZIP and open `model.blend`. Adding library motions in Workshop keeps the Blender companion's quad topology. A GLB round trip loses the editable quads because the GLB stores triangles.

The **target faces** setting controls mesh density during generation. **ReQuad** has its own target for editable quads. For a very dense source, use **Reduce Mesh** before ReQuad to lower the triangle count.

## Desktop shortcuts

| Action | Shortcut |
|---|---|
| Image to 3D | ⌘N |
| Import Model | ⌘O |
| Collection | ⌘1 |
| ReQuad | ⌘2 |
| Animate | ⌘3 |
| Frame Model | ⇧⌘F |
| Toggle Wireframe | ⇧⌘W |
| Export Model | ⇧⌘E |
| Show Downloads | ⇧⌘D |

Use **File → Show Model Files** to reveal the collection's job folders in Finder. Keep each folder intact so Workshop can reopen the model and its companion files. Close the main window or press **⌘Q** to quit once jobs and downloads finish.

## What to check after rigging

For an existing double-walled rig, start from its unrigged Metal original, run ReQuad with cleanup on and rig the new copy. Workshop leaves earlier versions intact. UniRig can also fill a temporary copy for estimating skin weights. This safeguard alone leaves the exported geometry unchanged. The weighting check is recorded in `rig-work/surface.json`.

Props that touch the body can be fused to it in a generated mesh. Check them during large movements. For best results generate a character with open space around the arms and add rigid props separately.

## Project details from your reference views

In **Image to 3D**, supply front, left, back and right images of the same subject in the same pose. Use transparent cutouts and a level camera. With **Generate PBR textures** enabled, **Project reference details** turns on automatically when you provide all four images. You can also enable it for fewer views. Leave it off when you want the model’s generated colors unchanged.

Workshop aligns the cutouts with the mesh and projects visible color details such as eyes, symbols or clothing patterns. With **Generate & rig**, the original generation stays unchanged. Workshop projects onto the new UV layout after the ReQuad material bake, then UniRig binds the textured copy. With **Generate model**, projection uses the generated mesh directly. For an older Metal generation with saved images, select its original, open **ReQuad** and enable **Project reference details**.

When multiple views match, **Seam blending** runs automatically. Workshop balances local lighting, blends broad colors across a wider area and keeps fine details from the clearest angle. The front camera gets 1.33 times the weight of an equally clear side camera in overlapping regions. Visibility and viewing angle still determine which views contribute. A single view keeps its original projection behavior.

Check **Reference details** in the model information to see which views were used. A mismatched silhouette, busy background or unsupported material can cause Workshop to skip a view. Check markings near edges and overlapping limbs. The projection changes only the base color. It cannot create missing geometry or make painted lights emissive. Use a base color atlas up to 4096 pixels. ReQuad projection requires a successful material bake.

## How Workshop transfers materials

Both **Run ReQuad and UniRig** and **Create quad copy** transfer materials automatically. ReQuad creates new UVs and Blender bakes the original base color, roughness and metallic maps onto them. UniRig receives the textured mesh. The GLB and the Blender file carry the maps. This step uses the CPU locally and requires no AI, Codex session or network connection.

In the model details, **Rebaked from original** means the new texture maps are in use. **Projected UVs** means the model kept its original maps with adjusted UVs. Projection is used for transparency, multiple materials, normal maps and other layouts beyond the standard opaque two-map PBR export. If the bake fails, Workshop keeps the projected version and flags it for review. Check seams and thin or overlapping surfaces in either case.

Existing models stay unchanged. To update an older result in Workshop, select its original unrigged generation and create a fresh ReQuad copy, then rig that copy. To recover painted details absent from the generated texture, enable **Project reference details** as described above.

## ReQuad

Workshop runs the [ReQuad 0.11.3 Apple silicon release](https://github.com/mlstr0m/requad/releases/tag/v0.11.3) in a private Blender process with the Organic preset. It uses the extension and bundled QuadWild bi-MDF binaries in the adjacent requad/ directory. The downloaded ZIP SHA-256 is e5002ff8ad69649a792386c91aab43d2ecf36224b9955896cd645f30d55dc4c7. The Workshop worker registers the extension only during the job. Keep the ReQuad Blender source alongside the GLB in each job folder. The rigging and animation workers use it to reconstruct editable quadrilateral faces and validate weight transfer.

## Local installation

The Tauri app in Applications uses macOS WebKit for its window. It manages a local service on `127.0.0.1:17865` and uses the existing installation in `~/.local/share/trellis-workshop/`. Keep that directory in place. Blender prepares generated models and renders collection thumbnails in the background.

Workshop runs the TRELLIS.2 Metal engine in `~/.local/share/trellis-workshop/metal/` and loads its weights from `models/trellis-studio/`. Workshop starts the engine for each generation job and manages shutdown and cancellation. The local generation endpoint is `POST /api/mac/generate`.

The local changes build on [yoslo59/TRELLIS-Studio 3.22.0](https://github.com/yoslo59/TRELLIS-Studio/tree/50d091ebeceb7a6e5cf81f0be294078ec324f514). Workshop uses FastAPI, Three.js, PyMeshLab and the upstream import, preparation, rigging and animation workers. The upstream installer manages both Python environments in `studio/`. The Tauri source lives in `desktop/`. Before updating, back up your collection in `studio/outputs/`, any files in `studio/trash/`, settings in `studio/config/`, exports and local changes.

UniRig inference runs in `unirig-mac/`. Its adapted [ComfyUI-UniRig inference modules](https://github.com/PozzettiAndrea/ComfyUI-UniRig/tree/69ee59dc459d2da7cb0291930c1f944886c31d7c/nodes/unirig) use PyTorch CPU kernels for sparse convolution and attention. Blender runs in separate background processes. The skin model predicts weights on a simplified surface and transfers them to the textured original. The installation includes local license notices, pinned Python packages in `requirements-mac.lock` and model sources and checksums in `weights.json`. Both [UniRig checkpoints](https://huggingface.co/apozz/UniRig-safetensors) live in `models/unirig/`. Keep the SSD mounted at that location. Inference is offline.

## Troubleshooting

- For startup errors choose **Help → Show Workshop Log in Finder** or check `macos/workshop.log`.
- For a failed job choose **File → Show Model Files** and inspect `generation.log` and `status.json` in the job folder.
- If generation or rigging is unavailable, check that the external model drive is mounted and Blender is in Applications.
- To check Apple Metal readiness, look for `generation_methods.metal.ready` in the local `/api/status` response. The adjacent `message` field describes missing requirements. The `/api/components` response reports Blender and UniRig separately.
