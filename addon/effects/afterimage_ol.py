"""The inverted-hull afterimage family: one joined object of posed copies drawn as a translucent hull.

The character's recognised parts (material slots named after a section of the type's `sections` table) are posed at
each spawn frame; a character none of whose slots the table names (any character but the one the table was measured
on) takes every shaded slot of its deformed meshes as its own section instead, hair or body by name, with the table's
draw count where a slot name ends with a table section and two otherwise, and its anchors from the rest-pose bounding
box. The parts are posed with only their Armature modifiers, frozen in world space and joined into `<Char>_GhostOL`. Each
vertex carries its spawn time (`ww_ghostSpawn`), copy index (`ww_ghostCopy`) and its component's anchor
(`ww_ghostAnchor`: body or hair, from the model JSON's bounds origin, or the rest-pose bounding-box centre when the two
disagree); each face its section's draw count (`ww_layerCount`). The object's origin is copy 0's body anchor.

Three modifiers draw it: `GN_GhostOL` (the hull over each copy's age; the live character's meshes,
`<Char>_GhostOL_ToonDepth`, a collection not linked to the scene, are its `Live Body`: ghost vertices whose camera ray
hits them are moved behind them (`Push Margin`, a Blender-side choice), and the material's per-vertex toon-depth cull,
which cut a jagged outline, is off by default), `GN_Outlines` with the source and
ghost materials and the outline inputs from the master row, then `GN_GhostOL_Shell`. The one ghost material,
`WW_GhostOL`, gets its two textures, the camera's half field of view, the render size and the material-instance
preset; a second character's afterimage of this family writes the same material.
"""

import math
import os
import re

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core import package
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError

TEMP = "ghostol"
# The attributes and UV maps the joined mesh must keep.
REQUIRED = ("ww_ghostSpawn", "ww_ghostCopy", "ww_ghostAnchor", "ww_layerCount", "UV0", "UV1")
NOT_RESET = ("NodeSocketGeometry", "NodeSocketMaterial", "NodeSocketImage", "NodeSocketObject",
             "NodeSocketCollection", "NodeSocketTexture")


def ol_ghost_name(cfg):
    return shared.ghost_name(cfg)


def toon_name(cfg):
    return cfg["TOON_COLLECTION"] or (ol_ghost_name(cfg) + cfg["TYPE"]["row"]["toon_suffix"])


# A character the type's table does not cover: the per-slot sections it gets.
HAIR_WORDS = ("hair", "bangs", "fringe")
DEFAULT_LAYER_COUNT = 2
# Meshes and slots that are not the shaded body: face-shadow casters, distortion shells, effect layers.
SKIP_OBJECT_TAILS = ("_FS",)
SKIP_SLOT_WORDS = ("shadow", "distortion", "outline")


def sections(cfg):
    """The section table in use: the per-slot one built for an uncovered character, else the type's."""
    return cfg.get("SECTIONS") or cfg["TYPE"]["sections"]


def section_of_name(cfg, name):
    """The section key for a material slot or object name: `MI_` stripped, then the longest section key the name
    ends with (after stripping .NNN)."""
    if not name:
        return None
    s = re.sub(r"\.\d{3}$", "", name)
    s = s[3:] if s.startswith("MI_") else s
    tails = [s.rsplit("_", 1)[-1], s]
    table = sections(cfg)
    for t in tails:
        for key in sorted(table, key=len, reverse=True):
            if t.endswith(key):
                return key
    return None


def find_armature(cfg, scene):
    cands = []
    for ob in scene.objects:
        if ob.type != "ARMATURE" or (cfg["ARMATURE_NAME"] and ob.name != cfg["ARMATURE_NAME"]):
            continue
        meshes = [c for c in ob.children_recursive if c.type == "MESH"]
        if any(section_of_name(cfg, s.material.name if s.material else "") for c in meshes for s in c.material_slots):
            cands.append(ob)
    if cfg["ARMATURE_NAME"]:
        a = bpy.data.objects.get(cfg["ARMATURE_NAME"])
        if a is None:
            raise AfterimageError("armature %r not found" % cfg["ARMATURE_NAME"])
        return a
    if len(cands) != 1:
        raise AfterimageError("expected exactly one armature with recognised parts, found %s: choose the character"
                              % [c.name for c in cands])
    return cands[0]


def find_parts(cfg, arm):
    """-> list of dict(ob, slots {slot index: section}), skipped list"""
    parts, skipped = [], []
    for ob in sorted(arm.children_recursive, key=lambda o: o.name):
        if ob.type != "MESH" or ob.name == ol_ghost_name(cfg):
            continue
        slots = {}
        for i, s in enumerate(ob.material_slots):
            sec = section_of_name(cfg, s.material.name if s.material else "")
            if sec is None and len(ob.material_slots) == 1:
                sec = section_of_name(cfg, ob.name)
            if sec is None:
                skipped.append("%s slot %d (%s)" % (ob.name, i, s.material.name if s.material else None))
            else:
                slots[i] = sec
        if not ob.material_slots:
            sec = section_of_name(cfg, ob.name)
            if sec:
                slots[0] = sec
            else:
                skipped.append(ob.name + " (no material slot)")
        if slots:
            parts.append(dict(ob=ob, slots=slots))
    return parts, skipped


def slot_key(name):
    """A slot material's name as a section key: `.NNN` and `MI_` stripped."""
    s = re.sub(r"\.\d{3}$", "", name)
    return s[3:] if s.startswith("MI_") else s


def deformed_by(ob, arm):
    return any(m.type == "ARMATURE" and m.object is arm for m in ob.modifiers)


def own_sections(cfg, arm, skip):
    """For a character the type's table does not cover: every shaded slot of the meshes the armature deforms is its own
    section. -> (parts, skipped, sections table)"""
    table = cfg["TYPE"]["sections"]
    parts, skipped, own = [], [], {}
    for ob in sorted(arm.children_recursive, key=lambda o: o.name):
        if ob.type != "MESH" or ob.name == ol_ghost_name(cfg) or ob.name in skip or not deformed_by(ob, arm):
            continue
        if ob.get(shared.OWNER) is not None or ob.hide_render or ob.name.endswith(SKIP_OBJECT_TAILS):
            skipped.append(ob.name + " (not a shaded body mesh)")
            continue
        slots = {}
        for i, s in enumerate(ob.material_slots):
            name = s.material.name if s.material else ""
            key = slot_key(name)
            if not key or any(w in key.lower() for w in SKIP_SLOT_WORDS):
                skipped.append("%s slot %d (%s)" % (ob.name, i, name or None))
                continue
            slots[i] = key
            if key not in own:
                match = section_of_name(dict(cfg, SECTIONS=None), name)
                own[key] = {"component": "hair" if any(w in key.lower() for w in HAIR_WORDS) else "body",
                            "tris_lod3": 0, "tris_lod0": 0,
                            "layer_count": table[match]["layer_count"] if match else DEFAULT_LAYER_COUNT}
        if slots:
            parts.append(dict(ob=ob, slots=slots))
    return parts, skipped, own


def add_missing_uvs(me, name, copy_i, report):
    """A mesh of an uncovered character lacking a UV map the ghost reads: a copy of its first UV map (zeros without
    one), reported once per mesh."""
    for uv in ("UV0", "UV1"):
        if uv in me.uv_layers:
            continue
        source = me.uv_layers[0] if len(me.uv_layers) else None
        layer = me.uv_layers.new(name=uv, do_init=False)
        if layer is None:               # the mesh already has the most UV maps Blender allows
            if copy_i == 0:
                report.warn(shared.CATEGORY, "afterimage: %s has no %s and no room for one" % (name, uv))
            continue
        if source is not None and source.name != uv:
            data = np.empty(len(me.loops) * 2, np.float32)
            source.uv.foreach_get("vector", data)
            layer.uv.foreach_set("vector", data)
        if copy_i == 0:
            report.warn(shared.CATEGORY, "afterimage: %s has no %s: %s" % (
                name, uv, "a copy of " + source.name if source is not None else "zeros"))


def tri_counts(parts):
    out = {}
    for p in parts:
        me = p["ob"].data
        for poly in me.polygons:
            sec = p["slots"].get(poly.material_index)
            if sec:
                out[sec] = out.get(sec, 0) + len(poly.vertices) - 2
    return out


def find_weapons(cfg, scene, arm, parts):
    names = set(p["ob"].name for p in parts)
    if cfg["WEAPON_OBJECTS"] is not None:
        return [bpy.data.objects[n] for n in cfg["WEAPON_OBJECTS"] if n in bpy.data.objects]
    out = []
    for ob in scene.objects:
        if ob.type != "MESH" or ob.name in names or ob.name == ol_ghost_name(cfg):
            continue
        linked = ob.parent is arm or (ob.parent_type == "BONE" and ob.parent is arm)
        p = ob.parent
        while p is not None and not linked:
            linked = p is arm
            p = p.parent
        for c in ob.constraints:
            if getattr(c, "target", None) is arm:
                linked = True
        if not linked:
            continue
        hay = [ob.name] + ([ob.parent_bone] if ob.parent_bone else []) + [getattr(c, "subtarget", "")
                                                                            for c in ob.constraints]
        if any(h.lower() in hay_.lower() for h in cfg["WEAPON_HINTS"] for hay_ in hay if hay_):
            out.append(ob)
    return out


def component_of(cfg, sec):
    return sections(cfg)[sec]["component"]


def rest_bbox_centre(cfg, arm, parts, comp):
    """Bounding-box centre (armature space, m) of the vertices the component's faces use, in the rest pose (the raw
    mesh, no modifiers)."""
    pts = []
    Ainv = arm.matrix_world.inverted()
    for p in parts:
        me = p["ob"].data
        used = np.zeros(len(me.vertices), bool)
        for poly in me.polygons:
            sec = p["slots"].get(poly.material_index)
            if sec and component_of(cfg, sec) == comp:
                used[list(poly.vertices)] = True
        if not used.any():
            continue
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)[used]
        M = np.array(Ainv @ p["ob"].matrix_world)
        pts.append(co @ M[:3, :3].T + M[:3, 3])
    if not pts:
        return None
    P = np.vstack(pts)
    return Vector(((P.min(0) + P.max(0)) / 2.0).tolist())


def anchors_armature_space(cfg, arm, parts, report):
    """-> {component: (anchor Vector in armature space m, how it was chosen, |delta|)}"""
    out = {}
    if cfg.get("SECTIONS"):
        # Not the model the table was measured on: the rest-pose bounding-box centres.
        for comp in ("body", "hair"):
            bb = rest_bbox_centre(cfg, arm, parts, comp)
            out[comp] = (bb, "rest-pose bbox centre (no model table for this character)", 0.0) if bb is not None                 else None
        return out
    table = cfg["TYPE"]["anchors_ue_cm"]
    assets = {"body": cfg["BODY_ASSET"], "hair": cfg["HAIR_ASSET"]}
    for comp, asset in assets.items():
        if asset not in table:
            raise AfterimageError("no anchor for asset %s in the type's table" % asset)
        x, y, z = table[asset]
        c = Vector((x, -y, z)) / 100.0
        bb = rest_bbox_centre(cfg, arm, parts, comp)
        if bb is None:
            out[comp] = None
            continue
        d = (c - bb).length
        if d <= cfg["ANCHOR_TOL_M"]:
            out[comp] = (c, "JSON ImportedBounds.Origin (|delta| to bbox centre %.4f m <= %.2f)"
                         % (d, cfg["ANCHOR_TOL_M"]), d)
        else:
            report.warn(shared.CATEGORY, "afterimage: the %s anchor from the JSON differs from the rest-pose bbox "
                                         "centre by %.3f m (> %.2f): using the bbox centre %s"
                        % (comp, d, cfg["ANCHOR_TOL_M"], tuple(round(v, 3) for v in bb)))
            out[comp] = (bb, "bbox centre (JSON %s differs by %.3f m)" % (tuple(round(v, 3) for v in c), d), d)
    return out


def root_bone(arm):
    roots = [b for b in arm.data.bones if b.parent is None]
    if not roots:
        raise AfterimageError("armature %s has no root bone" % arm.name)
    return roots[0]


def snapshot_part(p, depsgraph_fn):
    """The posed mesh of one part in world space, only its Armature modifiers evaluated."""
    ob = p["ob"]
    flags = [(m, m.show_viewport, m.show_render) for m in ob.modifiers]
    try:
        for m, _v, _r in flags:
            if m.type != "ARMATURE":
                m.show_viewport = False
                m.show_render = False
        bpy.context.view_layer.update()
        dg = depsgraph_fn()
        dg.update()
        ev = ob.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        me.transform(ob.matrix_world)
    finally:
        for m, v, r in flags:
            m.show_viewport, m.show_render = v, r
        bpy.context.view_layer.update()
    return me


def keep_recognised(me, slots):
    """Delete the faces of unrecognised slots (and their loose vertices); returns the section of every face."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bad = [f for f in bm.faces if f.material_index not in slots]
    if bad:
        bmesh.ops.delete(bm, geom=bad, context="FACES")
    bm.to_mesh(me)
    bm.free()
    mi = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("material_index", mi)
    return [slots[int(i)] for i in mi]


def vertex_components(cfg, me, face_secs):
    comp = np.full(len(me.vertices), -1, np.int32)      # 0 body, 1 hair
    conflicts = 0
    for poly, sec in zip(me.polygons, face_secs):
        c = 0 if component_of(cfg, sec) == "body" else 1
        for v in poly.vertices:
            if comp[v] >= 0 and comp[v] != c:
                conflicts += 1
            comp[v] = c if comp[v] < 0 else comp[v]
    return comp, conflicts


def write_attrs(cfg, me, spawn_s, copy_i, anchors_world, face_secs):
    nv = len(me.vertices)
    comp, conflicts = vertex_components(cfg, me, face_secs)
    comp[comp < 0] = 0
    a = me.attributes.new("ww_ghostSpawn", "FLOAT", "POINT")
    a.data.foreach_set("value", np.full(nv, spawn_s, np.float32))
    a = me.attributes.new("ww_ghostCopy", "INT", "POINT")
    a.data.foreach_set("value", np.full(nv, copy_i, np.int32))
    a = me.attributes.new("ww_ghostAnchor", "FLOAT_VECTOR", "POINT")
    anc = np.array([list(anchors_world["body"]), list(anchors_world["hair"])], np.float32)
    a.data.foreach_set("vector", anc[comp].ravel())
    a = me.attributes.new("ww_layerCount", "FLOAT", "FACE")
    a.data.foreach_set("value", np.array([sections(cfg)[s]["layer_count"] for s in face_secs], np.float32))
    return conflicts


def world_bbox_centre(me, comp_arr, comp_idx):
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    sel = comp_arr == comp_idx
    if not sel.any():
        return None
    P = co[sel]
    return Vector(((P.min(0) + P.max(0)) / 2.0).tolist())


def mod_set(md, ident, value):
    getattr(md.properties.inputs, ident).value = value


def outlines_defaults(md):
    """Every value input of the outline modifier set to its interface default (a modifier added from Python starts
    there; this makes it explicit)."""
    n = 0
    for it in md.node_group.interface.items_tree:
        if it.item_type != "SOCKET" or it.in_out != "INPUT" or it.socket_type in NOT_RESET:
            continue
        try:
            mod_set(md, it.identifier, it.default_value)
            n += 1
        except Exception:      # noqa: BLE001 -- an input whose default the modifier cannot take keeps its own
            pass
    return n


def outline_ids():
    """{input name: identifier} of the file's GN_Outlines, looked up by name."""
    from ..core import modifiers
    return modifiers.input_identifiers(bpy.data.node_groups[shared.OUTLINES])


def add_stack(cfg, ob, collection, view_size):
    """The three modifiers on `ob`, in order. Returns them."""
    row = cfg["TYPE"]["row"]
    mods, outlines = row["modifiers"], row["outlines"]
    src = bpy.data.materials[row["source_material"]]
    ghost = bpy.data.materials[row["ghost_material"]]
    for md in list(ob.modifiers):
        ob.modifiers.remove(md)
    m1 = ob.modifiers.new(mods["ghost"], "NODES")
    m1.node_group = bpy.data.node_groups[mods["ghost"]]
    shared.mod_set_name(m1, "Source Material", src)
    shared.mod_set_name(m1, "Toon Depth Collection", collection)
    shared.mod_set_name(m1, "Curve Time Scale", cfg.get("CURVE_TIME_SCALE", 1.0))
    if cfg["LIVE_IN_FRONT"]:
        # The same collection the cull reads (the live parts and weapons, not linked to the scene)
        shared.mod_set_name(m1, "Live Body", collection)
        shared.mod_set_name(m1, "Push Margin", float(cfg["LIVE_PUSH_MARGIN_M"]))
    m2 = ob.modifiers.new(mods["outlines"], "NODES")
    m2.node_group = bpy.data.node_groups[mods["outlines"]]
    ids = outline_ids()
    outlines_defaults(m2)
    mod_set(m2, ids[outlines["main"]], src)
    mod_set(m2, ids[outlines["outline"]], ghost)
    mod_set(m2, ids[outlines["view_x"]], float(view_size[0]))
    mod_set(m2, ids[outlines["view_y"]], float(view_size[1]))
    for name, v in outlines["values"].items():
        mod_set(m2, ids[name], v)
    for name in outlines["off"]:
        mod_set(m2, ids[name], False)
    m3 = None
    if mods.get("shell"):
        m3 = ob.modifiers.new(mods["shell"], "NODES")
        m3.node_group = bpy.data.node_groups[mods["shell"]]
        shared.mod_set_name(m3, "Source Material", src)
    return m1, m2, m3


def check_interface_names(cfg):
    """The inputs the stack writes, looked up by name: a list of the names the file's groups lack."""
    row = cfg["TYPE"]["row"]
    outlines, mods = row["outlines"], row["modifiers"]
    have = set(outline_ids())
    wanted = [outlines["main"], outlines["outline"], outlines["view_x"], outlines["view_y"]] \
        + list(outlines["values"]) + list(outlines["off"])
    bad = ["%s has no input %r" % (shared.OUTLINES, n) for n in wanted if n not in have]
    for gname, names in ((mods["ghost"], ("Source Material", "Toon Depth Collection", "Curve Time Scale")
                          + (("Live Body", "Push Margin") if cfg["LIVE_IN_FRONT"] else ())),
                         (mods.get("shell"), ("Source Material",))):
        if not gname:
            continue
        have = [it.name for it in bpy.data.node_groups[gname].interface.items_tree
                if it.item_type == "SOCKET" and it.in_out == "INPUT"]
        for n in names:
            if n not in have:
                bad.append("%s has no input %r (has %s)%s" % (gname, n, have, "; " + package.OLDER_COMPENDIUM if n in ("Live Body", "Push Margin") else ""))
    return bad, len(wanted)


def fill_material(cfg, scene, report):
    """Textures into the ghost material's two image nodes; HalfFOV / ViewSizeX / Y of its `Ghost UV` node."""
    row = cfg["TYPE"]["row"]
    m = bpy.data.materials[row["ghost_material"]]
    nt = m.node_tree
    done = []
    for node_name, (rel, cs) in row["textures"].items():
        path = os.path.join(cfg["TEXTURE_ROOT"], *rel.split("/"))
        if not os.path.isfile(path):
            report.warn("texture", "afterimage: texture not found: " + path)
            continue
        im = bpy.data.images.load(path, check_existing=True)
        im.colorspace_settings.name = cs
        im.alpha_mode = "CHANNEL_PACKED"
        nt.nodes[node_name].image = im
        done.append("%s <- %s (%s)" % (node_name, os.path.basename(path), cs))
    cam = scene.camera
    gu = nt.nodes["Ghost UV"]
    rx = scene.render.resolution_x * scene.render.resolution_percentage // 100
    ry = scene.render.resolution_y * scene.render.resolution_percentage // 100
    if cam is None or cam.type != "CAMERA":
        report.warn(shared.CATEGORY, "afterimage: the scene has no camera; HalfFOV stays %.3f"
                    % gu.inputs["HalfFOV"].default_value)
    else:
        gu.inputs["HalfFOV"].default_value = math.degrees(cam.data.angle_x) / 2.0
    gu.inputs["ViewSizeX"].default_value = float(rx)
    gu.inputs["ViewSizeY"].default_value = float(ry)
    from ..shading import outlines
    if outlines.view_width_on(m):
        done.append("on-screen width group added")
    outlines.write_view(scene)
    return "; ".join(done) + "; HalfFOV %.3f ViewSize %dx%d" % (gu.inputs["HalfFOV"].default_value, rx, ry)


def apply_preset(cfg, key):
    """A material instance's values onto the ghost material's `Ghost` and `Ghost UV` nodes. Inputs the preset does
    not name keep the group's defaults; linked inputs are left alone."""
    row = cfg["TYPE"]["row"]
    table = row.get("presets") or {}
    if key not in table:
        raise AfterimageError("material preset %r is not one of this type's (%s)" % (key, ", ".join(table)))
    nt = bpy.data.materials[row["ghost_material"]].node_tree
    done = []
    for node_name in ("Ghost", "Ghost UV"):
        nd = nt.nodes[node_name]
        for k, (v, _label) in table[key][node_name].items():
            sock = nd.inputs[k]
            if sock.is_linked:
                continue
            sock.default_value = tuple(v) + (1.0,) * (len(sock.default_value) - len(v)) \
                if isinstance(v, (list, tuple)) else v
            done.append(k)
    return "%d values written (%s)" % (len(done), ", ".join(done[:6]) + (" ..." if len(done) > 6 else ""))


def remove_previous(cfg):
    name = ol_ghost_name(cfg)
    ob = bpy.data.objects.get(name)
    if ob is not None:
        me = ob.data
        bpy.data.objects.remove(ob)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)
    for me in [m for m in bpy.data.meshes if m.name.startswith(name)]:
        if me.users == 0:
            bpy.data.meshes.remove(me)
    c = bpy.data.collections.get(toon_name(cfg))
    if c is not None:
        bpy.data.collections.remove(c)


def place(scene, cfg, report, owner=None):
    """The whole placement; returns the ghost object. `owner`: the armature whose earlier afterimage of this type goes
    first and whose name the new datablocks carry (None: the one the scene search finds)."""
    row = cfg["TYPE"]["row"]
    report.note("afterimage: %s, scene %s, fps %s / %s" % (cfg["TYPE"]["id"], scene.name, scene.render.fps,
                                                           scene.render.fps_base))
    if cfg["LIFETIME_S"] is not None:
        report.note("afterimage: Lifetime ignored for this type (its curves are inside %s)"
                    % row["modifiers"]["ghost"])
    # A move: the copies live its GhostLifeTime (Curve Time Scale = 1 / GhostLifeTime); else 1.0 as before.
    cfg["CURVE_TIME_SCALE"] = shared.curve_time_scale(scene, cfg)
    if cfg["CURVE_TIME_SCALE"] != 1.0:
        report.note("afterimage: copy life %g s (GhostLifeTime of the move), Curve Time Scale %g"
                    % (1.0 / cfg["CURVE_TIME_SCALE"], cfg["CURVE_TIME_SCALE"]))
    shared.ensure_items(cfg, row["append"], row["append_materials"], report)
    bad, count = check_interface_names(cfg)
    if bad:
        raise AfterimageError("the ghost groups lack inputs the placement writes: " + "; ".join(bad))
    report.note("afterimage: %s inputs: all %d found by name" % (shared.OUTLINES, count))
    if owner is not None:
        shared.remove_tagged(owner, cfg["TYPE"]["id"])
    remove_previous(cfg)
    arm = find_armature(cfg, scene)
    parts, skipped = find_parts(cfg, arm)
    if not parts:
        weapons = set(o.name for o in find_weapons(dict(cfg, WEAPON_OBJECTS=None), scene, arm, []))
        parts, skipped, own = own_sections(cfg, arm, weapons)
        if not parts:
            raise AfterimageError("no shaded meshes deformed by armature %s" % arm.name)
        cfg["SECTIONS"] = own
        report.warn(shared.CATEGORY, "afterimage: %s has none of the sections the %s table names: each slot is its "
                                     "own section, draw counts assumed (%s), anchors from the rest-pose bounding box"
                    % (arm.name, cfg["TYPE"]["id"], ", ".join("%s %s %d" % (k, v["component"], v["layer_count"])
                                                              for k, v in own.items())))
    report.note("afterimage: armature %s; parts: %s" % (arm.name, "; ".join(
        "%s slots %s" % (p["ob"].name, {i: s for i, s in sorted(p["slots"].items())}) for p in parts)))
    if skipped:
        report.note("afterimage: skipped (unknown parts): " + "; ".join(skipped))
    tc = tri_counts(parts)
    report.note("afterimage: triangles per section (found / LOD0 / LOD3 / layer count): " + "; ".join(
        "%s %s / %d / %d / %d" % (sec, tc.get(sec, "-"), r["tris_lod0"], r["tris_lod3"], r["layer_count"])
        for sec, r in sections(cfg).items()))
    anchors = anchors_armature_space(cfg, arm, parts, report)
    for comp, v in anchors.items():
        report.note("afterimage: anchor %s (armature space, m) %s: %s"
                    % (comp, tuple(round(x, 4) for x in v[0]) if v else None, v[1] if v else "no parts"))
    if anchors["body"] is None:
        raise AfterimageError("no body parts found")
    if anchors["hair"] is None:
        anchors["hair"] = anchors["body"]
        report.warn(shared.CATEGORY, "afterimage: no hair parts: the hair anchor is the body anchor")
    frames = shared.spawn_frames(scene, cfg)
    fps = scene.render.fps / scene.render.fps_base
    report.note("afterimage: spawn frames %s -> %s s" % (frames, [round(f / fps, 4) for f in frames]))
    root = root_bone(arm)
    frame0 = scene.frame_current
    snaps = []
    anchor0 = None

    def ctx_dg():
        return bpy.context.evaluated_depsgraph_get()

    for i, f in enumerate(frames):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        pb = arm.pose.bones[root.name]
        D = pb.matrix @ root.matrix_local.inverted()
        anchors_world = {c: (arm.matrix_world @ D @ anchors[c][0]) for c in ("body", "hair")}
        if i == 0:
            anchor0 = anchors_world["body"].copy()
        spawn_s = f * scene.render.fps_base / scene.render.fps
        for p in parts:
            me = snapshot_part(p, ctx_dg)
            face_secs = keep_recognised(me, p["slots"])
            if cfg.get("SECTIONS"):
                add_missing_uvs(me, p["ob"].name, i, report)
            conflicts = write_attrs(cfg, me, spawn_s, i, anchors_world, face_secs)
            snaps.append(dict(me=me, copy=i, ob=p["ob"]))
            if conflicts:
                report.warn(shared.CATEGORY, "afterimage: %s copy %d: %d vertices shared by body and hair faces "
                                             "(the first component kept)" % (p["ob"].name, i, conflicts))
    scene.frame_set(frame0)

    meshes = [s["me"] for s in snaps]
    ghost, tmp_names, tmp_col = shared.join(scene, meshes, TEMP)
    ghost.name = ol_ghost_name(cfg)
    ghost.data.name = ol_ghost_name(cfg) + "_mesh"
    me = ghost.data
    shared.finish_join(ghost, tmp_names, tmp_col, meshes)
    for nm in REQUIRED:
        if nm not in me.attributes:
            raise AfterimageError("the attribute or UV map %s did not survive the join" % nm)
    report.note("afterimage: joined %d vertices, %d faces, UV maps %s"
                % (len(me.vertices), len(me.polygons), [u.name for u in me.uv_layers]))
    # The origin is copy 0's body anchor.
    me.transform(Matrix.Translation(-anchor0))
    ghost.location = anchor0
    ghost.rotation_euler = (0.0, 0.0, 0.0)
    ghost.scale = (1.0, 1.0, 1.0)
    ghost.visible_shadow = False
    me.materials.clear()
    me.materials.append(bpy.data.materials[row["source_material"]])
    mi = np.zeros(len(me.polygons), np.int32)
    me.polygons.foreach_set("material_index", mi)
    me.update()
    for c in arm.users_collection or [scene.collection]:
        c.objects.link(ghost)
        break
    # The live character's meshes, which the hull is culled against.
    col = bpy.data.collections.new(toon_name(cfg))
    members = []
    for p in parts:
        if p["ob"].name not in col.objects:
            col.objects.link(p["ob"])
            members.append(p["ob"].name)
    weapons = find_weapons(cfg, scene, arm, parts)
    for w in weapons:
        if w.name not in col.objects:
            col.objects.link(w)
            members.append(w.name)
    for n in cfg["EXTRA_TOON_OBJECTS"]:
        o = bpy.data.objects.get(n)
        if o is not None and o.name not in col.objects and o.name != ol_ghost_name(cfg):
            col.objects.link(o)
            members.append(o.name)
    if not weapons and cfg["WEAPON_OBJECTS"] is None:
        report.warn(shared.CATEGORY, "afterimage: no weapon object found for %s (a mesh tied to the armature whose "
                                     "name holds %s)" % (col.name, list(cfg["WEAPON_HINTS"])))
    report.note("afterimage: %s (not linked to the scene): %s" % (col.name, members))
    rx = scene.render.resolution_x * scene.render.resolution_percentage // 100
    ry = scene.render.resolution_y * scene.render.resolution_percentage // 100
    add_stack(cfg, ghost, col, (rx, ry))
    report.note("afterimage: modifiers %s" % [m.name for m in ghost.modifiers])
    report.note("afterimage: material " + fill_material(cfg, scene, report))
    if cfg["LIVE_IN_FRONT"] or not cfg["USE_TOON_DEPTH_CULL"]:
        cull = bpy.data.materials[row["ghost_material"]].node_tree.nodes["Ghost"].inputs["UseToonDepthCull"]
        cull.default_value = bool(cfg["USE_TOON_DEPTH_CULL"])
        report.note("afterimage: live body (a Blender-side choice: in game the copies are depth-tested normally): "
                    "push %s (Live Body = %s, Push Margin %.2f m), the toon-depth cull %s"
                    % ("on" if cfg["LIVE_IN_FRONT"] else "off", col.name, cfg["LIVE_PUSH_MARGIN_M"],
                       "on" if cfg["USE_TOON_DEPTH_CULL"] else "off"))
    report.note("afterimage: preset %s: %s" % (cfg["MI_PRESET"], apply_preset(cfg, cfg["MI_PRESET"])))
    tagged_to = owner if owner is not None else arm
    for block in (ghost, col):
        shared.tag(block, tagged_to, cfg["TYPE"]["id"])
    report.note("afterimage: %s at %s (origin = copy 0's body anchor), %d copies"
                % (ghost.name, tuple(round(x, 3) for x in ghost.location), len(frames)))
    return ghost
