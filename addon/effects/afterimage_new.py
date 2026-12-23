"""The rim-lit afterimage family: one object of posed copies, its colour and alpha from a DataAsset's curves.

Every mesh whose Armature modifier targets the character's armature, and the weapon tied to it, is posed at each
spawn frame with only its Armature modifiers, frozen in world space and moved by the preset's offset. Each vertex
carries its spawn time (`ww_ghostSpawn`) and copy index (`ww_ghostCopy`), each face the index of its slot's texture
(`ww_ghostTex`, -1 for none). The copies are joined in spawn order into `<Char>_GhostNew`, origin at the bounding-box
centre.

The DataAsset's colour, alpha and float curves are sampled at a quarter frame over the lifetime into the points of a
table object, `<Char>_GhostNew_Table` (`ww_lut_rows`, `ww_ghost_span`, `ww_lut_color`, `ww_lut_dyn0`), which the
`GN_GhostTable` modifier reads. The modifier also takes two ages: `Texture Min Age` (younger copies are drawn
without the MainTex term) and `Fade-In End Age` (below it the alpha curve's fade-in is held at 1 and copies younger
than one frame are dropped), the second derived from the table unless set. For a type with the live body in front,
the modifier's `Live Body` is the collection `<Char>_GhostNew_Live`, not linked to the scene, holding the parts and
weapons, and `Push Margin` the distance ghost vertices are moved behind the body where their camera ray hits it. The
material is a `WW_GhostNew` copy, `<Char>_GhostNew_Mat`, with the preset's values; with more than one slot texture its
`MainTex select` frame picks the texture by `ww_ghostTex`.

A type that lists its own `data_assets` (a character's ghosts) chooses one in the Material instance menu: the
DataAsset's `MaterialRef` gives the material instance, whose values (its parent chain, then the master's defaults) fill
the material in place of a stored preset. An instance whose static switches turn on a branch the ghost material does
not have (the row's `covered_switches`) is refused. A DataAsset without a colour curve keeps the instance's `Color`; an
empty alpha curve is a constant 1. Such a copy lives the move's GhostLifeTime (else the notify default, 0.25 s), its
alpha curve read at 1 - age / life (the game's ghost script); the slot textures are drawn only when the move's ghost
notify asks for the base colour texture; an instance without the translucent pre-depth pass gets Transparency Overlap
(its copies are not drawn as one layer). The Adam Smasher type keeps its stored presets and its DataAsset's life,
StartTime, read at StartTime - age.

A slot's texture is the unparented image node of its material showing a `T_*_D` image (an eye material keeps its
image nodes in a frame: with no unparented match, the framed `T_*_D` image, the node called MainTex first), or the
settings' path for that slot material; armatures parented to the character's armature (a weapon's own skeleton) are attachments, not
characters.
"""

import json
import os
import re
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core import package
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError

TEMP = "ghostnew"
FRAME_IMAGE = re.compile(r"^T_.+_D$")
REQUIRED = ("ww_ghostSpawn", "ww_ghostCopy", "ww_ghostTex", "UV0")
TEXTURE_MIN_AGE, FADE_IN_END = "Texture Min Age", "Fade-In End Age"   # the table modifier's age inputs
LIVE_BODY, PUSH_MARGIN = "Live Body", "Push Margin"                    # and its live-body-in-front inputs
INTERP = {"RCIM_Linear": "linear", "RCIM_Constant": "constant", "RCIM_Cubic": "cubic"}


def new_ghost_name(cfg):
    return shared.ghost_name(cfg)


def da_name(cfg):
    """The DataAsset: the setting, the type's chosen DataAsset preset, else the type's own."""
    entry = cfg["TYPE"]
    if cfg["DA_NAME"]:
        return cfg["DA_NAME"]
    if entry.get("data_assets") and cfg.get("MI_PRESET") in (entry.get("presets") or {}):
        return cfg["MI_PRESET"]
    return entry.get("data_asset") or entry.get("notify_data_asset")


DEFAULT_LIFE_S = 0.25                  # the ghost notify's class default GhostLifeTime
GHOST_SCALARS = ("RimWidth", "RimScale", "DebugProcess", "DitherOffset")   # Alpha stays the artist's opacity
GHOST_SWITCHES = ("Debug", "UseDither")
NOISE_SCALARS = ("WPONoiseStrength", "MidGray", "AlphaScalar", "DissolveEdge", "DissolveFlowSpeed", "DissolveTexScalar")
GHOST_COLORS = ("RimColor", "Color")


def da_material(cfg, dname):
    """The material instance a DataAsset names (`MaterialRef`), read with its chain from the export."""
    from . import effect_sources
    root = cfg["TEXTURE_ROOT"]
    path = os.path.join(root, *cfg["TYPE"]["row"]["data_asset_folder"].split("/"), dname + ".json")
    if not os.path.isfile(path):
        raise AfterimageError("DataAsset JSON not found: " + path)
    with open(path, encoding="utf-8") as f:
        ref = (json.load(f)[0].get("Properties") or {}).get("MaterialRef")
    package = effect_sources.norm(ref or "")
    if not package:
        raise AfterimageError("the DataAsset %s names no material instance" % dname)
    content = os.path.dirname(os.path.dirname(os.path.dirname(os.path.normpath(root))))   # the Exports folder
    info = effect_sources.material_info(content, package)
    if info.json is None:
        raise AfterimageError("the material instance %s of %s is not in the export (%s)" % (
            effect_sources.leaf(package), dname, info.status))
    if info.master != cfg["TYPE"]["master"]:
        raise AfterimageError("the DataAsset %s uses %s on %s, not this type's %s" % (
            dname, info.name, info.master, cfg["TYPE"]["master"]))
    return info


def mi_preset(info):
    """A material instance's values as a preset {Ghost: {input: [value, label]}, placer: {GhostEffectOffset}}: the
    instance chain's value ("JSON"), else the master's default ("master default")."""
    from ..core import json_read
    mat = info.json
    master = json_read.master_defaults(mat) or {}

    def get(section, name):
        own = getattr(mat, section).get(name)
        if own is not None:
            return own, "JSON"
        found = (master.get(section) or {}).get(name)
        return (found, "master default") if found is not None else (None, None)

    ghost = {}
    for name in GHOST_SCALARS:
        value, label = get("scalars", name)
        if value is not None:
            ghost[name] = [float(value), label]
    for name in GHOST_COLORS:
        value, label = get("colors", name)
        if value is not None:
            ghost[name] = [[float(x) for x in value[:3]], label]
            if name == "Color":
                ghost["Color A"] = [float(value[3]), label]
    off, label = get("colors", "GhostEffectOffset")
    off = [float(x) for x in off[:3]] if off is not None else [0.0, 0.0, 0.0]
    pre_depth = bool(mat.overrides.get("bHasTranslucentPreDepth", False))
    switches = mat.switches
    for name in GHOST_SWITCHES:
        ghost[name] = [bool(switches.get(name, False)), "JSON"]
    blend = info.blend or "BLEND_Translucent"
    look = {"additive": blend == "BLEND_Additive", "masked": blend == "BLEND_Masked"}
    ghost["Additive Blend"] = [look["additive"], "JSON"]
    ghost["Masked Blend"] = [look["masked"], "JSON"]
    ghost["OpacityMaskClipValue"] = [float(mat.overrides.get("OpacityMaskClipValue", 0.3333)), "JSON"]
    noise = bool(switches.get("UseWPONoise", False))
    modifier = {"Keep Faded Copies": [bool(switches.get("Debug") or switches.get("UseDither")), "Blender-side"],
                "UseWPONoise": [noise, "JSON"]}
    if noise:
        for name in NOISE_SCALARS:
            value, label = get("scalars", name)
            if value is not None:
                modifier[name] = [float(value), label]
        modifier["NoiseMask"] = [noise_mask(info), "JSON"]
    return {"Ghost": ghost, "placer": {"GhostEffectOffset": [off, label or "not set"]}, "pre_depth": pre_depth,
            "look": look, "modifier": modifier}


def noise_mask(info):
    """The instance's NoiseMask texture as a non-colour image (its chain's, else the master's default)."""
    from ..core import json_read
    path = info.json.resolved.get("NoiseMask")
    if path is None:
        written = (json_read.master_defaults(info.json) or {}).get("textures", {}).get("NoiseMask")
        root = Path(info.json.path).parents[len(Path(info.package).parts) - 1] if info.json.path else None
        path = json_read.resolve_texture(written, str(root)) if written and root else None
    if path is None or not os.path.isfile(str(path)):
        raise AfterimageError("the noise texture of %s is not in the export" % info.name)
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    return image


def preset_for(cfg, dname, report):
    """(preset, where it came from): the chosen DataAsset's material instance for a type with its own DataAssets
    (refused when it needs a branch the material lacks), else the row's stored preset."""
    entry, row = cfg["TYPE"], cfg["TYPE"]["row"]
    if entry.get("data_assets"):
        info = da_material(cfg, dname)
        gaps = shared.branch_gaps(info.json.switches, row)
        if gaps:
            raise AfterimageError("the material instance %s of %s needs %s, a branch this ghost material does "
                                  "not draw yet" % (info.name, dname, ", ".join(gaps)))
        report.note("afterimage: material instance %s (from %s), switches %s" % (
            info.name, dname, dict(sorted(info.json.switches.items())) or "none"))
        return mi_preset(info), info.name
    pkey = cfg["MI_PRESET"]
    table = row.get("presets") or {}
    if pkey not in table or "placer" not in table[pkey]:
        raise AfterimageError("material preset %r is not one of this type's (%s)" % (pkey, ", ".join(table)))
    return table[pkey], pkey


def move_notifies(cfg):
    """The chosen move's ghost notifies, or [] (Custom schedule, explicit frames, no such move)."""
    if not cfg.get("SPAWN_PRESET") or cfg["SPAWN_FRAMES"] is not None:
        return []
    move = shared.type_moves(cfg).get(cfg["SPAWN_PRESET"])
    return move["notifies"] if move is not None else []


def per_character(cfg):
    """A type choosing among a character's DataAssets: the game script's copy life and alpha-curve time."""
    return bool(cfg["TYPE"].get("data_assets"))


def copy_life(scene, cfg, start_time):
    """(seconds a copy lives, how): the setting; for the Adam type the DataAsset's StartTime; else the move's
    GhostLifeTime; else the notify default."""
    from . import afterimage_moves
    if cfg["LIFETIME_S"] is not None:
        return cfg["LIFETIME_S"], "set"
    if start_time > 0.0 and not per_character(cfg):
        return start_time, "= StartTime"
    notifies = move_notifies(cfg)
    if notifies:
        life = afterimage_moves.lifetime(notifies, scene.render.fps / scene.render.fps_base)[0]
        if life > 0.0:
            return life, "the move's GhostLifeTime"
    return DEFAULT_LIFE_S, "the ghost notify's default GhostLifeTime"


def base_color_tex(cfg):
    """Whether the copies draw the slot textures: always for the Adam type; for a character's DataAsset only when the
    move's ghost notify asks for the base colour texture (no instance sets MainTex)."""
    if not per_character(cfg):
        return True
    return any(n.get("use_base_color_tex") for n in move_notifies(cfg))


# ---------------------------------------------------------------------- the DataAsset's curves

def _fkeys(keys):
    """A DataAsset curve's keys -> (time, value, mode, arrive, leave); weighted tangents and unknown modes stop."""
    out = []
    for k in keys:
        if k.get("TangentWeightMode", "RCTWM_WeightedNone") != "RCTWM_WeightedNone":
            raise AfterimageError("DataAsset key with TangentWeightMode %s: weighted tangents are not modelled"
                                  % k["TangentWeightMode"])
        mode = k.get("InterpMode", "RCIM_Linear")     # a value left out is the class default
        if mode not in INTERP:
            raise AfterimageError("DataAsset key with InterpMode %s: not modelled" % mode)
        out.append((float(k.get("Time", 0.0)), float(k.get("Value", 0.0)), INTERP[mode], k.get("ArriveTangent", 0.0),
                    k.get("LeaveTangent", 0.0)))
    return out


def rich_curve(keys, t):
    """Unreal's rich-curve evaluation for unweighted keys, constant before the first key and after the last;
    0 for a curve with no keys."""
    if not keys:
        return 0.0
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for k0, k1 in zip(keys[:-1], keys[1:]):
        if k0[0] <= t <= k1[0]:
            dt = k1[0] - k0[0]
            if dt <= 0.0:
                return k1[1]                    # stacked keys: a step to the later one
            a = (t - k0[0]) / dt
            if k0[2] == "linear":
                return k0[1] + (k1[1] - k0[1]) * a
            if k0[2] == "constant":
                return k0[1]
            p0, p3 = k0[1], k1[1]
            p1 = p0 + k0[4] * dt / 3.0
            p2 = p3 - k1[3] * dt / 3.0
            return ((1 - a) ** 3) * p0 + 3 * ((1 - a) ** 2) * a * p1 + 3 * (1 - a) * a * a * p2 + a ** 3 * p3
    return keys[-1][1]


def da_from_json(path):
    """The DataAsset JSON -> dict(StartTime, color (4 curves or a constant RGBA), alpha keys, floats [3 x curve |
    constant | None], warnings)."""
    if not os.path.isfile(path):
        raise AfterimageError("DataAsset JSON not found: " + path)
    try:
        return _da_values(path)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as failure:
        raise AfterimageError("the DataAsset %s could not be read (%s: %s)" % (
            os.path.basename(path), type(failure).__name__, failure)) from failure


def _da_values(path):
    """`da_from_json` without the error wrapping. Properties FModel leaves out read as their class default."""
    with open(path, encoding="utf-8") as f:
        P = json.load(f)[0].get("Properties") or {}
    warns = []
    col = [c for c in P.get("ColorParameters", []) if c.get("Key") == "Color"]
    cv = col[0]["Value"] if col else None
    if cv is None:
        color = None                    # no colour parameter: the material instance's Color
    elif cv.get("bUseCurve", False):
        cc = cv.get("Curve") or {}
        chans = [cc.get("ColorCurves") or {}] + [cc.get("ColorCurves[%d]" % i) or {} for i in (1, 2, 3)]
        color = [_fkeys(c.get("Keys") or []) for c in chans]
        for c in chans:
            for ex in ("PreInfinityExtrap", "PostInfinityExtrap"):
                if c.get(ex, "RCCE_Constant") != "RCCE_Constant":
                    warns.append("colour curve %s = %s: evaluated constant" % (ex, c[ex]))
    else:
        k = cv.get("Constant") or {}
        color = [float(k.get(c, 0.0)) for c in ("R", "G", "B", "A")]
    ac = ((P.get("AlphaCurve") or {}).get("Curve") or {}).get("EditorCurveData") or {}
    for ex in ("PreInfinityExtrap", "PostInfinityExtrap"):
        if ac.get(ex, "RCCE_Constant") != "RCCE_Constant":
            warns.append("AlphaCurve %s = %s: evaluated constant" % (ex, ac[ex]))
    floats = []
    for fp in P.get("FloatParameters", [])[:3]:
        v = fp.get("Value") or {}
        if v.get("bUseCurve", False):
            ed = (v.get("Curve") or {}).get("EditorCurveData") or {}
            for ex in ("PreInfinityExtrap", "PostInfinityExtrap"):
                if ed.get(ex, "RCCE_Constant") != "RCCE_Constant":
                    warns.append("FloatParameters %s %s = %s: evaluated constant" % (fp.get("Key"), ex, ed[ex]))
            floats.append(_fkeys(ed.get("Keys") or []))
        else:
            floats.append(float(v.get("Constant", 0.0)))
    while len(floats) < 3:
        floats.append(None)
    for k in ("LoopTime", "EndTime"):
        if k in P:
            warns.append("%s present: not modelled" % k)
    return dict(StartTime=float(P.get("StartTime", 0.0)), color=color, alpha=_fkeys(ac.get("Keys") or []),
                floats=floats, warnings=warns)


def da_table(path, fps, lifetime, substeps, color=None, normalised=None):
    """The DataAsset's curves as table rows at 1 / substeps of a frame: row i is age i * step, step = 1 / (fps *
    substeps), N = round(lifetime / step) + 1 rows. color = the Color RGBA at the age (`color`, the material
    instance's, when the DataAsset has none); dyn0 = (AlphaCurve at StartTime - age, or at 1 - age / lifetime when
    `normalised` (None: when StartTime is 0), 1 for an empty curve; FloatParameters 0-2 at the age or 0)."""
    DA = da_from_json(path)
    if DA["color"] is None:
        DA["color"] = [float(x) for x in (color or (1.0, 1.0, 1.0, 1.0))]
    if normalised is None:
        normalised = DA["StartTime"] <= 0.0
    step = 1.0 / (fps * substeps)
    N = int(round(lifetime / step)) + 1
    color, dyn0 = [], []
    for i in range(N):
        age = i * step
        if isinstance(DA["color"][0], list):
            col = [float(rich_curve(DA["color"][c], age)) for c in range(4)]
        else:
            col = [float(x) for x in DA["color"]]
        t = 1.0 - age / max(lifetime, 1e-9) if normalised else DA["StartTime"] - age
        d = [float(rich_curve(DA["alpha"], t)) if DA["alpha"] else 1.0]
        for fl in DA["floats"]:
            d.append(0.0 if fl is None else float(rich_curve(fl, age) if isinstance(fl, list) else fl))
        color.append(col)
        dyn0.append(d)
    keys = dict(color=[len(c) if isinstance(c, list) else 0 for c in DA["color"]]
                if isinstance(DA["color"][0], list) else "constant", alpha=len(DA["alpha"]),
                alpha_time="1 - age / life" if normalised else "StartTime - age")
    return dict(fps=fps, substeps=substeps, step=step, rows=N, span=(N - 1) * step, color=color, dyn0=dyn0,
                start_time=DA["StartTime"], warnings=DA["warnings"], keys=keys)


def make_table_object(name, tab, collection, da=None):
    """The curve table object: N vertices at the origin with the point attributes ww_lut_rows (INT), ww_ghost_span
    (FLOAT), ww_lut_color / ww_lut_dyn0 (FLOAT_COLOR); hidden in renders, not selectable."""
    N = tab["rows"]
    me = bpy.data.meshes.new(name + "_mesh")
    me.vertices.add(N)
    a = me.attributes.new("ww_lut_rows", "INT", "POINT")
    a.data.foreach_set("value", np.full(N, N, np.int32))
    a = me.attributes.new("ww_ghost_span", "FLOAT", "POINT")
    a.data.foreach_set("value", np.full(N, tab["span"], np.float32))
    a = me.attributes.new("ww_lut_color", "FLOAT_COLOR", "POINT")
    a.data.foreach_set("color", np.asarray(tab["color"], np.float32).ravel())
    a = me.attributes.new("ww_lut_dyn0", "FLOAT_COLOR", "POINT")
    a.data.foreach_set("color", np.asarray(tab["dyn0"], np.float32).ravel())
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.hide_render = True
    ob.hide_select = True
    ob["ww_ghost_da"] = da or ""
    ob["ww_ghost_fps"] = float(tab["fps"])
    ob["ww_ghost_substeps"] = int(tab["substeps"])
    ob["ww_ghost_start_time"] = float(tab.get("start_time", 0.0))
    collection.objects.link(ob)
    return ob


# ---------------------------------------------------------------------- the material

def build_maintex_select(mat, images, ghost_node="Ghost"):
    """The `MainTex select` frame in `mat`: images[0] goes in the material's own `Image MainTex`, the others get new
    image nodes; their red channels are summed, each times (ww_ghostTex == its index), into the ghost node's MainTex.
    Returns (nodes in the frame, links made - links replaced)."""
    nt = mat.node_tree
    k = len(images)
    uv, im0, red0, ghost = nt.nodes["UV0"], nt.nodes["Image MainTex"], nt.nodes["MainTex R"], nt.nodes[ghost_node]
    im0.image = images[0]
    fr = nt.nodes.new("NodeFrame")
    fr.name = fr.label = "MainTex select"
    fr.shrink = True
    nodes = []

    def nn(idname, name, loc, **props):
        n = nt.nodes.new(idname)
        n.name = n.label = name
        n.location = loc
        n.parent = fr
        for kk, v in props.items():
            setattr(n, kk, v)
        nodes.append(n)
        return n

    x0, y0 = im0.location.x, im0.location.y - 420.0
    links = 0
    attr = nn("ShaderNodeAttribute", "Attr Tex", (x0, y0 - 200.0), attribute_type="GEOMETRY",
              attribute_name="ww_ghostTex")
    reds = [red0.outputs["Red"]]
    for j in range(1, k):
        imj = nn("ShaderNodeTexImage", "Image MainTex %d" % j, (x0, y0 - 420.0 * j - 300.0), interpolation="Linear",
                 projection="FLAT", extension="REPEAT")
        imj.image = images[j]
        nt.links.new(uv.outputs["UV"], imj.inputs["Vector"])
        rj = nn("ShaderNodeSeparateColor", "MainTex R %d" % j, (x0 + 300.0, y0 - 420.0 * j - 300.0), mode="RGB")
        nt.links.new(imj.outputs["Color"], rj.inputs["Color"])
        reds.append(rj.outputs["Red"])
        links += 2
    sel = []
    for j in range(k):
        isj = nn("ShaderNodeMath", "is %d" % j, (x0 + 620.0, y0 - 200.0 - 160.0 * j), operation="COMPARE",
                 use_clamp=False)
        nt.links.new(attr.outputs["Fac"], isj.inputs[0])
        isj.inputs[1].default_value = float(j)
        isj.inputs[2].default_value = 0.5
        sj = nn("ShaderNodeMath", "sel %d" % j, (x0 + 880.0, y0 - 200.0 - 160.0 * j), operation="MULTIPLY",
                use_clamp=False)
        nt.links.new(reds[j], sj.inputs[0])
        nt.links.new(isj.outputs["Value"], sj.inputs[1])
        sel.append(sj)
        links += 3
    last = sel[0]
    for j in range(1, k):
        sm = nn("ShaderNodeMath", "sum %d" % j, (x0 + 1140.0 + 200.0 * j, y0 - 200.0), operation="ADD",
                use_clamp=False)
        nt.links.new(last.outputs["Value"], sm.inputs[0])
        nt.links.new(sel[j].outputs["Value"], sm.inputs[1])
        last = sm
        links += 2
    for lk in list(nt.links):
        if lk.to_node is ghost and lk.to_socket.name == "MainTex":
            nt.links.remove(lk)
            links -= 1
    nt.links.new(last.outputs["Value"], ghost.inputs["MainTex"])
    links += 1
    return len(nodes), links


def _image_stem(name):
    s = re.sub(r"\.\d{3}$", "", name)
    s = re.sub(r"\.(png|jpg|jpeg|tga|dds|exr|bmp|tif|tiff|webp|hdr)$", "", s, flags=re.I)
    return re.sub(r"\.\d{3}$", "", s)


def slot_texture(cfg, mat, by_slot, report):
    """The image for a slot material -> (image | None, how it was found)."""
    if mat is None:
        return None, "no material"
    base = re.sub(r"\.\d{3}$", "", mat.name)
    if base in by_slot:
        path = by_slot[base]
        if not os.path.isabs(path):
            path = os.path.join(cfg["TEXTURE_ROOT"], path)
        if not os.path.isfile(path):
            raise AfterimageError("the texture given for slot material %r is not on disk: %s" % (base, path))
        im = bpy.data.images.load(path, check_existing=True)
        im.colorspace_settings.name = "sRGB"
        im.alpha_mode = "CHANNEL_PACKED"
        return im, "given path %s" % os.path.basename(path)
    if mat.node_tree is None:
        return None, "no nodes"
    # An image alone in a frame of its own (the layout's texture frames) counts as unframed.
    def loose(n):
        return n.parent is None or (n.parent.parent is None
                                    and not any(o.parent == n.parent for o in mat.node_tree.nodes if o != n))
    cands = sorted([n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.image is not None
                    and loose(n) and FRAME_IMAGE.match(_image_stem(n.image.name))], key=lambda n: n.name)
    framed = ""
    if not cands:
        # an eye material (NG_Shader_Eye) keeps its image nodes inside the "Closures" frame: no unparented match, so take the
        # framed T_*_D image, the node called MainTex first
        cands = sorted([n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.image is not None
                        and not loose(n) and FRAME_IMAGE.match(_image_stem(n.image.name))],
                       key=lambda n: (re.sub(r"\.\d{3}$", "", n.name) != "MainTex", n.name))
        framed = " (in a frame)"
    if not cands:
        return None, "no Image node with a T_*_D image"
    distinct = []
    for n in cands:
        if n.image not in distinct:
            distinct.append(n.image)
    im = cands[0].image
    how = "node %s image %s%s" % (cands[0].name, im.name, framed)
    if len(distinct) > 1:
        report.warn(shared.CATEGORY, "afterimage: slot material %s has %d distinct T_*_D images (%s): using %s"
                    % (mat.name, len(distinct), ", ".join(i.name for i in distinct), im.name))
    if im.colorspace_settings.name != "sRGB":
        report.warn(shared.CATEGORY, "afterimage: image %s colour space is %s, not sRGB (used as it is)"
                    % (im.name, im.colorspace_settings.name))
    return im, how


# ---------------------------------------------------------------------- the parts

def is_tied_to(ob, arm):
    """How a (weapon) object is tied to the armature, or None: an Armature modifier targeting the armature or an
    armature parented / bone-parented / constrained to it; a parent chain or bone parent reaching it; a constraint
    targeting it."""
    def reaches(o):
        p = o.parent
        while p is not None:
            if p is arm:
                return True
            p = p.parent
        for c in o.constraints:
            if getattr(c, "target", None) is arm:
                return True
        return False
    if ob.parent is arm and ob.parent_type == "BONE":
        return "bone parent %s" % ob.parent_bone
    if reaches(ob):
        return "parent chain / constraint to the armature"
    for m in ob.modifiers:
        if m.type == "ARMATURE" and m.object is not None:
            if m.object is arm:
                return "Armature modifier -> the armature"
            if m.object.parent is arm and m.object.parent_type == "BONE":
                return "own skeleton %s bone-parented to %s" % (m.object.name, m.object.parent_bone)
            if reaches(m.object):
                return "own skeleton %s parented / constrained to the armature" % m.object.name
    return None


def find_armature(cfg, scene, report):
    if cfg["ARMATURE_NAME"]:
        a = bpy.data.objects.get(cfg["ARMATURE_NAME"])
        if a is None or a.type != "ARMATURE":
            raise AfterimageError("armature %r not found" % cfg["ARMATURE_NAME"])
        return a
    arms = {}
    for ob in scene.objects:
        if ob.type != "MESH":
            continue
        for m in ob.modifiers:
            if m.type == "ARMATURE" and m.object is not None:
                arms[m.object.name] = m.object
    if len(arms) > 1:
        # A weapon with its own skeleton, parented to a bone of the character's armature, is an attachment.
        def under_other(a):
            p = a.parent
            while p is not None:
                if p.name in arms and p is not a:
                    return True
                p = p.parent
            return any(getattr(c, "target", None) is not None and c.target.name in arms and c.target is not a
                       for c in a.constraints)
        attach = sorted(n for n, a in arms.items() if under_other(a))
        if attach and len(arms) - len(attach) == 1:
            report.note("afterimage: armature candidates %s: %s are attachments, ignored" % (sorted(arms), attach))
            for n in attach:
                del arms[n]
    if len(arms) != 1:
        raise AfterimageError("expected exactly one armature targeted by a mesh's Armature modifier, found %s: "
                              "choose the character" % sorted(arms))
    return list(arms.values())[0]


def find_parts(cfg, scene, arm, ghost_names, report):
    """-> parts [ob], weapons [(ob, how)], skipped [text]"""
    hints = [h.lower() for h in cfg["WEAPON_HINTS"]]
    parts, weapons, skipped = [], [], []
    cand_weapon = {}
    for ob in sorted(scene.objects, key=lambda o: o.name):
        if ob.type != "MESH" or ob.name in ghost_names or ob.name.startswith(ghost_names[0]):
            continue
        if any(h in ob.name.lower() for h in hints):
            how = is_tied_to(ob, arm)
            if how:
                cand_weapon[ob.name] = (ob, how)
                continue
    for ob in sorted(scene.objects, key=lambda o: o.name):
        if ob.type != "MESH" or ob.name in ghost_names or ob.name.startswith(ghost_names[0]):
            continue
        if ob.name in cand_weapon:
            continue
        if ob.name in cfg["EXCLUDE_OBJECTS"]:
            skipped.append("%s (excluded)" % ob.name)
            continue
        if any(m.type == "ARMATURE" and m.object is arm for m in ob.modifiers):
            parts.append(ob)
        else:
            skipped.append("%s (no Armature modifier targeting %s)" % (ob.name, arm.name))
    if cfg["INCLUDE_WEAPON"]:
        if cfg["WEAPON_OBJECTS"] is not None:
            for n in cfg["WEAPON_OBJECTS"]:
                o = bpy.data.objects.get(n)
                if o is None or o.type != "MESH":
                    raise AfterimageError("weapon mesh object %r not found" % n)
                tied = is_tied_to(o, arm)
                weapons.append((o, "named" + (("; " + tied) if tied else "")))
                if o in parts:
                    parts.remove(o)
        else:
            weapons = [cand_weapon[k] for k in sorted(cand_weapon)]
            if not weapons:
                report.warn(shared.CATEGORY, "afterimage: no weapon object found (a mesh object whose name holds %s "
                                             "and that is tied to the armature)" % list(cfg["WEAPON_HINTS"]))
    else:
        for k in sorted(cand_weapon):
            skipped.append("%s (weapon, Include Weapon off)" % k)
    return parts, weapons, skipped


def snapshot_live(ob, depsgraph_fn, live):
    """As the other family's snapshot (only Armature modifiers, world space); for copy 0 also the evaluated mesh's
    corner normals into `live`, before the transform."""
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
        if live is not None:
            tmp = ev.to_mesh()
            cn = np.empty(len(tmp.corner_normals) * 3, np.float32)
            tmp.corner_normals.foreach_get("vector", cn)
            live["cn"] = cn.reshape(-1, 3).copy()
            ev.to_mesh_clear()
        me.transform(ob.matrix_world)
    finally:
        for m, v, r in flags:
            m.show_viewport, m.show_render = v, r
        bpy.context.view_layer.update()
    return me


def corner_normals_of(me):
    cn = np.empty(len(me.corner_normals) * 3, np.float32)
    me.corner_normals.foreach_get("vector", cn)
    return cn.reshape(-1, 3)


def max_normal_angle(me_snap, live_cn, mw):
    snap = corner_normals_of(me_snap).astype(np.float64)
    nm = np.array(mw.to_3x3().inverted().transposed())
    ref = live_cn.astype(np.float64) @ nm.T
    ref /= np.maximum(np.linalg.norm(ref, axis=1, keepdims=True), 1e-30)
    snap /= np.maximum(np.linalg.norm(snap, axis=1, keepdims=True), 1e-30)
    if len(ref) != len(snap):
        return None
    d = np.arccos(np.clip((ref * snap).sum(1), -1.0, 1.0))
    return float(d.max()), int((d > 1e-3).sum()), int(len(d))


def tri_per_slot(ob):
    out = {}
    for p in ob.data.polygons:
        out[p.material_index] = out.get(p.material_index, 0) + len(p.vertices) - 2
    return out


def remove_previous(cfg):
    row = cfg["TYPE"]["row"]
    gn = new_ghost_name(cfg)
    live = bpy.data.collections.get(gn + row.get("live_suffix", "_Live"))
    if live is not None:
        bpy.data.collections.remove(live)
    holder = bpy.data.collections.get(gn)
    if holder is not None:                      # the copies as separate objects
        for ob in list(holder.objects):
            me = ob.data
            bpy.data.objects.remove(ob)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
        bpy.data.collections.remove(holder)
    for nm in (gn, gn + row["table_suffix"]):
        ob = bpy.data.objects.get(nm)
        if ob is not None:
            me = ob.data
            bpy.data.objects.remove(ob)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
    for me in [m for m in bpy.data.meshes if m.name.startswith(gn)]:
        if me.users == 0:
            bpy.data.meshes.remove(me)
    m = bpy.data.materials.get(gn + row["material_suffix"])
    if m is not None and m.users == 0:
        bpy.data.materials.remove(m)


def check_current_groups(cfg):
    """Stop when the file holds an older build of the ghost groups (the row's `requires`): those lack the table
    modifier's age or live-body inputs, or still assign the withdrawn second material slot. They are used by name, so a newer
    compendium does not replace them on its own."""
    missing = []
    for gname, wanted in (cfg["TYPE"]["row"].get("requires") or {}).items():
        group = bpy.data.node_groups.get(gname)
        inputs = {i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"} \
            if group is not None else set()
        nodes = set(group.nodes.keys()) if group is not None else set()
        missing += ["%s input %r" % (gname, n) for n in wanted.get("inputs", ()) if n not in inputs]
        missing += ["%s node %r" % (gname, n) for n in wanted.get("nodes", ()) if n not in nodes]
        missing += ["%s still has node %r" % (gname, n) for n in wanted.get("no_nodes", ()) if n in nodes]
    if missing:
        row = cfg["TYPE"]["row"]
        raise AfterimageError(
            "this file holds an older build of %s (%s): delete %s from this file (with the old afterimage that "
            "uses them) and place again; they are appended anew. If the message comes back, %s"
            % (", ".join(row["append"]), "; ".join(missing), ", ".join(row["append"]), package.OLDER_COMPENDIUM))


def fade_in_end(cfg, tab):
    """The fade-in end age and how it was chosen: the setting; else, for a type that derives it, the first table age
    at which the alpha curve (`ww_lut_dyn0` x) reaches its peak; else 0 (off)."""
    if cfg["FADE_IN_END_S"] is not None:
        return cfg["FADE_IN_END_S"], "set"
    if cfg["FADE_DERIVE"]:
        xs = [r[0] for r in tab["dyn0"]]
        pk = max(xs)
        k0 = next(i for i, v in enumerate(xs) if v >= pk - 1e-6)
        return k0 * tab["step"], "derived: the first table age where the alpha curve reaches its peak %.4f" % pk
    return 0.0, "off, the type's default"


def apply_preset(mat, preset):
    nd = mat.node_tree.nodes["Ghost"]
    done, skipped = [], []
    for k, (v, _label) in preset["Ghost"].items():
        sock = nd.inputs[k]
        if sock.is_linked:
            skipped.append(k)
            continue
        sock.default_value = tuple(v) + (1.0,) * (len(sock.default_value) - len(v)) \
            if isinstance(v, (list, tuple)) else v
        done.append(k)
    off = preset["placer"]["GhostEffectOffset"][0]
    return done, skipped, off


def joined_object(scene, meshes, name, report):
    """`meshes` (in spawn order) joined into one object called `name`, origin at its bounding-box centre, no rotation,
    scale 1, no shadow; unlinked. Checks the attributes and the copies' face order."""
    if len(meshes) == 1:
        ghost = bpy.data.objects.new(name, meshes[0])
    else:
        ghost, tmp_names, tmp_col = shared.join(scene, meshes, TEMP)
        shared.finish_join(ghost, tmp_names, tmp_col, meshes)
    ghost.name = name
    ghost.data.name = name + "_mesh"
    me = ghost.data
    for nm in REQUIRED:
        if nm not in me.attributes and nm not in me.uv_layers:
            raise AfterimageError("the attribute or UV map %s did not survive the join" % nm)
    nf = len(me.polygons)
    cp = np.empty(len(me.vertices), np.int32)
    me.attributes["ww_ghostCopy"].data.foreach_get("value", cp)
    fv = np.empty(nf, np.int32)
    me.polygons.foreach_get("loop_start", fv)
    lv = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", lv)
    fcopy = cp[lv[fv]]
    first = {int(c): int(np.argmax(fcopy == c)) for c in sorted(set(fcopy.tolist()))}
    if np.any(np.diff(fcopy) < 0):
        raise AfterimageError("the join did not keep the copies in spawn order (first face per copy %s)" % first)
    report.note("afterimage: %s: %d vertices, %d faces; first face per copy %s; UV maps %s"
                % (name, len(me.vertices), nf, first, [u.name for u in me.uv_layers]))
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    centre = Vector(((co.min(0).astype(np.float64) + co.max(0).astype(np.float64)) / 2.0).tolist())
    me.transform(Matrix.Translation(-centre))
    ghost.location = centre
    ghost.rotation_euler = (0.0, 0.0, 0.0)
    ghost.scale = (1.0, 1.0, 1.0)
    ghost.visible_shadow = False
    return ghost


def separate_copies(cfg, preset):
    """(one object per copy?, why): the setting; else on for a translucent look without the pre-depth pass, off for
    the pre-depth (one layer), additive (order-free) and masked (opaque) looks."""
    if cfg.get("SEPARATE_COPIES") is not None:
        return bool(cfg["SEPARATE_COPIES"]), "set"
    look = preset.get("look") or {}
    if preset.get("pre_depth") is not False:
        return False, "the pre-depth pass draws the copies as one layer"
    if look.get("additive"):
        return False, "additive: the order does not matter"
    if look.get("masked"):
        return False, "masked: opaque"
    return True, "translucent without the pre-depth pass: drawn back to front per copy"


# ---------------------------------------------------------------------- the placement

def place(scene, cfg, report, owner=None):
    """The whole placement; returns the ghost object. `owner`: the armature whose earlier afterimage of this type goes
    first and whose name the new datablocks carry (None: the one the scene search finds)."""
    T = cfg["TYPE"]
    row = T["row"]
    report.note("afterimage: %s, scene %s, fps %s / %s" % (T["id"], scene.name, scene.render.fps,
                                                           scene.render.fps_base))
    gname = new_ghost_name(cfg)
    dname = da_name(cfg)
    preset, pkey = preset_for(cfg, dname, report)       # a refusal comes before anything is changed
    items = list(row["append"]) + ([row["modifiers"]["vertex_fog"]] if cfg["USE_VERTEX_FOG"] else [])
    shared.ensure_items(cfg, items, row["append_materials"], report)
    check_current_groups(cfg)
    if owner is not None:
        shared.remove_tagged(owner, T["id"])
    remove_previous(cfg)
    arm = find_armature(cfg, scene, report)
    parts, weapons, skipped = find_parts(cfg, scene, arm, [gname, gname + row["table_suffix"]], report)
    if not parts:
        raise AfterimageError("no mesh with an Armature modifier targeting %s" % arm.name)
    allobs = [(p, None) for p in parts] + [(w, how) for (w, how) in weapons]
    lines = []
    for ob, how in allobs:
        tc = tri_per_slot(ob)
        slots = ["%d:%s tris %d" % (i, s.material.name if s.material else None, tc.get(i, 0))
                 for i, s in enumerate(ob.material_slots)]
        uv = [u.name for u in ob.data.uv_layers]
        lines.append("%s %s slots %s; UV maps %s" % (ob.name, "weapon (" + how + ")" if how else "part",
                                                     "; ".join(slots) or "none", uv))
        if "UV0" not in uv:
            report.warn(shared.CATEGORY, "afterimage: %s has no UV map named UV0 (the ghost's texture reads UV0)"
                        % ob.name)
    report.note("afterimage: armature %s; %d parts: %s" % (arm.name, len(parts), " | ".join(lines)))
    if skipped:
        report.note("afterimage: skipped: " + "; ".join(skipped))
    # A texture per (part, slot).
    use_tex = base_color_tex(cfg)
    if not use_tex:
        report.note("afterimage: no slot textures: the move's ghost notify does not ask for the base colour texture")
    images, tex_of = [], {}
    for ob, _how in allobs:
        for i, s in enumerate(ob.material_slots):
            key = (ob.name, i)
            im, how = slot_texture(cfg, s.material, cfg["MAINTEX_BY_SLOT"], report) if use_tex else (None, "off")
            if im is None:
                tex_of[key] = -1
                continue
            if im not in images:
                images.append(im)
            tex_of[key] = images.index(im)
    k = len(images)
    any_none = any(v < 0 for v in tex_of.values())
    report.note("afterimage: %d slot textures (%s); faces without a texture: %s"
                % (k, ", ".join(i.name for i in images), "yes" if any_none else "no"))
    # The schedule, the lifetime and the DataAsset.
    frames = shared.spawn_frames(scene, cfg)
    fps = scene.render.fps / scene.render.fps_base
    report.note("afterimage: %d spawn frames %s -> %s s" % (
        len(frames), frames, [round(f * scene.render.fps_base / scene.render.fps, 4) for f in frames]))
    dpath = os.path.join(cfg["TEXTURE_ROOT"], *row["data_asset_folder"].split("/"), dname + ".json")
    DA0 = da_from_json(dpath)
    lifetime, life_how = copy_life(scene, cfg, DA0["StartTime"])
    mi_color = None
    if DA0["color"] is None and "Color" in preset["Ghost"]:
        mi_color = list(preset["Ghost"]["Color"][0]) + [preset["Ghost"].get("Color A", [1.0])[0]]
    tab = da_table(dpath, fps, lifetime, row["table_substeps"], mi_color, per_character(cfg) or None)
    if DA0["color"] is None:
        report.note("afterimage: DataAsset %s has no colour curve: the material instance's Color %s" % (dname, mi_color))
    if not DA0["alpha"]:
        report.note("afterimage: DataAsset %s has an empty alpha curve: alpha 1" % dname)
    for w in tab["warnings"]:
        report.warn(shared.CATEGORY, "afterimage: DataAsset: " + w)
    fade_end, fade_how = fade_in_end(cfg, tab)
    report.note("afterimage: fade-in end age %.4f s (%s): below it the alpha curve's fade-in is held at 1 and no copy "
                "younger than one frame is drawn; 0 = off" % (fade_end, fade_how))
    report.note("afterimage: DataAsset %s: StartTime %.4f s; keys %s; lifetime %.4f s%s; table %d rows, span %.5f s"
                % (dname, DA0["StartTime"], tab["keys"], lifetime, " (%s)" % life_how, tab["rows"], tab["span"]))
    off_ue = preset["placer"]["GhostEffectOffset"][0]
    off_m = np.array([off_ue[0], -off_ue[1], off_ue[2]], np.float64) * 0.01
    # The posed copies.
    frame0 = scene.frame_current

    def ctx_dg():
        return bpy.context.evaluated_depsgraph_get()

    snaps = []
    worst_angle, angle_notes = 0.0, []
    for i, f in enumerate(frames):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        spawn_s = f * scene.render.fps_base / scene.render.fps
        for ob, _how in allobs:
            live = {} if i == 0 else None
            me = snapshot_live(ob, ctx_dg, live)
            nv, nf = len(me.vertices), len(me.polygons)
            if np.any(off_m != 0.0):
                co = np.empty(nv * 3, np.float32)
                me.vertices.foreach_get("co", co)
                co = (co.reshape(-1, 3).astype(np.float64) + off_m).astype(np.float32)
                me.vertices.foreach_set("co", co.ravel())
            a = me.attributes.new("ww_ghostSpawn", "FLOAT", "POINT")
            a.data.foreach_set("value", np.full(nv, spawn_s, np.float32))
            a = me.attributes.new("ww_ghostCopy", "INT", "POINT")
            a.data.foreach_set("value", np.full(nv, i, np.int32))
            mi = np.empty(nf, np.int32)
            me.polygons.foreach_get("material_index", mi)
            jmap = np.array([tex_of.get((ob.name, s), -1) for s in range(max(1, len(ob.material_slots)))],
                            np.float32)
            tex = np.where((mi >= 0) & (mi < len(jmap)), jmap[np.clip(mi, 0, len(jmap) - 1)], -1.0).astype(np.float32)
            a = me.attributes.new("ww_ghostTex", "FLOAT", "FACE")
            a.data.foreach_set("value", tex)
            me.update()
            if live is not None and "cn" in live:
                ang = max_normal_angle(me, live["cn"], ob.matrix_world)
                if ang is None:
                    angle_notes.append("%s: corner count differs" % ob.name)
                else:
                    worst_angle = max(worst_angle, ang[0])
                    angle_notes.append("%s %.2e rad, %d of %d corners > 1e-3" % (ob.name, ang[0], ang[1], ang[2]))
            snaps.append(dict(me=me, copy=i, ob=ob))
    scene.frame_set(frame0)
    report.note("afterimage: normal check (copy 0 against the live evaluation): max angle %.3e rad (%s)"
                % (worst_angle, "; ".join(angle_notes)))
    if worst_angle > 1e-3:
        report.warn(shared.CATEGORY, "afterimage: copy 0's normals differ from the live mesh's by %.3e rad: the rim "
                                     "may be misplaced" % worst_angle)
    # The material: one copy of the ghost material for every object.
    base = bpy.data.materials[row["ghost_material"]]
    mat = base.copy()
    mat.name = gname + row["material_suffix"]
    look = preset.get("look") or {}
    masked = bool(look.get("masked"))
    if preset.get("pre_depth") is False and not masked:
        mat.use_transparency_overlap = True     # no pre-depth pass: the copies are not one layer
        report.note("afterimage: %s has no translucent pre-depth pass: Transparency Overlap on" % pkey)
    done, skipped_p, off = apply_preset(mat, preset)
    report.note("afterimage: preset %s: written %s; linked inputs skipped %s; GhostEffectOffset %s cm -> the copies "
                "moved by %s m" % (pkey, done, skipped_p, off, [round(float(x), 4) + 0.0 for x in off_m]))
    if cfg["USE_VERTEX_FOG"]:
        if masked:
            report.note("afterimage: vertex fog left off: a masked ghost material draws opaque")
        else:
            mat.node_tree.nodes["Ghost"].inputs["UseVertexFog"].default_value = True
    if k == 0:
        report.note("afterimage: no slot texture (MainTex 0 = flat colour)")
    elif k == 1 and not any_none:
        mat.node_tree.nodes["Image MainTex"].image = images[0]
    else:
        ms = build_maintex_select(mat, images)
        report.note("afterimage: frame MainTex select with %d textures: %d nodes, %d links" % (k, ms[0], ms[1]))
    # One object, or one per copy.
    separate, sep_how = separate_copies(cfg, preset)
    colls = list(arm.users_collection) or [scene.collection]
    holder = colls[0]
    if separate:
        holder = bpy.data.collections.new(gname)
        colls[0].children.link(holder)
        width = len(str(max(len(frames) - 1, 0)))
        groups = [("%s_%0*d" % (gname, width, c), [s["me"] for s in snaps if s["copy"] == c])
                  for c in range(len(frames))]
    else:
        groups = [(gname, [s["me"] for s in snaps])]
    report.note("afterimage: copies %s (%s)" % ("as separate objects in collection %s" % gname if separate
                                                 else "joined into one object", sep_how))
    tob = make_table_object(gname + row["table_suffix"], tab, colls[0], dname)
    live = None
    if cfg["LIVE_IN_FRONT"]:
        # Not linked to the scene: Collection Info of an unlinked collection returns the armature-deformed meshes.
        live = bpy.data.collections.new(gname + row.get("live_suffix", "_Live"))
        for ob, _how in allobs:
            live.objects.link(ob)
        report.note("afterimage: live body in front (a Blender-side choice: in game the copies are depth-tested "
                    "normally): %s %s (not linked to the scene) = %d objects, %s %.2f m" % (
                        LIVE_BODY, live.name, len(allobs), PUSH_MARGIN, cfg["LIVE_PUSH_MARGIN_M"]))
    else:
        report.note("afterimage: live body in front off: %s left empty" % LIVE_BODY)
    report.note("afterimage: %s %.3f s (%s), %s %.4f s" % (
        TEXTURE_MIN_AGE, cfg["TEXTURE_MIN_AGE_S"], "younger copies get no MainTex term"
        if cfg["TEXTURE_MIN_AGE_S"] > 0 else "off: every copy gets the main texture", FADE_IN_END, fade_end))
    tagged_to = owner if owner is not None else arm
    ghosts, mods = [], []
    for name, meshes in groups:
        ghost = joined_object(scene, meshes, name, report)
        me = ghost.data
        me.materials.clear()
        me.materials.append(mat)
        me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), np.int32))
        me.update()
        ghost["ww_ghost_type"] = T["id"]
        ghost["ww_ghost_da"] = dname
        ghost["ww_ghost_spawn_frames"] = [int(x) for x in frames]
        holder.objects.link(ghost)
        md = ghost.modifiers.new(row["modifiers"]["ghost"], "NODES")
        md.node_group = bpy.data.node_groups[row["modifiers"]["ghost"]]
        shared.mod_set_name(md, "Table", tob)
        shared.mod_set_name(md, "Curve Time Scale", 1.0)
        shared.mod_set_name(md, TEXTURE_MIN_AGE, float(cfg["TEXTURE_MIN_AGE_S"]))
        shared.mod_set_name(md, FADE_IN_END, float(fade_end))
        if live is not None:
            shared.mod_set_name(md, LIVE_BODY, live)
            shared.mod_set_name(md, PUSH_MARGIN, float(cfg["LIVE_PUSH_MARGIN_M"]))
        for key, value in (preset.get("modifier") or {}).items():
            shared.mod_set_name(md, key, value[0])
        mods = [md.name]
        if cfg["USE_VERTEX_FOG"] and not masked:
            m2 = ghost.modifiers.new(row["modifiers"]["vertex_fog"], "NODES")
            m2.node_group = bpy.data.node_groups[row["modifiers"]["vertex_fog"]]
            mods.append(m2.name)
        shared.tag(ghost, tagged_to, T["id"])
        ghosts.append(ghost)
    if preset.get("modifier"):
        report.note("afterimage: modifier values from the material instance: %s" % ", ".join(
            "%s %s" % (key, getattr(v[0], "name", v[0])) for key, v in preset["modifier"].items()))
    for block in (tob, mat) + ((live,) if live is not None else ()) + ((holder,) if separate else ()):
        shared.tag(block, tagged_to, T["id"])
    ghost = ghosts[0]
    report.note("afterimage: %s at %s (origin = bbox centre), %d copies x (%d parts + %d weapons) in %d object(s), "
                "modifiers %s; table %s, %d rows" % (
                    ghost.name, tuple(round(x, 3) for x in ghost.location), len(frames), len(parts), len(weapons),
                    len(ghosts), mods, tob.name, len(tob.data.vertices)))
    return ghost
