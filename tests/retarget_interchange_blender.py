"""Exhaustive real-rig retargeting interchange verification across:
- Chimera Kit (Biped 58-bone & Human 23-bone, Walk / Punch / Jump procedural motions)
- Mixamo FBX (TEST/Sad Walk.fbx, both normalized and raw 0.01 scale, plus FBX export/import)
- Rigify (Generated Human 706-bone and Basic Human 222-bone)
- CloudRig (Generated META-Cloud_Human 474-bone and META-Sintel 1539-bone)

Verifies all 12 directed pairs (everyone talks to everyone), multi-hop round trips
(Chimera -> Rigify -> Chimera -> Mixamo -> CloudRig -> Mixamo -> Rigify), and
arm/leg mode combinations (BOTH, IK, FK) measured directly on evaluated DEFORM bones.
"""
import json
import math
from pathlib import Path
import sys
import bpy
import addon_utils
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import chimera_kit as cs
from chimera_kit import rig, motion, retarget

def check(cond, msg):
    if not cond:
        raise AssertionError(msg)

# Enable Rigify (core Blender add-on) & CloudRig (optional extension if installed)
available = {m.__name__ for m in addon_utils.modules()}
check("rigify" in available, "Rigify add-on is required for real-rig interchange tests")
bpy.ops.preferences.addon_enable(module="rigify")
cloudrig_mod = next((a for a in available if a.endswith(".cloudrig") or a == "cloudrig"), None)
if cloudrig_mod:
    bpy.ops.preferences.addon_enable(module=cloudrig_mod)

cs.register()
scene = bpy.context.scene
p = scene.cs_settings

OUT_DIR = ROOT / "tests" / "output"
OUT_DIR.mkdir(parents=True, exist_ok=True)
FBX_SAD_WALK = ROOT / "TEST" / "Sad Walk.fbx"

def ensure_mixamo_fbx():
    """Use TEST/Sad Walk.fbx when available; otherwise export a 0.01-scale Mixamo FBX."""
    if FBX_SAD_WALK.exists():
        return FBX_SAD_WALK
    synth_path = OUT_DIR / "synth_mixamo_sad_walk.fbx"
    h = 1.65
    m = "mixamorig:"
    data = bpy.data.armatures.new("MixamoSynth")
    arm = bpy.data.objects.new("Armature", data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    spec = [
        (m+"Hips", (0, 0, .53*h), (0, 0, .60*h), None),
        (m+"Spine", (0, 0, .60*h), (0, 0, .68*h), m+"Hips"),
        (m+"Spine1", (0, 0, .68*h), (0, 0, .75*h), m+"Spine"),
        (m+"Spine2", (0, 0, .75*h), (0, 0, .82*h), m+"Spine1"),
        (m+"Neck", (0, 0, .82*h), (0, -.02*h, .88*h), m+"Spine2"),
        (m+"Head", (0, -.02*h, .88*h), (0, -.02*h, h), m+"Neck"),
        (m+"HeadTop_End", (0, -.02*h, h), (0, -.02*h, 1.03*h), m+"Head"),
    ]
    for s, word in ((1, "Left"), (-1, "Right")):
        spec += [
            (m+word+"Shoulder", (s*.02*h, 0, .80*h), (s*.10*h, 0, .80*h), m+"Spine2"),
            (m+word+"Arm", (s*.10*h, 0, .80*h), (s*.26*h, 0, .80*h), m+word+"Shoulder"),
            (m+word+"ForeArm", (s*.26*h, 0, .80*h), (s*.41*h, 0, .80*h), m+word+"Arm"),
            (m+word+"Hand", (s*.41*h, 0, .80*h), (s*.47*h, 0, .80*h), m+word+"ForeArm"),
            (m+word+"UpLeg", (s*.055*h, 0, .50*h), (s*.058*h, -.01*h, .27*h), m+"Hips"),
            (m+word+"Leg", (s*.058*h, -.01*h, .27*h), (s*.06*h, .01*h, .05*h), m+word+"UpLeg"),
            (m+word+"Foot", (s*.06*h, .01*h, .05*h), (s*.06*h, -.09*h, .012*h), m+word+"Leg"),
            (m+word+"ToeBase", (s*.06*h, -.09*h, .012*h), (s*.06*h, -.14*h, .012*h), m+word+"Foot"),
        ]
    for bname, head, tail, parent in spec:
        eb = data.edit_bones.new(bname)
        eb.head, eb.tail = head, tail
        if parent:
            eb.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    from mathutils import Matrix as Mtx
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
    for fr in range(1, 57):
        t = math.tau * (fr - 1) / 56.0
        hips = arm.pose.bones[m+"Hips"]
        hips.location = hips.bone.matrix_local.to_3x3().inverted() @ Vector((0, -0.025*fr, 0.02*math.cos(2*t)))
        hips.keyframe_insert("location", frame=fr)
        for bname, axis, ang in (
            (m+"Spine1", "X", -0.18 + 0.06*math.sin(t)),
            (m+"Neck", "X", -0.22 + 0.08*math.sin(t)),
            (m+"Head", "X", -0.15 + 0.08*math.cos(t)),
            (m+"LeftUpLeg", "X", 0.45*math.sin(t)),
            (m+"RightUpLeg", "X", -0.45*math.sin(t)),
            (m+"LeftLeg", "X", 0.25 + 0.3*(1 - math.cos(t))),
            (m+"RightLeg", "X", 0.25 + 0.3*(1 + math.cos(t))),
            (m+"LeftFoot", "X", 0.18*math.sin(t)),
            (m+"RightFoot", "X", -0.18*math.sin(t)),
            (m+"LeftArm", "Y", 1.15 + 0.25*math.sin(t)),
            (m+"RightArm", "Y", -1.15 + 0.25*math.sin(t)),
            (m+"LeftForeArm", "Z", -0.35 - 0.15*math.sin(t)),
            (m+"RightForeArm", "Z", 0.35 - 0.15*math.sin(t)),
        ):
            pb = arm.pose.bones[bname]
            basis = pb.bone.matrix_local.to_3x3()
            pb.rotation_euler = (basis.inverted() @ Mtx.Rotation(ang, 3, axis) @ basis).to_euler("XYZ")
            pb.keyframe_insert("rotation_euler", frame=fr)
    arm.scale = (0.01, 0.01, 0.01)
    scene.frame_start, scene.frame_end = 1, 56
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.fbx(filepath=str(synth_path), use_selection=True, object_types={"ARMATURE"},
                             add_leaf_bones=False, bake_anim=True, bake_anim_use_all_actions=False,
                             bake_anim_use_nla_strips=False, apply_unit_scale=False)
    act = arm.animation_data.action
    bpy.data.objects.remove(arm, do_unlink=True)
    bpy.data.armatures.remove(data)
    if act:
        bpy.data.actions.remove(act)
    return synth_path

MIXAMO_FBX = ensure_mixamo_fbx()

# Map each rig kind to its true evaluated DEFORM bone segments (start_bone, end_bone_or_None).
def deform_map(arm):
    names = set(arm.data.bones.keys())
    if arm.get("cs_rig"):
        return {
            "neck": ("neck", "head"),
            "head": ("head", None),
            "upper_arm.L": ("arm.L", "forearm.L"),
            "forearm.L": ("forearm.L", "hand.L"),
            "upper_arm.R": ("arm.R", "forearm.R"),
            "forearm.R": ("forearm.R", "hand.R"),
            "thigh.L": ("leg.01.L.upper", "leg.01.L.lower"),
            "shin.L": ("leg.01.L.lower", "leg.01.L.foot"),
            "foot.L": ("leg.01.L.foot", "toe.L" if "toe.L" in names else None),
            "thigh.R": ("leg.01.R.upper", "leg.01.R.lower"),
            "shin.R": ("leg.01.R.lower", "leg.01.R.foot"),
            "foot.R": ("leg.01.R.foot", "toe.R" if "toe.R" in names else None),
            "hips_bone": "pelvis",
        }
    if any("mixamorig:" in n for n in names):
        return {
            "neck": ("mixamorig:Neck", "mixamorig:Head"),
            "head": ("mixamorig:Head", "mixamorig:HeadTop_End" if "mixamorig:HeadTop_End" in names else None),
            "upper_arm.L": ("mixamorig:LeftArm", "mixamorig:LeftForeArm"),
            "forearm.L": ("mixamorig:LeftForeArm", "mixamorig:LeftHand"),
            "upper_arm.R": ("mixamorig:RightArm", "mixamorig:RightForeArm"),
            "forearm.R": ("mixamorig:RightForeArm", "mixamorig:RightHand"),
            "thigh.L": ("mixamorig:LeftUpLeg", "mixamorig:LeftLeg"),
            "shin.L": ("mixamorig:LeftLeg", "mixamorig:LeftFoot"),
            "foot.L": ("mixamorig:LeftFoot", "mixamorig:LeftToeBase"),
            "thigh.R": ("mixamorig:RightUpLeg", "mixamorig:RightLeg"),
            "shin.R": ("mixamorig:RightLeg", "mixamorig:RightFoot"),
            "foot.R": ("mixamorig:RightFoot", "mixamorig:RightToeBase"),
            "hips_bone": "mixamorig:Hips",
        }
    if "DEF-upper_arm.L" in names:  # Rigify (Human & Basic Human)
        return {
            "neck": ("DEF-spine.004", "DEF-spine.006"),
            "head": ("DEF-spine.006", None),
            "upper_arm.L": ("DEF-upper_arm.L", "DEF-forearm.L"),
            "forearm.L": ("DEF-forearm.L", "DEF-hand.L"),
            "upper_arm.R": ("DEF-upper_arm.R", "DEF-forearm.R"),
            "forearm.R": ("DEF-forearm.R", "DEF-hand.R"),
            "thigh.L": ("DEF-thigh.L", "DEF-shin.L"),
            "shin.L": ("DEF-shin.L", "DEF-foot.L"),
            "foot.L": ("DEF-foot.L", "DEF-toe.L"),
            "thigh.R": ("DEF-thigh.R", "DEF-shin.R"),
            "shin.R": ("DEF-shin.R", "DEF-foot.R"),
            "foot.R": ("DEF-foot.R", "DEF-toe.R"),
            "hips_bone": "DEF-spine",
        }
    if "DEF-UpperArm_1.L" in names or "DEF-UpperArm.L" in names:  # CloudRig (Human & Sintel)
        ua_l = "DEF-UpperArm_1.L" if "DEF-UpperArm_1.L" in names else "DEF-UpperArm.L"
        fa_l = "DEF-Forearm_1.L" if "DEF-Forearm_1.L" in names else "DEF-Forearm.L"
        ua_r = "DEF-UpperArm_1.R" if "DEF-UpperArm_1.R" in names else "DEF-UpperArm.R"
        fa_r = "DEF-Forearm_1.R" if "DEF-Forearm_1.R" in names else "DEF-Forearm.R"
        th_l = "DEF-Thigh_1.L" if "DEF-Thigh_1.L" in names else "DEF-Thigh.L"
        sh_l = "DEF-Knee_1.L" if "DEF-Knee_1.L" in names else ("DEF-Shin_1.L" if "DEF-Shin_1.L" in names else "DEF-Shin.L")
        th_r = "DEF-Thigh_1.R" if "DEF-Thigh_1.R" in names else "DEF-Thigh.R"
        sh_r = "DEF-Knee_1.R" if "DEF-Knee_1.R" in names else ("DEF-Shin_1.R" if "DEF-Shin_1.R" in names else "DEF-Shin.R")
        return {
            "neck": ("DEF-Neck", "DEF-Head"),
            "head": ("DEF-Head", None),
            "upper_arm.L": (ua_l, fa_l),
            "forearm.L": (fa_l, "DEF-Hand.L"),
            "upper_arm.R": (ua_r, fa_r),
            "forearm.R": (fa_r, "DEF-Hand.R"),
            "thigh.L": (th_l, sh_l),
            "shin.L": (sh_l, "DEF-Foot.L"),
            "foot.L": ("DEF-Foot.L", "DEF-Toes.L"),
            "thigh.R": (th_r, sh_r),
            "shin.R": (sh_r, "DEF-Foot.R"),
            "foot.R": ("DEF-Foot.R", "DEF-Toes.R"),
            "hips_bone": "DEF-Hips",
        }
    raise ValueError("Unrecognised test rig: " + arm.name)

SEG_KEYS = ("neck", "upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R",
            "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R")

def seg_dir(arm, dmap, key):
    a, b = dmap[key]
    pa = arm.matrix_world @ arm.pose.bones[a].head
    pb = (arm.matrix_world @ arm.pose.bones[b].head) if b else (arm.matrix_world @ arm.pose.bones[a].tail)
    return (pb - pa).normalized()

def bone_world_delta(arm, bone_name):
    rest_q = (arm.matrix_world @ arm.data.bones[bone_name].matrix_local).to_3x3().normalized().to_quaternion()
    pose_q = (arm.matrix_world @ arm.pose.bones[bone_name].matrix).to_3x3().normalized().to_quaternion()
    return pose_q @ rest_q.inverted()

def measure_transfer(src, tgt, frames, label, arm_limit=6.0, leg_limit=10.0, require_arm_span=8.0, require_leg_span=15.0):
    ms, mt = deform_map(src), deform_map(tgt)
    worst = {k: 0.0 for k in SEG_KEYS}
    head_delta_err = 0.0
    hips_delta_err = 0.0
    tgt_dirs = {k: [] for k in SEG_KEYS}
    for f in frames:
        scene.frame_set(f)
        bpy.context.view_layer.update()
        for k in SEG_KEYS:
            if k.startswith("foot.") and (ms[k][1] is None or mt[k][1] is None):
                continue
            ds = seg_dir(src, ms, k)
            dt = seg_dir(tgt, mt, k)
            ang = math.degrees(ds.angle(dt))
            worst[k] = max(worst[k], ang)
            tgt_dirs[k].append(dt.copy())
        q_hs = bone_world_delta(src, ms["head"][0])
        q_ht = bone_world_delta(tgt, mt["head"][0])
        head_delta_err = max(head_delta_err, math.degrees(q_hs.rotation_difference(q_ht).angle))
        q_ps = bone_world_delta(src, ms["hips_bone"])
        q_pt = bone_world_delta(tgt, mt["hips_bone"])
        hips_delta_err = max(hips_delta_err, math.degrees(q_ps.rotation_difference(q_pt).angle))

    spans = {k: (max(math.degrees(d[0].angle(x)) for x in d[1:]) if len(d) > 1 else 0.0) for k, d in tgt_dirs.items()}
    max_arm_err = max(worst[k] for k in ("upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R"))
    max_leg_err = max(worst[k] for k in ("thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R"))
    min_arm_span = max(spans["upper_arm.L"], spans["forearm.L"])
    min_arm_span_r = max(spans["upper_arm.R"], spans["forearm.R"])
    min_leg_span = max(spans["thigh.L"], spans["shin.L"], spans["thigh.R"], spans["shin.R"])

    check(max_arm_err <= arm_limit, f"{label}: arm direction error {max_arm_err:.2f}° > {arm_limit}° ({worst})")
    check(max_leg_err <= leg_limit, f"{label}: leg direction error {max_leg_err:.2f}° > {leg_limit}° ({worst})")
    check(worst["neck"] <= 6.0, f"{label}: neck direction error {worst['neck']:.2f}° > 6°")
    check(head_delta_err <= 5.0, f"{label}: head delta rotation error {head_delta_err:.2f}° > 5°")
    check(hips_delta_err <= 6.0, f"{label}: hips delta rotation error {hips_delta_err:.2f}° > 6°")
    check(min_arm_span >= require_arm_span and min_arm_span_r >= require_arm_span,
          f"{label}: arms did not move enough! L={min_arm_span:.1f}°, R={min_arm_span_r:.1f}° < {require_arm_span}°")
    check(min_leg_span >= require_leg_span,
          f"{label}: legs did not move enough! {min_leg_span:.1f}° < {require_leg_span}°")
    check(retarget.HELPER_NAME not in bpy.data.objects, f"{label}: helper left behind")
    check(not any(c.name == retarget.CONSTRAINT_NAME for b in tgt.pose.bones for c in b.constraints),
          f"{label}: temporary constraints left behind")
    return dict(arm_err=round(max_arm_err, 2), leg_err=round(max_leg_err, 2),
                neck_err=round(worst["neck"], 2), head_err=round(head_delta_err, 2),
                arm_span_L=round(min_arm_span, 1), arm_span_R=round(min_arm_span_r, 1))

def do_retarget(src, tgt, arm_mode="BOTH", leg_mode="BOTH", in_place=False):
    p.rt_source = src
    p.rt_target = tgt
    p.rt_arm_mode = arm_mode
    p.rt_leg_mode = leg_mode
    p.rt_in_place = in_place
    p.rt_use_source_range = True
    check(bpy.ops.chimera_kit.retarget_automap() == {"FINISHED"}, f"automap {src.name}->{tgt.name}")
    check(bpy.ops.chimera_kit.retarget_run() == {"FINISHED"}, f"retarget {src.name}->{tgt.name}")

# --- Build the canonical rigs + variants ---
print("Building test rigs...")
mixamo_a, _ = retarget.import_fbx(bpy.context, str(MIXAMO_FBX))
mixamo_a.name = "Mixamo_A"
# Check that import_fbx normalized the 1.6 cm unit-mismatch FBX to human height (~1.65 m)
zs = [(mixamo_a.matrix_world @ b.head_local).z for b in mixamo_a.data.bones]
check(1.2 < (max(zs) - min(zs)) < 2.5, f"Mixamo_A world height unexpected: {max(zs)-min(zs):.3f} m")

# Also import a SECOND Mixamo FBX directly via raw bpy.ops.import_scene.fbx (keeping scale=0.01 = 1.6 cm!)
# to prove retargeting works on un-normalized 0.01-scale armatures too!
before = set(bpy.data.objects)
bpy.ops.import_scene.fbx(filepath=str(MIXAMO_FBX), ignore_leaf_bones=False, automatic_bone_orientation=False)
mixamo_raw = next(o for o in bpy.data.objects if o not in before and o.type == "ARMATURE")
mixamo_raw.name = "Mixamo_Raw001"
mixamo_raw.location = (-2.0, 0, 0)

p.species = "BIPED"
chimera_biped = rig.build(bpy.context, p)
chimera_biped.name = "Chimera_Biped"
chimera_biped.location = (2.0, 0, 0)

p.species = "HUMAN"
chimera_human = rig.build(bpy.context, p)
chimera_human.name = "Chimera_Human"
chimera_human.location = (3.5, 0, 0)

bpy.ops.object.select_all(action="DESELECT")
bpy.ops.object.armature_human_metarig_add()
meta_r = bpy.context.active_object
bpy.ops.pose.rigify_generate()
rigify_human = bpy.context.active_object
rigify_human.name = "Rigify_Human"
rigify_human.location = (5.0, 0, 0)
bpy.data.objects.remove(meta_r, do_unlink=True)

bpy.ops.object.select_all(action="DESELECT")
bpy.ops.object.armature_basic_human_metarig_add()
meta_rb = bpy.context.active_object
bpy.ops.pose.rigify_generate()
rigify_basic = bpy.context.active_object
rigify_basic.name = "Rigify_Basic"
rigify_basic.location = (6.5, 0, 0)
bpy.data.objects.remove(meta_rb, do_unlink=True)

cloud_human = None
if cloudrig_mod:
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.object.cloudrig_metarig_add(metarig_name="META-Cloud_Human")
    meta_c = bpy.context.active_object
    bpy.ops.pose.cloudrig_generate()
    cloud_human = bpy.context.active_object
    cloud_human.name = "CloudRig_Human"
    cloud_human.location = (8.0, 0, 0)
    bpy.data.objects.remove(meta_c, do_unlink=True)

report = {}

# ==============================================================================
# TEST 1: All Directed Pairs starting from Mixamo FBX (frames 1..56)
# ==============================================================================
print("\n--- TEST 1: All Directed Pairs (Everyone <-> Everyone) ---")
sad_frames = range(1, 57, 4)

seed_targets = [chimera_biped, rigify_human] + ([cloud_human] if cloud_human else [])
for tgt in seed_targets:
    do_retarget(mixamo_a, tgt)
    key = f"Mixamo->{tgt.name}"
    report[key] = measure_transfer(mixamo_a, tgt, sad_frames, key)
    print("  PASS", key, report[key])

all_pairs = [
    (chimera_biped, rigify_human),
    (chimera_biped, mixamo_raw),
    (rigify_human, chimera_biped),
    (rigify_human, mixamo_raw),
    (mixamo_raw, rigify_human),
    (mixamo_raw, chimera_biped),
]
if cloud_human:
    all_pairs += [
        (chimera_biped, cloud_human),
        (rigify_human, cloud_human),
        (cloud_human, chimera_biped),
        (cloud_human, rigify_human),
        (cloud_human, mixamo_raw),
        (mixamo_raw, cloud_human),
    ]
for src, tgt in all_pairs:
    do_retarget(src, tgt)
    key = f"{src.name}->{tgt.name}"
    report[key] = measure_transfer(src, tgt, sad_frames, key)
    print("  PASS", key, report[key])

# Verify BOTH IK and FK sliders work after a single "BOTH" retarget on Rigify & CloudRig!
print("\n--- TEST 2: Live IK <-> FK Slider Switching After 'BOTH' Retarget ---")
do_retarget(mixamo_a, rigify_human, arm_mode="BOTH", leg_mode="BOTH")
for fk_val, mode_label in ((0.0, "IK"), (1.0, "FK")):
    for side in ("L", "R"):
        rigify_human.pose.bones[f"upper_arm_parent.{side}"]["IK_FK"] = fk_val
        rigify_human.pose.bones[f"thigh_parent.{side}"]["IK_FK"] = fk_val
    rigify_human.update_tag()
    res = measure_transfer(mixamo_a, rigify_human, sad_frames, f"Rigify BOTH slider={mode_label}")
    print(f"  PASS Rigify slider={mode_label}:", res)
for side in ("L", "R"):
    rigify_human.pose.bones[f"upper_arm_parent.{side}"]["IK_FK"] = 0.0
    rigify_human.pose.bones[f"thigh_parent.{side}"]["IK_FK"] = 0.0

if cloud_human:
    do_retarget(mixamo_a, cloud_human, arm_mode="BOTH", leg_mode="BOTH")
    for ik_val, mode_label in ((1.0, "IK"), (0.0, "FK")):
        for word in ("left", "right"):
            cloud_human.pose.bones["Properties"][f"ik_{word}_arm"] = ik_val
            cloud_human.pose.bones["Properties"][f"ik_{word}_leg"] = ik_val
        cloud_human.update_tag()
        res = measure_transfer(mixamo_a, cloud_human, sad_frames, f"CloudRig BOTH slider={mode_label}")
        print(f"  PASS CloudRig slider={mode_label}:", res)
    for word in ("left", "right"):
        cloud_human.pose.bones["Properties"][f"ik_{word}_arm"] = 1.0
        cloud_human.pose.bones["Properties"][f"ik_{word}_leg"] = 1.0

# Explicit arm_mode="FK" & leg_mode="FK", and arm_mode="IK" & leg_mode="IK"
print("\n--- TEST 3: Explicit FK-only and IK-only Arm/Leg Modes ---")
control_targets = [rigify_human] + ([cloud_human] if cloud_human else [])
for mode in ("FK", "IK"):
    for tgt in control_targets:
        do_retarget(mixamo_a, tgt, arm_mode=mode, leg_mode=mode)
        res = measure_transfer(mixamo_a, tgt, sad_frames, f"{tgt.name} explicit {mode}")
        print(f"  PASS {tgt.name} mode={mode}:", res)

# ==============================================================================
# TEST 4: Add-on Procedural Walk Multi-Hop Round Trip!
# ==============================================================================
print("\n--- TEST 4: Add-on Procedural Walk Multi-Hop Round Trip ---")
p.species = "BIPED"
p.motion_type = "WALK"
p.gait = "WALK"
p.travel = True
p.arm_swing = 1.4
p.cycle_frames = 24
p.cycles = 2
p.start_frame = 1
motion.generate(bpy.context, chimera_biped, p)
walk_frames = range(1, 49, 3)

chain = ([chimera_biped, rigify_human, chimera_human, mixamo_raw, cloud_human, mixamo_a, rigify_basic]
         if cloud_human else [chimera_biped, rigify_human, chimera_human, mixamo_raw, mixamo_a, rigify_basic])
for a, b in zip(chain, chain[1:]):
    do_retarget(a, b, arm_mode="BOTH", leg_mode="BOTH")
    res = measure_transfer(a, b, walk_frames, f"Hop {a.name}->{b.name}", require_arm_span=15.0, require_leg_span=25.0)
    print(f"  PASS Hop {a.name} -> {b.name}:", res)

end_to_end = measure_transfer(chimera_biped, rigify_basic, walk_frames,
                              "Multi-Hop End-to-End (Chimera_Biped -> ... -> Rigify_Basic)",
                              arm_limit=6.0, leg_limit=10.0, require_arm_span=15.0, require_leg_span=25.0)
report["multi_hop_end_to_end"] = end_to_end
print("  PASS Multi-Hop End-to-End:", end_to_end)

# ==============================================================================
# TEST 5: Add-on Procedural PUNCH, KICK & JUMP Motions
# ==============================================================================
print("\n--- TEST 5: Add-on PUNCH, KICK and JUMP Motions ---")
action_hops = (
    ((chimera_biped, rigify_human), (rigify_human, mixamo_a), (mixamo_a, cloud_human), (cloud_human, chimera_human))
    if cloud_human else
    ((chimera_biped, rigify_human), (rigify_human, mixamo_a), (mixamo_a, chimera_human))
)
for mtype, min_arm, min_leg in (("PUNCH", 35.0, 1.0), ("KICK", 10.0, 35.0), ("JUMP", 15.0, 20.0)):
    p.motion_type = mtype
    p.travel = (mtype == "JUMP")
    p.cycle_frames = 32
    p.cycles = 1
    motion.generate(bpy.context, chimera_biped, p)
    m_frames = range(1, 33, 2)
    for src, tgt in action_hops:
        do_retarget(src, tgt)
        res = measure_transfer(src, tgt, m_frames, f"{mtype} {src.name}->{tgt.name}",
                               arm_limit=7.0, leg_limit=12.0, require_arm_span=min_arm, require_leg_span=min_leg)
        print(f"  PASS {mtype} {src.name} -> {tgt.name}:", res)

# ==============================================================================
# TEST 6: CloudRig Advanced Metarig (META-Sintel, 1539 bones) when installed
# ==============================================================================
if cloudrig_mod:
    print("\n--- TEST 6: CloudRig META-Sintel (1539 bones) Round Trip ---")
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.object.cloudrig_metarig_add(metarig_name="META-Sintel")
    meta_s = bpy.context.active_object
    bpy.ops.pose.cloudrig_generate()
    sintel = bpy.context.active_object
    sintel.name = "CloudRig_Sintel"
    sintel.location = (10.0, 0, 0)
    bpy.data.objects.remove(meta_s, do_unlink=True)

    mixamo_fresh, _ = retarget.import_fbx(bpy.context, str(MIXAMO_FBX))
    mixamo_fresh.name = "Mixamo_Fresh"
    do_retarget(mixamo_fresh, sintel)
    res_s1 = measure_transfer(mixamo_fresh, sintel, sad_frames, "Mixamo->Sintel")
    print("  PASS Mixamo -> CloudRig_Sintel:", res_s1)
    do_retarget(sintel, rigify_human)
    res_s2 = measure_transfer(sintel, rigify_human, sad_frames, "Sintel->Rigify")
    print("  PASS CloudRig_Sintel -> Rigify_Human:", res_s2)

print("\nCHIMERA_KIT_RETARGET_INTERCHANGE_PASSED", json.dumps(report["multi_hop_end_to_end"]))
cs.unregister()
