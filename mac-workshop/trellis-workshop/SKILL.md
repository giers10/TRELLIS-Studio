---
name: trellis-workshop
description: Use the installed TRELLIS Workshop on this Mac to make textured 3D assets, rigged characters and editable Blender files from descriptions, pictures or four-view turnarounds. Use for Workshop jobs, ReQuad, UniRig and export, including prompts that ask for a character or prop in 3D without naming the app.
---

# TRELLIS Workshop

Use this skill's executable helper for the local Mac workflow. It talks to the existing Workshop service or starts the installed Python backend without a UI. It never needs a browser. Generation uses Metal and the weights on the SD drive. ReQuad and UniRig run locally. Codex image generation is a separate, online step. If a user wants fully offline work, use supplied views and skip online image generation.

```bash
tw="${CODEX_HOME:-$HOME/.codex}/skills/trellis-workshop/scripts/workshop"
"$tw" doctor
```

Check that Metal, ReQuad, Blender and UniRig are available for a rigged run. `doctor --no-start` only checks an existing service. If the drive is disconnected, ask for **SD** to be mounted. Keep active jobs running.

## From a description or design reference

- Use the user's supplied views directly when available. For a request to reconstruct a specific photo faithfully, prefer the original front view unless other views were requested or provided. Indicate when unseen surfaces were inferred.
- For a new design, a requested four-view turnaround or a concept to develop, run `"$tw" prompt "subject and design details"`. Add `--object` for a prop. Use the resulting prompt with the built-in image generation tool to create **one transparent 2×2 atlas**. If the user gave a design reference, inspect it and include it as reference with the image tool. Preserve the requested style and design. A prompt alone is not an image.
- Inspect the sheet. Reading across each row, look for front, **nose pointing right**, back, **nose pointing left**. Camera names describe the camera position relative to the front. Check identity, proportions, markings, complete silhouettes, visibility of joints and clean gutters. If views just landed in different cells, use `--order` with the actual comma-separated row-major camera names. Regenerate a faulty angle using the original design reference when needed. Never fabricate a missing side by mirroring an asymmetric subject.
- Copy the generated sheet into the project. Use a fresh output directory for each run. Keep scratch work under work/ and user-facing models and images in the task's deliverable folder.

```bash
"$tw" make --sheet work/turnaround.png --name "Courier" --out outputs/Courier
```

The default makes a textured character, runs ReQuad with a 5,000-quad target, then automatically rigs that mesh. It saves the generated, remeshed and rigged versions in the Workshop collection. Use `--mode model` for static objects or when a rig was not requested for a prop. Use `--quality draft` for fast tests, `standard` for the default 512 run or `high` for 1024 when requested. Adjust `--quads`, `--steps`, `--faces` and `--seed` if useful. Textured generation extracts the exterior by default. Use `--keep-shells` on `make` or `requad` to preserve an intentional lining and skip automatic surface repairs. For older double-walled Metal jobs, run `requad` on the unrigged generated original with cleanup enabled, then rig the new version. Check `surface_cleanup.method` and `topology_repair.method` in the result. A value of `review` means the mesh needs inspection. ReQuad alone may preserve holes and overlapping layers. UniRig predicts bones and skin weights. Mechanical constraints and animation clips are separate work.

## Separate images or a single picture

Replace `--sheet` with `--front front.png --left left.png --back back.png --right right.png`. Separate images require `--front`. Omit any missing side or back views. Each camera accepts a still PNG, JPEG or WebP up to 25 MB. `prepare` takes these same image flags or a sheet plus `--out` to check and unpack without submitting. Inspect warnings about scale, missing transparency or edges before starting a long run. Transparent backgrounds avoid extra segmentation work.

## Check the result in background Blender

**Project reference details** is on by default for four textured views, including static models. Workshop fits the camera cutouts to the generated silhouette and projects visible colour details onto the final UV layout. In the automatic workflow this happens after ReQuad's material bake and before UniRig. Use `--project-views` for fewer matching cutouts or `--no-project-views` to disable it on `make` and `requad`. Projection needs a textured mesh with a base colour atlas up to 4096 pixels. Prefer transparent references and a consistent neutral pose.

With multiple matched cameras, Workshop balances colors and blends seams automatically. The front gets 1.33× weight in overlaps with an equally visible side. Check `reference_projection.seam_blending` for the method, overlap count and front weight. Inspect oblique angles for color shifts or doubled markings. A single view follows the original projection path.

Read `reference_projection.views` and `reference_projection.skipped` in the receipt. Report any skipped or visibly misaligned views. Projection restores painted details like eyes or markings. It cannot change the silhouette or create geometry. If the projection is poor, use the saved unpainted generation and run `requad ORIGINAL_ID --no-project-views` followed by `rig`. To recover details on an older Metal job, start from the original generation and run `requad ORIGINAL_ID --project-views` followed by `rig` when needed.

Run this on the just-exported directory. The preview comes from the GLB and the mesh checks come from the Blender file. The temporary pose tests are discarded.

```bash
"$tw" review outputs/Courier/model --out work/Courier-review
```

Inspect `textured.png` against the design and `clay.png` for fused limbs or holes. Read `inspection.json` for editable quads, boundary edges, packed textures, bone count, unweighted vertices and movement when up to three non-root joints rotate. Flag missing weights, edges shared by more than two faces, unexpected openings, joints that fail to move the mesh or visible defects. A successful movement test alone cannot establish that the skeleton matches the intended anatomy. Include a render with the files when useful.

ReQuad automatically bakes the original colours, roughness and metallic values onto new UVs before rigging when the source has one supported opaque PBR material. Look for `material_transfer.method` in the job result. A value of `baked` means this has already run. For `projected` or `fallback`, inspect the seams carefully. Normal maps, transparency and complex materials use the existing UV projection. Material transfer cannot recover features missing from the generated source.

For an older automatic rig with broken colour patches, try the same local transfer on a separate exported copy. This needs the original generation in the Workshop collection and the standard single-material Metal export before animation. Skip this operation on rigs that already have reference projection, as it would replace those details.

```bash
"$tw" rebake outputs/Courier/model --out outputs/Courier/rebaked
"$tw" review outputs/Courier/rebaked --out work/Courier-rebaked-review
```

Compare both previews and the joint tests. Deliver the better pair of files and say when the improved copy lives outside the Workshop collection. Keep the original in place.

## Follow through

- Let `make` finish. Capture the printed job ID and check progress. A run can take many minutes. Output includes views/, request.json, job.json, model/model.glb, model/model.blend, model/package.zip and model/verified.json. Return working file links. Check rig warnings and inspect deformation before claiming animation quality. The GLB is triangulated. Use the Blender file for editable quads.
- If interrupted, use `"$tw" status ID` and `"$tw" wait ID --out outputs/Recovered` with a fresh directory. Check `"$tw" list` after an ambiguous submission. Do not submit a duplicate. `export ID --out DIR` re-exports a completed version. `cancel ID` stops only that job when requested.
- If a later stage fails, check `versions` in the job result. Reuse an existing completed source when appropriate with `requad ORIGINAL_ID --quads 5000` or `rig REQUAD_ID --out DIR`. Both make a new version. If Workshop is busy with other work, leave it running and check the queue. Never cancel unrelated jobs to free the engine.
