"""Regression: a fitted narrow A-pose remains animatable without accepting vertical arms."""
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from humanoid_mapping import infer_positions
data=json.loads(Path(__file__).with_suffix('.json').read_text())
points={b['name']:b['head'] for b in data};parents={b['name']:b['parent'] for b in data}
mapping=infer_positions(points,parents,(0,0,0),(1,1.8,1))
assert mapping.get('left_arm')=='bone_7' and mapping.get('right_forearm')=='bone_27'
assert mapping.get('right_hand')=='bone_28' and mapping.get('left_leg')=='bone_44'



# Two different proportions: slim upper arms in the prediction, then a
# shoulder closer to the pelvis axis when frontal landmarks are applied.
def arm_pose(shoulder, elbow, wrist):
    pose = {name: list(point) for name, point in points.items()}
    for sign, start in ((1, 7), (-1, 26)):
        for i, x in enumerate((shoulder, elbow, wrist)):
            pose[f'bone_{start+i}'][0] = sign * x * 1.8
    return pose


def identify(pose, hierarchy=parents):
    return infer_positions(pose, hierarchy, (0, 0, 0), (1, 1.8, 1))


narrow = arm_pose(.083, .126, .169)
fitted = arm_pose(.066, .118, .166)
# Paired frontal targets with the root slightly off the midline. Both
# forearms reach just under 4% of height after the wrist adjustment.
offset = arm_pose(.058, .118, .1578)
for i, x in enumerate((.0704, .1417, .1815)):
    offset[f'bone_{26+i}'][0] = -x * 1.8
# Keep the upper body fixed while moving the pelvis to either side. An
# individual shoulder can be close to the pelvic axis even with normal width.
asymmetric = arm_pose(.0646, .130, .1715)
asymmetric['bone_26'][0] = -.0604 * 1.8
for step in range(-20, 21):
    translated = {**asymmetric, 'bone_0': [step * .001 * 1.8, *points['bone_0'][1:]]}
    assert identify(translated) == mapping
    assert infer_positions(translated, parents, (0, 0, 0), (1, 1.8, 1), narrow_only=True) == mapping
asymmetric['bone_0'][0] = .011 * 1.8
for pose in (narrow, fitted, offset, asymmetric):
    assert identify(pose) == mapping
    # Neither the absolute size nor the origin should determine acceptance.
    shifted = {k: (x * .5 + 2, y * .5 - 1, z * .5) for k, (x, y, z) in pose.items()}
    assert infer_positions(shifted, parents, (0, -1, 0), (1, -.1, 1)) == mapping
    advanced = pose.copy()
    tree = parents.copy()
    for elbow, wrist in [('bone_8', 'bone_9'), ('bone_27', 'bone_28')]:
        twist = elbow + '_StudioTwist'
        tree[twist] = elbow
        advanced[twist] = [(a + b) / 2 for a, b in zip(pose[elbow], pose[wrist])]
    for side, elbow, knee in [('left', 'bone_8', 'bone_45'), ('right', 'bone_27', 'bone_49')]:
        for part, parent in [('elbow', elbow), ('knee', knee)]:
            name = f'Studio_{side}_{part}_bend'
            tree[name] = parent
            advanced[name] = pose[parent]
    assert identify(advanced, tree) == mapping
    assert not identify({**advanced, twist: pose[elbow]}, tree)
    assert not identify(pose, {**parents, 'bone_49': 'bone_7'})
    assert not identify(pose, {**parents, 'bone_25': 'bone_2'})
    assert not identify({**pose, 'extra': pose['bone_8']}, {**parents, 'extra': 'bone_7'})
    assert not identify({**pose, 'bone_9': [pose['bone_9'][0], 1.35, 0]})
    assert not identify({**pose, 'bone_9': [pose['bone_9'][0], 1.15, 0]})

assert not identify(arm_pose(.058, .118, .1578))  # insufficient total shoulder span
assert not identify(arm_pose(.066, .108, .144))  # insufficient total outward reach
assert not identify(arm_pose(.066, .128, .161))  # too little forearm separation
assert not identify(arm_pose(.10, .10, .10))  # vertical
assert not identify(arm_pose(.085, .115, .165))  # too little elbow separation
assert not identify(arm_pose(.083, .126, .10))  # inward wrist
assert not identify(arm_pose(.05, .103, .155))  # shoulder too close to the axis
assert not identify(points, {**parents, 'bone_49': 'bone_7'})
print('PASS: ordinary, narrow and fitted A-poses, ambiguous and invalid limb rejection')
