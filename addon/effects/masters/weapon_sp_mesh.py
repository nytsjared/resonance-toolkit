"""`M_Weapon_SP` on placed meshes: the weapon-prop gem meshes an animation notify places (`DA_Fx_Mesh_*` DataAssets on
a WeaponProp socket).

The copy of `WW_Weapon_SP` is filled by `shading/weapon_sp.py`, the same fill a weapon or prop model's own slot gets:
values from the chain over the master's defaults, the switches, the images with the master-default rule, the blend
mode and culling. On the placed mesh, once its materials are on: UV0-UV3, `LightVectors` first, shadows cast.
"""

from ...core import modifiers
from ...shading import weapon_sp
from .. import row_engine

MASTER = weapon_sp.MASTER
RULE = "weapon_sp"


def handles(master):
    return master == MASTER or row_engine.has_rule(master, RULE)


def fill(ctx, material, info, obj):
    """The copy from the chain. Returns (written, missed)."""
    from .. import effect_sources
    return weapon_sp.fill(ctx, material, info.json, obj, effect_sources.root_of(ctx))


def apply(ctx, mesh, step, where):
    """UV0-UV3, `LightVectors` first and shadows on, for a placed mesh drawing this master. Returns the modifier or
    None."""
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    if not any(i is not None and i.name in names and handles(i.master) for i in ctx.placer.materials.values()):
        return None
    weapon_sp.prepare_object(ctx, mesh, where)
    light = modifiers.add_modifier(ctx, mesh, "LightVectors", modifiers.LIGHT_VECTORS)
    if light is not None:
        modifiers.fill_light_vectors(ctx, light)
        mesh.modifiers.move(len(mesh.modifiers) - 1, 0)
    return light
