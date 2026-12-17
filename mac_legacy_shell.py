"""Recover the visible sheet of a legacy trellis.cpp Metal output before ReQuad.

Input is a private copy. A second GLB is staged only after topology and scale
checks. Existing texture images and the UVs of every retained triangle survive.
"""

import json
import logging
import struct
from pathlib import Path

import numpy as np
from glb_data import accessor, read
from mac_skin_proxy import _shell_fraction
from studio_import import validate_glb

LOG = logging.getLogger(__name__)


def _eligible(doc):
    asset = doc.get("asset", {})
    if not (
        asset.get("generator", "").startswith("trellis.cpp ")
        and asset.get("extras", {}).get("backend") == "metal"
    ):
        return False
    if (
        doc.get("skins")
        or doc.get("animations")
        or len(doc["meshes"]) != 1
        or len(doc["meshes"][0]["primitives"]) != 1
        or len(doc.get("buffers", [])) != 1
        or doc.get("nodes") != [{"mesh": 0}]
        or "uri" in doc["buffers"][0]
    ):
        return False
    p = doc["meshes"][0]["primitives"][0]
    # trellis.cpp gives each attribute, index stream and image its own
    # contiguous view. Avoid guessing how to rewrite other buffer layouts.
    streams = list(p["attributes"].values()) + [p["indices"]]
    views = [doc["accessors"][i]["bufferView"] for i in streams]
    views += [i["bufferView"] for i in doc.get("images", [])]
    indices = doc["accessors"][p["indices"]]
    return (
        p.get("mode", 4) == 4
        and len(views) == len(set(views))
        and "POSITION" in p["attributes"]
        and indices["componentType"] in (5121, 5123, 5125)
        and indices["type"] == "SCALAR"
        and not indices.get("sparse")
        and doc["accessors"][p["attributes"]["POSITION"]]["type"] == "VEC3"
        and not p.get("extensions")
        and not p.get("targets")
        and set(p["attributes"]) <= {"POSITION", "NORMAL", "TEXCOORD_0", "TANGENT"}
        and all(
            i.get("componentType") == 5126 and not i.get("sparse")
            for i in [doc["accessors"][x] for x in p["attributes"].values()]
        )
    )


def _visible(mesh, ml):
    """Separate an exterior from lining even where tiny bridges join them."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import breadth_first_order, maximum_flow

    ms = ml.MeshSet()
    ms.add_mesh(ml.Mesh(mesh.vertices, mesh.faces.astype(np.int32)))
    ms.compute_scalar_ambient_occlusion(rays=96)
    ao = ms.current_mesh().vertex_scalar_array()
    if not np.isfinite(ao).all() or ao.max() <= 0:
        raise ValueError("No valid visibility samples.")
    score = (ao / ao.max())[mesh.faces].mean(1)
    # Anchor exposed faces to the exterior, deeply occluded samples to the
    # interior. Cut through high-curvature bridges rather than smooth walls.
    n = len(score)
    i = np.arange(n)
    pairs = mesh.face_adjacency
    smooth = 0.4 * ((1 + np.cos(mesh.face_adjacency_angles)) * 0.5) ** 4
    evidence = np.clip(score / 0.05 - 1, -1, 1)
    weight = np.r_[np.maximum(evidence, 0), np.maximum(-evidence, 0), smooth, smooth]
    left = np.r_[np.full(n, n), i, pairs[:, 0], pairs[:, 1]]
    right = np.r_[i, np.full(n, n + 1), pairs[:, 1], pairs[:, 0]]
    graph = csr_matrix((np.rint(weight * 1024).astype(np.int32), (left, right)), shape=(n + 2, n + 2))
    remaining = graph - maximum_flow(graph, n, n + 1).flow
    remaining.eliminate_zeros()
    kept = np.zeros(n + 2, bool)
    kept[breadth_first_order(remaining, n, return_predecessors=False)] = True
    return kept[:n]


def _trim(mesh, keep):
    """Remove branching edges and tiny isolated scraps left at wall contacts."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    edges = mesh.edges_unique_inverse.reshape(-1, 3)
    counts = np.bincount(edges[keep].ravel(), minlength=len(mesh.edges_unique))
    bad = np.bincount(mesh.edges_unique[counts > 2].ravel(), minlength=len(mesh.vertices))
    keep &= ~(bad[mesh.faces] > 0).any(1)
    for _ in range(8):
        counts = np.bincount(edges[keep].ravel(), minlength=len(mesh.edges_unique))
        degree = np.bincount(mesh.edges_unique[counts == 1].ravel(), minlength=len(mesh.vertices))
        if degree.max() <= 2:
            break
        keep &= ~(degree[mesh.faces] > 2).any(1)
    indices = np.flatnonzero(keep)
    labels = np.full(len(keep), -1)
    labels[indices] = np.arange(len(indices))
    pairs = mesh.face_adjacency[keep[mesh.face_adjacency].all(1)]
    graph = csr_matrix((np.ones(len(pairs)), labels[pairs].T), shape=(len(indices), len(indices)))
    _, parts = connected_components(graph, directed=False)
    keep[indices] &= np.bincount(parts)[parts] > 20


def _closed_surface(mesh, keep, ml):
    """Close small rim loops only. Reject large cuts and residual pinches."""
    import trimesh
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    if not keep.any():
        raise ValueError("No exterior remains.")
    vertices, idx = np.unique(mesh.faces[keep], return_inverse=True)
    retained = trimesh.Trimesh(mesh.vertices[vertices], idx.reshape(-1, 3), process=False)
    edges = retained.edges_unique[np.bincount(retained.edges_unique_inverse) == 1]
    extent = float(mesh.extents.max())
    if len(edges):
        border, idx = np.unique(edges, return_inverse=True)
        graph = csr_matrix((np.ones(len(edges)), idx.reshape(-1, 2).T), shape=(len(border), len(border)))
        count, label = connected_components(graph, directed=False)
        if count > 256 or len(edges) > len(retained.faces) * 0.025:
            raise ValueError("Too many open boundaries.")
        for part in range(count):
            points = retained.vertices[border[label == part]]
            if len(points) > 96 or np.ptp(points, axis=0).max() > extent * 0.065:
                raise ValueError("Openings are too large to close safely.")
    ms = ml.MeshSet()
    ms.add_mesh(ml.Mesh(retained.vertices, retained.faces.astype(np.int32)))
    if len(edges):
        ms.meshing_close_holes(maxholesize=96, selfintersection=True)
    ms.meshing_repair_non_manifold_vertices(vertdispratio=0.01)
    topology = ms.get_topological_measures()
    if not topology["is_mesh_two_manifold"] or topology["boundary_edges"]:
        raise ValueError("The remaining surface has openings or non-manifold edges.")
    ms.compute_selection_by_self_intersections_per_face()
    g = ms.current_mesh()
    if g.selected_face_number():
        raise ValueError("The repaired surface would self-intersect.")
    out = trimesh.Trimesh(g.vertex_matrix().astype(np.float32), g.face_matrix(), process=False)
    n = len(retained.faces)
    if (
        len(out.faces) < n
        or not out.is_volume
        or not out.is_winding_consistent
        or not 0.36 < out.area / mesh.area < 0.66
        or out.volume <= max(1.8 * abs(mesh.volume), 0.009 * out.area * extent)
        or np.max(np.abs(out.bounds - mesh.bounds)) > extent * 0.002
        or np.max(np.abs(out.triangles[:n] - retained.triangles)) > extent * 0.001
        or np.sum(out.area_faces[n:]) > 0.015 * out.area
    ):
        raise ValueError("The candidate would change too much of the silhouette.")
    return out


def _encode(doc, binary, p, retained, outer):
    """Preserve split UV corners. Only tiny cap faces need new local UVs."""
    n = len(retained)
    pairs = np.column_stack([retained.ravel(), outer.faces[:n].ravel()])
    key, inv = np.unique(pairs, axis=0, return_inverse=True)
    old, vertex = key.T
    attrs = {name: accessor(doc, binary, idx)[old].copy() for name, idx in p["attributes"].items()}
    attrs["POSITION"] = outer.vertices[vertex]
    triangles = inv.reshape(-1, 3)
    caps = outer.faces[n:]
    if len(caps):
        from scipy.spatial import cKDTree

        # A cap can cross multiple atlas charts. Fit each patch inside its
        # nearest retained triangle's UV island to avoid long colour streaks.
        ids = cKDTree(outer.triangles_center[:n]).query(outer.triangles_center[n:])[1]
        added = np.arange(len(old), len(old) + caps.size).reshape(-1, 3)
        for name, arr in attrs.items():
            if name == "POSITION":
                extra = outer.vertices[caps.ravel()]
            elif name == "NORMAL":
                extra = np.repeat(outer.face_normals[n:], 3, axis=0)
            else:
                extra = arr[triangles[ids]].reshape(-1, arr.shape[1])
            attrs[name] = np.vstack([arr, extra])
        triangles = np.vstack([triangles, added])
    chunks = []
    for view in doc["bufferViews"]:
        start = view.get("byteOffset", 0)
        chunks.append(binary[start : start + view["byteLength"]])
    for name, value in list(attrs.items()) + [("indices", triangles.ravel())]:
        idx = p["indices"] if name == "indices" else p["attributes"][name]
        a = doc["accessors"][idx]
        view = doc["bufferViews"][a["bufferView"]]
        view.pop("byteStride", None)
        a.pop("byteOffset", None)
        a["count"] = len(value)
        if name == "indices":
            a["componentType"] = 5125
            value = value.astype("<u4")
        else:
            value = value.astype("<f4")
        for key, fn in [("min", np.min), ("max", np.max)]:
            if key in a or name == "POSITION":
                a[key] = np.atleast_1d(fn(value, axis=0)).tolist()
        chunks[a["bufferView"]] = value.tobytes(order="C")
    out = bytearray()
    for view, chunk in zip(doc["bufferViews"], chunks):
        out.extend(bytes(-len(out) % 4))
        view.update(byteOffset=len(out), byteLength=len(chunk))
        out.extend(chunk)
    doc["buffers"][0]["byteLength"] = len(out)
    out.extend(bytes(-len(out) % 4))
    header = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    header += b" " * (-len(header) % 4)
    return (
        struct.pack("<4sIIII", b"glTF", 2, 28 + len(out) + len(header), len(header), 0x4E4F534A)
        + header
        + struct.pack("<II", len(out), 0x004E4942)
        + out
    )


def describe(report, default='checked'):
    if report['applied']:
        method = 'repaired'
    elif report.get('opposing_surface_fraction', 0) >= .82 or report.get('reason'):
        method = 'review'
    else:
        method = default
    return dict(report, method=method)


def prepare(source: Path, destination: Path) -> dict:
    """Stage an optional replacement in this job. Never alter the input GLB."""
    if destination.exists() or destination.is_symlink() or source.is_symlink():
        raise ValueError("Expected a new private destination and regular source file.")
    report = {"applied": False}
    try:
        if not _eligible(validate_glb(source)):
            return report
        doc, binary = read(source)
        primitive = doc["meshes"][0]["primitives"][0]
        v = accessor(doc, binary, primitive["attributes"]["POSITION"])
        f = accessor(doc, binary, primitive["indices"]).reshape(-1, 3)
        if len(f) < 100 or len(f) > 2_000_000 or not np.isfinite(v).all() or f.max() >= len(v):
            return report
        score = _shell_fraction(v, f)
        report["opposing_surface_fraction"] = score
        if score < 0.82:
            return report
        import pymeshlab as ml
        import trimesh

        mesh = trimesh.Trimesh(vertices=v.copy(), faces=f.copy())
        if len(f) != len(mesh.faces) or not np.array_equal(v[f], mesh.triangles):
            return report
        try:
            keep = _visible(mesh, ml)
            _trim(mesh, keep)
            outer = _closed_surface(mesh, keep, ml)
        except ml.PyMeshLabException as error:
            raise ValueError(f"MeshLab could not separate the wall safely. {error}") from error
        payload = _encode(doc, binary, primitive, f[keep], outer)
    except (
        ImportError,
        RuntimeError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        ArithmeticError,
        MemoryError,
    ) as error:
        LOG.warning("Legacy shell cleanup declined: %s", error)
        return {**report, "reason": str(error)}
    with destination.open("xb") as stream:
        stream.write(payload)
    return dict(
        report,
        applied=True,
        removed_inner_triangles=int((~keep).sum()),
        cap_triangles=len(outer.faces) - int(keep.sum()),
        exterior_triangles=len(outer.faces),
    )
