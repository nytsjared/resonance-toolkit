"""Afterimage family `GhostHolo`: Aimisi's ghost copies of `M_Character_EffectBase_Hologram` and their distortion twin
(`MI_Character_Absorbed_42002_CM`, DataAsset `DA_Fx_Ghost_R2T1AimisiMd10011_01`).

The GhostNew placement (`afterimage_new`: posed copies at the move's spawn frames joined into one object, a table object, the
`GN_GhostTable` modifier) with the family's differences:

* the table's `dyn0` = the DataAsset's `Opactiy`(t) and `Ref`(t) (`dyn0_keys`), its colour the type's constant (1, 1, 1, 1): the
  table's visibility rule "Color.a x dyn0.x > 0" is then "Opactiy(t) > 0"; a key the master does not have is dropped (warned);
* `Curve Time Scale` = 1 / the move's GhostLifeTime (the Carlotta rule), no MainTex select, no Live Body;
* each copy carries CORNER `ww_holo_n`, the world corner normals of its snapshot;
* the material `<Char>_GhostHolo_Mat` is a copy of `WW_HologramV1` with the 42002 chain's values by name (additive, `UseGhostTable`);
* a twin object `<Char>_GhostHolo_Dist` (a linked duplicate in the scene's `Distortion` collection, its slot linked to the object)
  wears `<Char>_GhostHolo_DistMat`: `NG_DistortionWriter`, Dithered, plus the `DistortionOffset` AOV (a Blended surface writes
  none), then `distortion.scene_state` turns the compositor entry on.
"""

import os

import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core import package
from . import afterimage_new as new
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError
from ..core import reroute

TEMP = "ghostholo"
REQUIRED = ("ww_ghostSpawn", "ww_ghostCopy", "ww_holo_n", "UV0")
TWIN = "ww_ghost_twin"
DISTORTION = "Distortion"
HOLO = "Holo"


def holo_name(cfg):
    return shared.ghost_name(cfg)


def da_from_json_holo(path, keys):
    """The DataAsset's FloatParameters filtered to `keys`, in that order: (StartTime, [curve keys | constant], dropped names,
    warnings). A DataAsset has no ColorParameters here; a name the master has no parameter for is dropped."""
    import json
    if not os.path.isfile(path):
        raise AfterimageError("DataAsset JSON not found: " + path)
    try:
        with open(path, encoding="utf-8") as f:
            properties = json.load(f)[0].get("Properties") or {}
    except (KeyError, IndexError, AttributeError, ValueError) as failure:
        raise AfterimageError("the DataAsset %s could not be read (%s)" % (os.path.basename(path), failure)) from failure
    found, dropped, warns = {}, [], []
    for entry in properties.get("FloatParameters", []):
        key, value = entry.get("Key"), entry.get("Value") or {}
        if key not in keys:
            dropped.append(key)
            continue
        if value.get("bUseCurve", False):
            data = (value.get("Curve") or {}).get("EditorCurveData") or {}
            for extrapolation in ("PreInfinityExtrap", "PostInfinityExtrap"):
                if data.get(extrapolation, "RCCE_Constant") != "RCCE_Constant":
                    warns.append("FloatParameters %s %s = %s: evaluated constant" % (key, extrapolation, data[extrapolation]))
            found[key] = new._fkeys(data.get("Keys") or [])
        else:
            found[key] = float(value.get("Constant", 0.0))
    for key in keys:
        if key not in found:
            raise AfterimageError("DataAsset %s has no FloatParameter %r" % (os.path.basename(path), key))
    return {"StartTime": float(properties.get("StartTime", 0.0)), "floats": [found[k] for k in keys], "dropped": dropped,
            "warnings": warns}


def da_table_holo(path, fps, keys, color, lifetime, substeps):
    """Rows at a quarter frame over the curve time 0..`lifetime`: colour the constant, dyn0 = (key0(t), key1(t), key2(t) or 0, 0)."""
    da = da_from_json_holo(path, keys)
    step = 1.0 / (fps * substeps)
    rows = int(round(lifetime / step)) + 1
    colors, dyn0 = [], []
    for i in range(rows):
        t = i * step
        d = [float(new.rich_curve(c, t) if isinstance(c, list) else c) for c in da["floats"]]
        dyn0.append((d + [0.0, 0.0, 0.0])[:4])
        colors.append(list(color))
    return {"fps": fps, "substeps": substeps, "step": step, "rows": rows, "span": (rows - 1) * step, "color": colors,
            "dyn0": dyn0, "start_time": da["StartTime"], "warnings": da["warnings"], "dropped": da["dropped"]}


def layer_count(cfg):
    """The character's draws per section (`data/ghost_layers.json`), 1 when it is not listed."""
    from . import ghost
    table = ghost.table()
    character = cfg["CHARACTER"] or ""
    entry = next((v for k, v in table.items() if character and character in k), None)
    return float((entry or {}).get("sections", 1))


def chain_view(cfg, mi_package):
    """(material_json, merged view) of the ghost MI over its master's defaults."""
    from pathlib import Path
    from ..core import json_read
    from ..states import hologram_state
    from . import effect_sources
    content = Path(cfg["TEXTURE_ROOT"])
    root = content.parents[2] if len(content.parents) > 2 else content
    info = effect_sources.material_info(root, mi_package)
    if info.json is None:
        raise AfterimageError("%s is not in the export (%s)" % (mi_package, root))
    view = json_read.with_master_defaults(info.json)
    return info.json, hologram_state.merged_view(view, {}), root


def holo_material(cfg, gname, report):
    """Nodes 6.3: a copy of `WW_HologramV1` with the 42002 chain's values by name; every value written (a template may carry
    Nightmare: Red's)."""
    from ..core import json_read
    from ..shading import outlines, textures, values
    from ..states import hologram_state as hs
    row = cfg["TYPE"]["row"]
    package = "Client/Content/Aki/Effect/Materials/MI_Character/MI_Character_Absorbed_42002_CM"
    material_json, merged, root = chain_view(cfg, package)
    mat = bpy.data.materials[row["ghost_material"]].copy()
    mat.name = gname + row["material_suffix"]
    nodes = mat.node_tree.nodes
    for node_name in (HOLO, hs.MASK_UV):
        values.write_matches(nodes[node_name], merged)
    second = hs.effect_leaf(merged.textures.get("Second")) not in (None, hs.WHITE)
    base_uv, second_uv = hs.uv_values(merged, second)
    for input_name, value in (("Mask Channel", hs.CHANNELS[hs.mask_letter(material_json)]), ("UseSecondTex", second),
                              ("Additive", json_read.base_property(material_json, "BlendMode") == "BLEND_Additive"),
                              ("Layer Count", layer_count(cfg)), ("UseGhostTable", True),
                              ("显隐效果开关", bool(merged.switches.get("显隐效果开关", False)))):
        hs.put(nodes[HOLO], input_name, value)
    for node_name, wanted in ((hs.BASE_UVS, base_uv), (hs.SECOND_UVS, second_uv)):
        for input_name, value in wanted.items():
            hs.put(nodes[node_name], input_name, value)
    scene = bpy.context.scene
    width, height = outlines.view_size(scene)
    hs.put(nodes[hs.MASK_UV], "ViewSizeX", float(width))
    hs.put(nodes[hs.MASK_UV], "ViewSizeY", float(height))
    mask_image = None
    for node_name, parameter, colorspace in (("Main_Tex", "Main_Tex", "sRGB"), ("Mask", "Mask", "sRGB"), ("Second Tex", "Second", "sRGB")):
        written = merged.textures.get(parameter)
        path = json_read.resolve_texture(written, root) if written else None
        image = textures.load_image(path, report) if path is not None else None
        if image is None:
            if parameter != "Second" or second:
                report.warn(shared.CATEGORY, "afterimage: texture %s of %s not loaded; the template's image stays" % (parameter, package))
            continue
        textures.set_colorspace(image, colorspace)
        textures.set_alpha_mode(image, "CHANNEL_PACKED" if parameter == "Mask" else "STRAIGHT")
        for single in (("Mask 00", "Mask 10", "Mask 01", "Mask 11") if parameter == "Mask" else (node_name,)):
            nodes[single].image = image
        if parameter == "Mask":
            mask_image = image
    if mask_image is not None and mask_image.size[0] and mask_image.size[1]:
        hs.put(nodes["Mask Quad"], "Width", float(mask_image.size[0]))
        hs.put(nodes["Mask Quad"], "Height", float(mask_image.size[1]))
    mat[hs.HOLO_PROPERTY] = 1
    mat.use_fake_user = False
    return mat


def twin_material(mat, scene):
    """Nodes 6.4: the ghost material, `Distortion Offset` (`NG_DistortionOffset`) -> AOV `DistortionOffset` and
    `Distortion Writer` (`NG_DistortionWriter`) -> Output; Dithered, culling on."""
    from ..shading import distortion
    dm = mat.copy()
    dm.name = mat.name[: -len("_Mat")] + "_DistMat" if mat.name.endswith("_Mat") else mat.name + "_DistMat"
    nt = dm.node_tree
    out = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    reroute.unlink(nt, out.inputs["Surface"])
    offset = nt.nodes.new("ShaderNodeGroup")
    offset.name = offset.label = "Distortion Offset"
    offset.node_tree = bpy.data.node_groups["NG_DistortionOffset"]
    nt.links.new(nt.nodes["Normal Attr"].outputs["Vector"], offset.inputs["Normal"])
    nt.links.new(nt.nodes[HOLO].outputs["Distortion Intensity"], offset.inputs["Intensity"])
    from ..core import camera_view
    fov = camera_view.half_fov(scene)
    if fov is not None:
        offset.inputs["HalfFOV"].default_value = float(fov)
    width, _height = camera_view.pixels(scene)
    offset.inputs["ViewSizeX"].default_value = float(width)
    aov = nt.nodes.new("ShaderNodeOutputAOV")
    aov.name = aov.label = "AOV " + distortion.AOV
    aov.aov_name = distortion.AOV
    nt.links.new(offset.outputs["Offset"], aov.inputs["Color"])
    writer = distortion.add_writer(dm, offset.outputs["Offset"], out)
    for k, node in enumerate((writer, offset, aov)):
        node.location = (700, -300 - 200 * k)
    dm.surface_render_method = "DITHERED"
    dm.use_backface_culling = True
    dm.use_fake_user = False
    return dm


def place(scene, cfg, report, owner=None):
    """The whole placement; returns the ghost object (the twin is tagged with it)."""
    from ..shading import distortion
    T = cfg["TYPE"]
    row = T["row"]
    report.note("afterimage: %s, scene %s, fps %s / %s" % (T["id"], scene.name, scene.render.fps, scene.render.fps_base))
    gname = holo_name(cfg)
    shared.ensure_items(cfg, list(row["append"]), row["append_materials"], report)
    missing = [n for g, ns in (("NG_HologramV1", ("Mask Channel", "UseSecondTex", "Z Rel", "UseGhostTable", "Ghost Dyn", "Layer Count", "Additive")),
                               ("NG_HologramV1UV", ("UV Weight", "UseTransform")))
               for n in ns if n not in {i.name for i in getattr(bpy.data.node_groups.get(g), "interface", SimpleStub).items_tree}]
    if missing:
        raise AfterimageError("the file's hologram groups are older (no %s): %s; then delete the old groups from "
                              "this file and place again" % (", ".join(missing), package.OLDER_COMPENDIUM))
    if bpy.data.collections.get(DISTORTION) is None:
        raise AfterimageError("the scene has no `%s` collection (the shader .blend brings it): the distortion twin has no place" % DISTORTION)
    if owner is not None:
        shared.remove_tagged(owner, T["id"])
    arm = new.find_armature(cfg, scene, report)
    parts, weapons, skipped = new.find_parts(cfg, scene, arm, [gname, gname + row["table_suffix"], gname + row["twin_suffix"]], report)
    if not parts:
        raise AfterimageError("no mesh with an Armature modifier targeting %s" % arm.name)
    allobs = [(p, None) for p in parts] + [(w, how) for (w, how) in weapons]
    report.note("afterimage: armature %s; %d parts + %d weapons" % (arm.name, len(parts), len(weapons)))
    if skipped:
        report.note("afterimage: skipped: " + "; ".join(skipped))
    frames = shared.spawn_frames(scene, cfg)
    fps = scene.render.fps / scene.render.fps_base
    cts = shared.curve_time_scale(scene, cfg)
    report.note("afterimage: %d spawn frames %s; Curve Time Scale %g (1 / GhostLifeTime)" % (len(frames), frames, cts))
    dname = shared.type_data_asset(cfg)
    dpath = os.path.join(cfg["TEXTURE_ROOT"], *row["data_asset_folder"].split("/"), dname + ".json")
    tab = da_table_holo(dpath, fps, row["dyn0_keys"], row["color_default"], 1.0, row["table_substeps"])
    for w in tab["warnings"]:
        report.warn(shared.CATEGORY, "afterimage: DataAsset: " + w)
    for key in tab["dropped"]:
        report.warn(shared.CATEGORY, "afterimage: DataAsset key %s is no parameter of the master; dropped" % key)
    report.note("afterimage: DataAsset %s: StartTime %.4f s, dyn0 %s, table %d rows, span %.5f s" % (
        dname, tab["start_time"], list(row["dyn0_keys"]), tab["rows"], tab["span"]))
    frame0 = scene.frame_current

    def ctx_dg():
        return bpy.context.evaluated_depsgraph_get()

    snaps = []
    for i, f in enumerate(frames):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        spawn_s = f * scene.render.fps_base / scene.render.fps
        for ob, _how in allobs:
            me = new.snapshot_live(ob, ctx_dg, None)
            nv = len(me.vertices)
            a = me.attributes.new("ww_ghostSpawn", "FLOAT", "POINT")
            a.data.foreach_set("value", np.full(nv, spawn_s, np.float32))
            a = me.attributes.new("ww_ghostCopy", "INT", "POINT")
            a.data.foreach_set("value", np.full(nv, i, np.int32))
            a = me.attributes.new("ww_holo_n", "FLOAT_VECTOR", "CORNER")
            a.data.foreach_set("vector", new.corner_normals_of(me).ravel())
            me.update()
            snaps.append(me)
    scene.frame_set(frame0)
    ghost, tmp_names, tmp_col = shared.join(scene, snaps, TEMP)
    ghost.name = gname
    ghost.data.name = gname + "_mesh"
    me = ghost.data
    shared.finish_join(ghost, tmp_names, tmp_col, snaps)
    for nm in REQUIRED:
        if nm not in me.attributes and nm not in [u.name for u in me.uv_layers]:
            raise AfterimageError("the attribute or UV map %s did not survive the join" % nm)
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
    mat = holo_material(cfg, gname, report)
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
    shared.mod_set_name(md, new.TEXTURE_MIN_AGE, float(cfg["TEXTURE_MIN_AGE_S"]))
    shared.mod_set_name(md, new.FADE_IN_END, 0.0)
    twin = ghost.copy()
    twin.name = gname + row["twin_suffix"]
    twin[TWIN] = 1
    for c in list(twin.users_collection):
        c.objects.unlink(twin)
    bpy.data.collections[DISTORTION].objects.link(twin)
    dm = twin_material(mat, scene)
    twin.material_slots[0].link = "OBJECT"
    twin.material_slots[0].material = dm
    twin.visible_shadow = False
    tagged_to = owner if owner is not None else arm
    for block in (ghost, tob, mat, twin, dm):
        shared.tag(block, tagged_to, T["id"])
    present = distortion.scene_state(scene, report)
    report.note("afterimage: %s at %s, %d copies x (%d parts + %d weapons); table %s, %d rows; twin %s in %s, material %s; "
                "distortion %s" % (ghost.name, tuple(round(x, 3) for x in ghost.location), len(frames), len(parts), len(weapons),
                                   tob.name, len(tob.data.vertices), twin.name, DISTORTION, dm.name, "on" if present else "off"))
    return ghost


class SimpleStub:
    items_tree = ()
