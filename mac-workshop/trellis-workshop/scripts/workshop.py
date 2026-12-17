"""Codex commands for the installed TRELLIS Workshop. All 3D computation stays on this Mac."""

import argparse
import json
import subprocess
import sys
import tempfile
from http.client import HTTPException
from pathlib import Path
from zipfile import BadZipFile

import client
from client import PRESETS, emit, write
from service import STUDIO, get_json, service
from views import ROLES, prepare


def options(a):
    resolution, steps, faces = PRESETS[a.quality]
    result = {
        "resolution": resolution,
        "steps": steps if a.steps is None else a.steps,
        "faces": faces if a.faces is None else a.faces,
        "seed": a.seed,
        "texture": not a.geometry_only,
        "bg_removal": a.background,
        "uv": a.uv,
        "atlas": a.atlas,
    }
    from mac_metal import validate_options

    result = validate_options(result)
    result["clean_shells"] = not a.keep_shells
    if a.project_views is not None:
        if a.project_views and a.geometry_only:
            raise ValueError("Reference projection needs textures.")
        result["project_views"] = a.project_views
    if a.mode == "rigged":
        from mac_metal_pipeline import validate_recipe

        result["auto_rig"] = validate_recipe(
            {"target_quads": a.quads, "clean_shells": not a.keep_shells}
        )
    return result


def projection_flag(q):
    q.add_argument(
        "--project-views",
        action=argparse.BooleanOptionalAction,
        help="Project matching saved cutouts onto the base color. Defaults on with four textured views.",
    )


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--isolated", type=Path, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", required=True)
    prompt = sub.add_parser(
        "prompt", help="Print the four-camera atlas prompt for image generation"
    )
    prompt.add_argument("description")
    prompt.add_argument("--object", action="store_true")
    for cmd in ("prepare", "make"):
        q = sub.add_parser(
            cmd,
            help="Extract and check camera views"
            + (" only" if cmd == "prepare" else ", generate, wait and export"),
        )
        q.add_argument("--sheet", type=Path, help="One 2 by 2 turnaround atlas")
        q.add_argument(
            "--order", default="front,left,back,right", help="Row-major camera order in a sheet"
        )
        for role in ROLES:
            q.add_argument(
                "--" + role,
                type=Path,
                help="Required for separate images" if role == "front" else "Optional camera image",
            )
        q.add_argument("--out", type=Path, required=True, help="New directory for this run")
        if cmd == "prepare":
            continue
        q.add_argument("--name", required=True)
        q.add_argument("--quality", choices=PRESETS, default="standard")
        q.add_argument("--mode", choices=("rigged", "model"), default="rigged")
        q.add_argument("--quads", type=int, default=5000)
        q.add_argument("--keep-shells", action="store_true")
        q.add_argument("--steps", type=int)
        q.add_argument("--faces", type=int)
        q.add_argument("--seed", type=int, default=42)
        q.add_argument("--geometry-only", action="store_true")
        projection_flag(q)
        q.add_argument("--background", choices=("auto", "birefnet", "threshold"), default="auto")
        q.add_argument("--uv", choices=("box", "xatlas"), default="box")
        q.add_argument(
            "--atlas", choices=("auto", "512", "1024", "2048", "4096", "8192"), default="auto"
        )
        q.add_argument(
            "--no-wait",
            action="store_true",
            help="Submit to an already running Workshop and return the ID",
        )
    check = sub.add_parser(
        "doctor", help="Check the service, drive, Metal, ReQuad, Blender and UniRig"
    )
    check.add_argument(
        "--no-start", action="store_true", help="Check an already running service only"
    )
    check = sub.add_parser(
        "review", help="Inspect an exported model in background Blender and render a preview"
    )
    check.add_argument("model", type=Path, help="Directory containing model.blend and model.glb")
    check.add_argument(
        "--out", type=Path, required=True, help="New directory for renders and inspection report"
    )
    bake = sub.add_parser(
        "rebake", help="Transfer the original Metal textures to a copy of an automatic rig"
    )
    bake.add_argument(
        "model", type=Path, help="Exported automatic rig directory with verified.json"
    )
    bake.add_argument("--out", type=Path, required=True, help="New directory for the rebaked copy")
    sub.add_parser("list", help="List compact collection records")
    for cmd in ("status", "wait", "export", "cancel", "requad", "rig"):
        q = sub.add_parser(cmd)
        q.add_argument("id", type=client.job_id)
        if cmd in ("export", "wait", "requad", "rig"):
            q.add_argument("--out", type=Path, required=cmd == "export")
        if cmd == "requad":
            projection_flag(q)
            q.add_argument("--quads", type=int, default=5000)
            q.add_argument("--keep-shells", action="store_true")
    return p


def run_blender(script, out, *arguments):
    command = [
        "/Applications/Blender.app/Contents/MacOS/Blender",
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--offline-mode",
        "--threads",
        "4",
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).with_name(script)),
        "--",
        *map(str, arguments),
    ]
    with (out / "blender.log").open("xb") as f:
        result = subprocess.run(
            command, stdout=f, stderr=subprocess.STDOUT, timeout=600, check=False
        )
    if result.returncode:
        raise RuntimeError(f"Blender failed. See {out / 'blender.log'}.")


def rebake(source, out, isolated):
    from glb_data import read
    from mac_rig_check import _check_geometry, _check_skeleton

    receipt = json.loads((source / "verified.json").read_text())
    versions = receipt.get("versions") or []
    if len(versions) != 2 or not receipt.get("skins") or receipt.get("clips"):
        raise ValueError("Use a fresh textured Metal → ReQuad → UniRig export.")
    identifier = client.job_id(versions[0])
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        original = Path(folder) / "donor.glb"
        with service(start=True, isolated=isolated) as port:
            job = client.status(port, identifier)
            if job["state"] != "done" or job["settings"].get("source_kind") != "metal":
                raise ValueError("The original textured Metal job is unavailable.")
            client.request(port, f"/api/jobs/{identifier}/files/model.glb", dest=original)
        client.validate_glb(original)
        run_blender("rebake.py", out, source, original, out, STUDIO)
    data, binary = read(out / "model.glb")
    joints, _, stats = _check_geometry(data, binary)
    _check_skeleton(data, joints, None)
    before = client.validate_glb(source / "model.glb")
    names = {before["nodes"][i].get("name") for skin in before["skins"] for i in skin["joints"]}
    if {data["nodes"][i].get("name") for i in joints} != names or len(data.get("images", [])) != 2:
        raise ValueError("The new copy did not preserve the joints and both texture maps.")
    report = {"original": identifier, "rig": receipt["id"], "rig_verification": stats}
    write(out / "rebake.json", report)
    emit(export=str(out), **report)


def review(source, out):
    out.mkdir(parents=True, exist_ok=False)
    run_blender("review.py", out, source, out, STUDIO / "tauri_collection_blender.py")
    emit(
        preview=str(out / "textured.png"),
        clay=str(out / "clay.png"),
        **json.loads((out / "inspection.json").read_text()),
    )


def main():
    a = parser().parse_args()
    cmd = a.command
    if cmd in ("review", "rebake"):
        source = a.model.resolve()
        if not all((source / f"model.{ext}").is_file() for ext in ("glb", "blend")):
            raise ValueError("Provide the exported directory with model.blend and model.glb.")
        if cmd == "rebake":
            return rebake(source, a.out.resolve(), a.isolated)
        return review(source, a.out.resolve())
    if cmd == "prompt":
        import turnaround

        print(turnaround.prompt(a.description, a.object))
        return
    if cmd in ("prepare", "make"):
        out = a.out.resolve()
        if cmd == "make":
            settings = options(a)
            if not a.name.strip() or len(a.name) > 80 or any(ord(c) < 32 for c in a.name):
                raise ValueError("Use a name of 1–80 characters.")
        out.mkdir(parents=True, exist_ok=False)
        paths, checks, warnings = prepare(a, out / "views")
        write(out / "views.json", {"cameras": checks, "warnings": warnings})
        emit(views={k: str(v) for k, v in paths.items()}, warnings=warnings)
        if cmd == "prepare":
            return
        settings.setdefault("project_views", settings["texture"] and len(paths) == 4)
        write(out / "request.json", {"name": a.name, "options": settings, "cameras": list(paths)})
    start = not (getattr(a, "no_wait", False) or getattr(a, "no_start", False))
    with service(start=start, isolated=a.isolated) as port:
        if cmd == "doctor":
            emit(**client.doctor(port))
        elif cmd == "list":
            emit(models=[client.summary(job) for job in get_json(port, "/api/jobs", timeout=40)])
        elif cmd == "make":
            identifier = client.submit(port, paths, settings, a.name)
            write(out / "job.json", {"id": identifier, "state": "submitted"})
            emit(id=identifier, state="submitted", receipt=str(out / "job.json"))
            if not a.no_wait:
                job = client.wait(port, identifier, out / "job.json")
                client.export(port, job, out / "model")
        elif cmd == "status":
            emit(**client.summary(client.status(port, a.id)))
        elif cmd == "export":
            client.export(port, client.status(port, a.id), a.out.resolve())
        elif cmd == "cancel":
            client.request(port, "/api/jobs/" + a.id + "/cancel", b"{}")
            emit(**client.summary(client.status(port, a.id)))
        else:
            identifier = a.id
            if cmd in ("requad", "rig"):
                payload = (
                    {"target_quads": a.quads, "clean_shells": not a.keep_shells}
                    if cmd == "requad"
                    else {"automatic": True}
                )
                if cmd == "requad" and a.project_views is not None:
                    payload["project_views"] = a.project_views
                response = client.request(
                    port, f"/api/jobs/{identifier}/{cmd}", json.dumps(payload).encode()
                )
                identifier = client.job_id(response["id"])
                emit(id=identifier, state="submitted")
            job = client.wait(port, identifier)
            if a.out:
                client.export(port, job, a.out.resolve())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        emit(error="Stopped waiting. Check the job ID before submitting another request.")
        sys.exit(130)
    except (
        ValueError,
        RuntimeError,
        OSError,
        HTTPException,
        subprocess.SubprocessError,
        BadZipFile,
        KeyError,
    ) as error:
        emit(error=str(error))
        sys.exit(1)
