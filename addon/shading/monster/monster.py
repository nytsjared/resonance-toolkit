"""A monster body's CustomizedDir WPO (`GN_MonsterCustomDirWPO`).

On every monster part whose body JSON turns `Use_CustomizedDirWPO` on (ChongLou's `Body2`,
`Body3`, `Hand1`, `Hand2`; WanELao's `BodyDown`), one `GN_MonsterCustomDirWPO` on the part's
own object, after the Armature and before `GN_Outlines`, so the outline shell is built from the
moved mesh. `DirTex` is the JSON's `CutomizedDirWPO_Tex` (the game's spelling), Non-Color,
Channel Packed; the `WaveAnim_*` inputs by name from the body chain. A part that turns
`Use_MachineWaveWPO` on alone needs nothing here (`GN_MachineWaveWPO` is a field helper, not a
modifier) and is noted.

The group is in the shader `.blend` on a fake user, not on `Sphere`, so it is appended when a
monster needs it.
"""

import bpy

from ...core import json_read, modifiers, multi, naming
from ...importer import mesh_split
from .. import routing, textures, values

CD_GROUP = "GN_MonsterCustomDirWPO"
CD_SWITCH = "Use_CustomizedDirWPO"
MW_SWITCH = "Use_MachineWaveWPO"
CD_TEX = "CutomizedDirWPO_Tex"
DIR_TEX = "DirTex"
# Not JSON values: the mesh's attribute names, UE centimetres, and the switch the JSON's
# material switch already decided.
CD_FIXED = {"UV0 Attr": "UV0", "UV2 Attr": "UV2", "UnitScale": 0.01,
            "UseCustomizedDirWPO": True}


class _Socket:
    """Enough of a socket for `values.value_for`, which reads only `.type`."""

    TYPES = {"NodeSocketBool": "BOOLEAN", "NodeSocketFloat": "VALUE", "NodeSocketInt": "INT",
             "NodeSocketVector": "VECTOR", "NodeSocketColor": "RGBA"}

    def __init__(self, item):
        self.type = self.TYPES.get(item.socket_type, "")


def wants(material_json):
    return routing.is_monster(material_json) and bool(material_json.switches.get(CD_SWITCH))


def find_group(ctx):
    found = naming.find(bpy.data.node_groups, CD_GROUP)
    if found is not None:
        return found
    appended = multi.append_groups(ctx.shader_blend, [CD_GROUP], ctx.report, "modifier")
    return appended.get(CD_GROUP)


def dir_image(ctx, material_json, where):
    path = material_json.resolved.get(CD_TEX)
    if path is None:
        written = material_json.textures.get(CD_TEX)
        path = (json_read.resolve_texture(written, ctx.export_root, material_json.model_dir,
                                              material_json.home_dirs)
                if written else None)
    if path is None or not path.is_file():
        ctx.report.warn("modifier", "%s: no file for %s, so the WPO reads no direction"
                                    % (where, CD_TEX))
        return None
    image = textures.load_image(path, ctx.report)
    if image is not None:
        textures.set_colorspace(image, textures.NON_COLOR)
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def master_value(master, item):
    """The monster master's default for an input the chain leaves unset (as for Second/Rim),
    or MISSING. The group's own defaults are ChongLou Body3's, not the master's."""
    if not master:
        return values.MISSING
    if item.socket_type == "NodeSocketFloat" and item.name in master["scalars"]:
        return master["scalars"][item.name]
    if item.socket_type in ("NodeSocketVector", "NodeSocketColor") \
            and item.name in master["colors"]:
        return master["colors"][item.name]
    return values.MISSING


def fill(ctx, modifier, material_json, where, fixed=None):
    """Inputs by name from the chain, else the master's default; `fixed` (default `CD_FIXED`)
    are not JSON values. Shared with the PBR monsters' `GN_MachineWaveBodyWPO`."""
    fixed = CD_FIXED if fixed is None else fixed
    missed = []
    master = json_read.master_defaults(material_json)
    for item in modifier.node_group.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" \
                or item.socket_type == "NodeSocketGeometry":
            continue
        if item.name == DIR_TEX:
            image = dir_image(ctx, material_json, where)
            if image is not None:
                modifiers.set_input(modifier, item.identifier, image)
        elif item.name in fixed:
            modifiers.set_input(modifier, item.identifier, fixed[item.name])
        else:
            value = values.value_for(_Socket(item), material_json, item.name)
            if value is values.MISSING:
                value = master_value(master, item)
            if value is values.MISSING:
                missed.append(item.name)
                continue
            if item.socket_type == "NodeSocketVector":
                value = tuple(value)[:3]
            modifiers.set_input(modifier, item.identifier, value)
    if missed:
        ctx.report.warn("modifier", "%s kept %d default(s): %s"
                                    % (where, len(missed), ", ".join(missed)))


def add_modifiers(ctx):
    """One `GN_MonsterCustomDirWPO` per CustomizedDir part, on its object. Called by
    `modifiers.add_modifiers` before the outlines."""
    wanted = [name for name in ctx.materials if wants(ctx.json.get(name))]
    alone = sorted(routing.part_of(name) or name for name in ctx.materials
                   if routing.is_monster(ctx.json.get(name))
                   and not routing.is_monster_pbr(ctx.json.get(name))     # monster_pbr builds it
                   and ctx.json[name].switches.get(MW_SWITCH)
                   and not ctx.json[name].switches.get(CD_SWITCH))
    if alone:
        ctx.report.note("modifier: %s turn %s on alone -- nothing to build (the body has no "
                        "MachineWave modifier); their outlines stay with the body"
                        % (", ".join(alone), MW_SWITCH))
    if not wanted:
        return []
    group = find_group(ctx)
    if group is None:
        ctx.report.warn("modifier", "%s is not in %s, so %d part(s) do not move: %s"
                                    % (CD_GROUP, ctx.shader_blend.name, len(wanted),
                                       ", ".join(wanted)))
        return []
    made = []
    for name in wanted:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        modifier = obj.modifiers.new(name=CD_GROUP, type="NODES")
        modifier.node_group = group
        fill(ctx, modifier, ctx.json[name], "%s/%s" % (obj.name, CD_GROUP))
        made.append(modifier)
    ctx.report.note("modifier: %s on %s" % (CD_GROUP, ", ".join(m.id_data.name for m in made)))
    return made
