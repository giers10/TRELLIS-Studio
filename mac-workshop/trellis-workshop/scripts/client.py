"""Small loopback client for the Workshop Mac API, with durable job receipts."""

import json
import re
import shutil
import sys
import tempfile
import time
import uuid
from http.client import HTTPConnection
from mimetypes import guess_type
from pathlib import Path
from zipfile import ZipFile

from service import HOST, STUDIO, get_json

sys.path.append(str(STUDIO))
from studio_import import validate_glb
from studio_workspace import write

PRESETS = {"draft": (512, 6, 50000), "standard": (512, 12, 150000), "high": (1024, 12, 300000)}


def emit(**info):
    print(json.dumps(info, ensure_ascii=False), flush=True)


def job_id(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("Expected a 32-character Workshop job ID.")
    return value


def request(port, path, body=None, mime="application/json", dest=None):
    if not path.startswith("/api/"):
        raise ValueError("Expected a Workshop API route.")
    conn = HTTPConnection(HOST, port, timeout=240)
    try:
        conn.request(
            "POST" if body is not None else "GET",
            path,
            body=body,
            headers={"Content-Type": mime} if body is not None else {},
        )
        r = conn.getresponse()
        if r.status not in (200, 201, 202):
            raw = r.read(4096).decode(errors="replace")
            try:
                detail = json.loads(raw).get("detail", raw)
            except ValueError:
                detail = raw
            raise RuntimeError(f"Workshop returned HTTP {r.status}. {str(detail)[:550]}")
        if dest:
            with dest.open("xb") as f:
                shutil.copyfileobj(r, f, 1024 * 1024)
        else:
            return json.loads(r.read())
    finally:
        conn.close()


def summary(job):
    result = job.get("result") or {}
    s = job.get("settings") or {}
    media = job.get("media") or {}
    out = {
        "id": job["id"],
        "name": (job.get("metadata") or {}).get("display_name") or s.get("name"),
        "state": job["state"],
        "stage": job.get("stage"),
        "progress": job.get("progress"),
        "seconds": job.get("elapsed"),
        "kind": s.get("source_kind"),
        "parent": s.get("parent_id"),
        "views": s.get("metal_views"),
        "versions": job.get("completed_versions"),
        "error": job.get("error"),
        "triangles": result.get("triangles"),
        "quads": result.get("quads") or s.get("quads"),
        "material_transfer": result.get("material_transfer") or s.get("material_transfer"),
        "reference_projection": result.get("reference_projection") or s.get("reference_projection"),
        "surface_cleanup": result.get("surface_cleanup") or s.get("surface_cleanup"),
        "topology_repair": result.get("topology_repair") or s.get("topology_repair"),
        "bones": media.get("bones") or result.get("bones"),
        "clips": media.get("clips"),
        "warning": result.get("rig_warning") or result.get("animation_warning"),
    }
    return {k: v for k, v in out.items() if v is not None and v != ""}


def doctor(port):
    status = get_json(port, "/api/status")
    comp = get_json(port, "/api/components")
    queue = get_json(port, "/api/queue")
    return {
        "port": port,
        "metal": status["generation_methods"]["metal"],
        "unirig": comp.get("unirig"),
        "blender": comp.get("blender"),
        "requad": "requad" in status.get("features", []),
        "active": status.get("active"),
        "exporting": status.get("export_active"),
        "queue_paused": queue.get("paused"),
        "queue_items": len(queue.get("items", [])),
    }


def submit(port, paths, options, name):
    check = doctor(port)
    if not check["metal"]["ready"]:
        raise RuntimeError(check["metal"]["message"])
    if options.get("auto_rig") and not (
        check["requad"] and (check["unirig"] or {}).get("ready") and check["blender"]
    ):
        raise RuntimeError("Rigging components unavailable. " + str(check))
    if check["active"]:
        raise RuntimeError("Workshop is occupied by job " + str(check["active"]))
    boundary = "tw" + uuid.uuid4().hex
    data = bytearray()

    def part(key, content, file=None):
        header = f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"'
        if file:
            header += f'; filename="{file.name}"\r\nContent-Type: {guess_type(file.name)[0]}'
        data.extend((header + "\r\n\r\n").encode())
        data.extend(content)
        data.extend(b"\r\n")

    part("name", name.encode())
    part("options", json.dumps(options).encode())
    for role, src in paths.items():
        part("image" if role == "front" else role, src.read_bytes(), src)
    data.extend(f"--{boundary}--\r\n".encode())
    response = request(port, "/api/mac/generate", data, "multipart/form-data; boundary=" + boundary)
    return job_id(response["id"])


def status(port, identifier):
    return get_json(port, "/api/jobs/" + job_id(identifier), timeout=30)


def wait(port, identifier, receipt=None):
    prev = None
    since = last = time.monotonic()
    failures = 0
    while True:
        try:
            job = status(port, identifier)
            failures = 0
        except RuntimeError as error:
            # Only retry reads after a dropped connection. Never repeat a submission.
            if failures >= 3 or error.__cause__ is None:
                raise RuntimeError(
                    f"{error} Use status {identifier} to resume checking."
                ) from error
            failures += 1
            emit(id=identifier, reconnecting=failures)
            time.sleep(5 * failures)
            continue
        stats = summary(job)
        key = (job["state"], job.get("stage"))
        if key != prev or time.monotonic() - last > 55:
            if receipt:
                write(receipt, stats)
            emit(**stats)
            prev = key
            last = time.monotonic()
        if job["state"] == "done":
            return job
        if job["state"] not in ("running", "queued"):
            raise RuntimeError(
                f"Job {identifier} stopped. {job.get('error') or job.get('stage')} Check saved versions before retrying."
            )
        if time.monotonic() - since > 6 * 3600:
            raise TimeoutError(f"Check job {identifier} using status. It was left running.")
        time.sleep(5)


def export(port, job, dest):
    if job["state"] != "done":
        raise ValueError("Only a completed model can be exported.")
    if dest.exists():
        raise FileExistsError(f"Choose a new export directory. {dest} already exists.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    identifier = job_id(job["id"])
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".workshop-") as name:
        work = Path(name)
        package = work / "package.zip"
        request(port, f"/api/jobs/{identifier}/files/Blender.zip", dest=package)
        with ZipFile(package) as archive:
            for leaf in ("model.glb", "model.blend"):
                entry = archive.getinfo(leaf)
                if entry.file_size < 16 or entry.file_size > 2 * 1024**3:
                    raise ValueError(f"Unexpected file size in {leaf}.")
                with archive.open(entry) as src, (work / leaf).open("xb") as output:
                    shutil.copyfileobj(src, output, 1024 * 1024)
            if archive.testzip() is not None:
                raise ValueError("Damaged Blender package.")
        data = validate_glb(work / "model.glb")
        if not data.get("meshes"):
            raise ValueError("No mesh in GLB.")
        skins = data.get("skins", [])
        if job["settings"].get("asset_type") == "rigged" and not skins:
            raise ValueError("Workshop returned a GLB without a skeleton.")
        if skins:
            primitives = [
                p
                for node in data.get("nodes", [])
                if "skin" in node and "mesh" in node
                for p in data["meshes"][node["mesh"]]["primitives"]
            ]
            if not primitives or not all(
                {"JOINTS_0", "WEIGHTS_0"} <= p["attributes"].keys() for p in primitives
            ):
                raise ValueError("Missing skin weights in GLB.")
        results = dict(
            **summary(job),
            rig_verification=(job.get("result") or {}).get("rig_verification"),
            embedded_images=len(data.get("images", [])),
            skins=len(skins),
        )
        write(work / "verified.json", results)
        work.rename(dest)
    emit(export=str(dest), glb=str(dest / "model.glb"), blend=str(dest / "model.blend"), **results)
