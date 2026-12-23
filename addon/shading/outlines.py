"""Outlines built from the `_OL` material instance JSONs.

A body material is outlined only when an `_OL` material instance pairs with it and its chain ends
at `M_CharacterOutline` (or its light copy `M_CharacterOutline_Lite`) / `M_MonsterOutline`. Each accepted OL MI gets one copy of
`WW_Shader_Outline` (`NGO` = `NG_Outline`, `MainTex`, `SLTex`, `SLUV`), shared when two parts pair
with the same OL MI, and each outlined part object (`mesh_split`) one `GN_Outlines` modifier,
last in its stack. Every mapped input is written from the merged chain -- master defaults, the
Default MI, any intermediate MI, the part MI, child winning -- by its looked-up identifier.

    stage 5  `prepare`        -- pairing, chains, the copies and their values and textures
    stage 7  `add_modifiers`  -- one `GN_Outlines` per outlined object, last
    tools    `refresh`        -- ViewSizeX/Y again from the render resolution
             `follow_state`   -- Switch State: the new state's own `_OL`, when it has one
"""

from pathlib import Path

import bpy

from ..core import json_read, naming, package, paths
from . import routing, textures, values

GN_GROUP = "GN_Outlines"
NG_GROUP = "NG_Outline"
TEMPLATE = routing.OUTLINE                      # WW_Shader_Outline
NGO, MAIN_TEX, SL_TEX, SL_UV = "NGO", "MainTex", "SLTex", "SLUV"
# The ghost outline's noise: its UV node (`NG_OutlineGhostUV`, the tiling) and its image, named as the JSON key.
GHOST_UV, GHOST_NOISE = "GHUV", "Ghost_NoiseTex"
MODIFIER_NAME = "Outline"                       # invented; the group is found by its tree
SOURCE_PROPERTY = "ww_source"                   # the OL MI's name
FOR_PROPERTY = "ww_outline_for"                 # the body sources it outlines

# The masters an accepted chain ends at, and the Default MI a flat file is taken to sit on,
# relative to the export root.
CHARACTER_MASTER, MONSTER_MASTER = "M_CharacterOutline", "M_MonsterOutline"
# The light copy of the character master: the same parameters and graph, only its vertex wobble calls a light
# function. Its defaults are read from its own JSON like any master's.
CHARACTER_LITE_MASTER = "M_CharacterOutline_Lite"
MASTERS = (CHARACTER_MASTER, CHARACTER_LITE_MASTER, MONSTER_MASTER)
# The ghost sway of the shell (`GN_Outlines` > `UseGhost`) is left off on the light master: what it does there is not
# known, and read as on the character master it swings a whole part whose vertex red is 1 by the full size. The
# ghost's colour terms in the outline material are kept.
GN_GHOST = "UseGhost"
MASTER_DIR = "Client/Content/Aki/Render/Shaders/Character"
DEFAULT_DIR = "Client/Content/Aki/Character/MaterialInstance/Outline"
FLAT_DEFAULT = {CHARACTER_MASTER: "MI_CharacterOL_Default", MONSTER_MASTER: "MI_MonsterOL_Default"}
EYE_OL = "MI_Eye_OL"
OL_SUFFIX = "_OL"
BODY_SLOT, OL_SLOT = "MI_", "OL_"
MAX_CHAIN = 8

# Textures, relative to the export root.
BLACK = "Client/Content/Aki/Render/Common/T_DefaultColorBlack_D.png"
SHADOW_LORD_TILE = "Client/Content/Aki/Effect/Texture/Tile/T_Tile_19_Vec.png"
WPO_TEXTURES = ("MachineWaveWPO_Tex", "CutomizedDirWPO_Tex")
WPO_SWITCHES = ("Use_MachineWaveWPO", "Use_CustomizedDirWPO")

# The input count of the `GN_Outlines` interface this module writes; a group with any other count stops the step.
# The count includes `UseHalfWidthLaw` and `FlattenFactor`, used by the hologram, which are left at the group's
# defaults on import, and the ghost's WPO panel (`UseGhost`, `Ghost_WPOsize`, `Ghost_WPOWavySize`,
# `Ghost_WPOTimeSpeed`, written from the chain; `Ghost_SkinBoundScale`, left at its 1).
GN_INPUTS = 68
# Inputs a later install adds that the step leaves at their defaults (identity when off), counted on top of GN_INPUTS
# when present: the Stylized outline's width hook, which the Buff State sets;
# the outline normal source, on only for a ForDragon shell of a listed model.
VERTEX_NORMAL = "UseVertexNormal"
TIME_INPUT = "Time"                     # the motions' seconds; driven by `sync_time`, never written from the chain
GN_OPTIONAL_INPUTS = ("UseWidthScale", "Width Scale Attribute", VERTEX_NORMAL, TIME_INPUT)
GN_FX = "UseOutlineFX"
LEGACY_INPUT = "MainMaterial_1"

# Constants and runtime values on `GN_Outlines` (not JSON keys).
GN_FIXED = {"Color Attribute": "COL0", "UV0 Attr": "UV0", "UV1 Attr": "UV1", "UV2 Attr": "UV2",
            "UV3 Attr": "UV3", "Exclude Attribute": "wwfur_face", "View280y": 1.0,
            "UnitScale": 0.01, "Mesh Axis Scale": (1.0, 1.0, 1.0), "FresnelAttackFactor": 0.0,
            "VertexAControlIndex": 0, "UseShadowLordMaterialDynamic": 0.0, GN_FX: False}
GN_SKIP = ("Geometry", "Main Material", "Outline Material", "ViewSizeX", "ViewSizeY") \
    + WPO_TEXTURES + WPO_SWITCHES
# On `NG_Outline`: inputs kept at the group's default, because no JSON key feeds them (the group's own additions and
# values the game sets at run time), and inputs set to a fixed value.
NG_KEEP = ("EmissionLerpColor", "EmissionLerp", "DissolveTexScale", "DissolveUV3Weight",
           "DissolveTexMode", "DissolveEmisPow", "ActorWorldPosition", "ClipPlaneOrigin",
           "ClipPlaneNormal", "ClipPlaneMin", "UsePlaneClip")
NG_FIXED = {"UseShadowLordMaterialDynamic": 0.0}
MASKED = "BLEND_Masked"
TRANSLUCENT = "BLEND_Translucent"
# Keys some MIs set that no socket reads yet: reported per part when set.
UNBUILT = ("UseIDColor", "UseTypeMask", "UseIDMask",
           "UsedWithFlatCharacter", "UseWaterCloth", "UseHairVertexAni", "AlphaBias",
           "PixelLimitMax", "OffsetIntensity", "OffsetSpeed", "UseWorldFlatPlane",
           "UseWorldClip", "RilingMode", "WaveAnim_UseCrossDir", "Use_PolarUV3WPO",
           "AttackDarkScaleMin", "AttackDarkScaleMax", "UseVertexColor_R_Mask")


class Chain:
    """One OL MI resolved: merged values, its master, whether it was flat."""

    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.master = None
        self.flat = False
        self.accepted = True
        self.flat_parent = None                 # a parent the export has only as FModel's summary
        self.levels = []                        # MI names, part first
        self.scalars, self.colors, self.switches = {}, {}, {}
        self.textures, self.overrides = {}, {}


# ------------------------------------------------------------------------------ chain

def raw_level(data):
    """{scalars, colors, switches, textures, overrides} of one raw MI or Material JSON. A
    texture whose value is null is kept as None: it means the master's "no texture"."""
    props = json_read.raw_properties(data)
    found = {"scalars": {}, "colors": {}, "switches": {}, "textures": {}, "overrides": {}}
    for entry in props.get("ScalarParameterValues") or ():
        name = (entry.get("ParameterInfo") or {}).get("Name")
        if name is not None and isinstance(entry.get("ParameterValue"), (int, float)):
            found["scalars"][name] = float(entry["ParameterValue"])
    for entry in props.get("VectorParameterValues") or ():
        name = (entry.get("ParameterInfo") or {}).get("Name")
        colour = json_read._color(entry.get("ParameterValue"))
        if name is not None and colour is not None:
            found["colors"][name] = colour
    for entry in props.get("TextureParameterValues") or ():
        name = (entry.get("ParameterInfo") or {}).get("Name")
        value = entry.get("ParameterValue")
        if name is not None:
            found["textures"][name] = value.get("ObjectPath") if isinstance(value, dict) else None
    static = props.get("StaticParameters") or {}
    for entry in static.get("StaticSwitchParameters") or ():
        name = (entry.get("ParameterInfo") or {}).get("Name")
        if name is not None:
            found["switches"][name] = bool(entry.get("Value"))
    found["overrides"] = json_read.plain_overrides(props.get("BasePropertyOverrides"))
    return found


def parent_of(data):
    parent = json_read.raw_properties(data).get(json_read.PARENT_KEY)
    if isinstance(parent, dict) and parent.get("ObjectPath"):
        return json_read.clean_texture_path(parent["ObjectPath"])
    return None


def walk(path, export_root, flat=None):
    """[(name, level)] from `path` up its Parent chain, and the master's stem (or None).
    `flat`, a list: a parent found only in FModel's flat summary is appended to it -- the
    summary has no `Parent`, so the chain cannot reach its master."""
    found, seen, master = [], set(), None
    while path is not None and len(found) < MAX_CHAIN:
        resolved = Path(path).resolve()
        if resolved in seen:
            break
        seen.add(resolved)
        data = json_read.load(path)
        if data is None or not json_read.is_raw(data):
            if data is not None and found and flat is not None:
                flat.append(Path(path))
            break
        found.append((Path(path).stem, raw_level(data)))
        parent = parent_of(data)
        if parent is None:
            break
        stem = parent.rsplit("/", 1)[-1]
        if stem in MASTERS or stem.startswith("M_"):
            master = stem
            break
        path = Path(export_root) / (parent + ".json")
        if not path.is_file():
            break
    return found, master


def resolve(name, path, export_root):
    """The merged chain of the OL MI at `path`. Returns None when the file cannot be read; a
    chain on another master or with a missing parent comes back with `accepted` False."""
    chain = Chain(name, path)
    data = json_read.load(path)
    if data is None:
        return None
    if json_read.is_raw(data):
        flat_parents = []
        levels, chain.master = walk(path, export_root, flat_parents)
        chain.flat_parent = flat_parents[0] if flat_parents else None
    else:
        # A flat file has no Parent, so it is read as a child of the Default MI of its kind.
        chain.flat = True
        monster = "/Character/Monster/" in str(path).replace("\\", "/")
        chain.master = MONSTER_MASTER if monster else CHARACTER_MASTER
        default = Path(export_root) / DEFAULT_DIR / (FLAT_DEFAULT[chain.master] + ".json")
        levels, _master = walk(default, export_root)
        flat = json_read.normalise(data)
        levels.insert(0, (name, {"scalars": flat["scalars"], "colors": flat["colors"],
                                 "switches": flat["switches"], "textures": flat["textures"],
                                 "overrides": flat["overrides"]}))
    if chain.master not in MASTERS:
        chain.accepted = False          # another master (DarkTide) or a broken chain
        return chain
    master = json_read.master_defaults_at(Path(export_root) / MASTER_DIR
                                          / (chain.master + ".json")) or {}
    for section in ("scalars", "colors", "textures"):
        getattr(chain, section).update(master.get(section, {}))
    for level_name, level in reversed(levels):
        chain.levels.insert(0, level_name)
        for section in ("scalars", "colors", "switches", "overrides"):
            getattr(chain, section).update(level[section])
        for key, value in level["textures"].items():
            # A null texture is the master's "no texture".
            chain.textures[key] = value if value is not None else master.get(
                "textures", {}).get(key)
    return chain


# ------------------------------------------------------------------------------ pairing

def model_entries(ctx):
    """[(slot name, material name, object path)] from every model JSON of the character. A slot whose material the
    caller sets itself (`ctx.slot_override`: a mech, whose meshes name none) reads as that material."""
    found = []
    models = getattr(ctx, "part_paths", None) or [ctx.model_path]
    for model in models:
        model_json = json_read.model_json_for(model) if model is not None else None
        data = json_read.load(model_json) if model_json is not None else None
        if not isinstance(data, list):
            continue
        for entry in data:
            if not isinstance(entry, dict):
                continue
            for index, slot in enumerate(json_read.material_slots(entry)):
                given = (getattr(ctx, "slot_override", None) or {}).get(index) if model == ctx.model_path else None
                if given:
                    cleaned = json_read.clean_texture_path(given)
                    found.append((str(slot.get(json_read.SLOT_NAME) or ""), cleaned.rsplit("/", 1)[-1], cleaned))
                    continue
                material = next((slot[key] for key in json_read.MATERIAL_KEYS
                                 if isinstance(slot.get(key), dict)), None)
                if material is None or not material.get("ObjectPath"):
                    continue
                match = json_read.OBJECT_NAME.search(str(material.get("ObjectName") or ""))
                cleaned = json_read.clean_texture_path(material["ObjectPath"])
                name = match.group("name") if match else cleaned.rsplit("/", 1)[-1]
                found.append((str(slot.get(json_read.SLOT_NAME) or ""), name, cleaned))
    return found


def pair(ctx, source, entries):
    """(OL MI name, its JSON path, how) for one body material, or (None, None, why). Tried in
    order: the model's entry named `<body>_OL`, the `OL_<X>` slot beside the body's `MI_<X>`, the first `OL_*` slot
    the body's section carries (`LODSectionExtraMaterialMap`: Aimisi's Heart `Fx01` on `MI_FxStar` has `OL_Fx`),
    then `<body>_OL.json` in the body's folder.

    A twin body (`MI_..Hair@Hair02`, `json_read.twin_packages`) takes the `_OL` beside its own MI, named as a twin too
    (`MI_..Hair_OL@Hair02`) so its copy is not the plain body's; an `_OL` named entry beside the body's own JSON wins
    over one of the same name elsewhere."""
    material_json = ctx.json.get(source)
    folder = material_json.path.parent if material_json is not None and material_json.path else None
    real = json_read.real_name(source)
    if real != naming.strip_suffix(source):
        wanted = (real + OL_SUFFIX).lower()
        tail = naming.strip_suffix(source)[len(real):]
        for candidate in (folder.iterdir() if folder is not None and folder.is_dir() else ()):
            if candidate.suffix.lower() == ".json" and candidate.stem.lower() == wanted:
                return candidate.stem + tail, candidate, "twin file"
        return None, None, "no _OL beside the twin"
    wanted = (source + OL_SUFFIX).lower()
    named = [(name, cleaned) for _slot, name, cleaned in entries if name.lower() == wanted]
    named.sort(key=lambda found: folder is None
               or (Path(ctx.export_root) / found[1]).parent.resolve() != folder.resolve())
    for name, cleaned in named[:1]:
        return name, Path(ctx.export_root) / (cleaned + ".json"), "name"
    body_slot = next((slot for slot, name, _c in entries
                      if name.lower() == source.lower() and slot.startswith(BODY_SLOT)), None)
    if body_slot is not None:
        ol_slot = (OL_SLOT + body_slot[len(BODY_SLOT):]).lower()
        for slot, name, cleaned in entries:
            if slot.lower() == ol_slot:
                return name, Path(ctx.export_root) / (cleaned + ".json"), "slot"
    from . import face_shadow
    by_slot = {slot: (name, cleaned) for slot, name, cleaned in entries}
    for model in face_shadow.model_paths(ctx):
        for slot, _leaf in face_shadow.extra_slots(model).get(source, []):
            if slot.startswith(OL_SLOT) and slot in by_slot:
                name, cleaned = by_slot[slot]
                return name, Path(ctx.export_root) / (cleaned + ".json"), "section"
    if folder is not None and folder.is_dir():
        for candidate in folder.iterdir():
            if candidate.suffix.lower() == ".json" and candidate.stem.lower() == wanted:
                return candidate.stem, candidate, "file"
    return None, None, "no _OL"


def excluded(ctx, source):
    """Why a part never takes an outline, whatever pairs with it, or None."""
    material_json = ctx.json.get(source)
    if routing.part_kind(source) == "Eye" or routing.is_xingstar(source):
        return "an eye or XingStar"
    if routing.is_lens(material_json):
        return "a glasses lens"
    if routing.no_outline(material_json) or routing.is_distortion(material_json):
        return "a Heart, EffectSpace, fire-hair or distortion material"
    if routing.is_monster_pbr(material_json):
        return "a PBR monster part (no Titan outlines, too large)"
    return None


def prepare(ctx):
    """Pair every body material, resolve the chains, make and fill one copy per OL MI.
    Fills `ctx.outlines` {body source: copy} and `ctx.outline_chains` {body source: Chain}."""
    ctx.outlines, ctx.outline_chains = {}, {}
    if ctx.export_root is None:
        return {}
    template = naming.find(bpy.data.materials, TEMPLATE)
    if template is None:
        ctx.report.warn("material", "the template %s is not in the file, so no outlines"
                                    % TEMPLATE)
        return {}
    entries = model_entries(ctx)
    copies, skipped, flat_parents = {}, [], {}
    for source in ctx.materials:
        why = excluded(ctx, source)
        name, path, how = (None, None, why) if why else pair(ctx, source, entries)
        if name is None:
            skipped.append("%s (%s)" % (routing.part_of(source) or source, how))
            continue
        if naming.strip_suffix(name) == EYE_OL:
            skipped.append("%s (MI_Eye_OL)" % (routing.part_of(source) or source))
            continue
        if path is None or not Path(path).is_file():
            skipped.append("%s (%s has no JSON)" % (routing.part_of(source) or source, name))
            continue
        chain = copies.get(name, (None, None))[1] or resolve(name, path, ctx.export_root)
        if chain is not None and chain.flat_parent is not None:
            # The export holds FModel's {Textures, Parameters} summary where the parent's
            # package JSON should be (written over it when a mesh's materials are exported).
            flat_parents.setdefault(chain.flat_parent.name, []).append(
                routing.part_of(source) or source)
            continue
        if chain is not None and not chain.accepted and effect_shell(ctx, source, name, path, chain):
            continue                    # an effect master drawn as the shell (ForDragon `_Outline`)
        if chain is None or not chain.accepted:
            skipped.append("%s (%s is not on an outline master%s)"
                           % (routing.part_of(source) or source, name,
                              ": " + chain.master if chain and chain.master else ""))
            continue
        if name not in copies:
            copy = template.copy()
            copy.name = routing.outline_name_for(source, ctx.character) or (
                "%s_%s_%s" % (TEMPLATE, name, ctx.character))
            copy[SOURCE_PROPERTY] = name
            copy[FOR_PROPERTY] = [source]
            copies[name] = (copy, chain)
            fill_material(ctx, copy, chain, source)
            if chain.flat:
                ctx.report.note("material: %s -- %s is flat; read as a child of %s"
                                % (copy.name, name, FLAT_DEFAULT[chain.master]))
        else:
            copy = copies[name][0]
            copy[FOR_PROPERTY] = list(copy[FOR_PROPERTY]) + [source]
        ctx.outlines[source] = copies[name][0]
        ctx.outline_chains[source] = chain
    for copy, chain in copies.values():
        bangs_mask(ctx, copy)
        body_clip(ctx, copy, chain)
    for parent, parts in sorted(flat_parents.items()):
        ctx.report.warn("json", "%s is FModel's flat summary, not the package JSON (it has no "
                                "Parent), so %d outline(s) cannot reach their master and are "
                                "not built: %s. Re-export it with Save Properties (.json)"
                        % (parent, len(parts), ", ".join(parts)))
    if skipped:
        ctx.report.note("material: no outline on %d part(s): %s"
                        % (len(skipped), "; ".join(skipped)))
    return ctx.outlines


def effect_shell(ctx, source, name, path, chain):
    """An OL MI whose chain reaches an effect master row with an `outline_slot` block (`M_AdvancedEffect_Depth_CM_
    ForDragon_Outline`: the snake's `OL_Snake`): its `WW_ES_Master` copy outlines `source` as the shell material, the
    chain's widths go on `GN_Outlines` (`effects/masters/fordragon.py`). True when taken."""
    from ..effects import effect_materials
    from ..effects.masters import fordragon
    material_json = json_read.read_material(name, Path(path).parent, ctx.export_root, ctx.report)
    master, block = fordragon.outline_row(material_json)
    if block is None:
        return False
    shell = fordragon.outline_copy(ctx, source, name, material_json, master)
    if shell is None:
        return False
    shell[FOR_PROPERTY] = list(shell.get(FOR_PROPERTY) or []) + [source]
    view = effect_materials.merged(material_json)
    chain.master, chain.accepted = master, True
    chain.scalars, chain.colors = dict(view.scalars), dict(view.colors)
    chain.switches, chain.textures = dict(view.switches), dict(view.textures)
    ctx.outlines[source] = shell
    ctx.outline_chains[source] = chain
    ctx.report.note("material: %s outlined by %s (%s), an effect shell" % (
        routing.part_of(source) or source, shell.name, master))
    return True


# --------------------------------------------------------------------------- material

def by_name(node_or_group):
    """{input name: identifier} of a group's interface."""
    tree = getattr(node_or_group, "node_tree", node_or_group)
    return {i.name: i.identifier for i in tree.interface.items_tree
            if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}


def chain_value(chain, socket_name, socket_type):
    """The merged chain's value for a socket of that name, or None. A colour or vector key
    is RGBA in the JSON: RGB into the socket (alpha 1 on a colour), A into `<name>_A`."""
    if socket_name in chain.switches and socket_type in ("BOOLEAN", "Bool"):
        return chain.switches[socket_name]
    if socket_name in chain.scalars:
        return chain.scalars[socket_name]
    if socket_name in chain.colors:
        colour = tuple(chain.colors[socket_name])
        return colour[:3] + (1.0,) if socket_type in ("RGBA", "Color") else colour[:3]
    if socket_name.endswith("_A") and socket_name[:-2] in chain.colors:
        return chain.colors[socket_name[:-2]][3]
    if socket_name in chain.switches:
        return chain.switches[socket_name]
    return None


def bangs_aov_node(material):
    """The template's AOV output that writes `BangsMask`, found by its AOV name."""
    tree = material.node_tree
    return next((n for n in tree.nodes if n.type == "OUTPUT_AOV"
                 and n.aov_name == values.AOV_BANGS_INPUT), None) if tree else None


BODY_MASK, VERTEX_ALPHA = "Body Mask", "Vertex Color Alpha"


def body_clip(ctx, material, chain):
    """A BLEND_Masked body whose OL JSON is not masked: the outline clips with the body's `MainTex`
    alpha and clip value. NGO's masked clip compares `Vertex Color Alpha` with `OpacityMaskClipValue`
    and nothing else reads that input, so the body's alpha goes in there (node `Body Mask`, on UV0)
    and `UseMaskedClip` turns on; the shader's output is not rewired, because the fire dissolve
    needs it. A copy shared by bodies that are not all masked, or by masked bodies on different
    textures, is left as it is, reported. Returns True when the clip is built."""
    if chain.overrides.get("BlendMode") == MASKED:
        return False                    # the OL's own mask applies
    sources = list(material.get(FOR_PROPERTY) or [])
    bodies = [ctx.json.get(source) for source in sources]
    masked = [b for b in bodies if b is not None and json_read.base_property(b, "BlendMode") == MASKED]
    if not masked:
        return False
    main_textures = {b.resolved.get("MainTex") for b in masked}
    if len(masked) != len(sources) or len(main_textures) != 1 or None in main_textures:
        ctx.report.warn("material", "%s: outlines %s, not all masked on one MainTex, so its outline is not clipped"
                                    % (material.name, ", ".join(routing.part_of(s) or s for s in sources)))
        return False
    tree = material.node_tree
    node = tree.nodes.get(NGO)
    uv = tree.nodes.get("UV0")
    if node is None or VERTEX_ALPHA not in node.inputs or uv is None:
        ctx.report.warn("material", "%s: no %s.%s or UV0 node, so the outline is not clipped by the body's mask"
                                    % (material.name, NGO, VERTEX_ALPHA))
        return False
    path = main_textures.pop()
    image = bpy.data.images.load(str(path), check_existing=True)
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    mask = tree.nodes.get(BODY_MASK) or tree.nodes.new("ShaderNodeTexImage")
    mask.name = mask.label = BODY_MASK
    mask.image = image
    mask.interpolation, mask.extension = "Linear", "REPEAT"
    main = tree.nodes.get(MAIN_TEX)
    if main is not None:
        mask.location = (main.location.x, main.location.y - 300)
    tree.links.new(uv.outputs["UV"], mask.inputs["Vector"])
    tree.links.new(mask.outputs["Alpha"], node.inputs[VERTEX_ALPHA])
    clip = json_read.base_property(masked[0], "OpacityMaskClipValue")
    put(node, "UseMaskedClip", True)
    if clip is not None:
        put(node, "OpacityMaskClipValue", clip)
    ctx.report.note("material: %s -- its body is BLEND_Masked, its OL is not: clipped by %s's alpha at %s"
                    % (material.name, Path(path).name, clip))
    return True


def bangs_mask(ctx, material):
    """The outline of the bangs writes `BangsMask` white like the bangs material itself
    (`values.bangs_aov`: the model's bangs part); every other outline keeps the template's black.
    Returns True when it wrote white, False for black, None when there is no AOV to write."""
    node = bangs_aov_node(material)
    if node is None or values.BANGS_AOV_INPUT not in node.inputs:
        # A shader file without the BangsMask AOV: nothing to write.
        return None
    kind = routing.bangs_part_kind(ctx.model_path)
    on = any(routing.part_kind(source) == kind for source in material.get(FOR_PROPERTY) or ())
    node.inputs[values.BANGS_AOV_INPUT].default_value = (values.BANGS_AOV_ON if on
                                                         else values.BANGS_AOV_OFF)
    return on


def fill_material(ctx, material, chain, source):
    """Fills `NGO`'s unlinked inputs from the chain, and the `MainTex`, `SLTex` and `SLUV` nodes."""
    tree = material.node_tree
    node = tree.nodes.get(NGO)
    if node is None:
        ctx.report.warn("material", "%s has no %s node" % (material.name, NGO))
        return
    for socket in node.inputs:
        if socket.is_linked or not hasattr(socket, "default_value") or socket.name in NG_KEEP:
            continue
        if socket.name in NG_FIXED:
            values.set_socket(socket, NG_FIXED[socket.name])
            continue
        value = chain_value(chain, socket.name, socket.type)
        if value is None and socket.type == "BOOLEAN":
            value = False               # an absent static switch is off
        elif value is None:
            value = interface_default(node, socket.identifier)
        if value is not None:
            values.set_socket(socket, value)
    blend = chain.overrides.get("BlendMode")
    put(node, "UseMaskedClip", blend == MASKED)
    clip = chain.overrides.get("OpacityMaskClipValue")
    if clip is not None:
        put(node, "OpacityMaskClipValue", clip)
    if blend == TRANSLUCENT:
        ctx.report.warn("material", "%s: %s is BLEND_Translucent; no translucent outline "
                                    "exists, so it is built opaque" % (material.name, chain.name))
    unbuilt = sorted(k for k in UNBUILT if chain.switches.get(k) or k in chain.scalars
                     and chain.scalars[k])
    if unbuilt:
        ctx.report.note("material: %s -- not built: %s" % (material.name, ", ".join(unbuilt)))

    image_node = tree.nodes.get(MAIN_TEX)
    if image_node is not None:
        image_node.image = main_texture(ctx, chain)
    tile = tree.nodes.get(SL_TEX)
    if tile is not None:
        tile.image = load(ctx, Path(ctx.export_root) / SHADOW_LORD_TILE, "sRGB")
    uv = tree.nodes.get(SL_UV)
    tiling = chain.colors.get("ShadowLord_ColorTiling")
    if uv is not None and tiling is not None:
        put(uv, "ShadowLord_ColorTiling", tuple(tiling)[:3])
        put(uv, "ShadowLord_ColorTiling_A", tiling[3])
    ghost_noise(ctx, material, chain)


def ghost_noise(ctx, material, chain):
    """The ghost outline's noise: the tiling onto the `GHUV` node by name, the chain's `Ghost_NoiseTex` into its image
    node (colour space by the texture lookup). No texture leaves the node empty, which reads black, so the ghost's
    noise term is 0."""
    tree = material.node_tree
    uv = tree.nodes.get(GHOST_UV)
    if uv is not None:
        for socket in uv.inputs:
            if socket.is_linked or not hasattr(socket, "default_value"):
                continue
            value = chain_value(chain, socket.name, socket.type)
            if value is not None:
                values.set_socket(socket, value)
    image_node = tree.nodes.get(GHOST_NOISE)
    written = chain.textures.get(GHOST_NOISE)
    if image_node is None or not written:
        return None
    path = json_read.resolve_texture(written, ctx.export_root, paths.to_path(ctx.model_path).parent
                                     if ctx.model_path else None)
    if path is None:
        ctx.report.warn("texture", "%s: the outline's %s %s is not in the export"
                                   % (chain.name, GHOST_NOISE, json_read.clean_texture_path(written)))
        return None
    image = textures.load_image(path, ctx.report)
    if image is not None:
        textures.apply_settings(image, path, ctx.report)
        image_node.image = image
    return image


def put(node, name, value):
    socket = node.inputs.get(name)
    if socket is not None and not socket.is_linked:
        values.set_socket(socket, value)


def interface_default(node, identifier):
    item = next((i for i in node.node_tree.interface.items_tree
                 if getattr(i, "identifier", None) == identifier), None)
    value = getattr(item, "default_value", None) if item is not None else None
    if value is None:
        return None
    return tuple(value) if hasattr(value, "__len__") else value


def load(ctx, path, colorspace):
    if path is None or not Path(path).is_file():
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    textures.set_colorspace(image, colorspace)
    return image


def main_texture(ctx, chain):
    """The chain's `MainTex`: its package path, else the same file anywhere under the
    model folder; black for the master's "no texture"; nothing when the chain names none."""
    if "MainTex" not in chain.textures:
        return None
    written = chain.textures["MainTex"]
    if written is None:
        return load(ctx, Path(ctx.export_root) / BLACK, "sRGB")
    cleaned = json_read.clean_texture_path(written)
    path = Path(ctx.export_root) / (cleaned + ".png")
    if not path.is_file():
        wanted = (cleaned.rsplit("/", 1)[-1] + ".png").lower()
        model = paths.to_path(ctx.model_path)
        folder = model.parent.parent if model is not None else None
        path = next((p for p in (folder.rglob("*.png") if folder else ())
                     if p.name.lower() == wanted), None)
    if path is None:
        ctx.report.warn("texture", "%s: the outline's MainTex %s is not in the export"
                                   % (chain.name, cleaned))
        return None
    return load(ctx, path, "sRGB")


# --------------------------------------------------------------------------- modifiers

def check_group(ctx, group):
    """True when `group` has the interface this module writes, else a report and False."""
    names = by_name(group)
    if LEGACY_INPUT in names:
        ctx.report.warn("modifier", "%s is the old 10-slot interface; the outline step was "
                                    "skipped -- update the shader .blend" % GN_GROUP)
        return False
    optional = len([n for n in GN_OPTIONAL_INPUTS if n in names])
    if len(names) - optional != GN_INPUTS or GN_FX not in names:
        ctx.report.warn("modifier", "%s has %d inputs (%s expected, with %s; %s may come on top); the outline "
                                    "step was skipped" % (GN_GROUP, len(names), GN_INPUTS, GN_FX,
                                                          " / ".join(GN_OPTIONAL_INPUTS)))
        return False
    return True


def view_size(scene):
    """The rendered size, whole pixels (`camera_view.pixels`)."""
    from ..core import camera_view
    width, height = camera_view.pixels(scene)
    return float(width), float(height)


def add_modifiers(ctx):
    """One `GN_Outlines` per outlined part object, last in its stack."""
    from ..importer import mesh_split
    built = []
    if not ctx.outlines:
        return built
    group = naming.find(bpy.data.node_groups, GN_GROUP)
    if group is None:
        ctx.report.warn("modifier", "the node group %s is not in the file" % GN_GROUP)
        return built
    if not check_group(ctx, group):
        return built
    for source, outline in ctx.outlines.items():
        obj = mesh_split.object_for(ctx, source)
        if obj is None:
            continue
        modifier = obj.modifiers.new(name=MODIFIER_NAME, type="NODES")
        modifier.node_group = group
        fill_modifier(ctx, modifier, source, ctx.outline_chains[source], ctx.materials[source],
                      outline)
        view_width_on(outline, ctx.shader_blend)
        shell_normal(ctx, modifier, outline)
        sync_time(obj, ctx.scene)
        # Off in the viewport once set up (Toggle Outlines turns it on).
        modifier.show_viewport = False
        # The bone weights dropped just before it: the shell would copy them for nothing.
        from . import drop_weights
        drop_weights.add(obj, modifier)
        # A Buff State that swaps this outline shows its live modifier right after it: added now, hidden.
        from ..states import buff_states
        buff_states.add_live_modifiers(obj)
        built.append(obj.name)
    if built:
        write_view(ctx.scene)
        ctx.report.note("modifier: %s on %d object(s): %s"
                        % (GN_GROUP, len(built), ", ".join(built)))
    return built


def fill_modifier(ctx, modifier, source, chain, material, outline):
    """Every input from the merged chain, by its looked-up identifier."""
    from ..core import modifiers
    ids = by_name(modifier.node_group)
    items = {i.name: i for i in modifier.node_group.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    modifiers.set_input(modifier, ids["Main Material"], material)
    modifiers.set_input(modifier, ids["Outline Material"], outline)
    width, height = view_size(ctx.scene)
    modifiers.set_input(modifier, ids["ViewSizeX"], width)
    modifiers.set_input(modifier, ids["ViewSizeY"], height)
    for name, value in GN_FIXED.items():
        if name in ids:
            modifiers.set_input(modifier, ids[name], value)
    for name, item in items.items():
        if name in GN_FIXED or name in GN_SKIP or name in GN_OPTIONAL_INPUTS:
            continue                    # an optional input stays at the group's default (the Buff State sets it)
        value = chain_value(chain, name, item.socket_type.replace("NodeSocket", ""))
        if value is None and item.socket_type == "NodeSocketBool":
            value = False               # an absent static switch is off
        elif value is None:
            default = getattr(item, "default_value", None)
            value = tuple(default) if hasattr(default, "__len__") else default
        if value is None:
            continue
        if item.socket_type == "NodeSocketBool":
            value = bool(value)
        elif item.socket_type == "NodeSocketInt":
            value = int(round(value))
        elif item.socket_type == "NodeSocketFloat":
            value = float(value)
        modifiers.set_input(modifier, ids[name], value)
    if chain.master == CHARACTER_LITE_MASTER and chain.switches.get(GN_GHOST) and GN_GHOST in ids:
        modifiers.set_input(modifier, ids[GN_GHOST], False)
        ctx.report.note("modifier: %s on %s -- the ghost sway is left off (%s; how it moves there is not known)"
                        % (modifier.name, modifier.id_data.name, CHARACTER_LITE_MASTER))
    # The shell follows the body's own WPO, so the outline's is on only where the body's is not.
    body = ctx.json.get(source)
    for name in WPO_SWITCHES:
        on = bool(chain.switches.get(name)) and not bool(body.switches.get(name) if body else False)
        modifiers.set_input(modifier, ids[name], on)
    for name in WPO_TEXTURES:
        written = chain.textures.get(name)
        if written:
            path = Path(ctx.export_root) / (json_read.clean_texture_path(written) + ".png")
            image = wpo_image(path)
            if image is not None:
                modifiers.set_input(modifier, ids[name], image)


def shell_normal(ctx, modifier, outline):
    """A ForDragon shell (`effects/masters/fordragon.py`): `UseVertexNormal` on for the models its row lists (the
    Calbrena wing, whose UV1 is a UV0 copy), off elsewhere (the snake's UV1 is the encoded normal)."""
    from ..core import modifiers
    from ..effects.masters import fordragon
    if not outline.get(fordragon.SHELL):
        return False
    ids = by_name(modifier.node_group)
    if VERTEX_NORMAL not in ids:
        ctx.report.warn("modifier", "%s on %s: %s has no %s (%s; the shell "
                                    "takes the UV1 normal)" % (modifier.name, modifier.id_data.name, GN_GROUP,
                                                               VERTEX_NORMAL, package.OLDER_SHADER))
        return False
    on = fordragon.vertex_normal(outline.get("ww_master"), ctx.model_path)
    modifiers.set_input(modifier, ids[VERTEX_NORMAL], on)
    return True


def wpo_image(path):
    """A WPO texture. It holds data, but the game samples it through an sRGB view, so it loads as sRGB to read the
    same values; Channel Packed; its own datablock, so a Non-Color load of the same file is left alone."""
    if not path.is_file():
        return None
    name = path.name + " (WPO)"
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.load(str(path), check_existing=False)
        image.name = name
    textures.set_colorspace(image, "sRGB")
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    return image


SHELL_MODIFIER = "Effect Shell"         # a Buff State's live effect shell (`controllers.effect_shell_items`): not the
                                        # part's outline, so outline-following code leaves it alone


def outline_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) == GN_GROUP and naming.strip_suffix(m.name) != SHELL_MODIFIER]


def shell_modifiers(obj):
    """The live effect shells on `obj` (`GN_Outlines` named `SHELL_MODIFIER`)."""
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) == GN_GROUP and naming.strip_suffix(m.name) == SHELL_MODIFIER]


# The outline's motions (ghost sway, machine and custom-direction waves, dissolve) read their seconds from the group's
# `Time` input, not from the scene's clock: a group that reads the clock is rebuilt on every frame change, moving or
# not. So the input follows the frame (a driver) only on an outline with a motion on; elsewhere it stays 0.
MOTION_SWITCHES = (GN_GHOST,) + WPO_SWITCHES
MOTION_AMOUNT = "UseShadowLordMaterialDynamic"
TIME_EXPRESSION = "frame * base / fps"      # seconds, as the scene clock gives them


def moving(modifier):
    """True when one of the outline's motions is on."""
    from ..core import modifiers
    ids = by_name(modifier.node_group)
    if any(name in ids and modifiers.get_input(modifier, ids[name]) for name in MOTION_SWITCHES):
        return True
    return MOTION_AMOUNT in ids and float(modifiers.get_input(modifier, ids[MOTION_AMOUNT]) or 0.0) > 0.0


def time_driver(obj, path):
    data = obj.animation_data
    return data.drivers.find(path) if data is not None else None


# Other groups whose seconds come from a `Time` input instead of the scene clock (a hidden modifier keeps its
# clock dependency, so its part would be rebuilt every frame): driven only while the modifier is shown.
CLOCK_GROUPS = ("GN_HologramV1",)


def follow_frame(obj, modifier, identifier, on, scene):
    """The modifier input `identifier` driven by the frame (seconds) when `on`, else not driven and 0. True when it
    is driven afterwards."""
    from ..core import modifiers
    path = modifiers.input_path(modifier, identifier)
    found = time_driver(obj, path)
    if on and found is None:
        driver = obj.driver_add(path).driver
        driver.type = "SCRIPTED"
        for name, prop in (("fps", "render.fps"), ("base", "render.fps_base")):
            var = driver.variables.new()
            var.name, var.type = name, "SINGLE_PROP"
            var.targets[0].id_type = "SCENE"
            var.targets[0].id = scene
            var.targets[0].data_path = prop
        driver.expression = TIME_EXPRESSION
    elif not on and found is not None:
        obj.driver_remove(path)
        modifiers.set_input(modifier, identifier, 0.0)
    return on


def sync_time(obj, scene=None):
    """Every outline on `obj` (its own and a state's effect shell): `Time` driven by the frame where a motion is on,
    not driven and 0 elsewhere; every `CLOCK_GROUPS` modifier: driven while shown. Run after anything that turns a
    motion on or off or shows or hides such a modifier. Returns the modifiers now driven."""
    scene = scene or bpy.context.scene
    driven = 0
    for modifier in outline_modifiers(obj) + shell_modifiers(obj):
        ids = by_name(modifier.node_group)
        if TIME_INPUT not in ids:
            continue                    # a shader file from before the outline took its seconds as an input
        driven += follow_frame(obj, modifier, ids[TIME_INPUT], moving(modifier), scene)
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None \
                or naming.strip_suffix(modifier.node_group.name) not in CLOCK_GROUPS:
            continue
        ids = by_name(modifier.node_group)
        if TIME_INPUT not in ids:
            continue                    # a compendium from before the group took its seconds as an input
        driven += follow_frame(obj, modifier, ids[TIME_INPUT], modifier.show_viewport or modifier.show_render, scene)
    return driven


# The outline's on-screen width is drawn by the shell material: `VIEW_GROUP` on its Displacement moves each shell
# vertex outward on the GPU, from the shell attributes `GN_Outlines` stores and the camera's half-angle tangents on
# the scene (`VIEW_PROPERTY`). So moving the camera does not evaluate the modifier stack again.
VIEW_GROUP = "NG_OutlineViewWidth"
VIEW_PROPERTY = "ww_outline_view"
VIEW_NODE = "Outline width in view"
MAX_DISPLACEMENT = 1.0                  # metres; EEVEE culls a moved vertex beyond this from its bounds


def write_view(scene):
    """The scene camera's half-angle tangents (horizontal, vertical) on the scene, for `VIEW_GROUP`. Written only
    when they changed. False without a camera."""
    import math
    from ..core import camera_view
    fov = camera_view.half_fov(scene)
    if fov is None:
        return False
    width, height = camera_view.pixels(scene)
    tan_h = math.tan(math.radians(fov))
    value = (tan_h, tan_h * height / max(width, 1), 0.0)
    old = scene.get(VIEW_PROPERTY)
    if old is None or len(old) != 3 or any(abs(a - b) > 1e-7 for a, b in zip(old, value)):
        scene[VIEW_PROPERTY] = value
        scene.update_tag()
    return True


def view_group(shader_blend=None):
    """The file's `VIEW_GROUP`, appended from the shader .blend when the file has none. None when neither has it."""
    group = naming.find(bpy.data.node_groups, VIEW_GROUP)
    if group is not None:
        return group
    from ..core import multi, prefs
    path = shader_blend or prefs.shader_blend()
    if path is None:
        return None
    return multi.append_groups(path, [VIEW_GROUP], category="outline").get(VIEW_GROUP)


def has_view_width(material):
    tree = material.node_tree if material is not None else None
    return tree is not None and any(node.type == "GROUP" and node.node_tree is not None
                                    and naming.strip_suffix(node.node_tree.name) == VIEW_GROUP for node in tree.nodes)


def view_width_on(material, shader_blend=None):
    """`VIEW_GROUP` on the Displacement of a material drawn on an outline shell (added to what is linked there), and
    the material set to move its vertices. True when it was added; False when it was there already, or when neither
    the file nor the shader .blend has the group (the old outline, which reads the camera itself)."""
    if material is None or material.node_tree is None or has_view_width(material):
        return False
    group = naming.find(bpy.data.node_groups, GN_GROUP)
    if group is None or any(node.bl_idname in ("GeometryNodeInputActiveCamera", "GeometryNodeCameraInfo")
                            for node in group.nodes):
        return False                    # the file's GN_Outlines still offsets the shell itself
    view = view_group(shader_blend)
    tree = material.node_tree
    output = tree.get_output_node("EEVEE") or tree.get_output_node("ALL")
    if view is None or output is None:
        return False
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = view
    node.name = node.label = VIEW_NODE
    node.location = (output.location.x - 220, output.location.y - 260)
    socket = output.inputs["Displacement"]
    if socket.is_linked:
        add = tree.nodes.new("ShaderNodeVectorMath")
        add.operation = "ADD"
        add.label = "Add outline width"
        add.location = (output.location.x - 60, output.location.y - 300)
        tree.links.new(socket.links[0].from_socket, add.inputs[0])
        tree.links.new(node.outputs[0], add.inputs[1])
        tree.links.new(add.outputs[0], socket)
    else:
        tree.links.new(node.outputs[0], socket)
    material.displacement_method = "DISPLACEMENT"
    material.max_vertex_displacement = max(material.max_vertex_displacement, MAX_DISPLACEMENT)
    return True


def shell_materials():
    """Every material drawn on an outline shell in the file: each `GN_Outlines` modifier's Outline Material, and the
    outline-swap copies a state puts there. A hologram state's copy is drawn on the body, not the shell: left out."""
    from ..core import modifiers
    from ..states import controllers, hologram_state
    found = []
    for obj in bpy.data.objects:
        for modifier in obj.modifiers:
            group = getattr(modifier, "node_group", None)
            if modifier.type != "NODES" or group is None or naming.strip_suffix(group.name) != GN_GROUP:
                continue
            ident = by_name(group).get("Outline Material")
            material = modifiers.get_input(modifier, ident) if ident else None
            if material is not None and material not in found:
                found.append(material)
    found += [m for m in bpy.data.materials if m.get(controllers.SWAP_COPY) and not m.get(hologram_state.HOLO_PROPERTY)
              and m not in found]
    return found


def refresh(scene):
    """ViewSizeX/Y on every `GN_Outlines` in the file, from the render size; the view constants (`HalfFOV`,
    `ViewSizeX`, `ViewSizeY`) of every outline-swap copy (a Buff State's), from the scene camera; the camera's
    half-angle tangents on the scene, and the on-screen width group on every shell material that lacks it."""
    from ..core import modifiers
    width, height = view_size(scene)
    done = 0
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        for modifier in outline_modifiers(obj) + shell_modifiers(obj):
            ids = by_name(modifier.node_group)
            if "ViewSizeX" not in ids:
                continue
            modifiers.set_input(modifier, ids["ViewSizeX"], width)
            modifiers.set_input(modifier, ids["ViewSizeY"], height)
            obj.update_tag()
            done += 1
        sync_time(obj, scene)
    refresh_swap_copies(scene)
    write_view(scene)
    for material in shell_materials():
        view_width_on(material)
    return done, (width, height)


def refresh_swap_copies(scene):
    """The view constants on the group nodes of every outline-swap copy that has all three. Returns the copies
    written."""
    from ..core import camera_view
    from ..states import controllers
    fov = camera_view.half_fov(scene)
    if fov is None:
        return []
    width, height = view_size(scene)
    done = []
    for material in bpy.data.materials:
        if not material.get(controllers.SWAP_COPY) or material.node_tree is None:
            continue
        for node in material.node_tree.nodes:
            if node.type == "GROUP" and all(node.inputs.get(n) is not None for n in controllers.VIEW_INPUTS):
                for name, value in zip(controllers.VIEW_INPUTS, (fov, width, height)):
                    controllers.put_input(node, name, float(value))
                done.append(material.name)
    return done


# ------------------------------------------------------------------------- Switch State

def follow_state(ctx, old_source, new_source, outline, armature):
    """A part that changes state takes the new state's own `_OL` when it has one: the copy's
    values and MainTex, and the part's `GN_Outlines`. Without one the outline stays as it was.
    Either way the copy then outlines `new_source`. Returns True when the new `_OL` was applied."""
    from ..importer import mesh_split
    for_list = [new_source if s == old_source else s
                for s in list(outline.get(FOR_PROPERTY) or [old_source])]
    outline[FOR_PROPERTY] = for_list
    bangs_mask(ctx, outline)
    if ctx.export_root is None:
        return False
    name, path, _how = pair(ctx, new_source, model_entries(ctx))
    if name is None or naming.strip_suffix(name) == EYE_OL or path is None or \
            not Path(path).is_file():
        ctx.report.note("state: %s has no _OL of its own; %s stays as it was"
                        % (new_source, outline.name))
        return False
    chain = resolve(name, path, ctx.export_root)
    if chain is None or not chain.accepted:
        return False
    if ctx.scene is None:
        ctx.scene = bpy.context.scene
    others = [s for s in for_list if s != new_source]
    if others:
        # The copy also outlines parts that are not moving: they keep it, and this part gets its own.
        outline[FOR_PROPERTY] = others
        bangs_mask(ctx, outline)
        outline = outline.copy()
        outline[FOR_PROPERTY] = [new_source]
        bangs_mask(ctx, outline)
        ctx.outlines[new_source] = outline
    fill_material(ctx, outline, chain, new_source)
    outline[SOURCE_PROPERTY] = name
    material = ctx.materials.get(new_source)
    obj = mesh_split.object_for(ctx, new_source)
    for modifier in outline_modifiers(obj) if obj is not None else ():
        fill_modifier(ctx, modifier, new_source, chain, material, outline)
        obj.update_tag()
    if obj is not None and armature is not None:
        # A Buff State that swaps this outline is shown: its set again, over the new look's values.
        from ..states import buff_states
        if buff_states.refollow(armature, obj):
            ctx.report.note("state: %s keeps the shown Buff State's outline over the new look" % obj.name)
    ctx.report.note("state: %s takes %s's outline (%s)" % (outline.name, new_source, name))
    return True
