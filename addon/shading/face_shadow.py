"""The bangs-on-face shadow, `M_FaceShadowMesh`, on a camera-invisible caster and a light pair.

Per character (stage 7, after the split, the materials and the outlines):

* **JSON.** The mesh JSON's slot `FS_*` must hang (`LODSectionExtraMaterialMap`) on the bangs section: `MI_Bangs`,
  or `MI_Hair` on a model whose bangs are its hair (`routing.BANGS_FROM_HAIR`); its MI's parent must be
  `M_FaceShadowMesh`; `UseHairVertexAni` on is skipped. Any other host (`MI_Body`, `MI_Hair` elsewhere), an orphan
  slot, another master: one report line, nothing built.
* **Parts.** Source = the part whose material is the host slot's MI (the bangs). Receivers = the **Face and Eye**
  parts only (not Up / Down / Cloth), never a translucent one.
* **Scene, once.** `WW_FaceShadowMesh` and the point lights `WW_FSM_Shadow` (red, shadows) and
  `WW_FSM_Ref` (green, no shadow), 2e4 W, radius 0.0001, jitter on, following `scene.camera`; shadow jitter in the
  viewport. Needs a scene camera and shadows on, else reported and skipped. An existing pair is updated in place.
  Both carry the object property `ww_ignore` = 1 (excluded from `NG_EnvLights`). **Receivers:**
  the lights' receiver is `WW_FSM_Receivers`, a linking-only collection outside the scene (fake user) holding every
  object with a receiver material (`ww_face_shadow`), so lit (PBR) materials on other parts never see the 2e4 W
  pair. `sync_receivers` rebuilds it after every setup and from Update Scene Dependencies; a light whose receiver is `Characters` (the
  older setting) or none moves to it, any other receiver a file set is kept. An empty set would light
  everything (Blender 5.3), so with no receiver the lights stay on `Characters`. The blocker stays the file's
  (`Characters` or none). The addon links `WW_FaceShadowMesh` inside `Characters` only when the scene has none.
* **Caster.** `<source>_FS`, locked, unselectable, shadow-only, its one modifier `FaceShadowMesh` on
  `GN_FaceShadowMesh` (from the shader .blend): Source, Source Material, `PositionOffset` the MI's raw (R, G, B) -- the
  group mirrors and scales it --, `UseDistanceOffset`, `VCol Attr` COL0, `Unit Scale` 0.01, `Bias Comp` 0.0002.
  `UseDistanceOffset` != 0 without a float `COL0` is reported and written 0: the per-vertex scale would read
  bytes still in sRGB.
* **Receivers.** The main group (`NG_Shader_Character_V1` / `_V2` /
  `NG_Shader_Eye`) gets `UseFaceShadowMesh` on and `FS_SolidShadowStrength` the MI's (default 0.5), found by name;
  linked inputs are left alone. No node, no material is added.
* **Camera.** `retarget(scene)` points both lights at the current scene camera; run after every setup and
  from the Retarget Face Shadow button.
"""

from pathlib import Path

import bpy
from mathutils import Matrix

from ..core import json_read, modifiers, naming
from . import routing

GROUP = "GN_FaceShadowMesh"
MODIFIER = "FaceShadowMesh"
COLLECTION = "WW_FaceShadowMesh"
RECEIVERS = "WW_FSM_Receivers"  # linking-only receiver set of the light pair (not in the scene)
SHADOW_LIGHT, REF_LIGHT = "WW_FSM_Shadow", "WW_FSM_Ref"
IGNORE = "ww_ignore"            # NG_EnvLights skips these lights
LIGHTS = {SHADOW_LIGHT: ((1.0, 0.0, 0.0), True), REF_LIGHT: ((0.0, 1.0, 0.0), False)}
LIGHT_VALUES = {"energy": 2.0e4, "shadow_soft_size": 0.0001, "use_shadow_jitter": True,
                "shadow_filter_radius": 0.0, "shadow_maximum_resolution": 0.0001, "diffuse_factor": 1.0,
                "specular_factor": 0.0, "transmission_factor": 0.0, "volume_factor": 0.0}
MAINS = ("NG_Shader_Character_V1", "NG_Shader_Character_V2", "NG_Shader_Eye")
USE, STRENGTH = "UseFaceShadowMesh", "FS_SolidShadowStrength"
RECEIVER_KINDS = ("Face", "Eye")
MASTER, HOST_SLOT = "M_FaceShadowMesh", "MI_Bangs"
DEFAULTS = {"PositionOffset": (0.0, -0.3, -0.5), "UseDistanceOffset": 0.0, "SolidShadowStrength": 0.5}
FIXED = {"VCol Attr": "COL0", "Unit Scale": 0.01, "Bias Comp": 0.0002}


def note(ctx, message):
    ctx.report.note("face shadow: " + message)


# ---------------------------------------------------------------------- JSON

def mesh_entry(model_path):
    for entry in json_read.load(Path(model_path).with_suffix(".json")) or []:
        if isinstance(entry, dict) and json_read.material_slots(entry):
            return entry
    return None


def model_paths(ctx):
    """Every model of this import: the main one, a two-part character's second model, an NPC's parts. A split
    character keeps its `FS_` slot with the bangs: Kmola's `_Hair1` / `_Hair2` carry it, her `_Body` does not."""
    paths = getattr(ctx, "part_paths", None) or [getattr(ctx, "model_path", None)]
    return [p for p in paths if p]


def host_of(ctx):
    """`host` over the import's models: the first that has an FS slot, else the first reason, else (None, None)."""
    reason = None
    for path in model_paths(ctx):
        found, why = host(path)
        if found is not None:
            return found, None
        reason = reason or why
    return None, reason


def all_extra_hosts(ctx):
    """`extra_hosts` of every model of the import, merged (the main model's first)."""
    found = {}
    for path in reversed(model_paths(ctx)):
        found.update(extra_hosts(path))
    return found


def host(model_path):
    """(FS slot, its MI package, host slot name, host MI leaf) or (None, why)."""
    from ..effects import effect_sources
    entry = mesh_entry(model_path)
    if entry is None:
        return None, "no mesh JSON"
    slots = json_read.material_slots(entry)
    fs = [k for k, s in enumerate(slots) if str(s.get(json_read.SLOT_NAME, "")).startswith("FS_")]
    if not fs:
        return None, None                   # no face shadow on this model
    k = fs[0]
    lod = ((entry.get("Properties") or entry).get("LODInfo") or [{}])[0]
    extra = lod.get("LODSectionExtraMaterialMap") or []
    section = next((i for i, e in enumerate(extra) if k in (e.get("MaterialMap") or [])), None)
    if section is None:
        return None, "FS slot %s hosted on no section, skipped" % slots[k].get(json_read.SLOT_NAME)
    slot = section_slot(entry, slots, section)
    if not isinstance(slot, int) or not 0 <= slot < len(slots):
        return None, "FS slot %s: its host section %d has no material slot (%s), skipped" % (
            slots[k].get(json_read.SLOT_NAME), section, slot)
    host_name = slots[slot].get(json_read.SLOT_NAME)
    return (k, effect_sources.norm(slot_reference(slots[k])), host_name,
            effect_sources.leaf(effect_sources.norm(slot_reference(slots[slot])))), None


def slot_reference(slot):
    return next((slot.get(key) for key in json_read.MATERIAL_KEYS if slot.get(key)), None)


def section_slot(entry, slots, section):
    """The material slot of mesh section `section`: `LODMaterialMap[section]` when it is a slot index; any other
    value (65535 = INDEX_NONE, 65531-65534 on Yinlin, Jiyan ...) means no override -- the section's own
    `LODModels[0].Sections[section].MaterialIndex` (as on Daniya's Md10011_Body)."""
    lod = ((entry.get("Properties") or entry).get("LODInfo") or [{}])[0]
    lmm = lod.get("LODMaterialMap") or []
    override = lmm[section] if section < len(lmm) else None
    sections = ((entry.get("LODModels") or [{}])[0] or {}).get("Sections") or []
    own = sections[section].get("MaterialIndex") if section < len(sections) else section
    return override if isinstance(override, int) and 0 <= override < len(slots) else own


def extra_hosts(model_path):
    """{extra slot's MI leaf: its host section's MI leaf} from the mesh JSON's `LODSectionExtraMaterialMap` (the
    `_OL`, `_FX` and `FS_` slots a section carries besides its own)."""
    from ..effects import effect_sources
    entry = mesh_entry(model_path)
    if entry is None:
        return {}
    slots = json_read.material_slots(entry)
    lod = ((entry.get("Properties") or entry).get("LODInfo") or [{}])[0]
    found = {}
    for section, item in enumerate(lod.get("LODSectionExtraMaterialMap") or []):
        slot = section_slot(entry, slots, section)
        if not isinstance(slot, int) or not 0 <= slot < len(slots) or slot_reference(slots[slot]) is None:
            continue
        host_leaf = effect_sources.leaf(effect_sources.norm(slot_reference(slots[slot])))
        for k in item.get("MaterialMap") or []:
            if isinstance(k, int) and 0 <= k < len(slots) and slot_reference(slots[k]) is not None:
                found[effect_sources.leaf(effect_sources.norm(slot_reference(slots[k])))] = host_leaf
    return found


def extra_slots(model_path):
    """{host section's MI leaf: [(extra slot name, its MI leaf)]} from the mesh JSON's `LODSectionExtraMaterialMap`,
    in the map's order."""
    from ..effects import effect_sources
    entry = mesh_entry(model_path)
    if entry is None:
        return {}
    slots = json_read.material_slots(entry)
    lod = ((entry.get("Properties") or entry).get("LODInfo") or [{}])[0]
    found = {}
    for section, item in enumerate(lod.get("LODSectionExtraMaterialMap") or []):
        slot = section_slot(entry, slots, section)
        if not isinstance(slot, int) or not 0 <= slot < len(slots) or slot_reference(slots[slot]) is None:
            continue
        host_leaf = effect_sources.leaf(effect_sources.norm(slot_reference(slots[slot])))
        for k in item.get("MaterialMap") or []:
            if isinstance(k, int) and 0 <= k < len(slots) and slot_reference(slots[k]) is not None:
                found.setdefault(host_leaf, []).append((str(slots[k].get(json_read.SLOT_NAME) or ""),
                                                        effect_sources.leaf(effect_sources.norm(
                                                            slot_reference(slots[k])))))
    return found


def mi_values(export_root, package):
    """(PositionOffset, UseDistanceOffset, SolidShadowStrength, parent, UseHairVertexAni) from the `_FS` MI."""
    from ..effects import effect_sources
    exports = effect_sources.load_package(export_root, package) or []
    entry = next((e for e in exports if isinstance(e, dict) and isinstance(e.get("Properties"), dict)), None)
    if entry is None:
        return None
    props = entry["Properties"]
    vectors = {v["ParameterInfo"]["Name"]: v["ParameterValue"] for v in props.get("VectorParameterValues") or []}
    scalars = {v["ParameterInfo"]["Name"]: float(v["ParameterValue"])
               for v in props.get("ScalarParameterValues") or []}
    offset = vectors.get("PositionOffset")
    offset = (offset["R"], offset["G"], offset["B"]) if isinstance(offset, dict) else DEFAULTS["PositionOffset"]
    parent = str((props.get("Parent") or {}).get("ObjectName") or "")
    statics = (props.get("StaticParameters") or props.get("StaticParametersRuntime") or {})
    vertex_ani = any((s.get("ParameterInfo") or {}).get("Name") == "UseHairVertexAni" and s.get("Value")
                     for s in statics.get("StaticSwitchParameters") or [])
    return (tuple(float(c) for c in offset), scalars.get("UseDistanceOffset", DEFAULTS["UseDistanceOffset"]),
            scalars.get("SolidShadowStrength", DEFAULTS["SolidShadowStrength"]), parent, vertex_ani)


# ---------------------------------------------------------------------- scene

def collection(name):
    found = bpy.data.collections.get(name)
    return found if found is not None else bpy.data.collections.new(name)


def setup_scene(ctx, scene):
    """The collections and the light pair, once. Returns True when the scene can take casters."""
    problems = []
    if scene.camera is None:
        problems.append("the scene has no camera (the light pair follows it)")
    if not getattr(scene.eevee, "use_shadows", True):
        problems.append("EEVEE shadows are off (no band anywhere)")
    if problems:
        ctx.report.warn("setup", "face shadow not set up: %s" % "; ".join(problems))
        return False
    from ..importer import finish
    characters = finish.characters_collection(scene, ctx.report)
    home = collection(COLLECTION)
    if home not in scene.collection.children_recursive:
        # Only a scene without it: where the shader file puts it, and its view-layer states, are kept.
        characters.children.link(home)
    for name, (colour, shadow) in LIGHTS.items():
        obj = bpy.data.objects.get(name)
        if obj is None:
            obj = bpy.data.objects.new(name, bpy.data.lights.new(name, "POINT"))
            home.objects.link(obj)
        light = obj.data
        obj[IGNORE] = 1
        light.color = colour
        light.use_shadow = shadow
        for key, value in LIGHT_VALUES.items():
            if hasattr(light, key):
                setattr(light, key, value)
        if obj.light_linking.receiver_collection is None:
            obj.light_linking.receiver_collection = characters
        if not any(c.type == "COPY_TRANSFORMS" for c in obj.constraints):
            obj.constraints.new("COPY_TRANSFORMS")
    if hasattr(scene.eevee, "use_shadow_jitter_viewport"):
        scene.eevee.use_shadow_jitter_viewport = True
    retarget(scene)
    return True


def receiver_objects(scene):
    """The scene's mesh objects with a receiver material (tagged `ww_face_shadow` by `run`)."""
    return [o for o in scene.objects if o.type == "MESH"
            and any(s.material is not None and RECEIVER in s.material for s in o.material_slots)]


def pair_scenes(scene):
    """Every scene that holds the light pair, and `scene` itself: the pair and its receiver set are one per file."""
    found = [s for s in bpy.data.scenes if any(name in s.objects for name in LIGHTS)]
    return found if scene in found else found + [scene]


def sync_receivers(scene):
    """`WW_FSM_Receivers` = exactly the receiver objects of every scene holding the light pair; the light pair's
    receiver moved onto it from `Characters` (or none). Returns (members, lights moved). With no member the set is
    left unused: an empty receiver collection lights every object."""
    wanted = []
    for each in pair_scenes(scene):
        wanted += [o for o in receiver_objects(each) if o not in wanted]
    found = bpy.data.collections.get(RECEIVERS)
    if not wanted and found is None:
        return [], []
    home = found if found is not None else bpy.data.collections.new(RECEIVERS)
    home.use_fake_user = True
    for obj in list(home.objects):
        if obj not in wanted:
            home.objects.unlink(obj)
    for obj in wanted:
        if obj.name not in home.objects:
            home.objects.link(obj)
    characters = bpy.data.collections.get("Characters")
    moved = []
    for name in LIGHTS:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        linking = obj.light_linking
        if wanted and linking.receiver_collection in (None, characters):
            linking.receiver_collection = home
            moved.append(name)
        elif not wanted and linking.receiver_collection is home and characters is not None:
            linking.receiver_collection = characters
            moved.append(name)
    return [o.name for o in wanted], moved


def retarget(scene):
    """Both lights onto the current scene camera. Returns the lights retargeted."""
    done = []
    for name in LIGHTS:
        obj = bpy.data.objects.get(name)
        constraint = next((c for c in obj.constraints if c.type == "COPY_TRANSFORMS"), None) if obj else None
        if constraint is not None and scene.camera is not None and constraint.target is not scene.camera:
            constraint.target = scene.camera
            done.append(name)
    return done


# ---------------------------------------------------------------------- per character

def group(ctx):
    """`GN_FaceShadowMesh`, appended from the shader .blend when the file lacks it; None (reported) otherwise."""
    found = [g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == GROUP]
    if not found and ctx.shader_blend:
        with bpy.data.libraries.load(str(ctx.shader_blend), link=False) as (source, target):
            target.node_groups = [GROUP] if GROUP in source.node_groups else []
        found = [g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == GROUP]
    if len(found) != 1:
        ctx.report.warn("setup", "face shadow not set up: %s %s in the file" % (
            GROUP, "is not" if not found else "has %d copies" % len(found)))
        return None
    if not found[0].is_modifier:
        found[0].is_modifier = True
        note(ctx, "%s had its Modifier flag off; turned on" % GROUP)
    return found[0]


def main_node(material):
    if material is None or material.node_tree is None:
        return None
    return next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) in MAINS), None)


RECEIVER = "ww_face_shadow"       # on a receiver material: its FS_SolidShadowStrength


def reapply(material):
    """After a Switch State refill (its template reset turns the switch off): a receiver material
    gets `UseFaceShadowMesh` on and its strength again. Returns True when it was a receiver."""
    if material is None or RECEIVER not in material:
        return False
    node = main_node(material)
    if node is None or USE not in node.inputs or STRENGTH not in node.inputs \
            or node.inputs[USE].is_linked or node.inputs[STRENGTH].is_linked:
        return False
    node.inputs[USE].default_value = True
    node.inputs[STRENGTH].default_value = float(material[RECEIVER])
    return True


def receivers_of(ctx):
    found = []
    for name, obj in (getattr(ctx, "parts", None) or {}).items():
        if routing.part_kind(name) not in RECEIVER_KINDS or obj.type != "MESH":
            continue
        material_json = (getattr(ctx, "json", None) or {}).get(name)
        if material_json is not None and json_read.base_property(material_json, "BlendMode") == "BLEND_Translucent":
            note(ctx, "%s is translucent: not a receiver" % obj.name)
            continue
        if obj not in found:
            found.append(obj)
    return found


def run(ctx):
    """Stage 7 -- this character's face shadow. Returns the caster or None."""
    if not getattr(ctx, "model_path", None) or not getattr(ctx, "parts", None):
        return None
    found, why = host_of(ctx)
    if found is None:
        if why:
            note(ctx, why)
        return None
    _k, package, host_name, host_mi = found
    # A model whose bangs are its `Hair` (routing.BANGS_FROM_HAIR: one mesh for the whole hair)
    # hosts the caster on `MI_Hair`.
    wanted = "MI_" + routing.bangs_part_kind(ctx.model_path)
    if host_name not in (HOST_SLOT, wanted):
        note(ctx, "host %s, not set up (only the %s host is built)" % (host_name, wanted))
        return None
    values = mi_values(ctx.export_root, package)
    if values is None:
        ctx.report.warn("json", "face shadow: %s is not in the export" % package)
        return None
    offset, distance, strength, parent, vertex_ani = values
    if MASTER not in parent:
        note(ctx, "%s's parent is %s, not %s: skipped" % (package.rsplit("/", 1)[-1], parent or "unknown", MASTER))
        return None
    if vertex_ani:
        note(ctx, "%s uses UseHairVertexAni (not supported): skipped" % package.rsplit("/", 1)[-1])
        return None
    source = next((o for name, o in ctx.parts.items() if naming.same_asset(name, host_mi)), None)
    receivers = receivers_of(ctx)
    if source is None or not receivers:
        note(ctx, "no %s part with a Face / Eye part beside it: nothing built" % host_mi)
        return None
    if not source.material_slots or source.material_slots[0].material is None:
        ctx.report.warn("setup", "face shadow: %s has no material in slot 0" % source.name)
        return None
    node_group = group(ctx)
    if node_group is None or not setup_scene(ctx, ctx.scene):
        return None
    caster = build_caster(ctx, source, node_group, offset, distance)
    touched = []
    for obj in receivers:
        for slot in obj.material_slots:
            node = main_node(slot.material)
            if node is None or USE not in node.inputs or STRENGTH not in node.inputs:
                continue
            if node.inputs[USE].is_linked or node.inputs[STRENGTH].is_linked:
                ctx.report.warn("value", "face shadow: %s's %s / %s is linked, left alone" % (
                    slot.material.name, USE, STRENGTH))
                continue
            node.inputs[USE].default_value = True
            node.inputs[STRENGTH].default_value = float(strength)
            slot.material[RECEIVER] = float(strength)     # Switch State turns it on again
            touched.append(slot.material.name)
    sync_receivers(ctx.scene)
    note(ctx, "caster %s from %s (host %s), PositionOffset %s, UseDistanceOffset %s, FS_SolidShadowStrength %s; "
              "receivers %s" % (caster.name, source.name, host_name, tuple(round(c, 6) for c in offset),
                                caster.get("ww_distance_offset"), round(float(strength), 6),
                                ", ".join(touched) or "none with a main group"))
    from . import solid_view
    solid_view.apply_now()              # the new caster takes the state of the open 3D views
    return caster


def build_caster(ctx, source, node_group, offset, distance):
    name = source.name + "_FS"
    caster = bpy.data.objects.get(name)
    if caster is None:
        caster = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    for c in (bpy.data.collections[COLLECTION],):
        if caster.name not in c.objects:
            c.objects.link(caster)
    from . import env_lights
    env_lights.exclude_casters()        # env lights must not be blocked by it
    for modifier in list(caster.modifiers):
        modifiers.remove(caster, modifier)
    modifier = caster.modifiers.new(MODIFIER, "NODES")
    modifier.node_group = node_group
    ids = {i.name: i.identifier for i in node_group.interface.items_tree
           if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    col0 = source.data.attributes.get("COL0")
    if distance and (col0 is None or col0.data_type != "FLOAT_COLOR"):
        ctx.report.warn("value", "face shadow: UseDistanceOffset %s with %s COL0 on %s: written 0, the per-vertex "
                                 "scale would read bytes still in sRGB" % (distance, col0.data_type if col0 else "no",
                                                                          source.name))
        distance = 0.0
    written = {"Source": source, "Source Material": source.material_slots[0].material,
               "PositionOffset": offset, "UseDistanceOffset": float(distance)}
    written.update(FIXED)
    for key, value in written.items():
        if key in ids:
            modifiers.set_input(modifier, ids[key], value)
        else:
            ctx.report.warn("setup", "face shadow: %s has no input %s" % (GROUP, key))
    caster["ww_distance_offset"] = float(distance)
    caster.matrix_world = Matrix.Identity(4)
    caster.lock_location = caster.lock_rotation = caster.lock_scale = (True, True, True)
    caster.hide_select = True
    caster["ww_solid_hide"] = 1         # drawn in no Solid view (solid_view)
    caster.visible_camera = False
    caster.visible_shadow = True
    for flag in ("visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter",
                 "visible_raycast"):
        if hasattr(caster, flag):
            setattr(caster, flag, False)
    return caster


class WW_OT_retarget_face_shadow(bpy.types.Operator):
    """Point the face-shadow lights at the scene's current camera (after switching cameras)"""

    bl_idname = "ww.retarget_face_shadow"
    bl_label = "Retarget Face Shadow"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.scene is not None and bpy.data.objects.get(SHADOW_LIGHT) is not None

    def execute(self, context):
        done = retarget(context.scene)
        self.report({"INFO"}, "Face shadow lights on %s (%s)" % (
            context.scene.camera.name if context.scene.camera else "no camera",
            ", ".join(done) if done else "already there"))
        return {"FINISHED"}
