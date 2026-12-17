"""Decode the four images supplied to the Mac Metal generator, in camera order."""

import hashlib
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

ROLES = ("front", "left", "back", "right")
TYPES = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}


def inspect(path):
    if not path.is_file() or path.stat().st_size > 25 * 1024**2:
        raise ValueError(
            f"Provide a readable PNG, JPEG or WebP under 25 MB per image. Check {path}."
        )
    with Image.open(path) as im:
        if im.format not in TYPES or getattr(im, "n_frames", 1) != 1:
            raise ValueError(f"Expected a still PNG, JPEG or WebP at {path}.")
        if min(im.size) < 32 or im.width * im.height > 40000000:
            raise ValueError(f"Image too small or over 40 megapixels at {path}.")
        rgba = ImageOps.exif_transpose(im).convert("RGBA")
        size = rgba.size
        channel = rgba.getchannel("A")
        bounds = channel.point(lambda x: 255 if x > 204 else 0).getbbox()
        if not bounds:
            raise ValueError(f"No opaque subject in {path.name}.")
        return {
            "width": size[0],
            "height": size[1],
            "format": TYPES[im.format],
            "orientation": im.getexif().get(274, 1),
            "transparent": channel.getextrema()[0] < 32,
            "bounds": list(bounds),
            "digest": hashlib.sha256(rgba.tobytes()).hexdigest(),
        }


def unpack(sheet, dest, order=ROLES):
    if len(order) != 4 or set(order) != set(ROLES):
        raise ValueError("Provide each camera exactly once in row-major order.")
    src = inspect(sheet)
    if src["orientation"] != 1:
        raise ValueError("Provide an upright sheet with no EXIF rotation, or four separate images.")
    w, h = src["width"] // 2, src["height"] // 2
    if min(w, h) < 128:
        raise ValueError("Each quadrant must be at least 128 px across.")
    paths = {role: dest / (role + ".png") for role in order}
    native = Path(__file__).with_name("Atlas.swift")
    subprocess.run(
        ["/usr/bin/swift", str(native), str(sheet.resolve()), *map(str, paths.values())],
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=100,
    )
    for role, output in paths.items():
        with Image.open(output) as view:
            if view.size != (w, h):
                raise ValueError(f"Unexpected tile size for {role}.")
    return {r: paths[r] for r in ROLES}


def prepare(args, dest):
    dest.mkdir()
    sources = {role: getattr(args, role) for role in ROLES if getattr(args, role)}
    if args.sheet:
        if sources:
            raise ValueError("Supply either a turnaround sheet or individual views.")
        paths = unpack(args.sheet, dest, args.order.split(","))
    else:
        if "front" not in sources:
            raise ValueError("Provide --sheet or at least --front.")
        paths = {}
        for role, src in sources.items():
            destfile = dest / (role + "." + inspect(src)["format"])
            shutil.copyfile(src, destfile)
            paths[role] = destfile
    checks = {role: inspect(p) for role, p in paths.items()}
    messages = []
    for role, info in checks.items():
        w, h = info["width"], info["height"]
        a, b, c, d = info["bounds"]
        if not info["transparent"]:
            messages.append(
                f"{role} has an opaque background. Check the cutout. Automatic matting can take several minutes per image."
            )
        elif min(a, b, w - c, h - d) < 2:
            messages.append(f"{role} touches an edge. Check for clipping or an adjacent view.")
        if info["transparent"] and (c - a) * (d - b) < w * h * 0.025:
            raise ValueError(f"{role} has almost no visible subject. Inspect the sheet layout.")
    for left, right in [("front", "back"), ("left", "right")]:
        if left in checks and right in checks:
            x, y = checks[left], checks[right]
            if x["digest"] == y["digest"]:
                messages.append(
                    f"{left} and {right} are identical. Confirm symmetry and camera order."
                )
            heights = [info["bounds"][3] - info["bounds"][1] for info in (x, y)]
            if min(heights) < 0.82 * max(heights):
                messages.append(
                    f"{left} and {right} differ in scale by over 18%. Check the source views."
                )
    if len({i["digest"] for i in checks.values()}) == 1 and len(checks) > 1:
        raise ValueError(
            "All reference views are identical. Supply different views or one front image."
        )
    return paths, checks, messages
