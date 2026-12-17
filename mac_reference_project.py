"""Transfer saved Metal camera colours to the final, visible UV surface.

AssetFurnace supplies the camera registration, depth test and view sampling.
Keep this outside neural inference and run it only on a private unfinished job.
"""

import logging
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from native_process import owned_process
from PIL import Image
from pixal3d_runtime import VIEW_FILES
from scipy.ndimage import distance_transform_edt
from studio_import import find_blender, validate_glb
from texture_projection import (
    PRIMARY_VIEW_WEIGHT,
    VIEWS,
    TextureProjectionError,
    _load_mesh,
)
from third_party.assetfurnace.image_to_3dlab import photo_paint as pp
from third_party.assetfurnace.image_to_3dlab import view_align

FRAME = ((0, 1, 2), (1, 1, 1))  # Metal exports in the glTF camera frame.
ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger(__name__)
MIN_FIT = 0.77
FEATHER_PASSES = 5


def cutout(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 25 * 1024**2:
        raise ValueError("Saved view unavailable.")
    with Image.open(path, formats=["PNG"]) as image:
        if image.n_frames != 1 or min(image.size) < 32 or image.width * image.height > 16_777_216:
            raise ValueError("Unsupported reference dimensions.")
        rgba = image.convert("RGBA")
        # Bound alignment work, even for large original drawings.
        rgba.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        data = np.array(rgba)
    if data[:, :, 3].min() > 127:
        # Accept a plain studio background only if its border is uniform. Never
        # guess at a complex backdrop. Keep enclosed light details in the matte.
        rgb = data[:, :, :3].astype(np.int16)
        border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
        key = np.median(border, axis=0).astype(np.int16)
        if np.percentile(np.max(np.abs(border - key), axis=1), 97) > 10:
            raise ValueError("Use a transparent cutout or a solid background.")
        background = (np.max(np.abs(rgb - key), axis=2) < 19).astype(np.uint8)
        _, groups = cv2.connectedComponents(background, connectivity=4)
        edge = np.unique(np.concatenate((groups[0], groups[-1], groups[:, 0], groups[:, -1])))
        data[np.isin(groups, edge[edge != 0]), 3] = 0
    mask = (data[:, :, 3] > 127).astype(np.uint8)
    # Ignore tiny isolated alpha specks for framing, not detached accessories.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    keep = stats[:, cv2.CC_STAT_AREA] >= max(3, mask.sum() * 0.0002)
    keep[0] = False
    mask = keep[labels]
    data[~mask, 3] = 0
    if not 0.015 < mask.mean() < 0.97:
        raise ValueError("A visible silhouette is required.")
    y, x = np.nonzero(mask)
    return data, np.array([x.min(), y.min()]), np.array([x.max() + 1, y.max() + 1])


def camera(role, path, vertices, uv, faces, atlas):
    picture, lo, hi = cutout(path)
    height, width = picture.shape[:2]
    basis = np.asarray(VIEWS[role], dtype=float)
    plane = vertices @ basis.T
    span = np.ptp(plane[:, :2], axis=0)
    axis = int(np.argmax(span))
    if np.min(span) < 1e-8:
        raise ValueError("View is edge-on.")
    # Fit the long axis without stretching the image. A very distant camera
    # approximates the orthographic turnaround to subpixel precision.
    scale = (hi - lo)[axis] / span[axis]
    distance = 1000 * float(np.ptp(vertices, axis=0).max())
    center = (plane.min(0) + plane.max(0)) / 2
    dx, dy = ([width, height] - lo - hi) / (2 * scale)
    matrix = np.eye(4)
    matrix[:3, :3] = basis.T
    matrix[:3, 3] = basis.T @ (center + [dx, -dy, distance])
    view = pp.View(picture, matrix, 2 * np.arctan(width / (2 * scale * distance)), role)
    aligned, fit = view_align.align_view(view, vertices, uv, faces, atlas, FRAME, 1.0)
    if fit.iou_after < MIN_FIT:
        raise ValueError("Silhouette does not match this camera.")
    return aligned, round(fit.iou_after, 4)


def shared_pixels(triangles, faces, vertices, owner, points):
    """Find texels assigned to separate surfaces, common with box mapping."""
    # Reverse the priority to find a second owner. Adjacent triangles may
    # share edge samples, which still describe the same 3D position.
    other, weights = pp.rasterize(
        triangles[::-1], np.zeros((len(faces), 3)), owner.shape, chunk=128
    )
    seen = owner >= 0
    last = len(faces) - 1 - other[seen]
    conflict = (last != owner[seen]) & (last < len(faces))
    if conflict.any():
        corners = faces[last[conflict]]
        xyz = np.sum(weights[seen][conflict, :, None] * vertices[corners], axis=1)
        gap = np.linalg.norm(xyz - points[conflict], axis=1)
        conflict[conflict] = gap > np.ptp(vertices, axis=0).max() * 0.003
    return conflict


def view_bands(view, visible, rendered, *, single):
    """Estimate a smooth exposure field in each camera, independent of atlas tiles."""
    rgb = view.image[..., :3].astype(np.float32)
    own = rendered.astype(np.float32)
    common = visible & (view.image[..., 3] > 225)
    if single:
        # Keep the original one-view colour balance when there is no overlap.
        center = np.median((rgb - own)[common], axis=0) if common.sum() > 256 else np.zeros(3)
        return None, None, center
    height, width = common.shape
    scale = max(width, height) / 768
    interior = cv2.erode(
        common.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(1, round(3 * scale))
    )
    residual = rgb - own

    # Ignore hard transitions, highlights and features missing on the bake.
    def gradient(a):
        lum = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
        return cv2.magnitude(cv2.Sobel(lum, -1, 1, 0), cv2.Sobel(lum, -1, 0, 1))

    center = (
        np.median(residual[interior != 0], axis=0).astype(np.float32)
        if interior.sum() > 256
        else np.zeros(3, np.float32)
    )
    stable = interior / (1 + (np.maximum(gradient(rgb), gradient(own)) / 90) ** 2)
    stable *= 1 / (1 + (np.linalg.norm(residual - center, axis=2) / 64) ** 4)

    def average(data, weight, radius):
        filtered = cv2.GaussianBlur(
            np.dstack((data * weight[..., None], weight)), (0, 0), max(1.0, radius * scale)
        )
        return filtered[..., :3] / np.maximum(filtered[..., 3:], 1e-5), filtered[..., 3:]

    drift, support = average(residual, stable, 14)
    fit = support / (support + 0.025)
    correction = np.clip(fit * drift + (1 - fit) * center, -56, 56)
    # Limit hue changes where the old albedo and new markings disagree.
    level = correction.mean(axis=2, keepdims=True)
    correction = level + np.clip(correction - level, -12, 12)
    # A narrow high-frequency band preserves individual markings. The coarse
    # band will be combined from a wider range of viewing angles.
    coarse, _ = average(rgb, common.astype(np.float32), 4)
    return coarse, correction, center


def feather(seen, points, normal, baked, proposed, seam, extent):
    """Relax only the colour correction inside transition bands on smooth surfaces."""
    active = seam > 0.015
    if not active.any():
        return proposed
    index = np.full(seen.shape, -1, dtype=np.int32)
    index[seen] = np.arange(len(points))
    # Connect direct neighbours only on the same piece of surface. Sharp
    # changes in the reference or original material are preserved as edges.
    a, b = index[:, :-1], index[:, 1:]
    c, d = index[:-1], index[1:]
    i = np.concatenate((a.ravel(), c.ravel()))
    j = np.concatenate((b.ravel(), d.ravel()))
    inside = (i >= 0) & (j >= 0)
    i, j = i[inside], j[inside]
    near = active[i] | active[j]
    i, j = i[near], j[near]

    def distance(values):
        return np.linalg.norm(values[i] - values[j], axis=1)

    w = 1 - pp.smoothstep(distance(points) / extent, 0.004, 0.015)
    w *= 1 - pp.smoothstep(distance(normal), 0.18, 0.52)
    w *= 1 - pp.smoothstep(distance(baked), 32, 90)
    w *= 1 - pp.smoothstep(distance(proposed), 38, 95)
    idx = np.concatenate((i, j))
    adj = np.concatenate((j, i))
    w = np.tile(w, 2)
    strength = np.where(active, seam * 4, 0.0)
    denom = 1 + strength * np.bincount(idx, weights=w, minlength=len(points))
    raw = proposed - baked
    filtered = raw.copy()
    # A screened diffusion of the difference from the bake. The original
    # surface is fixed outside the transition. A finite radius also makes
    # overlapping tiles produce the same result as a single pass.
    for _ in range(FEATHER_PASSES):
        for channel in range(3):
            rhs = np.bincount(idx, weights=w * filtered[adj, channel], minlength=len(points))
            filtered[:, channel] = (raw[:, channel] + strength * rhs) / denom
    return baked + filtered


def compose(
    seen, points, normal, ambiguous, vertices, faces, cameras, bands, settings, counts, on_tile, own
):
    """Give low frequencies a wide angular blend and keep detail in the clearer camera."""
    broad = np.zeros_like(points)
    fine = np.zeros_like(points)
    broad_sum = np.zeros(len(points))
    fine_sum = np.zeros(len(points))
    missing = np.ones(len(points))
    squared = np.zeros_like(missing)
    bias = np.clip(np.median([band[2] for band in bands], axis=0), -24, 24) * 0.7
    contributors = np.zeros(len(points), dtype=np.uint8)
    for view, (coarse, correction, _) in zip(cameras, bands, strict=True):
        alpha, rgb = pp.view_weights(points, normal, view, vertices, faces, settings, outward=1.0)
        alpha[ambiguous] = 0
        facing = np.clip(normal @ view.cam_to_world[:3, 2], 0, 1)
        w = alpha * facing**4
        counts[view.name] += int(np.count_nonzero((w > 0.02) & on_tile))
        if len(cameras) == 1:
            return own + alpha[:, None] * (rgb - bias - own), alpha, 0
        contributors += w > 0.02
        valid = alpha > 0
        if not valid.any():
            continue
        x, y, _ = pp.project(points[valid], view)
        low = pp.sample_rgb(coarse, x, y)
        shift = pp.sample_rgb(correction, x, y)
        # Match local colours most strongly where visibility is fading.
        core = pp.smoothstep(facing[valid], 0.64, 0.98) * pp.smoothstep(alpha[valid], 0.57, 1)
        # Tone down corrections on well-seen, high-contrast markings.
        gap = np.linalg.norm(rgb[valid] - own[valid] - shift, axis=1)
        protect = core * pp.smoothstep(gap, 25, 75)
        shift = bias + (shift - bias) * (0.97 - 0.31 * core[:, None]) * (1 - protect[:, None])
        # Use Workshop's primary-camera preference only on valid samples.
        # Normalisation cancels this factor wherever just one camera sees a point.
        priority = PRIMARY_VIEW_WEIGHT if view.name == "front" else 1.0
        wb = priority * alpha[valid] * facing[valid] ** 1.25
        wf = priority * w[valid]
        broad[valid] += (low - shift) * wb[:, None]
        fine[valid] += (rgb[valid] - low) * wf[:, None]
        squared[valid] += wb**2
        broad_sum[valid] += wb
        fine_sum[valid] += wf
        missing[valid] *= 1 - alpha[valid]
    confidence = 1 - missing
    projected = broad / np.maximum(broad_sum[:, None], 1.0e-12) + fine / np.maximum(
        fine_sum[:, None], 1.0e-12
    )
    target = own + confidence[:, None] * (projected - own)
    # A sum of squared shares near one means a single source dominates.
    # Include the original bake so its transition is also treated as a seam.
    dominance = missing**2 + squared * (confidence / np.maximum(broad_sum, 1.0e-12)) ** 2
    seam = np.clip(2 * (1 - dominance), 0, 1)
    output = feather(seen, points, normal, own, target, seam, np.ptp(vertices, axis=0).max())
    return output, confidence, int(np.count_nonzero((contributors > 1) & on_tile))


def paint(atlas, vertices, normals, uv, faces, cameras):
    """Blend the best-facing visible views; preserve untouched texels and alpha."""
    h, w = atlas.shape[:2]
    uv_triangles = (uv * [w, h])[faces]
    low, high = uv_triangles.min(axis=1), uv_triangles.max(axis=1)
    settings = pp.Settings(facing_low=0.32, facing_high=0.82, align=False, match_colour=False)
    bands = [
        view_bands(
            view,
            *view_align.render_own_paint(vertices, uv, faces, atlas, view, FRAME, 1.0),
            single=len(cameras) == 1,
        )
        for view in cameras
    ]
    result = atlas.copy()
    counts = {cam.name: 0 for cam in cameras}
    covered = changed = overlaps = 0
    # Rasterize bounded tiles with overlapping borders so 4K atlases need no
    # full-resolution point, normal, depth or per-camera RGB buffers.
    border = max(4, w // 256)
    halo = border + FEATHER_PASSES
    step = 1024
    for y in range(0, h, step):
        for x in range(0, w, step):
            x0, y0 = max(0, x - halo), max(0, y - halo)
            x1, y1 = min(x + step + halo, w), min(y + step + halo, h)
            tile = atlas[y0:y1, x0:x1].copy()
            mask = (low[:, 0] < x1) & (high[:, 0] > x0) & (low[:, 1] < y1) & (high[:, 1] > y0)
            if not mask.any():
                continue
            owner, bary = pp.rasterize(
                uv_triangles[mask] - [x0, y0], np.zeros((mask.sum(), 3)), tile.shape[:2], chunk=128
            )
            seen = owner >= 0
            iy, ix = np.nonzero(seen)
            if not len(iy):
                continue
            on_tile = (ix + x0 >= x) & (iy + y0 >= y) & (ix + x0 < x + step) & (iy + y0 < y + step)
            covered += int(on_tile.sum())
            corners = faces[mask][owner[seen]]
            blend = bary[seen, :, None]
            points = np.sum(blend * vertices[corners], axis=1)
            ambiguous = shared_pixels(
                uv_triangles[mask] - [x0, y0], faces[mask], vertices, owner, points
            )
            normal = np.sum(blend * normals[corners], axis=1)
            normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
            rgb, confidence, overlap = compose(
                seen,
                points,
                normal,
                ambiguous,
                vertices,
                faces,
                cameras,
                bands,
                settings,
                counts,
                on_tile,
                tile[seen, :3].astype(float),
            )
            overlaps += overlap
            tile[seen, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
            changed += int(np.count_nonzero((confidence > 0.05) & on_tile))
            # Pad only painted island borders. Never flood an unobserved chart.
            if seen.any() and not seen.all():
                dist, near = distance_transform_edt(~seen, return_indices=True)
                active = np.zeros(seen.shape, bool)
                active[seen] = confidence > 0.01
                gutter = (~seen) & (dist <= border) & active[tuple(near)]
                tile[gutter, :3] = tile[near[0][gutter], near[1][gutter], :3]
            result[y : y + step, x : x + step] = tile[
                y - y0 : y - y0 + step, x - x0 : x - x0 + step
            ]
    return result, counts, covered, changed, overlaps


def publish(job, stage, source, atlas):
    png = pp.encode_png(atlas if atlas[..., 3].min() < 255 else atlas[:, :, :3])
    (stage / "reference-color.png").write_bytes(png)
    (stage / "model.glb").write_bytes(pp.replace_base_colour(source.read_bytes(), png))
    validate_glb(stage / "model.glb")
    blender = find_blender()
    if not blender:
        raise ValueError("Blender is unavailable.")
    command = [
        str(blender),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--offline-mode",
        "--threads",
        "4",
        "--python-exit-code",
        "1",
        "--python",
        str(ROOT / "mac_reference_blender.py"),
        "--",
        str(job / "model.blend"),
        str(stage),
    ]
    with owned_process(
        command, cwd=ROOT, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT
    ) as owner:
        if owner.process.wait(timeout=240) or not (stage / "model.blend").stat().st_size:
            raise ValueError("Could not pack the updated Blender material.")
    # Both files are staged before either becomes visible. The caller has not
    # yet published a completed job. Restore the pair on a failed second rename.
    shutil.copyfile(source, stage / "previous.glb")
    os.replace(stage / "model.glb", source)
    try:
        os.replace(stage / "model.blend", job / "model.blend")
    except OSError:
        try:
            os.replace(stage / "previous.glb", source)
        except OSError as exc:
            raise RuntimeError("Could not restore the matching GLB and Blender files.") from exc
        raise


def project(job: Path, roles: list[str]) -> dict:
    job = Path(job).resolve()
    source = job / "model.glb"
    skipped = {}
    report = {"method": "skipped", "views": [], "skipped": skipped}
    try:
        _, _, _, _, atlas, vertices, normals, uv, faces = _load_mesh(source)
        cameras = []
        fit = {}
        for role, name in VIEW_FILES.items():
            if role not in roles:
                continue
            try:
                view, fit[role] = camera(role, job / name, vertices, uv, faces, atlas)
            except (ValueError, OSError, cv2.error, Image.DecompressionBombError) as error:
                skipped[role] = (
                    str(error) if isinstance(error, ValueError) else "Unreadable reference."
                )
                continue
            cameras.append(view)
        if not cameras:
            return dict(
                report, reason="No matching cutouts. Check the views and their backgrounds."
            )
        painted, counts, covered, changed, overlaps = paint(
            atlas, vertices, normals, uv, faces, cameras
        )
        used = [role for role, count in counts.items() if count]
        for role, count in counts.items():
            if not count:
                skipped[role] = "No visible matching surface."
        if not used or not changed:
            return dict(report, reason="No visible surfaces matched.")
        with TemporaryDirectory(prefix=".project-", dir=job) as temp:
            publish(job, Path(temp), source, painted)
        return dict(
            report,
            method="projected",
            views=used,
            silhouette_iou=fit,
            surface_texels=covered,
            projected_texels=changed,
            base_color_only=True,
            seam_blending={
                "method": "multiband" if len(used) > 1 else "single_view",
                "overlap_texels": overlaps,
                "front_weight": PRIMARY_VIEW_WEIGHT if len(used) > 1 and "front" in used else 1.0,
            },
        )
    except TextureProjectionError as error:
        return dict(report, reason=str(error))
    except (OSError, ValueError, subprocess.SubprocessError, cv2.error, IndexError, KeyError):
        LOG.exception("Keeping the original Workshop textures.")
        return dict(report, reason="Texture transfer unavailable. Original materials kept.")
