"""Afterimage family `GhostAbsorbed`: the ghost copies of `M_Character_Absorbed` (Jingran, Qiuyuan, Fuludelisi,
MingShiHuaShen, Adam; and the Vision clones' copies, through `afterimage_clone`).

The GhostHolo placement (posed copies at the spawn frames joined into one object, a table object, `GN_GhostTable`) with
the family's differences:

* the table's `dyn0` = the DataAsset's `dyn0_keys` curves (Mask Alpha Multiply, the rim strength), a key the DataAsset
  lacks = the MI's constant, a key the master does not have dropped (warned); its colour the DataAsset's `Color` curve
  when it has one, else the MI's `Color`, alpha 1: the table's rule "Color.a x dyn0.x > 0" is then "visible while the
  Mask Alpha Multiply curve is above 0";
* `Curve Time Scale` = 1 / the move's GhostLifeTime, no MainTex select, no Live Body, no distortion twin;
* each copy carries FACE `ww_layer_count` (the layer rule of its part's slot) and POINT `ww_absorbed_anchor_z` (the model
  anchor Empty's world Z at the spawn frame, else the copy's own bounding-box centre Z);
* the modifiers `GN_GhostTable` then the row's live group (the chain's values, the toon hull dropped, no actor or anchor
  object: the copies take the anchor from the attribute);
* the material `<Char>_GhostAbsorbed_Mat` is a copy of the template filled by `absorbed_state.fill` with the
  DataAsset's MI chain, `UseGhostTable` on, the table's two attributes read by attribute nodes added to the copy.
"""

import os

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import afterimage_new as new
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError

TEMP = "ghostabsorbed"
REQUIRED = ("ww_ghostSpawn", "ww_ghostCopy", "ww_absorbed_anchor_z", "ww_layer_count")
GHOST_ATTRIBUTES = (("Ghost Color Attr", "ww_ghostColor", "Ghost Color"), ("Ghost Dyn Attr", "ww_ghostDyn0", "Ghost Dyn"))
ANCHOR_PART = "_GhostOL_Anchor_"
LAYER_PROPERTY = "ww_layer_n"           # on a part: its layer count, set by whoever made it (a Vision clone part)
MATERIAL_REF = "MaterialRef"


def block_of(info):
    from . import effect_sources
    return ((effect_sources.master_map().get("masters") or {}).get(info.master) or {}).get("absorbed") or {}


def content_root(cfg):
    from pathlib import Path
    content = Path(cfg["TEXTURE_ROOT"])
    return content.parents[2] if len(content.parents) > 2 else content


def data_asset_mi(cfg, path):
    """(material info, DataAsset properties) of a ghost DataAsset's `MaterialRef`."""
    import json
    from . import effect_sources
    if not os.path.isfile(path):
        raise AfterimageError("DataAsset JSON not found: " + path)
    try:
        with open(path, encoding="utf-8") as handle:
            properties = json.load(handle)[0].get("Properties") or {}
    except (KeyError, IndexError, AttributeError, ValueError) as failure:
        raise AfterimageError("the DataAsset %s could not be read (%s)" % (os.path.basename(path), failure)) from failure
    package = effect_sources.norm(properties.get(MATERIAL_REF) or "")
    if not package:
        raise AfterimageError("DataAsset %s has no MaterialRef" % os.path.basename(path))
    info = effect_sources.material_info(content_root(cfg), package)
    if info.json is None:
        raise AfterimageError("%s is not in the export" % package)
    if not block_of(info):
        raise AfterimageError("%s's master %s has no absorbed block in master_map.json" % (info.name, info.master))
    return info, properties


def table(properties, view, fps, keys, substeps, lifetime=1.0):
    """Rows at a quarter frame over the curve time 0..`lifetime`: colour = the DataAsset's `Color`(t) else the MI's,
    alpha 1; dyn0 = (key0(t), key1(t), 0, 0), a key the DataAsset lacks = the MI's constant."""
    floats, dropped, warns = {}, [], []
    for entry in properties.get("FloatParameters", []):
        key, value = entry.get("Key"), entry.get("Value") or {}
        if key not in keys:
            dropped.append(key)
            continue
        if value.get("bUseCurve", False):
            data = (value.get("Curve") or {}).get("EditorCurveData") or {}
            for extrapolation in ("PreInfinityExtrap", "PostInfinityExtrap"):
                if data.get(extrapolation, "RCCE_Constant") != "RCCE_Constant":
                    warns.append("FloatParameters %s %s = %s: evaluated constant" % (key, extrapolation,
                                                                                      data[extrapolation]))
            floats[key] = new._fkeys(data.get("Keys") or [])
        else:
            floats[key] = float(value.get("Constant", 0.0))
    color = None
    for entry in properties.get("ColorParameters", []):
        if entry.get("Key") != "Color":
            continue
        value = entry.get("Value") or {}
        if value.get("bUseCurve"):
            curve = value.get("Curve") or {}
            color = [new._fkeys(((curve.get("ColorCurves" if i == 0 else "ColorCurves[%d]" % i) or {})
                                 .get("Keys") or [])) or None for i in range(4)]
        else:
            constant = value.get("Constant") or {}
            color = [float(constant.get(c, 0.0)) for c in "RGBA"]
    mi_color = list(tuple(view.colors.get("Color", (1.0, 1.0, 1.0, 1.0)))[:3])
    step = 1.0 / (fps * substeps)
    rows = int(round(lifetime / step)) + 1
    colours, dyn0 = [], []
    for i in range(rows):
        t = i * step
        values = []
        for key in keys:
            source = floats.get(key, float(view.scalars.get(key, 0.0)))
            values.append(float(new.rich_curve(source, t)) if isinstance(source, list) else float(source))
        dyn0.append((values + [0.0, 0.0, 0.0, 0.0])[:4])
        if color is not None and any(isinstance(c, list) for c in color):
            colours.append([float(new.rich_curve(c, t)) if c else 0.0 for c in color[:3]] + [1.0])
        elif color is not None:
            colours.append(list(color[:3]) + [1.0])
        else:
            colours.append(mi_color + [1.0])
    used = [k for k in keys if k in floats] + (["Color"] if color is not None else [])
    return {"fps": fps, "substeps": substeps, "step": step, "rows": rows, "span": (rows - 1) * step,
            "color": colours, "dyn0": dyn0, "dropped": dropped, "warnings": warns, "from_da": used,
            "start_time": float(properties.get("StartTime", 0.0))}


def model_slots(arm):
    """{slot: MI leaf} of the armature's model(s), or {}."""
    from ..states import controllers
    model = str(arm.get("ww_model", "")) if arm is not None else ""
    return controllers.mesh_parts(model) if model and os.path.isfile(model) else {}


def layer_counts(ob, slots, rule):
    """The layer count per material slot of `ob`: the object's own (a clone part), else the rule on the model's slot
    whose MI the slot's material comes from, else the rule's base (monsters: no see-through slots)."""
    from ..core import naming
    from ..shading import materials
    from ..states import absorbed_state
    from ..shading import routing
    if LAYER_PROPERTY in ob:
        return [float(ob[LAYER_PROPERTY])] * max(1, len(ob.material_slots))
    counts = []
    for slot in ob.material_slots or [None]:
        source = slot.material.get(materials.SOURCE_PROPERTY, "") if slot is not None and slot.material else ""
        name = next((s for s, mi in slots.items() if source and naming.same(mi, source) and s.startswith("MI_")), None)
        part = routing.slot_part(name) if name else ""
        counts.append(absorbed_state.layer_count(slots, part, rule) if part else float(rule.get("base", 2)))
    return counts


def anchor_of(arm):
    """The model's anchor Empty (the outline swap's) under `arm`, or None."""
    return next((o for o in bpy.data.objects if o.type == "EMPTY" and ANCHOR_PART in o.name and o.parent is arm), None)


def ghost_material(name, info, row, cfg, report):
    """A copy of the template with the MI chain's values, `UseGhostTable` on and the table's attribute nodes."""
    from ..states import absorbed_state
    block = block_of(info)
    view = absorbed_state.view_of(info.json)
    mat = bpy.data.materials[row["ghost_material"]].copy()
    mat.name = name
    unwritten = absorbed_state.fill(mat, view, block, content_root(cfg), report, info.json)
    tree = mat.node_tree
    node = tree.nodes["Absorbed"]
    absorbed_state.put_input(node, "UseGhostTable", True)
    for label, attribute, socket in GHOST_ATTRIBUTES:
        reader = tree.nodes.new("ShaderNodeAttribute")
        reader.name = reader.label = label
        reader.attribute_type = "GEOMETRY"
        reader.attribute_name = attribute
        reader.location = (node.location.x - 300, node.location.y - 700 - 200 * GHOST_ATTRIBUTES.index(
            (label, attribute, socket)))
        tree.links.new(reader.outputs["Color"], node.inputs[socket])
    for item in unwritten:
        report.warn(shared.CATEGORY, "afterimage: %s: %s not written" % (name, item))
    for item in absorbed_state.unbuilt(info.json, view, block):
        report.warn(shared.CATEGORY, "afterimage: %s: %s is set; not built" % (info.name, item))
    from ..shading import materials
    mat[materials.SOURCE_PROPERTY] = info.name
    mat.use_fake_user = False
    return mat, view, block


def live_modifier(ob, view, block, cfg, report, actor=None, anchor=None):
    """The row's live group as a modifier with the chain's values, the hull dropped, the objects given."""
    from ..states import absorbed_state
    md = ob.modifiers.new(block["live_modifier"], "NODES")
    md.node_group = bpy.data.node_groups[block["gn_group"]]
    values = absorbed_state.gn_values(view, block)
    values.update({"UV0 Attr": absorbed_state.UV0, "UnitScale": 0.01, "Drop Outline": True})
    for name, value in values.items():
        shared.mod_set_name(md, name, tuple(value) if isinstance(value, list) else value)
    for socket, parameter in (block.get("gn_textures") or {}).items():
        image = absorbed_state.load_texture(view.textures.get(parameter), content_root(cfg), "sRGB", True, report)
        if image is None:
            report.warn(shared.CATEGORY, "afterimage: %s: texture %s not loaded" % (ob.name, parameter))
        else:
            shared.mod_set_name(md, socket, image)
    if actor is not None:
        shared.mod_set_name(md, "Actor Object", actor)
    if anchor is not None:
        shared.mod_set_name(md, "Anchor Object", anchor)
    return md


def da_name(cfg):
    """The type's DataAsset: the setting, a DataAsset preset of the type, else the type's own."""
    entry = cfg["TYPE"]
    if cfg["DA_NAME"]:
        return cfg["DA_NAME"]
    if cfg.get("MI_PRESET") and cfg["MI_PRESET"] in (entry.get("presets") or {}):
        return cfg["MI_PRESET"]
    return entry.get("data_asset") or entry.get("notify_data_asset")


def place(scene, cfg, report, owner=None, arm=None, parts=None, frames=None, cts=None, gname=None, dname=None):
    """The whole placement; returns the ghost object. A Vision clone passes its armature, parts, spawn frames, curve
    time scale, ghost name and DataAsset."""
    T = cfg["TYPE"]
    row = T["row"]
    gname = gname or shared.ghost_name(cfg)
    if arm is None:
        report.note("afterimage: %s, scene %s, fps %s / %s" % (T["id"], scene.name, scene.render.fps,
                                                               scene.render.fps_base))
        shared.ensure_items(cfg, list(row["append"]), row["append_materials"], report)
        if owner is not None:
            shared.remove_tagged(owner, T["id"])
        arm = new.find_armature(cfg, scene, report)
    if parts is None:
        parts, _weapons, skipped = new.find_parts(cfg, scene, arm, [gname, gname + row["table_suffix"]], report)
        if skipped:
            report.note("afterimage: skipped: " + "; ".join(skipped))
    if not parts:
        raise AfterimageError("no mesh with an Armature modifier targeting %s" % arm.name)
    fps = scene.render.fps / scene.render.fps_base
    if frames is None:
        frames = shared.spawn_frames(scene, cfg)
        if cfg["LIFETIME_S"]:
            cts = 1.0 / float(cfg["LIFETIME_S"])        # the panel's Lifetime: the copy's life
        else:
            cts = shared.curve_time_scale(scene, cfg)    # 1 / the move's GhostLifeTime, 1 without a move
    dname = dname or da_name(cfg)
    dpath = os.path.join(cfg["TEXTURE_ROOT"], *row["data_asset_folder"].split("/"), dname + ".json")
    info, properties = data_asset_mi(cfg, dpath)
    mat, view, block = ghost_material(gname + row["material_suffix"], info, row, cfg, report)
    tab = table(properties, view, fps, list(row["dyn0_keys"]), row["table_substeps"])
    for w in tab["warnings"]:
        report.warn(shared.CATEGORY, "afterimage: DataAsset: " + w)
    for key in tab["dropped"]:
        report.warn(shared.CATEGORY, "afterimage: DataAsset key %s is no parameter of the master; dropped" % key)
    report.note("afterimage: DataAsset %s (%s): from the DataAsset %s, the rest from the MI; table %d rows, span %.5f s; "
                "%d spawn frames %s; Curve Time Scale %g" % (dname, info.name, tab["from_da"], tab["rows"], tab["span"],
                                                              len(frames), frames, cts))
    slots, rule = model_slots(arm), block.get("layer_rule") or {}
    anchor = anchor_of(arm)
    frame0 = scene.frame_current

    def ctx_dg():
        return bpy.context.evaluated_depsgraph_get()

    snaps = []
    for i, f in enumerate(frames):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        spawn_s = f * scene.render.fps_base / scene.render.fps
        anchor_z = float(anchor.matrix_world.translation.z) if anchor is not None else None
        for ob in parts:
            me = new.snapshot_live(ob, ctx_dg, None)
            nv, nf = len(me.vertices), len(me.polygons)
            a = me.attributes.new("ww_ghostSpawn", "FLOAT", "POINT")
            a.data.foreach_set("value", np.full(nv, spawn_s, np.float32))
            a = me.attributes.new("ww_ghostCopy", "INT", "POINT")
            a.data.foreach_set("value", np.full(nv, i, np.int32))
            z = anchor_z
            if z is None:
                co = np.empty(nv * 3, np.float32)
                me.vertices.foreach_get("co", co)
                co = co.reshape(-1, 3)
                z = float((co[:, 2].min() + co[:, 2].max()) / 2.0) if nv else 0.0
            a = me.attributes.new("ww_absorbed_anchor_z", "FLOAT", "POINT")
            a.data.foreach_set("value", np.full(nv, z, np.float32))
            counts = np.asarray(layer_counts(ob, slots, rule), np.float32)
            index = np.empty(nf, np.int32)
            me.polygons.foreach_get("material_index", index)
            a = me.attributes.new("ww_layer_count", "FLOAT", "FACE")
            a.data.foreach_set("value", counts[np.clip(index, 0, len(counts) - 1)])
            me.update()
            snaps.append(me)
    scene.frame_set(frame0)
    ghost, tmp_names, tmp_col = shared.join(scene, snaps, TEMP)
    ghost.name = gname
    ghost.data.name = gname + "_mesh"
    me = ghost.data
    shared.finish_join(ghost, tmp_names, tmp_col, snaps)
    for nm in REQUIRED:
        if nm not in me.attributes:
            raise AfterimageError("the attribute %s did not survive the join" % nm)
    nf = len(me.polygons)
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    centre = Vector(((co.min(0).astype(np.float64) + co.max(0).astype(np.float64)) / 2.0).tolist())
    me.transform(Matrix.Translation(-centre))
    ghost.location = centre
    ghost.rotation_euler = (0.0, 0.0, 0.0)
    ghost.scale = (1.0, 1.0, 1.0)
    ghost.visible_shadow = False
    me.materials.clear()
    me.materials.append(mat)
    me.polygons.foreach_set("material_index", np.zeros(nf, np.int32))
    me.update()
    ghost["ww_ghost_type"] = T["id"]
    ghost["ww_ghost_da"] = dname
    ghost["ww_ghost_spawn_frames"] = [int(x) for x in frames]
    colls = list(arm.users_collection) or [scene.collection]
    colls[0].objects.link(ghost)
    tob = new.make_table_object(gname + row["table_suffix"], tab, colls[0], dname)
    md = ghost.modifiers.new(row["modifiers"]["ghost"], "NODES")
    md.node_group = bpy.data.node_groups[row["modifiers"]["ghost"]]
    shared.mod_set_name(md, "Table", tob)
    shared.mod_set_name(md, "Curve Time Scale", float(cts))
    shared.mod_set_name(md, new.TEXTURE_MIN_AGE, float(row.get("texture_min_age_s", 0.0)))
    shared.mod_set_name(md, new.FADE_IN_END, 0.0)
    live_modifier(ghost, view, block, cfg, report)
    tagged_to = owner if owner is not None else arm
    for block_ in (ghost, tob, mat):
        shared.tag(block_, tagged_to, T["id"])
    report.note("afterimage: %s at %s, %d copies x %d parts, %d faces; anchor Z from %s; table %s; material %s (overlap %s)"
                % (ghost.name, tuple(round(x, 3) for x in ghost.location), len(frames), len(parts), nf,
                   anchor.name if anchor is not None else "each copy's bounding-box centre", tob.name, mat.name,
                   "on" if mat.use_transparency_overlap else "off"))
    return ghost
