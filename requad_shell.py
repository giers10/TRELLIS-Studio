"""Conservative duplicate-wall removal for ReQuad's private input mesh."""
from mathutils.bvhtree import BVHTree
from mathutils import Vector
import bmesh


def strip_inner_shell(bm):
    """Only collapse an entire, oppositely wound, nearly identical inner skin.

    A single connected mesh, open surface, several parts, or a visibly smaller
    enclosed object is not a match. Keep clothing and intentional cavities by
    switching off the check in Prepare.
    """
    if len(bm.faces)<100 or any(not e.is_manifold or not e.is_contiguous for e in bm.edges):
        return 0
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.normal_update()
    components=[]
    unseen=set(bm.verts)
    while unseen:
        if len(components)==2:
            return 0
        stack=[unseen.pop()]
        members=[]
        while stack:
            v=stack.pop()
            members.append(v)
            for e in v.link_edges:
                u=e.other_vert(v)
                if u in unseen:
                    unseen.remove(u)
                    stack.append(u)
        components.append(members)
    if len(components)!=2:
        return 0
    def box(points):
        return [Vector(tuple(fn(v.co[i] for v in points) for i in range(3))) for fn in (min,max)]
    def describe(members):
        faces={f for v in members for f in v.link_faces}
        lo,hi=box(members)
        centre=(lo+hi)*.5
        volume=sum(f.calc_area()*f.normal.dot(f.calc_center_median()-centre) for f in faces)/3
        return volume, members, faces, lo, hi
    (v1,outer,faces,lo,hi),(v2,inner,inside,a,b)=sorted(map(describe,components),key=lambda c:-c[0])
    if v1<=0 or not .72 < -v2/v1 < 1:
        return 0
    size=max(hi-lo)
    margin=.012*size
    if any(not (0<a[i]-lo[i]<margin and 0<hi[i]-b[i]<margin) for i in range(3)):
        return 0
    if not .76<sum(f.calc_area() for f in inside)/sum(f.calc_area() for f in faces)<1.12:
        return 0
    tree=BVHTree.FromPolygons([v.co.copy() for v in bm.verts],
               [[v.index for v in f.verts] for f in faces],all_triangles=True)
    # Check every vertex on the inner surface. Refuse disjoint parts, thick
    # linings and open cavities. Tiny contact ambiguities keep both walls.
    matches=0
    for v in inner:
        point,normal,index,gap=tree.find_nearest(v.co,margin)
        if point is None or gap<1e-6*size or normal.dot(v.co-point)>=0:
            return 0
        if normal.dot(v.normal)<-.5:
            matches+=1
    if matches<len(inner)*.95:
        return 0
    count=len(inside)
    bmesh.ops.delete(bm,geom=inner,context='VERTS')
    return count
