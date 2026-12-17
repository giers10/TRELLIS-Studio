"""Protect UniRig skin inference from hollow double walls on TRELLIS meshes.

All operations are on the inference proxy. The original textured model and
predicted joint positions remain in their exact Blender world frame.
"""
import numpy as np

_MIN_SHELL_FRACTION = .65


def _shell_fraction(vertices, faces):
    """Estimate opposing thin walls by area rather than triangle density."""
    from scipy.spatial import cKDTree

    extent = float(np.ptp(vertices, axis=0).max())
    if extent <= 0 or len(faces) < 100:
        return 0.
    if not np.isfinite(extent) or faces.min() < 0 or faces.max() >= len(vertices):
        return 0.
    centered = vertices - (vertices.min(0) + np.ptp(vertices, axis=0) / 2)
    a, b, c = np.moveaxis((centered / extent)[faces], 1, 0)
    normal = np.cross(b - a, c - a)
    area = np.linalg.norm(normal, axis=1)
    total = area.sum(dtype=np.float64)
    if total < 1e-8:
        return 0.
    # A thin skin encloses very little signed volume relative to area.
    if abs(np.sum(a * normal, dtype=np.float64)) / (3 * total) > .008:
        return 0.
    normal /= area[:, None].clip(min=1e-12)
    centers = (a + b + c) / 3
    samples = np.searchsorted(np.cumsum(area, dtype=np.float64), np.linspace(.001, .999, 4096) * total)
    distances, neighbors = cKDTree(centers).query(centers[samples], k=20)
    opposite = (normal[neighbors] * normal[samples, None]).sum(2) < -.65
    close = (distances > 1e-5) & (distances < .012)
    hit = np.any(close & opposite, axis=1)
    if hit.mean() < _MIN_SHELL_FRACTION:
        # On a reduced mesh, the nearest point of the opposite wall can be
        # close even when the center of its triangle is far from this sample.
        # Limit the more expensive test to unmatched samples and the same
        # twenty candidate faces. No all-pairs mesh queries are needed.
        from trimesh.triangles import closest_point
        rows, cols = np.nonzero(~hit[:, None] & opposite)
        if rows.size:
            ids = neighbors[rows, cols]
            triangles = np.stack((a[ids], b[ids], c[ids]), axis=1).astype(float)
            points = centers[samples[rows]].astype(float)
            gap = np.linalg.norm(points - closest_point(triangles, points), axis=1)
            hit[rows[(gap > 1e-5) & (gap < .012)]] = True
    return float(hit.mean())


def _outer_surface(mesh, pitch):
    """Seal pinholes, discard internal walls, and triangulate only the exposed faces."""
    from scipy import ndimage
    import fast_simplification
    import trimesh

    # Trimesh subdivides each triangle into four until its longest edge
    # fits half a cell. Thin slivers can otherwise exhaust memory here.
    longest = np.max(mesh.edges_unique_length[mesh.edges_unique_inverse].reshape(-1, 3), axis=1)
    levels = np.ceil(np.log2(np.maximum(1., longest / (pitch * .5))))
    if np.exp2(2 * levels).sum() > 8_000_000:
        return None
    grid = mesh.voxelized(pitch=pitch)
    raw = np.pad(grid.matrix, 3)
    filled = ndimage.binary_fill_holes(ndimage.binary_closing(raw, iterations=2))
    if filled.sum() < raw.sum() * 1.25:
        return None
    faces = []
    for axis in range(3):
        n = np.eye(3, dtype=int)[axis]
        u, v = np.roll(n, 1), np.roll(n, 2)
        for sign in (-1, 1):
            exposed = filled & ~np.roll(filled, -sign, axis=axis)
            corner = np.argwhere(exposed) + (n if sign > 0 else 0)
            corners = np.stack([corner, corner + u, corner + u + v, corner + v], axis=1)
            if sign < 0:
                corners = corners[:, ::-1]
            faces.append(corners[:, [[0, 1, 2], [0, 2, 3]], :].reshape(-1, 3))
    points, indices = np.unique(np.vstack(faces), axis=0, return_inverse=True)
    # Three cells of padding and half a cell from center to lower corner.
    xyz = (points - 3.5) * pitch + grid.transform[:3, 3]
    surface = trimesh.Trimesh(xyz, indices.reshape(-1, 3), process=False)
    trimesh.smoothing.filter_taubin(surface, lamb=.6, nu=.55, iterations=16)
    if len(surface.faces) > 15000:
        vertices, triangles = fast_simplification.simplify(
            surface.vertices.copy(), surface.faces.copy(), target_count=15000)
        surface = trimesh.Trimesh(vertices, triangles)
    return surface


def exterior_proxy(vertices, faces, proxy):
    """Return (proxy, report) for the skin stage. Keep the ordinary proxy by default."""
    try:
        return _try_exterior(vertices, faces, proxy)
    except (ValueError, IndexError, ArithmeticError, np.linalg.LinAlgError, RuntimeError, MemoryError) as error:
        # This optimization is optional. If a pathological surface cannot
        # be reconstructed, use the already validated Blender proxy.
        return proxy, dict(applied=False, opposing_surface_fraction=None, fallback=type(error).__name__)


def _try_exterior(vertices, faces, proxy):
    import trimesh

    fraction = _shell_fraction(vertices, faces)
    report = dict(applied=False, opposing_surface_fraction=fraction)
    if fraction < _MIN_SHELL_FRACTION:
        return proxy, report
    mesh = trimesh.Trimesh(vertices, faces)
    pitch = float(mesh.extents.max()) / 160
    surface = _outer_surface(mesh, pitch)
    if surface is None or len(surface.vertices) < 64:
        return proxy, report
    # Decline changes that lose body parts, enclose no new volume, or fail
    # to remove a substantial proportion of duplicate inner faces.
    if (surface.volume <= 1.5 * abs(mesh.volume)
            or not .18 < surface.area / mesh.area < .84
            or np.max(np.abs(surface.bounds - mesh.bounds)) > pitch * 3):
        return proxy, report
    result = dict(vertices=surface.vertices.astype(np.float32), faces=surface.faces.astype(np.int32),
                  normals=surface.vertex_normals.astype(np.float32))
    if not all(np.isfinite(array).all() for array in result.values()):
        return proxy, report
    report.update(applied=True, vertices=len(surface.vertices), triangles=len(surface.faces))
    return result, report
