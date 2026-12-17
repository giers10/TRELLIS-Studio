"""Build detachable humanoid profile variants in Studio's Blender worker."""

from collections import Counter, defaultdict
import math
from statistics import median

import bpy
from humanoid_mapping import BEND_JOINTS

_SIDES = ('left', 'right')
_MIN_FINGER_WEIGHT = 0.12
_PROFILES = ('advanced',)
_BODY_PARENTS = {
    'root': None,
    'spine_1': 'root',
    'spine_2': 'spine_1',
    'spine': 'spine_2',
    'neck': 'spine',
    'head': 'neck',
}
for _side in _SIDES:
    _BODY_PARENTS.update({
        f'{_side}_clavicle': 'spine',
        f'{_side}_arm': f'{_side}_clavicle',
        f'{_side}_forearm': f'{_side}_arm',
        f'{_side}_hand': f'{_side}_forearm',
        f'{_side}_leg': 'root',
        f'{_side}_shin': f'{_side}_leg',
        f'{_side}_foot': f'{_side}_shin',
        f'{_side}_toe': f'{_side}_foot',
    })


def _ancestor(bone, names):
    parent = bone.parent
    while parent is not None:
        if parent.name in names:
            return parent.name
        parent = parent.parent
    return None


def _body_mapping(arm, mapping):
    body = {role: mapping.get(role) for role in _BODY_PARENTS}
    retained = set(body.values())
    bones = arm.data.bones
    if None in retained or len(retained) != len(body) or any(name not in bones for name in retained):
        raise ValueError('This profile requires 22 distinct humanoid joints. Check the joint landmarks.')
    for role, parent in _BODY_PARENTS.items():
        if _ancestor(bones[body[role]], retained) != body.get(parent):
            raise ValueError('The humanoid joint hierarchy is incompatible with this profile. Check the joint landmarks.')
    return body


def verified_landmark_body(arm, options, report):
    """Reuse the pre-fit roles only for the verified skeleton and requested landmarks."""
    from rig_joint_placement import landmark_anchors

    error = 'The verified landmark placement does not match this skeleton. Check the rig landmarks.'
    try:
        if (report['applied'] is not True or report['final_rig_verification']['passed'] is not True
                or any(report[key] != options[key] for key in ('landmarks', 'height_m', 'offset_m'))):
            raise ValueError(error)
        mapping = report['mapping']
        if not isinstance(mapping, dict) or not all(isinstance(name, str) for name in mapping.values()):
            raise ValueError(error)
        # Some older predictions only identify the joints needed for placement.
        # Leave those to the ordinary full-body inference path.
        if not _BODY_PARENTS.keys() <= mapping.keys():
            return None
        body = _body_mapping(arm, mapping)
        bones = list(arm.data.bones)
        anchors = landmark_anchors([bone.name for bone in bones], body)
        tolerance = max(.002, options['height_m'] * .003)
        for key, index in anchors.items():
            anchor = report['anchors'][key]
            bone = bones[index // 2]
            endpoint = 'tail' if index % 2 else 'head'
            point = arm.matrix_world @ (bone.tail_local if index % 2 else bone.head_local)
            if (anchor['bone'] != bone.name or anchor['endpoint'] != endpoint
                    or not math.dist(point, anchor['after']) <= tolerance):
                raise ValueError(error)
        return body
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(error) from exc


def _finger_mapping(bones, body):
    fingers = {}
    for side in _SIDES:
        roots = sorted(bones[body[f'{side}_hand']].children, key=lambda bone: bone.name)
        if len(roots) != 5:
            raise ValueError('Articulated fingers require five separate finger chains per hand. Choose rigid hands for this model.')
        for finger, bone in enumerate(roots):
            for segment in range(3):
                if bone.length < 1e-6:
                    raise ValueError('A finger joint is too short to articulate. Choose rigid hands or check the rig.')
                fingers[f'{side}_finger_{finger}_{segment}'] = bone.name
                if segment < 2:
                    if len(bone.children) != 1:
                        raise ValueError('Articulated fingers require three joints per finger. Choose rigid hands for this model.')
                    bone = bone.children[0]
    return fingers


def _finger_regions(bones, fingers):
    result = {}
    for side in _SIDES:
        for index in range(5):
            role = f'{side}_finger_{index}_'
            chain = tuple(fingers[f'{role}{segment}'] for segment in range(3))
            start = bones[chain[0]].head_local.copy()
            end = bones[chain[-1]].tail_local.copy()
            axis = end - start
            if axis.length_squared < 1e-12:
                raise ValueError('The finger geometry does not match the skeleton. Choose rigid hands.')
            result[(side, index)] = (chain, start, axis / axis.length_squared)
    return result


def _distal_mesh(arm, mesh, matrix, body, regions, geometry_hits, support=None):
    """Detect actual mesh connections beyond the palm and normal finger webs."""
    from mathutils import Vector

    bones = arm.data.bones
    heel = (bones[body['left_foot']].head_local + bones[body['right_foot']].head_local) * 0.5
    height = (bones[body['head']].head_local - heel).length
    if not math.isfinite(height) or height <= 0.0:
        raise ValueError('The finger geometry does not match the skeleton. Choose rigid hands.')
    radius = height * 0.017
    margin = height * 0.0035
    weld = 1 / (height * 1e-6)
    points = [matrix @ vertex.co for vertex in mesh.data.vertices]
    for side in _SIDES:
        digits = {}
        endpoints = []
        for finger, (chain, start, direction) in regions.items():
            if finger[0] != side:
                continue
            segments = []
            shift = start - bones[chain[0]].head_local
            for name in chain:
                head, tail = bones[name].head_local + shift, bones[name].tail_local + shift
                axis = tail - head
                endpoints.extend((head, tail))
                # Imported leaf tails can fall short of the fingertip. Allow a
                # small overhang when comparing distances between neighboring digits.
                if name == chain[-1]:
                    axis += axis.normalized() * (radius * 0.5)
                segments.append((head, axis, 1 / axis.length_squared))
            digits[finger] = (start, direction, segments)
        low = Vector(min(endpoint[i] for endpoint in endpoints) - radius for i in range(3))
        high = Vector(max(endpoint[i] for endpoint in endpoints) + radius for i in range(3))
        crop = {}
        tags = {}
        for index, point in enumerate(points):
            if any(point[i] < low[i] or point[i] > high[i] for i in range(3)):
                continue
            ranked = []
            for finger, (start, direction, segments) in digits.items():
                distances = []
                for head, axis, inverse in segments:
                    delta = point - head
                    projection = min(1.0, max(0.0, delta.dot(axis) * inverse))
                    distances.append((delta - axis * projection).length)
                ranked.append((min(distances), finger, (point - start).dot(direction)))
            ranked.sort()
            nearest, finger, depth = ranked[0]
            if depth <= 0.50 or nearest > radius:
                continue
            # Include ambiguous points in the graph. They may form a real bridge
            # even when none can be confidently assigned to either digit.
            # glTF splits shared positions at UV and normal seams.
            key = tuple(round(value * weld) for value in point)
            crop[index] = key
            if ranked[1][0] - nearest < margin:
                continue
            if depth > 0.67:
                tags[key] = finger
            elif support is not None:
                # A wrist adjustment may push the last pivot past the actual
                # fingertip. Require spatial and skin evidence for the same digit.
                tip = regions[finger][0][-1]
                group = mesh.vertex_groups.get(tip)
                if group and any(g.group == group.index and g.weight > .5 for g in mesh.data.vertices[index].groups):
                    support[finger][key] = point
        graph = defaultdict(set)
        for edge in mesh.data.edges:
            a, b = (crop.get(index) for index in edge.vertices)
            if a is not None and b is not None and a != b:
                graph[a].add(b)
                graph[b].add(a)
        visited = set()
        for start in tags:
            if start in visited:
                continue
            stack = [start]
            visited.add(start)
            evidence = Counter()
            while stack:
                node = stack.pop()
                if node in tags:
                    evidence[tags[node]] += 1
                adjacent = graph[node] - visited
                stack.extend(adjacent)
                visited.update(adjacent)
            confirmed = {finger for finger, count in evidence.items() if count >= 3}
            if len(confirmed) > 1:
                raise ValueError('The hand mesh appears joined between fingers. Choose rigid hands for this model.')
            geometry_hits.update(confirmed)


def _fit_fingers(arm, meshes, body, regions):
    """Plan a small axial translation for overextended fingers, without editing the rig."""
    if not regions:
        return {}
    bones = arm.data.bones
    inverse = arm.matrix_world.inverted_safe()
    hits = set()
    support = defaultdict(dict)
    for mesh in meshes:
        _distal_mesh(arm, mesh, inverse @ mesh.matrix_world, body, regions, hits, support)
    missing = regions.keys() - hits
    shifts = {}
    for finger in sorted(missing):
        chain, start, direction = regions[finger]
        tip = bones[chain[-1]]
        axis = direction.normalized()
        offsets = [(point - tip.head_local).dot(axis) for point in support[finger].values()
                   if (point - tip.head_local).length < 1.6 * tip.length]
        # Distinct positions must lie behind this pivot. Keep all segment
        # lengths and angles, placing the supported tip inside its last bone.
        if len(offsets) < 8 or median(offsets) >= 0:
            continue
        distance = min(.75 * tip.length, .25 * tip.length - median(offsets))
        shift = -axis * distance
        regions[finger] = chain, start + shift, direction
        shifts.update(dict.fromkeys(chain, shift))
    if shifts:
        # Recheck the entire hand, including welded seams and bridges,
        # with exactly the same geometry thresholds as for an unmodified rig.
        hits.clear()
        for mesh in meshes:
            _distal_mesh(arm, mesh, inverse @ mesh.matrix_world, body, regions, hits)
    if regions.keys() - hits:
        raise ValueError('Five separate finger regions could not be confirmed in the mesh. Choose rigid hands for this model.')
    return shifts


def _deformation_target(bone, retained, hands, forearms):
    if bone.name in retained:
        return bone.name
    parent = _ancestor(bone, retained)
    if any(child.name in retained for child in bone.children_recursive):
        return parent
    if parent in hands:
        # Fingers and other compact hand descendants may move with the hand.
        hand = hands[parent]
        limit = max(hand.length * 4, forearms[parent].length * 1.2)
        if (bone.tail_local - hand.head_local).length <= limit:
            return parent
    return None


def _check_mesh(arm, mesh):
    modifiers = [modifier for modifier in mesh.modifiers if modifier.type == 'ARMATURE']
    if (len(modifiers) != 1 or modifiers[0].object != arm or not modifiers[0].use_vertex_groups
            or modifiers[0].use_bone_envelopes or modifiers[0].vertex_group):
        raise ValueError('Profiles require each mesh to follow one armature through its vertex weights.')
    if mesh.data.users > 1:
        raise ValueError('Profiles require an independent mesh for each skin. Duplicate shared mesh data before rigging.')


def _twist_specs(bones, body):
    specs = {}
    for side in _SIDES:
        forearm = bones[body[f'{side}_forearm']]
        hand = bones[body[f'{side}_hand']]
        head = forearm.head_local.copy()
        axis = hand.head_local - head
        if axis.length_squared < 1e-12:
            raise ValueError('The elbow and wrist coincide. Check the joint landmarks.')
        if len(forearm.name.encode('utf-8')) > 45:
            name = f'Studio_{side}_forearm_twist'
        else:
            name = f'{forearm.name}_StudioTwist'
        if name in bones:
            raise ValueError('The source armature already contains a Studio twist bone.')
        specs[side] = (name, forearm.name, head, axis)
    return specs


def _transfer_twist(weights, point, spec):
    name, forearm, start, axis = spec
    t = (point - start).dot(axis) / axis.length_squared
    factor = min(1.0, max(0.0, (t - 0.15) / 0.75))
    factor = factor * factor * (3.0 - 2.0 * factor)
    if factor <= 0.0:
        return
    redistributed = weights[forearm] * factor
    weights[name] = redistributed
    weights[forearm] -= redistributed


def _bend_specs(bones, body):
    specs = {}
    for role, chain in BEND_JOINTS.items():
        upper, joint, end = [bones[body[key]] for key in chain]
        pivot = joint.head_local.copy()
        incoming = pivot - upper.head_local
        outgoing = end.head_local - pivot
        span = min(incoming.length, outgoing.length)
        name = 'Studio_' + role
        if span < 1e-6 or (incoming + outgoing).length < span * .5 or name in bones:
            raise ValueError('Cannot place the bend helpers. Check the joint positions and bone names.')
        specs[role] = (name, upper.name, joint.name, pivot, outgoing, span)
    return specs


def _transfer_bend(weights, point, spec):
    # Redistribute only the two adjoining bones' influence, with a smooth
    # radial falloff around their joint. Keep clothing and unrelated groups.
    name, upper, joint, pivot, _, span = spec
    t = min(1., (point - pivot).length / (.45 * span))
    share = .8 * (1. - t * t * (3. - 2. * t))
    if share > 0:
        weights[name] = share * (weights.get(upper, 0.) + weights.get(joint, 0.))
        for bone in (upper, joint):
            if bone in weights:
                weights[bone] *= 1. - share


def _rebalance_finger_bases(arm, plans, regions, peaks):
    """Repair a weak first phalanx only from its own well-weighted neighbour.

    Work on the final four-influence plan, after checking digit separation.
    Missing chains, unweighted bones and ambiguous geometry still fail closed.
    """
    repaired = {}
    for chain, start, _ in regions.values():
        base, middle, tip = chain
        if not (0 < peaks[base] < _MIN_FINGER_WEIGHT
                and min(peaks[middle], peaks[tip]) >= _MIN_FINGER_WEIGHT):
            continue
        span = arm.data.bones[middle].head_local - arm.data.bones[base].head_local
        if span.length_squared < 1e-12:
            continue
        candidates = []
        support = set()
        for mesh, _, plan in plans:
            matrix = arm.matrix_world.inverted_safe() @ mesh.matrix_world
            for index, row in enumerate(plan):
                # Transfer from the dominant middle segment only. Never
                # evict a fourth influence or borrow from a neighbouring digit.
                if row[0][0] != middle or row[0][1] <= .5:
                    continue
                weights = dict(row)
                if base not in weights and len(weights) == 4:
                    continue
                offset = matrix @ mesh.data.vertices[index].co - start
                t = offset.dot(span) / span.length_squared
                if not 0 < t < 1:
                    continue
                radial = (offset - t * span).length / span.length
                # Smooth taper at the two joint centres and off the bone axis.
                blend = min(1., t / .25, (1. - t) / .55, (.85 - radial) / .4)
                if blend <= 0:
                    continue
                share = .75 * blend * blend * (3. - 2. * blend)
                transfer = weights[middle] * share
                weights[middle] -= transfer
                weights[base] = weights.get(base, 0.) + transfer
                if weights[base] >= _MIN_FINGER_WEIGHT:
                    support.add(tuple(round(v / span.length, 4) for v in offset))
                candidates.append((plan, index, weights))
        # Count geometrically distinct positions, not UV seam duplicates.
        if len(support) < 3:
            continue
        for plan, index, weights in candidates:
            plan[index] = tuple(sorted(weights.items(), key=lambda item: (-item[1], item[0])))
        previous = peaks[base]
        peaks[base] = max(weights[base] for _, _, weights in candidates)
        repaired[base] = dict(donor=middle, vertices=len(candidates),
                              peak_before=previous, peak_after=peaks[base])
    return repaired


def _plan_mesh(arm, mesh, body, destinations, twist_specs, finger_peaks, bends):
    _check_mesh(arm, mesh)
    groups = {group.index: group.name for group in mesh.vertex_groups}
    bones = arm.data.bones
    deform = {bone.name for bone in bones if bone.use_deform}
    bone_groups = [name for name in groups.values() if name in bones]
    matrix = arm.matrix_world.inverted_safe() @ mesh.matrix_world
    plan = []
    for vertex in mesh.data.vertices:
        weights = {}
        for entry in vertex.groups:
            name = groups[entry.group]
            if name not in deform:
                continue
            if not math.isfinite(entry.weight) or entry.weight < 0:
                raise ValueError('The source contains invalid skin weights.')
            if entry.weight <= 0:
                continue
            keep = destinations[name]
            if keep is None:
                raise ValueError(
                    f'The weighted bone {name} belongs to an unsupported branch. Use Auto to preserve it.'
                )
            weights[keep] = weights.get(keep, 0.0) + entry.weight
        if bends:
            point = matrix @ vertex.co
            for spec in bends.values():
                if spec[1] in weights or spec[2] in weights:
                    _transfer_bend(weights, point, spec)
        for spec in twist_specs.values():
            if spec[1] in weights:
                _transfer_twist(weights, matrix @ vertex.co, spec)
        largest = sorted(
            ((name, weight) for name, weight in weights.items() if weight > 1e-8),
            key=lambda pair: (-pair[1], pair[0]),
        )[:4]
        total = sum(weight for _, weight in largest)
        if not math.isfinite(total) or total <= 0:
            raise ValueError('Every skinned vertex needs at least one usable bone weight. Check the source rig.')
        row = tuple((name, weight / total) for name, weight in largest)
        if finger_peaks:
            for name, weight in row:
                if name in finger_peaks:
                    finger_peaks[name] = max(finger_peaks[name], weight)
        plan.append(row)
    return mesh, bone_groups, plan


def _edit_hierarchy(arm, retained, additional, finger_shifts):
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        bones = arm.data.edit_bones
        parents = {name: _ancestor(bones[name], retained) for name in retained}
        for name, parent in parents.items():
            bone = bones[name]
            if (bone.parent.name if bone.parent else None) != parent:
                head, tail, roll = bone.head.copy(), bone.tail.copy(), bone.roll
                bone.use_connect = False
                bone.parent = bones.get(parent) if parent else None
                bone.head, bone.tail, bone.roll = head, tail, roll
        for bone in list(bones):
            if bone.name not in retained:
                bones.remove(bone)
        for name in finger_shifts:
            bones[name].use_connect = False
        for name, shift in finger_shifts.items():
            bones[name].translate(shift)
        for name, parent, head, tail in additional:
            bone = bones.new(name)
            bone.head = head
            bone.tail = tail
            bone.parent = bones[parent]
            bone.use_connect = False
            bone.use_deform = True
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')


def _apply_weights(arm, mesh, bone_groups, plan):
    for name in bone_groups:
        mesh.vertex_groups.remove(mesh.vertex_groups[name])
    used = {name for weights in plan for name, _ in weights}
    groups = {name: mesh.vertex_groups.new(name=name) for name in sorted(used)}
    for name in used:
        arm.data.bones[name].use_deform = True
    for index, weights in enumerate(plan):
        for name, weight in weights:
            groups[name].add([index], weight, 'REPLACE')


def validate_profile_mapping(arm, mapping, profile):
    """Check the persisted role map against a reimported profiled rig."""
    if profile not in _PROFILES or not isinstance(mapping, dict):
        raise ValueError('The stored rig profile mapping is invalid.')
    if any(not isinstance(name, str) or not name for name in mapping.values()):
        raise ValueError('The stored rig profile contains an invalid bone name.')
    body = _body_mapping(arm, mapping)
    bones = arm.data.bones
    expected = set(body)
    finger_roles = {
        f'{side}_finger_{finger}_{segment}'
        for side in _SIDES for finger in range(5) for segment in range(3)
    }
    has_fingers = bool(finger_roles & mapping.keys())
    if has_fingers:
        expected.update(finger_roles)
    expected.update(f'{side}_forearm_twist' for side in _SIDES)
    if BEND_JOINTS.keys() & mapping.keys():
        expected.update(BEND_JOINTS)
        for role, (_, joint, _) in BEND_JOINTS.items():
            parent = bones[body[joint]]
            helper = bones.get(mapping.get(role, ''))
            if (not helper or helper.name != 'Studio_' + role or helper.parent != parent or helper.children
                    or (helper.head_local - parent.head_local).length > 1e-5):
                raise ValueError('The stored profile contains an invalid elbow or knee helper.')
    if set(mapping) != expected or len(mapping) != len(bones) or set(mapping.values()) != {bone.name for bone in bones}:
        raise ValueError('The stored profile does not match the bones in this model.')
    for side in _SIDES:
        hand = bones[body[f'{side}_hand']]
        if has_fingers:
            for finger in range(5):
                parent = hand
                for segment in range(3):
                    bone = bones[mapping[f'{side}_finger_{finger}_{segment}']]
                    if bone.parent != parent:
                        raise ValueError('The stored profile contains an invalid finger hierarchy.')
                    parent = bone
        if profile == 'advanced':
            forearm = bones[body[f'{side}_forearm']]
            twist = bones[mapping[f'{side}_forearm_twist']]
            span = hand.head_local - forearm.head_local
            anchor = forearm.head_local + span * 0.5
            if (twist.parent != forearm or span.length_squared < 1e-12
                    or (twist.head_local - anchor).length > span.length * 0.02):
                raise ValueError('The stored profile contains an invalid forearm twist joint.')
    return dict(mapping)


def apply_profile(arm, meshes, mapping, profile, articulated_fingers, *, bend_helpers=False):
    """Adapt a private, newly skinned humanoid while retaining its rest geometry."""
    if profile not in _PROFILES:
        raise ValueError('Unknown configurable rig profile.')
    if not meshes:
        raise ValueError('A rig profile needs a skinned humanoid mesh.')
    if arm.animation_data and (arm.animation_data.action or arm.animation_data.nla_tracks):
        raise ValueError('Create a new profile from an unanimated source mesh, then retarget its motions.')
    if type(articulated_fingers) is not bool:
        raise ValueError('The articulated fingers option must be boolean.')
    articulated = articulated_fingers
    body = _body_mapping(arm, mapping)
    bones = arm.data.bones
    fingers = _finger_mapping(bones, body) if articulated else {}
    roles = {**body, **fingers}
    retained = set(roles.values())
    hands = {body[f'{side}_hand']: bones[body[f'{side}_hand']] for side in _SIDES}
    forearms = {body[f'{side}_hand']: bones[body[f'{side}_forearm']] for side in _SIDES}
    destinations = {bone.name: _deformation_target(bone, retained, hands, forearms) for bone in bones}
    if type(bend_helpers) is not bool:
        raise ValueError('Bend helpers must be a boolean.')
    bends = _bend_specs(bones, body) if bend_helpers else {}
    if any(mesh.vertex_groups.get(spec[0]) for mesh in meshes for spec in bends.values()):
        raise ValueError('A Studio bend helper conflicts with an existing vertex group.')
    twist_specs = _twist_specs(bones, body)
    if any(mesh.vertex_groups.get(spec[0]) for mesh in meshes for spec in twist_specs.values()):
        raise ValueError('A Studio twist bone name conflicts with a source vertex group.')
    regions = _finger_regions(bones, fingers) if articulated else {}
    peaks = dict.fromkeys(fingers.values(), 0.)
    plans = [_plan_mesh(arm, mesh, body, destinations, twist_specs, peaks, bends) for mesh in meshes]
    finger_shifts = _fit_fingers(arm, meshes, body, regions)
    repaired = _rebalance_finger_bases(arm, plans, regions, peaks)
    if any(peak < _MIN_FINGER_WEIGHT for peak in peaks.values()):
        raise ValueError('Each finger joint needs usable mesh weights. Choose rigid hands for this model.')
    additional = [(name, parent, head + axis * 0.5, head + axis * 0.9)
                  for name, parent, head, axis in twist_specs.values()]
    bend_names = {role: spec[0] for role, spec in bends.items()}
    if bends:
        used = {name for _, _, plan in plans for weights in plan for name, _ in weights}
        if set(bend_names.values()) - used:
            raise ValueError('No usable skin weights at one or more elbows or knees. Check placement or disable bend helpers.')
        additional.extend((name, joint, pivot, pivot + axis * .25)
                          for name, _, joint, pivot, axis, _ in bends.values())
        roles.update(bend_names)
    _edit_hierarchy(arm, retained, additional, finger_shifts)
    twists = {side: spec[0] for side, spec in twist_specs.items()}
    roles.update({f'{side}_forearm_twist': name for side, name in twists.items()})
    for mesh, groups, weights in plans:
        _apply_weights(arm, mesh, groups, weights)
    bpy.context.view_layer.update()
    return validate_profile_mapping(arm, roles, profile), {
        'profile': profile,
        'articulated_fingers': bool(articulated),
        'joint_count': len(arm.data.bones),
        'max_influences': 4,
        'twists': twists,
        **({'bends': bend_names} if bends else {}),
        **({'finger_repairs': repaired} if repaired else {}),
        **({'fitted_fingers': [chain[0] for chain, _, _ in regions.values()
                               if chain[0] in finger_shifts]} if finger_shifts else {}),
    }
