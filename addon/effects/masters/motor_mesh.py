"""`M_Motor_Com` on placed meshes: the bikes and props an animation notify places (Lynae's motorcycles, Hiyuki's ice cat
and ice stone, as `DA_Fx_Mesh_*` DataAssets on a socket).

The copy of `WW_Shader_Motor` is filled by `shading/motor.py`, the same fill a vehicle's own slot and a wrap get: values
from the chain over the master's defaults, the switches, the images with the master-default rule, culling. On the
placed mesh, once its materials are on: `LightVectors` first (the group reads the light from it), shadows cast.
"""

from ...core import modifiers
from ...shading import motor
from .. import row_engine

MASTER = motor.MASTER
RULE = "motor"


def handles(master):
    return master == MASTER or row_engine.has_rule(master, RULE)


def fill(ctx, material, info, obj):
    """The copy from the chain. Returns (written, missed)."""
    from .. import effect_sources
    return motor.fill(ctx, material, info.json, obj, effect_sources.root_of(ctx))


def apply(ctx, mesh, step, where):
    """`LightVectors` first and shadows on, for a placed mesh drawing this master. Returns the modifier or None."""
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    if not any(i is not None and i.name in names and handles(i.master) for i in ctx.placer.materials.values()):
        return None
    mesh.visible_shadow = True
    light = modifiers.add_modifier(ctx, mesh, "LightVectors", modifiers.LIGHT_VECTORS)
    if light is not None:
        modifiers.fill_light_vectors(ctx, light)
        mesh.modifiers.move(len(mesh.modifiers) - 1, 0)
    return light
