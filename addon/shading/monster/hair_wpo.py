"""Hair that sways: the `GN_MonsterHairWPO` modifier on every part whose chain draws the game's hair WPO, and the
`M_Char_WPOHair` material.

Two masters carry it:

* `M_Char_WPOHair` (Lorelei's `Hair2`, Jue's hair): its own unlit material, a copy of the compendium's
  `WW_MonsterHairWPO` (`NG_MonsterHairUnlit`, `NG_HairStrandUV`), routed by `routing.is_wpo_hair`. No outline, and
  never Zanni's fire hair although Lorelei's chain turns `UseFireHair` on: the strand cut is this group's own.
* `M_CharMonster` parts whose chain turns `UseHairWPO` on (Shangheng's hair, the Lady of the Sea's ribbon): the
  monster material stays and only the modifier is added, `UseFireHair` off. With `UseWPOUV3` the material's albedo
  comes from `NoiseTex` at `UV2` (`albedo`); the alpha still comes from `MainTex` at `UV0`.

The modifier sits on the part's own object after the Armature (and the position-free `GN_LightVectors`), before
`GN_Outlines`. Its values are the chain's over its master's defaults, as the JSON writes them, in centimetres: the
group itself converts to metres (`UnitScale`) and mirrors Y. A texture the chain names nothing for takes its master's
default, as in the game -- the white `TilingMap` among them, where an empty input would read 0 (the short set).

    stage 5  `prepare`        -- append the template when a chain needs it
    stage 5  `albedo`         -- from `materials.assign` (and a state switch): the `UseWPOUV3` albedo
    stage 7  `add_modifiers`  -- from `modifiers.add_modifiers`, before the outlines
"""

import bpy

from ...core import json_read, modifiers, multi, naming
from .. import effect_compendium, fire_hair, fur, routing, textures, values
from .monster import _Socket
from ...core import reroute

GROUP = "GN_MonsterHairWPO"
MODIFIER_PREFIX = GROUP + "_"
USE_HAIR_WPO = "UseHairWPO"
USE_FIRE_HAIR = routing.USE_FIRE_HAIR
USE_WPO_UV3 = "UseWPOUV3"
USE_TILING_VERTEX_R = "UseTilingVertexR"
# Static switches: the chain's own, off when it does not name them.
SWITCHES = (USE_FIRE_HAIR, USE_WPO_UV3, USE_TILING_VERTEX_R)
# Image inputs, by JSON key, and the switch that makes each one read (None: always read).
IMAGES = {"NoiseTex": None, "DissolveTex": USE_FIRE_HAIR, "TilingMap": USE_TILING_VERTEX_R}
ATTRIBUTES = {"UV0 Attr": "uv", "UV2 Attr": "uv", "UV3 Attr": "uv", "VCol Attr": "color"}
# Invented by the group (centimetres to metres), carried by no JSON. A note, not a warning.
EXPECTED_MISSES = ("UnitScale",)
# The group's panel of inputs that only `UseFireHair` reads: a monster master has none of them, so with the switch
# off their misses are a note.
FIRE_HAIR_PANEL = "FIRE HAIR"

# The `UseWPOUV3` albedo: the chain's `NoiseTex` at UV2 into the monster core's colour input, upstream of the group.
ALBEDO_KEY = "NoiseTex"
ALBEDO_NODE = "NoiseTex Albedo"
ALBEDO_UV_NODE = "NoiseTex Albedo UV"
ALBEDO_UV = "UV2"
MONSTER_CORE = "NG_Shader_Monster"
MAIN_COLOR = "Main Color (_D)"
# On the albedo node: (node name, output identifier) that fed the colour input before, put back when it goes.
REPLACED = "ww_replaces"


# ------------------------------------------------------------------------------ which parts

def is_monster_hair(material_json):
    """A toon monster chain that turns `UseHairWPO` on."""
    return (routing.is_monster(material_json) and not routing.is_monster_pbr(material_json)
            and bool(material_json.switches.get(USE_HAIR_WPO)))


def wants(material_json):
    return routing.is_wpo_hair(material_json) or is_monster_hair(material_json)


def wants_albedo(material_json):
    return material_json is not None and is_monster_hair(material_json) \
        and bool(material_json.switches.get(USE_WPO_UV3))


# ------------------------------------------------------------------------------ the template

def prepare(ctx):
    """Append `WW_MonsterHairWPO` from the compendium, once, before the material stage copies it."""
    ctx.wpo_hair_template = None
    if not any(routing.is_wpo_hair(m) for m in ctx.json.values()):
        return None
    from .. import heart
    ctx.wpo_hair_template = heart.append_material(
        ctx, routing.WPO_HAIR, "effect", "the M_Char_WPOHair parts keep their imported materials")
    return ctx.wpo_hair_template


# ------------------------------------------------------------------------------ images

def chain_image(ctx, material_json, key, where):
    """The image the chain names for `key`, else its master's default, loaded with the texture rules (sRGB or not by
    its own JSON, Channel Packed). None when neither names one (silent) or the export lacks the file (reported)."""
    path = (getattr(material_json, "resolved", None) or {}).get(key)
    written = material_json.textures.get(key)
    if path is None and not written:
        written = ((json_read.master_defaults(material_json) or {}).get("textures") or {}).get(key)
    if path is None and written:
        path = json_read.resolve_texture(written, ctx.export_root, getattr(material_json, "model_dir", None),
                                         getattr(material_json, "home_dirs", ()))
    if path is None or not path.is_file():
        if written:
            ctx.report.warn("texture", "%s: no file for %s (%s), so it stays empty"
                                       % (where, key, routing.clean_stem(written)))
        return None
    loaded = {textures.key(bpy.path.abspath(image.filepath)) for image in bpy.data.images if image.filepath}
    existing = textures.key(path) in loaded
    image = textures.load_image(path, ctx.report)
    if image is not None and not existing:
        textures.apply_settings(image, path, ctx.report)
    return image


# ------------------------------------------------------------------------------ the modifier

def fill(ctx, name, modifier, obj):
    """Images, the attribute names checked, the static switches, then name matches over the master's defaults."""
    material_json = ctx.json[name]
    view = json_read.with_master_defaults(material_json)
    where = "%s/%s" % (obj.name, modifier.name)
    missed, idle = [], []
    fire = bool(material_json.switches.get(USE_FIRE_HAIR))
    for item in fur.input_items(modifier.node_group):
        key = item.identifier
        if item.socket_type == "NodeSocketGeometry":
            continue
        if item.name in IMAGES:
            switch = IMAGES[item.name]
            image = chain_image(ctx, material_json, item.name, where)
            if image is not None:
                modifiers.set_input(modifier, key, image)
            elif switch is None or material_json.switches.get(switch):
                ctx.report.warn("modifier", "%s: no %s image to give it" % (where, item.name))
        elif item.name in ATTRIBUTES:
            attribute = modifiers.get_input(modifier, key)
            layers = obj.data.uv_layers if ATTRIBUTES[item.name] == "uv" else obj.data.color_attributes
            if attribute not in layers:
                ctx.report.warn("modifier", "%s.%s names %s, which %s does not have"
                                            % (where, item.name, attribute, obj.name))
        elif item.name in SWITCHES:
            modifiers.set_input(modifier, key, bool(material_json.switches.get(item.name)))
        else:
            value = values.value_for(_Socket(item), view, item.name)
            if value is values.MISSING:
                panel = getattr(getattr(item, "parent", None), "name", "")
                (idle if panel == FIRE_HAIR_PANEL and not fire else missed).append(item.name)
                continue
            if item.socket_type == "NodeSocketBool":
                written = bool(value)
            elif item.socket_type == "NodeSocketVector":
                written = tuple(float(v) for v in tuple(value)[:3])
            else:
                written = float(value)
            modifiers.set_input(modifier, key, written)
            got = modifiers.get_input(modifier, key)
            if not fire_hair.close(got, written):
                ctx.report.warn("modifier", "%s.%s would not take %s and holds %s" % (where, item.name, written, got))
    if idle:
        ctx.report.note("modifier: %s -- %s off, so %s keep the group's defaults" % (where, USE_FIRE_HAIR,
                                                                                    ", ".join(idle)))
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("modifier", "%s kept %d default(s): %s" % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("modifier: %s -- no JSON carries %s, as expected" % (where, ", ".join(expected)))


def find_group(ctx):
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        return None
    return multi.append_groups(compendium, [GROUP], ctx.report, "modifier").get(GROUP)


def add_modifiers(ctx):
    """One `GN_MonsterHairWPO_<part>` on each hair WPO part's own object. Called by `modifiers.add_modifiers` after
    the fire-hair modifiers, before `GN_Outlines`."""
    wanted = [name for name in ctx.materials if wants(ctx.json.get(name))]
    if not wanted:
        return []
    group = find_group(ctx)
    if group is None:
        ctx.report.warn("modifier", "%s is not in %s, so %d part(s) do not sway: %s"
                                    % (GROUP, effect_compendium.COMPENDIUM, len(wanted), ", ".join(wanted)))
        return []
    from ...importer import mesh_split
    made = []
    for name in wanted:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        modifier = obj.modifiers.new(name=MODIFIER_PREFIX + (routing.part_of(name) or name), type="NODES")
        modifier.node_group = group
        fill(ctx, name, modifier, obj)
        made.append(modifier)
    if made:
        ctx.report.note("modifier: %s on %s" % (GROUP, ", ".join(m.id_data.name for m in made)))
    return made


def wpo_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) == GROUP]


# ------------------------------------------------------------------------------ the UseWPOUV3 albedo

def albedo(ctx, name, material, template):
    """On a `UseWPOUV3` monster hair copy, `NG_Shader_Monster ▸ Main Color (_D)` from the chain's `NoiseTex` at UV2
    (node `NoiseTex Albedo`); `Main Color Alpha` keeps `MainTex` at UV0. On any other monster copy that has the node
    (a state that no longer turns it on), `MainTex` goes back and the node goes. True when the relink is in place."""
    if template != routing.MONSTER or material is None or material.node_tree is None:
        return False
    tree = material.node_tree
    core = values.group_node(material, MONSTER_CORE)
    socket = core.inputs.get(MAIN_COLOR) if core is not None else None
    node = tree.nodes.get(ALBEDO_NODE)
    material_json = ctx.json.get(name)
    if not wants_albedo(material_json):
        if node is not None:
            was_node, was_output = tuple(node.get(REPLACED) or (routing.MAIN_TEX, "Color"))
            source = tree.nodes.get(was_node)
            output = next((o for o in source.outputs if o.identifier == was_output), None) if source else None
            if socket is not None and output is not None:
                tree.links.new(output, socket)
            uv = tree.nodes.get(ALBEDO_UV_NODE)
            for old in (node, uv):
                if old is not None:
                    tree.nodes.remove(old)
        return False
    where = "%s/%s" % (material.name, ALBEDO_NODE)
    if socket is None:
        ctx.report.warn("material", "%s has no %s ▸ %s, so its albedo stays MainTex" % (material.name, MONSTER_CORE,
                                                                                         MAIN_COLOR))
        return False
    image = chain_image(ctx, material_json, ALBEDO_KEY, where)
    if image is None:
        ctx.report.warn("material", "%s: no %s image, so the albedo stays MainTex" % (where, ALBEDO_KEY))
        return False
    obj = next((o for o in bpy.data.objects if o.type == "MESH"
                and any(slot.material == material for slot in o.material_slots)), None)
    if obj is not None and ALBEDO_UV not in obj.data.uv_layers:
        ctx.report.warn("material", "%s reads %s, which %s does not have" % (where, ALBEDO_UV, obj.name))
    if node is None:
        main = tree.nodes.get(routing.MAIN_TEX)
        x, y = (main.location.x, main.location.y - 320) if main is not None else (socket.node.location.x - 600, 0)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.name = node.label = ALBEDO_NODE
        node.interpolation = "Linear"
        node.extension = "REPEAT"
        node.location = (x, y)
        uv = tree.nodes.get(ALBEDO_UV_NODE) or tree.nodes.new("ShaderNodeUVMap")
        uv.name = uv.label = ALBEDO_UV_NODE
        uv.uv_map = ALBEDO_UV
        uv.location = (x - 220, y)
        tree.links.new(uv.outputs["UV"], node.inputs["Vector"])
        if socket.is_linked:
            node[REPLACED] = [reroute.source_node(socket).name, reroute.source(socket).identifier]
    node.image = image
    tree.links.new(node.outputs["Color"], socket)
    return True
