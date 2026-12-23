"""The E rim a monster's material controller turns on, built on a Buff State copy of the part's material.

A controller with `bUseRim` makes the game add a rim to the monster's colour: the rim colour times its intensity, shaped
by `(1 - |V.N|) ^ range`, optionally modulated by a texture sample (`bUseTextureSample`) and by that sample's alpha
(`bUseAlphaToMask`). This module builds that on the copy the controller's state uses.

What is built (a frame `E Rim (controller)` in the state material):

* `E Rim` -- the compendium's `NG_ERim`, a member of the colour chain (`core/chain.py`) after the Fresnel rim and before
  the E-layer apply, so the rim is added to the finished colour. Its `Normal Raw` input is the core's `Normal Raw`
  output (the unnormalised normal the game's rim reads), and `UV3` the foot-mask UV (inert at the controller's values).
* With a texture sample, the compendium's `NG_ES_UV` (rotate about the centre, tile, offset, pan) drives the mask image;
  the image times the tint feeds `E` and `E Alpha`. The mask alpha is read at the untransformed UV (or the window
  position for the screen UV) and feeds `Mask Alpha` only when `bUseAlphaToMask` is on.

The values are the controller's Loop phase (a curve at 0 s), an absent field being the cache default.
`TextureSampleParam.Rotation` is degrees; `NG_ES_UV` takes turns, so the value is divided by 360 (the unit is assumed).

Which parts get it: a part whose material holds a monster core (`NG_Shader_Monster`, `NG_Shader_MonsterPBR`) **and**
whose chain reaches a supported monster master (`DECODED_MASTERS`). `M_CharMonster_SP` compiles the same E rim as
`M_CharMonster`, so its parts take the toon path unchanged. Anything else is reported by the caller.

Role characters: the part decides, not the model. A part whose material holds a character core (`NG_Shader_Character_V1`,
`NG_Shader_Character_V2`, `NG_Shader_Eye`) and whose chain reaches a supported character master (`ROLE_MASTERS`) gets the
same fragment, whatever kind of model it is on (a monster built from a character has such parts). The rim reads the
core's `Normal Raw` output (the eye core's plain `Normal`). A V2 body or hair part whose texture sample picks the second
UV set reads the constant (0, 1) there, because the game's V2 body shader interpolates no second UV set. An outline slot
gets a copy of the part's outline material (`add_outline`): the same rim values written on its outline group, the sample
linked into the group's E colour, and the group's outline effect switched on.

The Nightmare rim and a controller's rim are one E layer in the game: the controller writes the same rim values. A state
copy that shows a rim (or a black one, as a Custom copy) therefore has the core's Nightmare rim off,
`NightmareRimIntensity` 0 (`silence_nightmare`); the value it had is kept on the material. The Nightmare look itself
(`UseNightmare`) is left to Nightmare Mode, which writes every material a part can show.

Sources, checked before any copy is made so no group is left behind: the compendium holds `NG_ERim` with the mask
inputs and `NG_ES_UV` (`sources`), and the core has its normal output (`missing`). Both come from install scripts the
user runs in the shader files; the messages name them.

    stage 6  `missing`      -- from `controllers.finish`: the source check for one part
    stage 6  `add`          -- from `controllers.finish`: the fragment, after the custom values are written
    stage 6  `add_outline`  -- from `controllers.finish`: the same rim on a copy of a part's outline material
"""

from pathlib import Path

import bpy

from ...core import chain, json_read, multi, naming, package
from .. import colorspace, effect_compendium, second_rim, textures
from ...core import reroute

RIM_GROUP = "NG_ERim"
UV_GROUP = "NG_ES_UV"
FRAME = "E Rim (controller)"
NORMAL_RAW = "Normal Raw"
CORES = ("NG_Shader_Monster", "NG_Shader_MonsterPBR")
EYE_CORE, V2_CORE = "NG_Shader_Eye", "NG_Shader_Character_V2"
ROLE_CORES = ("NG_Shader_Character_V1", V2_CORE, EYE_CORE)
ROLE_MASTERS = ("M_Char_Com", "M_Char_Com_Special", "M_CharV2_Com", "M_Char_Eye")
OUTLINE_MASTERS = ("M_CharacterOutline", "M_CharacterOutline_Lite")
# The output of each character core the rim's normal comes from (the eye core has no `Normal Raw`: its `Normal` is the
# vertex normal).
NORMAL_SOURCE = {EYE_CORE: "Normal"}
OUTLINE_GROUP, OUTLINE_NODE = "NG_Outline", "NGO"
OUTLINE_FX = "UseOutlineFX"
OUTLINE_RIM_INPUTS = ("E_Rim_UseRim", "E_Rim_RimColor", "E_Rim_Intensity", "E_Rim_RimRange", "E_Rim_Channel",
                      "E_Rim_Channel_A", "E_Rim_UseTex")
OUTLINE_SAMPLE_INPUTS = ("E_Tex_Color", "E_Tex_Color_A", "E_Outline_EmissionColor")
DECODED_MASTERS = ("M_CharMonster", "M_CharMonsterDarkTide", "M_CharMonster_SP", "M_TitanMonster_Com")
MASK_INPUTS = ("E_Tex_UseMask", "E_Tex_MaskRange", "Mask Alpha")
UV_INPUTS = ("UV", "UV1", "UVSwitch", "bScreenUV", "Rotation", "UVParam", "UVParam A", "Offset", "Time", "DynOffset",
             "bClamp", "ClampTime", "PreAdd", "PostAdd")
# The controller's UV choice -> the mesh's UV layer (the layers are 0-based, the controller's names 1-based).
UV_MAPS = {None: "UV0", "UV1": "UV0", "UV2": "UV1", "UV3": "UV2", "UV4": "UV3", "ScreenUV": "UV0"}
FOOT_UV = "UV3"
WHITE = "Client/Content/Aki/Render/Common/T_DefaultColorWhite_D"
# Both axes clamp / mirror -> the image extension; anything else repeats (the game's wrap default).
ADDRESS = {("TA_Clamp", "TA_Clamp"): "EXTEND", ("TA_Mirror", "TA_Mirror"): "MIRROR"}
# The older enum spells the channels `NewEnumerator0-3` (R, G, B, A in the enum's order).
ENUMERATOR_CHANNELS = {"NewEnumerator0": "R", "NewEnumerator1": "G", "NewEnumerator2": "B", "NewEnumerator3": "A"}
HOLOGRAM = "USE Hologram"
NIGHTMARE_INTENSITY = "NightmareRimIntensity"
NIGHTMARE_SAVED = "ww_erim_nightmare_intensity"     # on the state copy: the intensity it had before the rim switched it off
TOON_CORE = "NG_Shader_Monster"
# What to do when a file lacks what the rim needs, by which file it is.
UPDATE_HINTS = {"compendium": package.OLDER_COMPENDIUM, "v2": package.OLDER_SHADER, "role_v2": package.OLDER_SHADER}
# Defaults when the controller omits a field: the cache's, which the game's material also starts from.
RIM_DEFAULTS = {"RimRange": 0.5, "RimIntensity": 1.0}
CHANNEL_DEFAULT = ((-1.0, 0.0, 0.0), 0.0)
TINT_DEFAULT = (1.0, 1.0, 1.0, 1.0)
SCALE_DEFAULT = (1.0, 1.0, 0.0, 0.0)
SPEED_DEFAULT = (0.0, 0.0, 0.0, 0.0)
NO_LOOP = "no Loop value"
SCENE_TIME = "GeometryNodeInputSceneTime"
UV_NODE, MAP_NODE, IMAGE_NODE = "ShaderNodeGroup", "ShaderNodeUVMap", "ShaderNodeTexImage"
OUTLINE_PREFIX = "OL "


# ------------------------------------------------------------------------------------------------ reading

def core_of(material, cores=CORES):
    """The group node of a core (by default a monster core; `ROLE_CORES` for a character's) in the material, or None."""
    if material is None or material.node_tree is None:
        return None
    return next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) in cores), None)


def rim_core(material):
    """The monster or character core the rim is built on, or None."""
    return core_of(material) or core_of(material, ROLE_CORES)


def is_role_core(core):
    return core is not None and naming.strip_suffix(core.node_tree.name) in ROLE_CORES


def normal_output(core):
    """The name of the core output the rim reads as its normal."""
    return NORMAL_SOURCE.get(naming.strip_suffix(core.node_tree.name), NORMAL_RAW)


def part_why(material_json, material):
    """None when the part gets the rim, else why not. The part's own material decides, not the model's kind: a monster
    core needs a supported monster master, a character core a supported character master."""
    masters = [naming.strip_suffix(Path(p).stem) for p in getattr(material_json, "parents", ())]
    if core_of(material) is not None:
        if not any(m in DECODED_MASTERS for m in masters):
            return "not a supported monster material (master chain: %s)" % (", ".join(masters) or "none")
        return None
    if core_of(material, ROLE_CORES) is None:
        return "not a supported monster or character material (no monster or character core in it)"
    if not any(m in ROLE_MASTERS for m in masters):
        return "not a supported character material (master chain: %s)" % (", ".join(masters) or "none")
    return None


def outline_why(chain):
    """None when an outline copy of this resolved chain can take the rim, else why not (the character outline masters;
    a monster's outline is not built)."""
    master = getattr(chain, "master", None)
    if master not in OUTLINE_MASTERS:
        return "not a supported character outline (master: %s)" % (master or "none")
    return None


def is_hologram(properties):
    """The controller drives the hologram: a custom float `USE Hologram` whose Loop value is at least 0.5."""
    from ...states import controller_states
    from .. import hologram_controller
    found = hologram_controller.customs(properties).get(HOLOGRAM)
    if not found or found[0] != "CustomFloatParameters":
        return False
    value = controller_states.loop_value(found[1])
    return isinstance(value, float) and value >= 0.5


def loop(field, default):
    """(value, why): a field's Loop value, the default when the field has none, and the reason when the default
    stands in for a value that exists but cannot be read (a curve with no keys)."""
    from ...states import controllers
    value, why = controllers.phase_value({"Group": field}, controllers.PHASE)
    if value is None:
        return default, (None if why == NO_LOOP else why)
    return value, None


def is_black(properties, constants_only=False):
    """The Loop rim shows nothing: the colour's rgb all 0 or the intensity 0 (curves read at 0 s). With
    `constants_only` only a Loop constant counts, a field with a Loop curve is taken as visible. An absent colour is
    black (its default)."""
    rim = (properties or {}).get("RimParam") or {}
    colour, intensity = rim.get("RimColor"), rim.get("RimIntensity")

    def curved(field):
        return bool(((field or {}).get("LoopCurve") or {}).get("bUseCurve"))

    if constants_only and (curved(colour) or curved(intensity)):
        if not curved(colour) and max(loop(colour, (0.0, 0.0, 0.0, 1.0))[0][:3]) == 0.0:
            return True
        if not curved(intensity) and loop(intensity, 1.0)[0] == 0.0:
            return True
        return False
    return max(loop(colour, (0.0, 0.0, 0.0, 1.0))[0][:3]) == 0.0 or loop(intensity, 1.0)[0] == 0.0


def suffix(value):
    """`UV4` from `ECharacterControllerUVSwitch::UV4`; None when absent."""
    return str(value).rsplit("::", 1)[-1] if value else None


def values(properties):
    """(rim, uv, sample, skipped) -- what the controller says, at its Loop phase.

    `rim`: {`NG_ERim` input: value}; `uv`: {`NG_ES_UV` input: value} or None without a texture sample; `sample`:
    {uv_map, screen, texture, default, tint, mask} or None; `skipped`: ["<field> (<why>)"] for fields whose value could
    not be read or has no socket.
    """
    from ...states import controller_states
    rim_p = (properties or {}).get("RimParam") or {}
    sample_p = (properties or {}).get("TextureSampleParam") or {}
    skipped = []

    def get(group, key, default):
        value, why = loop(group.get(key), default)
        if why:
            skipped.append("%s (%s)" % (key, why))
        return value

    colour = get(rim_p, "RimColor", (0.0, 0.0, 0.0, 1.0))
    channel_raw = rim_p.get("RimChannel")
    channel, channel_a = CHANNEL_DEFAULT
    if channel_raw is not None:
        letter = ENUMERATOR_CHANNELS.get(suffix(channel_raw), suffix(channel_raw))
        if letter in controller_states.CHANNELS:
            channel, channel_a = controller_states.CHANNELS[letter]
        else:
            skipped.append("RimChannel (%s is not a channel the addon knows)" % suffix(channel_raw))
    sampled = bool(properties.get("bUseTextureSample"))
    rim = {"E_Rim_UseRim": 1.0, "E_Rim_RimColor": (colour[0], colour[1], colour[2], 1.0),
           "E_Rim_Intensity": get(rim_p, "RimIntensity", RIM_DEFAULTS["RimIntensity"]),
           "E_Rim_RimRange": get(rim_p, "RimRange", RIM_DEFAULTS["RimRange"]),
           "E_Rim_UseTex": 1.0 if rim_p.get("bRimUseTex") else 0.0,
           "E_Rim_Channel": tuple(channel), "E_Rim_Channel_A": float(channel_a),
           "E_Tex_UseMask": 1.0 if sampled and sample_p.get("bUseAlphaToMask") else 0.0,
           "E_Tex_MaskRange": get(sample_p, "TextureMaskRange", 1.0)}
    if not sampled:
        return rim, None, None, skipped
    selection = suffix(sample_p.get("UvSelection"))
    if selection not in UV_MAPS:
        skipped.append("UvSelection (%s is not a choice the addon knows)" % selection)
        selection = None
    scale = get(sample_p, "TextureScaleAndOffset", SCALE_DEFAULT)
    speed = get(sample_p, "TextureSpeed", SPEED_DEFAULT)
    degrees = get(sample_p, "Rotation", 0.0)
    tint = get(sample_p, "TextureColorTint", TINT_DEFAULT)
    written = (sample_p.get("MaskTexture") or {}).get("ObjectPath")
    uv = {"UVSwitch": 0.0, "bScreenUV": 1.0 if selection == "ScreenUV" else 0.0, "Rotation": degrees / 360.0,
          "UVParam": (scale[0], scale[1], speed[0]), "UVParam A": speed[1], "Offset": (scale[2], scale[3], 0.0),
          "DynOffset": 0.0, "bClamp": 0.0, "ClampTime": 0.0, "PreAdd": (0.0, 0.0, 0.0), "PostAdd": (0.0, 0.0, 0.0)}
    sample = {"uv_map": UV_MAPS[selection], "screen": selection == "ScreenUV", "texture": written or WHITE,
              "default": not written, "tint": tuple(tint), "mask": bool(sample_p.get("bUseAlphaToMask")),
              "selection": selection}
    return rim, uv, sample, skipped


# ------------------------------------------------------------------------------------------------ the sources

def _inputs(group):
    return {i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"}


def _outputs(group):
    return {i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "OUTPUT"}


def _forget(before):
    """Remove the groups an append brought that nothing uses, so no stale tagged copy stays."""
    for _ in range(4):
        gone = [g for g in bpy.data.node_groups if g.name not in before and g.users == 0]
        if not gone:
            return
        for group in gone:
            bpy.data.node_groups.remove(group)


def sources(ctx):
    """({group name: node group}, None) or (None, (why, script key)); checked once per import and kept on `ctx`."""
    cached = getattr(ctx, "e_rim_sources", None)
    if cached is not None:
        return cached
    found = _sources(ctx)
    ctx.e_rim_sources = found
    return found


def release(ctx):
    """Drop the groups `sources` appended when no rim fragment ended up using them (every part was refused), so a
    refused import leaves nothing behind."""
    before = getattr(ctx, "e_rim_before", None)
    if before is not None:
        _forget(before)


def _sources(ctx):
    path = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if path is None:
        return None, ("%s was not found" % effect_compendium.COMPENDIUM, "compendium")
    before = {g.name for g in bpy.data.node_groups}
    ctx.e_rim_before = before
    groups = multi.append_groups(path, (RIM_GROUP, UV_GROUP), ctx.report)
    absent = [name for name in (RIM_GROUP, UV_GROUP) if groups.get(name) is None]
    if absent:
        _forget(before)
        return None, ("the compendium holds no %s" % ", ".join(absent), "compendium")
    lacking = [name for name in MASK_INPUTS if name not in _inputs(groups[RIM_GROUP])]
    if lacking:
        _forget(before)
        return None, ("the compendium's %s has no %s input (an older version)" % (RIM_GROUP, ", ".join(lacking)),
                      "compendium")
    uv_missing = [name for name in UV_INPUTS if name not in _inputs(groups[UV_GROUP])]
    if uv_missing or "UV" not in _outputs(groups[UV_GROUP]):
        _forget(before)
        return None, ("the compendium's %s lacks %s" % (UV_GROUP, ", ".join(uv_missing) or "its UV output"),
                      "compendium")
    return groups, None


def missing(ctx, material):
    """None when the rim can be built on `material`, else (why, script key): the compendium's groups, then the core's
    normal output (`Normal Raw`; the eye core's `Normal`)."""
    groups, why = sources(ctx)
    if groups is None:
        return why
    core = rim_core(material)
    output = normal_output(core) if core is not None else NORMAL_RAW
    if core is None or output not in core.outputs:
        return ("%s has no %s output" % (naming.strip_suffix(core.node_tree.name) if core else "the part's core",
                                         output), "role_v2" if is_role_core(core) else "v2")
    return None


def outline_node(material):
    """The `NGO` node of an outline material when it is a `NG_Outline` group node, else None."""
    node = material.node_tree.nodes.get(OUTLINE_NODE) if material is not None and material.node_tree else None
    if node is None or node.type != "GROUP" or node.node_tree is None \
            or naming.strip_suffix(node.node_tree.name) != OUTLINE_GROUP:
        return None
    return node


def outline_missing(material):
    """None when the outline copy's group can take the rim, else why not."""
    node = outline_node(material)
    if node is None:
        return "the outline material has no %s node of %s" % (OUTLINE_NODE, OUTLINE_GROUP)
    lacking = [name for name in OUTLINE_RIM_INPUTS + OUTLINE_SAMPLE_INPUTS + (OUTLINE_FX,) if name not in node.inputs]
    if lacking:
        return "the outline material lacks %s" % ", ".join(lacking)
    return None


# ------------------------------------------------------------------------------------------------ the fragment

def extension_of(path):
    """(image extension, note or None) from the texture JSON's address mode on both axes."""
    entry = colorspace.texture_entry(json_read.load(Path(path).with_suffix(".json"))) if path is not None else None
    props = (entry or {}).get("Properties") or {}
    address = (props.get("AddressX", "TA_Wrap"), props.get("AddressY", "TA_Wrap"))
    note = None
    if address[0] != address[1] and "TA_Clamp" in address:
        note = "%s clamps one axis only (%s / %s); repeated" % (Path(path).stem, address[0], address[1])
    return ADDRESS.get(address, "REPEAT"), note


def put_all(node, written):
    for name, value in written.items():
        second_rim.put(node, name, value)


def add(material, properties, obj, groups, export_root, model_dir):
    """The rim fragment on `material` (a state copy), written from the controller's Loop values and put into the colour
    chain. Returns (the `E Rim` node, notes) with notes [(level, code, message)]; (None, [refusal]) -- and nothing
    created -- when the core has no `Normal Raw` or the chain cannot take the node."""
    core = rim_core(material)
    output = normal_output(core) if core is not None else NORMAL_RAW
    refusal = None
    if core is None or output not in core.outputs:
        refusal = "%s has no %s output (%s)" % (
            naming.strip_suffix(core.node_tree.name) if core else "the part's core", output, package.OLDER_SHADER)
    elif chain.links_out(core) is None or not chain.links_out(core).is_linked:
        refusal = "the core's colour output is not linked, so the rim has no place in the chain"
    if refusal:
        return None, [("warn", "controller_rim_refused", refusal)]
    rim, uv, sample, skipped = values(properties)
    tree = material.node_tree
    notes, made = [], []

    def new(idname, name, **settings):
        node = tree.nodes.new(idname)
        node.name = node.label = name
        for key, value in settings.items():
            setattr(node, key, value)
        made.append(node)
        return node

    try:
        frame = new("NodeFrame", FRAME)
        frame.location = (core.location[0] + 1200.0, core.location[1] - 900.0)
        e_rim = new("ShaderNodeGroup", "E Rim")
        e_rim.node_tree = groups[RIM_GROUP]
        put_all(e_rim, rim)
        foot = new(MAP_NODE, "E UV3", uv_map=FOOT_UV, from_instancer=False)
        tree.links.new(foot.outputs["UV"], e_rim.inputs["UV3"])
        tree.links.new(core.outputs[output], e_rim.inputs[NORMAL_RAW])
        if sample is not None:
            sample_nodes(tree, new, (e_rim.inputs["E"], e_rim.inputs["E Alpha"], e_rim.inputs["Mask Alpha"]), groups, uv,
                         sample, export_root, model_dir, notes, uv_const=constant_uv(core, sample))
        for node in made:
            if node is not frame:
                node.parent = frame
        layout(made, frame)
        if not chain.insert(material, core, e_rim):
            raise RuntimeError("the chain would not take %s" % e_rim.name)
    except Exception as error:      # noqa: BLE001  (nothing is left behind: the caller reports the refusal)
        for node in reversed(made):
            if node.name in tree.nodes:
                tree.nodes.remove(node)
        return None, [("warn", "controller_rim_refused", "the rim fragment could not be built: %s" % error)]
    problem = silence_nightmare(material)
    if problem is not None:
        notes.append(problem)
    if skipped:
        notes.append(("note", "controller_rim_skipped", "fields not applied: %s" % ", ".join(skipped)))
    if sample is not None and not constant_uv(core, sample):
        missing_layer(obj, sample, notes)
    return e_rim, notes


def add_outline(material, properties, obj, groups, export_root, model_dir):
    """The rim on `material`, a copy of a part's outline material: the controller's rim values written on its outline
    group node (`NGO`), the outline effect switched on there (the template feeds it from a vertex attribute; the state
    writes the value), the texture sample linked into the group's E colour, and, with an alpha mask, the rim colour and
    the outline's own emission colour multiplied by the mask (the group has no mask input). Returns (the `NGO` node,
    notes); (None, [refusal]) -- and nothing changed -- when the group lacks an input the rim needs."""
    problem = outline_missing(material)
    if problem:
        return None, [("note", "controller_rim_part", problem)]
    node = outline_node(material)
    rim, uv, sample, skipped = values(properties)
    tree = material.node_tree
    notes, made = [], []

    def new(idname, name, **settings):
        made_node = tree.nodes.new(idname)
        made_node.name = made_node.label = name
        for key, value in settings.items():
            setattr(made_node, key, value)
        made.append(made_node)
        return made_node

    def fold(mask):
        power = new("ShaderNodeMath", OUTLINE_PREFIX + "Mask Pow", operation="POWER", use_clamp=False)
        tree.links.new(mask.outputs["Alpha"], power.inputs[0])
        power.inputs[1].default_value = rim["E_Tex_MaskRange"]
        scaled = [power]
        for name, socket, base in (("Rim Color", "E_Rim_RimColor", rim["E_Rim_RimColor"]),
                                   ("Emission Color", "E_Outline_EmissionColor", node.inputs["E_Outline_EmissionColor"].default_value)):
            row = new("ShaderNodeVectorMath", OUTLINE_PREFIX + name, operation="SCALE")
            row.inputs[0].default_value = tuple(base)[:3]
            tree.links.new(power.outputs["Value"], row.inputs["Scale"])
            tree.links.new(row.outputs["Vector"], node.inputs[socket])
            scaled.append(row)
        return scaled

    try:
        put_all(node, rim)
        if sample is not None:
            frame = new("NodeFrame", FRAME)
            frame.location = (node.location[0] - 1800.0, node.location[1] - 1200.0)
            sample_nodes(tree, new, (node.inputs["E_Tex_Color"], node.inputs["E_Tex_Color_A"], None), groups, uv, sample,
                         export_root, model_dir, notes, prefix=OUTLINE_PREFIX, mask_pow=fold if sample["mask"] else None)
            for member in made:
                if member is not frame:
                    member.parent = frame
            layout(made, frame)
    except Exception as error:      # noqa: BLE001  (the caller removes the copy and reports the refusal)
        for member in reversed(made):
            if member.name in tree.nodes:
                tree.nodes.remove(member)
        return None, [("warn", "controller_rim_refused", "the outline's rim could not be built: %s" % error)]
    reroute.unlink(tree, node.inputs[OUTLINE_FX])
    node.inputs[OUTLINE_FX].default_value = True
    if skipped:
        notes.append(("note", "controller_rim_skipped", "fields not applied: %s" % ", ".join(skipped)))
    if sample is not None:
        missing_layer(obj, sample, notes)
    return node, notes


def missing_layer(obj, sample, notes):
    """A note when the part's mesh lacks the UV layer the sample reads."""
    if obj is not None:
        layers = {layer.name for layer in getattr(obj.data, "uv_layers", ())}
        if sample["uv_map"] not in layers:
            notes.append(("warn", "uv_layer_missing", "%s has no UV layer %s, so the rim texture reads one texel"
                          % (obj.name, sample["uv_map"])))


def constant_uv(core, sample):
    """The sample reads the constant (0, 1) instead of a mesh UV layer: a V2 body or hair part (not the face) whose
    sample picks the second UV set, which that shader does not interpolate."""
    if core is None or naming.strip_suffix(core.node_tree.name) != V2_CORE or sample.get("selection") != "UV2":
        return False
    face = core.inputs.get("IsFace")
    return face is not None and not face.is_linked and not face.default_value


def silence_nightmare(material):
    """Switch the core's Nightmare rim off on a state copy: `NightmareRimIntensity` 0 (its gate is intensity times
    `UseNightmare`, so the Nightmare rim term is exactly 0 and nothing else of the Nightmare look changes). The value it had is
    kept in `NIGHTMARE_SAVED`. The PBR core has no Nightmare rim. None, or a note when the input is linked or missing."""
    core = core_of(material)
    if core is None or naming.strip_suffix(core.node_tree.name) != TOON_CORE:
        return None
    socket = core.inputs.get(NIGHTMARE_INTENSITY)
    if socket is None or socket.is_linked:
        return ("note", "controller_rim_nightmare", "the core's %s is linked / missing; the Nightmare rim is not switched off"
                % NIGHTMARE_INTENSITY)
    if NIGHTMARE_SAVED not in material:
        material[NIGHTMARE_SAVED] = float(socket.default_value)
    socket.default_value = 0.0
    return None


def sample_nodes(tree, new, sinks, groups, uv, sample, export_root, model_dir, notes, uv_const=False, prefix="",
                 mask_pow=None):
    """The texture-sample rows; returns the nodes made, in order.

    `sinks`: the input sockets the tinted colour, the tinted alpha and (with an alpha mask) the mask alpha are linked
    into; the mask socket is None for a target that folds the mask in itself (the outline copy, which passes `mask_pow`,
    a function given the mask node that returns more nodes). `uv_const`: the constant (0, 1) replaces the mesh UV
    layer. `prefix`: the rows' name prefix (`"OL "` on an outline copy)."""
    colour_to, alpha_to, mask_to = sinks
    nodes = []
    if uv_const:
        select = new("ShaderNodeCombineXYZ", prefix + "E UV Const")
        select.inputs["X"].default_value = 0.0
        select.inputs["Y"].default_value = 1.0
        select.inputs["Z"].default_value = 0.0
        coords = select.outputs["Vector"]
    else:
        select = new(MAP_NODE, prefix + "E UV Sel", uv_map=sample["uv_map"], from_instancer=False)
        coords = select.outputs["UV"]
    clock = next((n for n in tree.nodes if n.bl_idname == SCENE_TIME), None)
    if clock is None:
        clock = new(SCENE_TIME, prefix + "E Time")
    shift = new(UV_NODE, prefix + "E UV")
    shift.node_tree = groups[UV_GROUP]
    put_all(shift, uv)
    tree.links.new(coords, shift.inputs["UV"])
    tree.links.new(clock.outputs["Seconds"], shift.inputs["Time"])
    image, extension = load_mask(sample, export_root, model_dir, notes)
    picture = new(IMAGE_NODE, prefix + "E_Tex", interpolation="Linear", projection="FLAT", extension=extension)
    picture.image = image
    tree.links.new(shift.outputs["UV"], picture.inputs["Vector"])
    tint = new("ShaderNodeVectorMath", prefix + "E Tint", operation="MULTIPLY")
    tint.inputs[1].default_value = sample["tint"][:3]
    tree.links.new(picture.outputs["Color"], tint.inputs[0])
    tree.links.new(tint.outputs["Vector"], colour_to)
    alpha = new("ShaderNodeMath", prefix + "E Alpha Tint", operation="MULTIPLY", use_clamp=False)
    alpha.inputs[1].default_value = sample["tint"][3]
    tree.links.new(picture.outputs["Alpha"], alpha.inputs[0])
    tree.links.new(alpha.outputs["Value"], alpha_to)
    nodes += [select, shift, picture, tint, alpha]
    if sample["mask"]:
        mask = new(IMAGE_NODE, prefix + "E_Tex Mask", interpolation="Linear", projection="FLAT", extension=extension)
        mask.image = image
        if sample["screen"]:
            coord = new("ShaderNodeTexCoord", prefix + "E Mask Coord", from_instancer=False)
            tree.links.new(coord.outputs["Window"], mask.inputs["Vector"])
            nodes.append(coord)
        else:
            tree.links.new(coords, mask.inputs["Vector"])
        if mask_to is not None:
            tree.links.new(mask.outputs["Alpha"], mask_to)
        nodes.append(mask)
        if mask_pow is not None:
            nodes += mask_pow(mask)
    return nodes


def load_mask(sample, export_root, model_dir, notes):
    """(image, extension) of the sample's texture; the white default when the export lacks it (reported)."""
    path = json_read.resolve_texture(sample["texture"], export_root, model_dir)
    if path is None and not sample["default"]:
        notes.append(("warn", "controller_rim_texture", "%s is not in the export; the white default is used"
                      % json_read.clean_texture_path(sample["texture"]).rsplit("/", 1)[-1]))
        path = json_read.resolve_texture(WHITE, export_root, model_dir)
    image = textures.load_image(path) if path is not None else None
    if image is None:
        return textures.white_default(), "REPEAT"
    textures.apply_settings(image, path)
    extension, note = extension_of(path)
    if note:
        notes.append(("note", "mask_one_axis_clamp", note))
    return image, extension


def layout(nodes, frame):
    """Left to right in dependency order, inside the frame (positions only)."""
    column = {"E UV3": 0, "E UV Sel": 0, "E UV Const": 0, "E Time": 0, "E Mask Coord": 0, "E UV": 1, "E_Tex": 2,
              "E_Tex Mask": 2, "E Tint": 3, "E Alpha Tint": 3, "Mask Pow": 3, "E Rim": 4, "Rim Color": 4,
              "Emission Color": 4}
    rows = {}
    for node in nodes:
        if node is frame:
            continue
        col = column.get(node.name.removeprefix(OUTLINE_PREFIX), 2)
        row = rows.get(col, 0)
        rows[col] = row + 1
        node.location = (col * 260.0, -row * 300.0)
