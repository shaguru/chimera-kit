"""Retarget motion between armatures: Chimera Kit rigs, Mixamo skeletons,
CloudRig / Rigify-style control rigs and plain FK skeletons.

The source is sampled in world space on every frame. Each mapped target bone
receives the source bone's world rotation change, corrected for any difference
between the two rest poses. Hips and IK feet also receive scaled world
translation. Temporary world-space constraints drive the target controls while
the result is keyed, so the target's own parenting never has to be understood.
"""
import json
import math
import re
import bpy
from mathutils import Matrix, Quaternion, Vector

SIDES=("L","R")
FINGERS=("thumb","index","middle","ring","pinky")
LIMB_SLOTS=("shoulder","upper_arm","forearm","hand","thigh","shin","foot","toe")
# Slot whose head gives each slot its rest direction.
CHILD={"shoulder":"upper_arm","upper_arm":"forearm","forearm":"hand","thigh":"shin","shin":"foot","foot":"toe"}
# Leaf slots without a mapped child reuse the correction of this slot.
INHERIT={"hand":"forearm","ik_hand":"forearm","toe":"foot","ik_toe":"foot"}

SYNONYMS={
    "hips":{"hips","hip","pelvis"},
    "neck":{"neck"},
    "head":{"head"},
    "shoulder":{"shoulder","clavicle","collar","collarbone"},
    "upper_arm":{"upperarm","arm","uparm","armupper","bicep"},
    "forearm":{"forearm","lowerarm","armlower","lowarm","elbow"},
    "hand":{"hand","wrist"},
    "thigh":{"thigh","upleg","upperleg","legupper"},
    "shin":{"shin","calf","lowerleg","leglower","lowleg","leg","knee"},
    "foot":{"foot","ankle"},
    "toe":{"toe","toes","toebase","ball"},
}
SPINE_WORDS=("spine","chest","ribcage","abdomen","waist","belly","stomach","upperchest")
FINGER_WORDS={"thumb":("thumb",),"index":("index","pointer"),"middle":("middle","mid"),
              "ring":("ring",),"pinky":("pinky","little","pinkie")}
PREFIXES=("DEF","ORG","MCH","STR","TGT","FK","IK","CTRL","POLE","MSTR","ROOT","TWK","VIS","P","WGT","CON","SKH","SKP","PSX",
          "DSP","LINE","SNAP","RIK","ROLL","SCALE","W","HNG","M")
INTERNAL={"DEF","ORG","MCH","STR","TGT","VIS","WGT","TWK","CON","SKH","SKP","PSX","P",
          "DSP","LINE","SNAP","RIK","ROLL","SCALE","W","HNG","M"}

def parse(name):
    """Split a bone name into rig-layer classes, a letters-only core, a side and a number."""
    text=name.split(":")[-1]
    classes=[]
    while True:
        match=re.match(r"^([A-Za-z]+)[-_]",text)
        if match and match.group(1).upper() in PREFIXES:
            classes.append(match.group(1).upper())
            text=text[match.end():]
        else:
            break
    for suffix,cls in (("_fk","FK"),(".fk","FK"),("_ik","IK"),(".ik","IK")):
        found=re.search(re.escape(suffix)+r"(?=$|[._\- ])",text,re.I)
        if found:
            classes.append(cls)
            text=text[:found.start()]+text[found.end():]
    side=""
    match=re.search(r"[._\- ]([LlRr])(?=$|[._\- ]\d+$|\.)",text)
    if match:
        side=match.group(1).upper()
        text=text[:match.start()]+text[match.end():]
    else:
        match=re.match(r"^(left|right)",text,re.I) or re.search(r"(left|right)$",text,re.I) \
            or re.match(r"^([lr])[_\-. ]",text,re.I)
        if match:
            side=match.group(1)[0].upper()
            text=text[:match.start()]+text[match.end():]
    digits=re.findall(r"\d+",text)
    core=re.sub(r"[^a-z]","",text.lower())
    return dict(name=name,classes=tuple(classes),core=core,side=side,number=int(digits[-1]) if digits else 0)

def depth(bone):
    count=0
    while bone.parent:
        bone=bone.parent
        count+=1
    return count

def finger_of(core):
    for finger,words in FINGER_WORDS.items():
        for word in words:
            if core in {word,"hand"+word,"f"+word,word+"finger","finger"+word}:
                return finger
    return None

def empty_layout():
    layout={"hips":"","spine":[],"neck":"","head":"","ik_foot":{},"pole_leg":{},"ik_toe":{},"ik_hand":{},"pole_arm":{},"fingers":{}}
    for slot in LIMB_SLOTS:
        layout[slot]={}
    return layout

def match_layer(arm,wanted):
    """Find humanoid slots among bones of one rig layer ('' means unprefixed)."""
    layout=empty_layout()
    spine=[]
    best={}
    def offer(key,bone,info):
        score=(info["number"],depth(bone),len(bone.name))
        if key not in best or score<best[key][0]:
            best[key]=(score,bone.name)
    for bone in arm.data.bones:
        info=parse(bone.name)
        layer=info["classes"][0] if info["classes"] else ""
        if layer!=wanted or len(info["classes"])>1:
            continue
        core,side=info["core"],info["side"]
        if not side:
            if core in SYNONYMS["hips"]: offer(("hips",),bone,info)
            elif core in SYNONYMS["head"]: offer(("head",),bone,info)
            elif core.startswith("neck"): offer(("neck",),bone,info)
            elif core.startswith(SPINE_WORDS): spine.append(bone)
            continue
        finger=finger_of(core)
        if finger:
            if not re.search(r"[._\- ][LlRr]\.\d+$",bone.name):
                layout["fingers"].setdefault((finger,side),[]).append(bone)
            continue
        for slot in LIMB_SLOTS:
            if core in SYNONYMS[slot]:
                offer((slot,side),bone,info)
                break
    for key,(_,name) in best.items():
        if len(key)==1: layout[key[0]]=name
        else: layout[key[0]][key[1]]=name
    # A chain's order is its height in the rest pose, whatever it is called.
    spine.sort(key=lambda b:(arm.matrix_world @ b.head_local).z)
    layout["spine"]=[b.name for b in spine]
    layout["fingers"]={key:[b.name for b in sorted(bones,key=depth)][:3]
                       for key,bones in layout["fingers"].items()}
    return layout

def score(layout):
    total=bool(layout["hips"])+bool(layout["head"])+bool(layout["neck"])+min(len(layout["spine"]),2)
    return total+sum(len(layout[slot]) for slot in LIMB_SLOTS)

def cs_layout(arm):
    """Explicit layout of a Chimera Kit rig: (skeleton, controls)."""
    names=set(arm.data.bones.keys())
    skeleton=empty_layout()
    skeleton["hips"]="pelvis" if "pelvis" in names else ""
    skeleton["spine"]=sorted(n for n in names if re.fullmatch(r"spine\.\d+",n))
    skeleton["neck"]="neck" if "neck" in names else ""
    skeleton["head"]="head" if "head" in names else ""
    limbs=json.loads(arm.get("cs_limbs","[]"))
    controls=json.loads(json.dumps(skeleton))
    controls["fingers"]={}
    controls["hips"]="CTRL-body" if "CTRL-body" in names else ""
    for side in SIDES:
        for slot,name in (("shoulder",f"clavicle.{side}"),("upper_arm",f"arm.{side}"),
                          ("forearm",f"forearm.{side}"),("hand",f"hand.{side}"),("toe",f"toe.{side}")):
            if name in names:
                skeleton[slot][side]=controls[slot][side]=name
        # The walking legs of an upright rig are its first leg pair.
        limb=next((l for l in limbs if l["index"]==0 and l["side"]==(1 if side=="L" else -1)),None)
        if limb:
            skeleton["thigh"][side]=limb["upper"]
            skeleton["shin"][side]=limb["lower"]
            skeleton["foot"][side]=limb["foot"]
            controls["ik_foot"][side]=limb["control"]
            controls["pole_leg"][side]=limb["pole"]
        for finger in FINGERS:
            chain=sorted(n for n in names if re.fullmatch(finger+r"\.\d+\."+side,n))
            if chain:
                skeleton["fingers"][(finger,side)]=controls["fingers"][(finger,side)]=chain
    return skeleton,controls

def describe(arm):
    """Return (kind, skeleton layout, control layout) for any armature.

    The skeleton layout names bones that carry the final pose and give rest
    geometry. The control layout names what an animator keys."""
    if arm.get("cs_rig"):
        skeleton,controls=cs_layout(arm)
        return "Chimera Kit rig",skeleton,controls
    layers={layer:match_layer(arm,layer) for layer in ("","ORG","DEF","FK")}
    fk=layers["FK"]
    plain=layers[""]
    if score(fk)>=6:
        # A control rig: key FK controls, plus IK hands/feet, poles and a torso master.
        if arm.data.get("is_generated_cloudrig") and score(plain)>=score(layers["DEF"]):
            skeleton=plain
        else:
            skeleton=max((layers["ORG"],layers["DEF"],fk),key=score)
            if score(layers["ORG"])>=score(skeleton)-1 and score(layers["ORG"])>=6:
                skeleton=layers["ORG"]
        skeleton=dict(skeleton)
        skeleton["spine"]=list(skeleton["spine"])
        skeleton["fingers"]=dict(skeleton["fingers"])
        controls=json.loads(json.dumps({k:v for k,v in fk.items() if k!="fingers"}))
        controls["fingers"]=dict(fk["fingers"])

        # Rigs like Rigify leave neck, head, clavicles and fingers unprefixed.
        def free_control(name):
            pb=arm.pose.bones.get(name) if name else None
            return bool(pb) and not any(c.type=="COPY_TRANSFORMS" for c in pb.constraints)
        for key in ("neck","head"):
            if not controls[key] and free_control(plain[key]):
                controls[key]=plain[key]
        for slot in LIMB_SLOTS:
            for side in SIDES:
                if side not in controls[slot] and free_control(plain[slot].get(side)):
                    controls[slot][side]=plain[slot][side]
        if not controls["fingers"]:
            for key,chain in plain["fingers"].items():
                if chain and all(free_control(n) for n in chain):
                    controls["fingers"][key]=list(chain)

        # Rigify names its entire central ORG/DEF column spine..spine.006; split
        # head, neck and pelvis out using the rest positions of the head/neck controls.
        def world_z(name):
            return (arm.matrix_world @ arm.data.bones[name].head_local).z
        if not skeleton["head"] and controls["head"] in arm.data.bones and skeleton["spine"]:
            hz=world_z(controls["head"])
            at_head=[n for n in skeleton["spine"] if world_z(n)>=hz-1e-3]
            if at_head:
                skeleton["head"]=at_head[0]
                skeleton["spine"]=[n for n in skeleton["spine"] if world_z(n)<hz-1e-3]
        if not skeleton["neck"] and controls["neck"] in arm.data.bones and skeleton["spine"]:
            nz=world_z(controls["neck"])
            at_neck=[n for n in skeleton["spine"] if world_z(n)>=nz-1e-3]
            if at_neck:
                skeleton["neck"]=at_neck[0]
                skeleton["spine"]=[n for n in skeleton["spine"] if world_z(n)<nz-1e-3]
        if not skeleton["hips"] and len(skeleton["spine"])>=2:
            skeleton["hips"]=skeleton["spine"].pop(0)

        torso=[]
        feet={}
        leg_poles={}
        ik_toes={}
        hands={}
        arm_poles={}
        for bone in arm.data.bones:
            info=parse(bone.name)
            classes=info["classes"]
            if INTERNAL & set(classes):
                continue
            core,side=info["core"],info["side"]
            if "tweak" in core:
                continue
            if not side and ("torso" in core or core in {"cog","com"}):
                torso.append((len(bone.name),bone.name))
            if side and "IK" in classes and ("foot" in core or "ankle" in core) and "POLE" not in classes \
                    and not any(w in core for w in ("pole","target","roll","heel","spin","outer")):
                # Prefer a master control over the bare IK target.
                rank=(0 if "MSTR" in classes else 1,len(bone.name))
                if side not in feet or rank<feet[side][0]:
                    feet[side]=(rank,bone.name)
            if side and ((("POLE" in classes or "pole" in core) and any(w in core for w in ("leg","knee","thigh","shin","foot")))
                         or ("IK" in classes and "target" in core and any(w in core for w in ("thigh","leg","knee","shin")))):
                rank=len(bone.name)
                if side not in leg_poles or rank<leg_poles[side][0]:
                    leg_poles[side]=(rank,bone.name)
            if side and "IK" in classes and core in SYNONYMS["toe"]:
                rank=len(bone.name)
                if side not in ik_toes or rank<ik_toes[side][0]:
                    ik_toes[side]=(rank,bone.name)
            if side and "IK" in classes and core in SYNONYMS["hand"]:
                rank=(0 if "MSTR" in classes else 1,len(bone.name))
                if side not in hands or rank<hands[side][0]:
                    hands[side]=(rank,bone.name)
            if side and ((("POLE" in classes or "pole" in core) and any(w in core for w in ("arm","elbow","forearm","bicep")))
                         or ("IK" in classes and "target" in core and any(w in core for w in ("arm","upperarm","forearm","elbow")))):
                rank=len(bone.name)
                if side not in arm_poles or rank<arm_poles[side][0]:
                    arm_poles[side]=(rank,bone.name)
        if torso:
            controls["hips"]=min(torso)[1]
        elif not controls["hips"]:
            controls["hips"]=plain["hips"] or skeleton["hips"]
        if not skeleton["hips"]:
            skeleton["hips"]=controls["hips"]

        # Do not map inverted lower-spine FK controls that sit above the pelvis in
        # the parenting tree (Rigify's spine_fk / spine_fk.001), or rotating them
        # will swing the pelvis and hip sockets off the torso control.
        if skeleton["hips"] in arm.data.bones and controls["spine"]:
            pelvis_ancestors=set()
            parent=arm.data.bones[skeleton["hips"]].parent
            while parent:
                pelvis_ancestors.add(parent.name)
                parent=parent.parent
            upper_spine=[n for n in controls["spine"] if n not in pelvis_ancestors]
            if upper_spine:
                controls["spine"]=upper_spine

        controls["ik_foot"]={side:value[1] for side,value in feet.items()}
        controls["pole_leg"]={side:value[1] for side,value in leg_poles.items()}
        controls["ik_toe"]={side:value[1] for side,value in ik_toes.items()}
        controls["ik_hand"]={side:value[1] for side,value in hands.items()}
        controls["pole_arm"]={side:value[1] for side,value in arm_poles.items()}
        if any(b.name.startswith("FK-") for b in arm.data.bones):
            kind="CloudRig-style control rig"
        elif arm.data.get("rig_id") or any(b.name.endswith(("_fk.L","_fk.R")) for b in arm.data.bones):
            kind="Rigify control rig"
        else:
            kind="Control rig"
        return kind,skeleton,controls
    skeleton=max((layers[""],layers["ORG"],layers["DEF"]),key=score)
    mixamo=any("mixamorig" in b.name.lower() for b in arm.data.bones)
    return ("Mixamo skeleton" if mixamo else "Skeleton"),skeleton,skeleton

def spread(source_chain,target_chain):
    """Pair every target chain bone with the source bone at the same relative height."""
    pairs=[]
    ns,nt=len(source_chain),len(target_chain)
    if not ns or not nt:
        return pairs
    for j,name in enumerate(target_chain):
        index=round(j*(ns-1)/(nt-1)) if nt>1 else ns-1
        pairs.append((source_chain[index],name))
    return pairs

def automap(source,target):
    """Build mapping rows: dict(slot,label,kind,source,target,ref)."""
    source_kind,src,_=describe(source)
    target_kind,ref,ctl=describe(target)
    rows=[]
    def row(slot,label,kind,source_bone,target_bone,ref_bone=""):
        if source_bone or target_bone:
            rows.append(dict(slot=slot,label=label,kind=kind,source=source_bone or "",
                             target=target_bone or "",ref=ref_bone or target_bone or ""))
    row("hips","Hips","HIPS",src["hips"],ctl["hips"],ref["hips"])
    if ctl["spine"] and ref["spine"] and len(ctl["spine"])<len(ref["spine"]):
        # Some control rigs (Rigify) only expose FK controls for the upper spine segments.
        src_for_ref=dict(zip([r for _,r in spread(src["spine"],ref["spine"])],
                             [s for s,_ in spread(src["spine"],ref["spine"])])) if src["spine"] else {}
        for index,target_bone in enumerate(ctl["spine"]):
            th=target.data.bones[target_bone].head_local
            ref_bone=min(ref["spine"],key=lambda r:(target.data.bones[r].head_local-th).length)
            source_bone=src_for_ref.get(ref_bone) or (src["spine"][min(index,len(src["spine"])-1)] if src["spine"] else "")
            row(f"spine.{index+1}",f"Spine {index+1}","ROT",source_bone,target_bone,ref_bone)
    else:
        ref_spine=spread(ref["spine"],ctl["spine"])
        for index,(source_bone,target_bone) in enumerate(spread(src["spine"],ctl["spine"])):
            row(f"spine.{index+1}",f"Spine {index+1}","ROT",source_bone,target_bone,
                ref_spine[index][0] if index<len(ref_spine) else target_bone)
    row("neck","Neck","ROT",src["neck"],ctl["neck"],ref["neck"])
    row("head","Head","ROT",src["head"],ctl["head"],ref["head"])
    labels={"shoulder":"Clavicle","upper_arm":"Upper arm","forearm":"Forearm","hand":"Hand",
            "thigh":"Thigh","shin":"Calf","foot":"Foot","toe":"Toe"}
    for side in SIDES:
        for slot in LIMB_SLOTS:
            row(f"{slot}.{side}",f"{labels[slot]} {side}","ROT",src[slot].get(side),
                ctl[slot].get(side),ref[slot].get(side))
        if ctl.get("ik_hand",{}).get(side):
            row(f"ik_hand.{side}",f"IK hand {side}","IK_HAND",src["hand"].get(side),
                ctl["ik_hand"][side],ref["hand"].get(side))
        if ctl.get("pole_arm",{}).get(side):
            row(f"pole_arm.{side}",f"Elbow pole {side}","POLE_ARM",src["forearm"].get(side),
                ctl["pole_arm"][side],ref["forearm"].get(side))
        if ctl["ik_foot"].get(side):
            row(f"ik_foot.{side}",f"IK foot {side}","IK_FOOT",src["foot"].get(side),
                ctl["ik_foot"][side],ref["foot"].get(side))
        if ctl["pole_leg"].get(side):
            row(f"pole_leg.{side}",f"Knee pole {side}","POLE",src["shin"].get(side),
                ctl["pole_leg"][side],ref["shin"].get(side))
        if ctl.get("ik_toe",{}).get(side):
            row(f"ik_toe.{side}",f"IK toe {side}","IK_TOE",src["toe"].get(side),
                ctl["ik_toe"][side],ref["toe"].get(side))
    for side in SIDES:
        for finger in FINGERS:
            source_chain=src["fingers"].get((finger,side),[])
            target_chain=ctl["fingers"].get((finger,side),[])
            ref_chain=ref["fingers"].get((finger,side),target_chain)
            for index in range(min(len(source_chain),len(target_chain))):
                row(f"{finger}.{index+1}.{side}",f"{finger.title()} {index+1} {side}","ROT",
                    source_chain[index],target_chain[index],
                    ref_chain[index] if index<len(ref_chain) else target_chain[index])
    return source_kind,target_kind,rows

def slot_base(slot):
    parts=slot.split(".")
    side=parts[-1] if parts[-1] in SIDES else ""
    return parts[0],side

def rest_matrix(arm,name):
    return arm.matrix_world @ arm.data.bones[name].matrix_local

def rotation_of(matrix):
    return matrix.to_3x3().normalized().to_quaternion()

def leg_length(arm,layout_rows,which):
    """Average hip-to-ankle chain length in world units, or 0."""
    lengths=[]
    for side in SIDES:
        names=[layout_rows.get(f"{slot}.{side}",{}).get(which) for slot in ("thigh","shin","foot")]
        if all(names) and all(n in arm.data.bones for n in names):
            a,b,c=(rest_matrix(arm,n).translation for n in names)
            lengths.append((b-a).length+(c-b).length)
    return sum(lengths)/len(lengths) if lengths else 0

def action_range(arm):
    data=arm.animation_data
    if data and data.action:
        start,end=data.action.frame_range
        return int(math.floor(start)),int(math.ceil(end))
    if data and data.nla_tracks:
        strips=[s for t in data.nla_tracks if not t.mute for s in t.strips]
        if strips:
            return int(min(s.frame_start for s in strips)),int(max(s.frame_end for s in strips))
    return None

def ensure_fcurve(action,obj,path,index,group):
    if hasattr(action,"fcurve_ensure_for_datablock"):
        return action.fcurve_ensure_for_datablock(obj,path,index=index,group_name=group)
    curve=action.fcurves.find(path,index=index)
    return curve or action.fcurves.new(path,index=index,action_group=group)

def write_curve(action,obj,path,index,group,frames,values):
    curve=ensure_fcurve(action,obj,path,index,group)
    curve.keyframe_points.clear()
    curve.keyframe_points.add(len(frames))
    flat=[0.0]*(2*len(frames))
    flat[0::2]=[float(f) for f in frames]
    flat[1::2]=[float(v) for v in values]
    curve.keyframe_points.foreach_set("co",flat)
    for point in curve.keyframe_points:
        point.interpolation="LINEAR"
    curve.update()

HELPER_NAME="CK · Retarget helper"
CONSTRAINT_NAME="CK · Retarget"

def prepare_target_switches(target,usable_slots,arm_mode,leg_mode):
    """Configure and record custom rig properties (IK/FK switches, spine IK overrides,
    Rigify pole-vector toggles) so keyed controls actually drive the character."""
    prop_curves=[]
    def set_prop(bone_name,prop_name,value):
        pb=target.pose.bones.get(bone_name)
        if pb is None or prop_name not in pb:
            return
        current=pb[prop_name]
        pb[prop_name]=bool(value) if isinstance(current,bool) else (int(round(value)) if isinstance(current,int) else float(value))
        escaped_bone=bone_name.replace('\\','\\\\').replace('"','\\"')
        escaped_prop=prop_name.replace('\\','\\\\').replace('"','\\"')
        prop_curves.append((f'pose.bones["{escaped_bone}"]["{escaped_prop}"]',bone_name,float(value)))

    # CloudRig Properties bone: disable IK spine override when FK spine controls are driven,
    # and match limb IK/FK switches when an explicit FK-only or IK-only mode is requested.
    if "Properties" in target.pose.bones:
        if any(s.startswith("spine.") for s in usable_slots):
            for key in ("Spine_ik","ik_spine"):
                set_prop("Properties",key,0.0)
        for side,word in (("L","left"),("R","right")):
            if arm_mode=="FK" or (f"upper_arm.{side}" in usable_slots and f"ik_hand.{side}" not in usable_slots):
                set_prop("Properties",f"ik_{word}_arm",0.0)
            elif arm_mode=="IK" and f"ik_hand.{side}" in usable_slots:
                set_prop("Properties",f"ik_{word}_arm",1.0)
            if leg_mode=="FK" or (f"thigh.{side}" in usable_slots and f"ik_foot.{side}" not in usable_slots):
                set_prop("Properties",f"ik_{word}_leg",0.0)
            elif leg_mode=="IK" and f"ik_foot.{side}" in usable_slots:
                set_prop("Properties",f"ik_{word}_leg",1.0)

    # Rigify limb parent bones: enable pole_vector whenever we key a pole target,
    # and set IK_FK (0.0 = IK, 1.0 = FK) when FK-only or IK-only is requested.
    for side in SIDES:
        arm_parent=f"upper_arm_parent.{side}"
        if f"pole_arm.{side}" in usable_slots:
            set_prop(arm_parent,"pole_vector",1.0)
        if arm_mode=="FK" or (f"upper_arm.{side}" in usable_slots and f"ik_hand.{side}" not in usable_slots):
            set_prop(arm_parent,"IK_FK",1.0)
        elif arm_mode=="IK" and f"ik_hand.{side}" in usable_slots:
            set_prop(arm_parent,"IK_FK",0.0)
        leg_parent=f"thigh_parent.{side}"
        if f"pole_leg.{side}" in usable_slots:
            set_prop(leg_parent,"pole_vector",1.0)
        if leg_mode=="FK" or (f"thigh.{side}" in usable_slots and f"ik_foot.{side}" not in usable_slots):
            set_prop(leg_parent,"IK_FK",1.0)
        elif leg_mode=="IK" and f"ik_foot.{side}" in usable_slots:
            set_prop(leg_parent,"IK_FK",0.0)

    if prop_curves:
        target.update_tag()
    return prop_curves

def pole_location(root_pos,mid_pos,end_pos,anat_dir,distance):
    """Place a 2-bone IK pole target in the limb's bend plane, smoothly falling
    back to the upper bone's rotated rest pole axis when the limb is straight."""
    line=end_pos-root_pos
    line_len=line.length
    u=line/max(line_len,1e-6)
    geom=(mid_pos-root_pos)-u*((mid_pos-root_pos).dot(u))
    anat=anat_dir-u*(anat_dir.dot(u))
    anat=anat.normalized() if anat.length>1e-6 else Vector((0,-1,0))
    geom_len=geom.length
    span=max(distance,line_len,1e-4)
    if geom_len<1e-5 or (geom.dot(anat)<0 and geom_len<0.025*span):
        direction=anat
    else:
        w=min(1.0,geom_len/(0.05*span))
        blended=geom.normalized()*w+anat*(1.0-w)
        direction=blended.normalized() if blended.length>1e-6 else geom.normalized()
    return (root_pos+end_pos)*.5+direction*distance

def retarget(context,source,target,rows,frame_start,frame_end,align_rest=True,in_place=False,
             leg_mode="BOTH",arm_mode="BOTH",height_offset=0.0,action_name=""):
    """Key `target` so that it performs `source`'s motion. Returns the new action."""
    if source==target:
        raise ValueError("Choose two different armatures")
    if frame_end<frame_start:
        raise ValueError("The frame range is empty")
    by_slot={}
    for r in rows:
        if not r.get("ref") or r["ref"] not in target.data.bones:
            r=dict(r,ref=r.get("target",""))
        by_slot[r["slot"]]=r
    usable=[]
    for r in by_slot.values():
        if not r["source"] or not r["target"]:
            continue
        if r["source"] not in source.data.bones:
            raise ValueError("Source bone not found: "+r["source"])
        if r["target"] not in target.data.bones:
            raise ValueError("Target bone not found: "+r["target"])
        base,side=slot_base(r["slot"])
        if leg_mode=="IK" and base in {"thigh","shin","foot"} and by_slot.get("ik_foot."+side,{}).get("target"):
            continue
        if leg_mode=="IK" and base=="toe" and by_slot.get("ik_toe."+side,{}).get("target"):
            continue
        if leg_mode=="FK" and r["kind"] in {"IK_FOOT","POLE","IK_TOE"}:
            continue
        if arm_mode=="IK" and base in {"upper_arm","forearm","hand"} and by_slot.get("ik_hand."+side,{}).get("target"):
            continue
        if arm_mode=="FK" and r["kind"] in {"IK_HAND","POLE_ARM"}:
            continue
        usable.append(r)
    if not usable:
        raise ValueError("No bones are mapped. Run Auto-map or fill in the table")
    lookup={r["slot"]:r for r in usable}

    # Rest geometry. A chain bone's direction runs to the next mapped joint.
    def direction(arm,which,r):
        base,side=slot_base(r["slot"])
        if base.startswith("spine"):
            index=int(r["slot"].split(".")[1])
            nxt=by_slot.get(f"spine.{index+1}") or by_slot.get("neck")
        elif base in FINGERS:
            index=int(r["slot"].split(".")[1])
            nxt=by_slot.get(f"{base}.{index+1}.{side}")
        elif base=="neck":
            nxt=by_slot.get("head")
        elif base in {"ik_foot"}:
            nxt=by_slot.get("toe."+side)
        elif base in {"hand","ik_hand"}:
            nxt=by_slot.get(f"middle.1.{side}")
        else:
            nxt=by_slot.get(f"{CHILD[base]}.{side}") if base in CHILD else None
        mine=r[which] if which=="source" else r["ref"]
        other=(nxt or {}).get(which if which=="source" else "ref")
        if other and other in arm.data.bones and other!=mine:
            vector=rest_matrix(arm,other).translation-rest_matrix(arm,mine).translation
            return vector.normalized() if vector.length>1e-6 else None
        if base in {"foot","ik_foot"} and mine in arm.data.bones:
            bone=arm.data.bones[mine]
            vector=(arm.matrix_world @ bone.tail_local)-(arm.matrix_world @ bone.head_local)
            return vector.normalized() if vector.length>1e-6 else None
        return None

    # Compute rest-alignment for all valid rows (including upper_arm/forearm/thigh
    # even in IK-only mode, so IK hands and poles still know the limb swing).
    all_valid=[r for r in by_slot.values() if r["source"] in source.data.bones and r["ref"] in target.data.bones]
    align={}
    for r in all_valid:
        correction=Quaternion()
        if align_rest and r["kind"] in {"ROT","IK_FOOT","IK_HAND","IK_TOE"} and slot_base(r["slot"])[0]!="head":
            a=direction(source,"source",r)
            b=direction(target,"ref",r)
            if a and b:
                correction=b.rotation_difference(a)
            else:
                correction=None
        align[r["slot"]]=correction
    for r in all_valid:
        if align[r["slot"]] is None:
            base,side=slot_base(r["slot"])
            parent=INHERIT.get(base)
            if base in FINGERS:
                index=int(r["slot"].split(".")[1])
                inherited=align.get(f"{base}.{index-1}.{side}")
            else:
                inherited=align.get(f"{parent}.{side}") if parent else None
            align[r["slot"]]=inherited or Quaternion()
    for r in usable:
        align.setdefault(r["slot"],Quaternion())

    source_rest={r["slot"]:rest_matrix(source,r["source"]) for r in all_valid}
    for r in usable:
        source_rest.setdefault(r["slot"],rest_matrix(source,r["source"]))
    target_rest={r["slot"]:rest_matrix(target,r["target"]) for r in usable}
    ref_rest={r["slot"]:rest_matrix(target,r["ref"]) for r in all_valid}
    for r in usable:
        ref_rest.setdefault(r["slot"],rest_matrix(target,r["ref"]))
    source_rest_rot={slot:rotation_of(m) for slot,m in source_rest.items()}
    target_rest_rot={slot:rotation_of(m) for slot,m in target_rest.items()}
    source_legs=leg_length(source,by_slot,"source")
    target_legs=leg_length(target,by_slot,"ref")
    if source_legs>1e-6 and target_legs>1e-6:
        scale=target_legs/source_legs
    else:
        hips=by_slot.get("hips")
        a=rest_matrix(source,hips["source"]).translation.z-source.matrix_world.translation.z if hips and hips["source"] in source.data.bones else 0
        b=rest_matrix(target,hips["ref"] if hips.get("ref") in target.data.bones else hips["target"]).translation.z-target.matrix_world.translation.z \
            if hips and hips["target"] in target.data.bones else 0
        scale=b/a if a>1e-6 and b>1e-6 else 1.0

    # Precompute rest pole directions & distances for leg and arm IK poles.
    leg_pole_rest={}
    arm_kinematics={}
    for side in SIDES:
        if f"pole_leg.{side}" in lookup:
            p_pos=target_rest[f"pole_leg.{side}"].translation
            m_pos=ref_rest[f"pole_leg.{side}"].translation
            d=p_pos-m_pos
            leg_pole_rest[side]=(d.normalized() if d.length>1e-6 else Vector((0,-1,0)),
                                 max(target_legs*.75,d.length))
        ua,fa,ha=by_slot.get(f"upper_arm.{side}"),by_slot.get(f"forearm.{side}"),by_slot.get(f"hand.{side}")
        if (f"ik_hand.{side}" in lookup or f"pole_arm.{side}" in lookup) and ua and fa and ha \
                and all(x["source"] in source.data.bones and x["ref"] in target.data.bones for x in (ua,fa,ha)):
            u_rest=ref_rest[f"upper_arm.{side}"].translation
            f_rest=ref_rest[f"forearm.{side}"].translation
            h_rest=ref_rest[f"hand.{side}"].translation
            arm_len=(f_rest-u_rest).length+(h_rest-f_rest).length
            p_dir,p_dist=Vector((0,1,0)),max(arm_len*.75,.3)
            if f"pole_arm.{side}" in lookup:
                d=target_rest[f"pole_arm.{side}"].translation-f_rest
                if d.length>1e-6:
                    p_dir,p_dist=d.normalized(),max(arm_len*.65,d.length)
            arm_kinematics[side]=dict(ref_upper=ua["ref"],vec_upper=f_rest-u_rest,vec_fore=h_rest-f_rest,
                                      pole_dir=p_dir,pole_dist=p_dist)

    scene=context.scene
    view_layer=context.view_layer
    previous_frame=scene.frame_current
    if context.object and context.object.mode!="OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    prop_curves=prepare_target_switches(target,set(lookup.keys()),arm_mode,leg_mode)
    view_layer.update()

    # Helper armature: one free bone per driven control, posed in world space.
    data=bpy.data.armatures.new(HELPER_NAME)
    helper=bpy.data.objects.new(HELPER_NAME,data)
    scene.collection.objects.link(helper)
    helper["cs_owned"]=True
    view_layer.objects.active=helper
    bpy.ops.object.mode_set(mode="EDIT")
    helper_name={}
    for index,r in enumerate(usable):
        bone=data.edit_bones.new(f"H{index:03d}")
        bone.head=(0,0,0)
        bone.tail=(0,.1,0)
        helper_name[r["slot"]]=bone.name
    bpy.ops.object.mode_set(mode="OBJECT")
    helper_rest_inverse={slot:data.bones[name].matrix_local.inverted() for slot,name in helper_name.items()}
    for bone in helper.pose.bones:
        bone.rotation_mode="QUATERNION"

    added=[]
    def constrain(pose_bone,kind,subtarget):
        c=pose_bone.constraints.new(kind)
        c.name=CONSTRAINT_NAME
        c.target=helper
        c.subtarget=subtarget
        c.target_space=c.owner_space="WORLD"
        added.append((pose_bone,c))
    for r in usable:
        pose_bone=target.pose.bones[r["target"]]
        if r["kind"] in {"HIPS","IK_FOOT","IK_HAND","POLE","POLE_ARM"}:
            constrain(pose_bone,"COPY_LOCATION",helper_name[r["slot"]])
        if r["kind"] not in {"POLE","POLE_ARM"}:
            constrain(pose_bone,"COPY_ROTATION",helper_name[r["slot"]])

    frames=list(range(frame_start,frame_end+1))
    samples={r["slot"]:{"loc":[],"rot":[]} for r in usable}
    source_inverse_rest={slot:q.inverted() for slot,q in source_rest_rot.items()}
    hips_row=lookup.get("hips")
    sample_rows={r["slot"]:r for r in usable}
    for side in arm_kinematics:
        for stem in ("upper_arm","forearm","hand"):
            slot=f"{stem}.{side}"
            if slot in by_slot:
                sample_rows[slot]=by_slot[slot]
    for side in leg_pole_rest:
        slot=f"thigh.{side}"
        if slot in by_slot and by_slot[slot]["source"] in source.data.bones:
            sample_rows[slot]=by_slot[slot]

    # Leg joints anchor all translation, so neither rest pose has to be a
    # neutral stand: hips and ankles are measured from the ground up.
    joints={}
    for side in SIDES:
        thigh,foot=by_slot.get("thigh."+side),by_slot.get("foot."+side)
        if thigh and foot and thigh["source"] in source.data.bones and foot["source"] in source.data.bones \
                and thigh.get("ref") in target.data.bones and foot.get("ref") in target.data.bones:
            joints[side]=(thigh,foot)
    grounded=len(joints)==2 and source_legs>1e-6 and target_legs>1e-6
    arm_ik_rows=[r for r in usable if r["kind"] in {"IK_HAND","POLE_ARM"}]
    primary_rows=[r for r in usable if r["kind"] not in {"IK_HAND","POLE_ARM"}]
    try:
        # Pass 1: sample the source in world space.
        track=[]
        for frame in frames:
            scene.frame_set(frame)
            world={slot:source.matrix_world @ source.pose.bones[r["source"]].matrix for slot,r in sample_rows.items()}
            legs={side:((source.matrix_world @ source.pose.bones[thigh["source"]].matrix).translation,
                        (source.matrix_world @ source.pose.bones[foot["source"]].matrix).translation)
                  for side,(thigh,foot) in joints.items()}
            track.append((world,legs))
        if grounded:
            source_ground=min(ankle.z for _,legs in track for _,ankle in legs.values())
            source_origin=Vector((source.matrix_world.translation.x,source.matrix_world.translation.y,source_ground))
            hip_rest={side:rest_matrix(target,thigh["ref"]).translation for side,(thigh,foot) in joints.items()}
            ankle_rest={side:rest_matrix(target,foot["ref"]).translation for side,(thigh,foot) in joints.items()}
            target_middle=(hip_rest["L"]+hip_rest["R"])*.5
            target_origin=Vector((target_middle.x,target_middle.y,min(v.z for v in ankle_rest.values())))
        # Pass 2: pose the helper, let the constraints drive the controls, read them back.
        for frame,(world,legs) in zip(frames,track):
            scene.frame_set(frame)
            delta={slot:rotation_of(m) @ source_inverse_rest[slot] for slot,m in world.items()}
            travel=Vector((0,0,0))
            if grounded:
                middle=(legs["L"][0]+legs["R"][0])*.5
                if in_place:
                    travel=Vector((middle.x-source_origin.x,middle.y-source_origin.y,0))
                def place(point):
                    return target_origin+(point-travel-source_origin)*scale
                ankles={side:place(legs[side][1]) for side in SIDES}
            elif in_place and hips_row:
                travel=world["hips"].translation-source_rest["hips"].translation
                travel.z=0
            desired={}
            for r in primary_rows:
                slot=r["slot"]
                swing=delta[slot] @ align[slot]
                rotation=swing @ target_rest_rot[slot]
                location=target_rest[slot].translation.copy()
                side=slot_base(slot)[1]
                if r["kind"]=="HIPS":
                    if grounded:
                        # Carry the control rigidly with the hip joints.
                        location=place(middle)+swing @ (target_rest[slot].translation-target_middle)
                    else:
                        location=location+(world[slot].translation-source_rest[slot].translation-travel)*scale
                    location.z+=height_offset
                elif r["kind"]=="IK_FOOT":
                    if grounded:
                        ankle=ankles[side]
                    else:
                        ankle=ref_rest[slot].translation+(world[slot].translation-source_rest[slot].translation-travel)*scale
                    # The control may pivot away from the ankle, e.g. at the heel.
                    location=ankle+swing @ (target_rest[slot].translation-ref_rest[slot].translation)
                elif r["kind"]=="POLE" and side in legs:
                    hip,ankle=legs[side]
                    knee=world[slot].translation
                    thigh_slot=f"thigh.{side}"
                    thigh_swing=(delta[thigh_slot] @ align[thigh_slot]) if thigh_slot in delta else swing
                    p_dir,p_dist=leg_pole_rest.get(side,(Vector((0,-1,0)),max(target_legs,.5)*.75))
                    t_hip=place(hip) if grounded else (ref_rest.get(thigh_slot,ref_rest[slot]).translation+(hip-travel)*scale)
                    t_knee=place(knee) if grounded else (ref_rest[slot].translation+(knee-source_rest[slot].translation-travel)*scale)
                    t_ankle=ankles[side] if grounded else ref_rest[slot].translation
                    location=pole_location(t_hip,t_knee,t_ankle,thigh_swing @ p_dir,
                                           max(p_dist,(t_ankle-t_hip).length*.75))
                desired[slot]=(location,rotation)
            for slot,(location,rotation) in desired.items():
                matrix=Matrix.Translation(location) @ rotation.to_matrix().to_4x4()
                helper.pose.bones[helper_name[slot]].matrix_basis=helper_rest_inverse[slot] @ matrix
            helper.update_tag()
            view_layer.update()

            # Substep 2: anchor IK hands and elbow poles from the target's posed shoulder
            # sockets so arm proportions never hyper-extend or under-bend the IK chain.
            if arm_ik_rows:
                arm_targets={}
                for side,kin in arm_kinematics.items():
                    shoulder_world=target.matrix_world @ target.pose.bones[kin["ref_upper"]].head
                    swing_u=delta[f"upper_arm.{side}"] @ align[f"upper_arm.{side}"]
                    swing_f=delta[f"forearm.{side}"] @ align[f"forearm.{side}"]
                    elbow_world=shoulder_world+swing_u @ kin["vec_upper"]
                    wrist_world=elbow_world+swing_f @ kin["vec_fore"]
                    arm_targets[side]=(shoulder_world,elbow_world,wrist_world,swing_u)
                for r in arm_ik_rows:
                    slot=r["slot"]
                    side=slot_base(slot)[1]
                    swing=delta[slot] @ align[slot]
                    rotation=swing @ target_rest_rot[slot]
                    location=target_rest[slot].translation.copy()
                    if side in arm_targets:
                        s_pos,e_pos,w_pos,swing_u=arm_targets[side]
                        if r["kind"]=="IK_HAND":
                            location=w_pos+swing @ (target_rest[slot].translation-ref_rest[slot].translation)
                        elif r["kind"]=="POLE_ARM":
                            kin=arm_kinematics[side]
                            location=pole_location(s_pos,e_pos,w_pos,swing_u @ kin["pole_dir"],kin["pole_dist"])
                    else:
                        location=ref_rest[slot].translation+(world[slot].translation-source_rest[slot].translation-travel)*scale
                    matrix=Matrix.Translation(location) @ rotation.to_matrix().to_4x4()
                    helper.pose.bones[helper_name[slot]].matrix_basis=helper_rest_inverse[slot] @ matrix
                helper.update_tag()
                view_layer.update()

            for r in usable:
                pose_bone=target.pose.bones[r["target"]]
                local=target.convert_space(pose_bone=pose_bone,matrix=pose_bone.matrix,
                                           from_space="POSE",to_space="LOCAL")
                samples[r["slot"]]["loc"].append(local.to_translation())
                samples[r["slot"]]["rot"].append(local.to_quaternion())
    finally:
        for pose_bone,constraint in added:
            pose_bone.constraints.remove(constraint)
        bpy.data.objects.remove(helper,do_unlink=True)
        bpy.data.armatures.remove(data)

    target.animation_data_create()
    animation=target.animation_data
    if animation.action:
        animation.action.use_fake_user=True
    action=bpy.data.actions.new(action_name or f"{target.name} · from {source.name}")
    action.use_fake_user=True
    action["cs_retarget"]=True
    action["cs_retarget_source"]=source.name
    animation.action=action
    for prop_path,group,val in prop_curves:
        write_curve(action,target,prop_path,0,group,[frame_start],[val])
    for r in usable:
        pose_bone=target.pose.bones[r["target"]]
        group=r["target"]
        data_samples=samples[r["slot"]]
        base=pose_bone.path_from_id()
        if r["kind"] in {"HIPS","IK_FOOT","IK_HAND","POLE","POLE_ARM"}:
            for axis in range(3):
                write_curve(action,target,base+".location",axis,group,frames,[v[axis] for v in data_samples["loc"]])
        if r["kind"] in {"POLE","POLE_ARM"}:
            continue
        mode=pose_bone.rotation_mode
        if mode=="QUATERNION":
            previous=None
            values=[]
            for q in data_samples["rot"]:
                if previous is not None:
                    q.make_compatible(previous)
                previous=q
                values.append(q)
            for axis in range(4):
                write_curve(action,target,base+".rotation_quaternion",axis,group,frames,[q[axis] for q in values])
        elif mode=="AXIS_ANGLE":
            values=[]
            for q in data_samples["rot"]:
                axis_vector,angle=q.to_axis_angle()
                values.append((angle,axis_vector.x,axis_vector.y,axis_vector.z))
            for axis in range(4):
                write_curve(action,target,base+".rotation_axis_angle",axis,group,frames,[v[axis] for v in values])
        else:
            previous=None
            values=[]
            for q in data_samples["rot"]:
                euler=q.to_euler(mode,previous) if previous is not None else q.to_euler(mode)
                previous=euler
                values.append(euler)
            for axis in range(3):
                write_curve(action,target,base+".rotation_euler",axis,group,frames,[e[axis] for e in values])
    target.update_tag()
    scene.frame_set(previous_frame)
    return action,len(usable),scale

def import_fbx(context,filepath):
    """Import an FBX and return its armature. Mixamo files need no special options."""
    before=set(bpy.data.objects)
    if context.object and context.object.mode!="OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.import_scene.fbx(filepath=filepath,ignore_leaf_bones=False,automatic_bone_orientation=False)
    created=[obj for obj in bpy.data.objects if obj not in before]
    armatures=[obj for obj in created if obj.type=="ARMATURE"]
    if not armatures:
        raise ValueError("The file contains no skeleton")
    arm=max(armatures,key=lambda obj:len(obj.data.bones))
    # Some Mixamo FBX files store metre bone coordinates inside a centimetre unit
    # header, leaving a 1.7 cm armature (`scale = 0.01`) in Blender. Restore 1.7 m.
    if arm.data.bones:
        world_zs=[(arm.matrix_world @ pt).z for b in arm.data.bones for pt in (b.head_local,b.tail_local)]
        local_span=max((pt.length for b in arm.data.bones for pt in (b.head_local,b.tail_local)),default=0.0)
        world_span=max(world_zs)-min(world_zs)
        if 0<world_span<0.05 and 0.3<=local_span<=10.0 and min(abs(s) for s in arm.scale)<0.05:
            for obj in created:
                if obj.parent not in created:
                    obj.scale=tuple(s*100.0 for s in obj.scale)
            context.view_layer.update()
    return arm,created
