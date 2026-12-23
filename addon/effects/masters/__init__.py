"""One module per effect material master: what is special about filling and placing it.

The placer, the material fill (`effects/effect_materials.py`) and the row engine (`effects/row_engine.py`) call the
masters through the hook lists below, in the order listed, so a master takes part in a step by being named in its
list. The lists hold module names and are imported when a hook runs: masters import the placer, the material fill and
the row engine at load time, so importing them all here would be circular.

Each module in a list provides the function the hook calls, with that hook's arguments, and decides for itself
whether the material in hand is one of its own (most check `handles(master)` first and return early).

Adding a master:
1. a module here, with its `master_map.json` row;
2. its name in every list below whose step it changes;
3. the steps that are not lists yet, because their callers pass different arguments: `effect_materials.fill`
   (`translate`, `uv_switch`, `after_fill`, `after_images`), `row_engine.after_fill` (the order matters there, see
   its docstring), `effect_materials.material_for` (particle values before the copy is chosen, notes after the
   copy), `effect_materials.assign_materials`, `placer.plan_steps` (sprite refusals), `placer.build_step` (facing,
   curve groups, scale baking), `sprites.material` and `sprites.build`.
"""

import importlib

# placer.plan_steps -- may this mesh renderer be placed? `refuse(ctx, plan, mis)` either marks the plan for the
# placeholder or sets `placed` False; each runs only while the plan is still placed.
REFUSE_MESH = ("distortion_mp", "vertex_anim", "subuv", "ray_s", "flash_diamond", "m_effect", "vat_tools",
               "mesh_select")

# effect_materials.fill -- masters that fill their own template: the first whose `handles(master)` is true returns
# `fill(ctx, material, info, obj)`.
OWN_FILL = ("distortion_mp", "flash_diamond", "pbr_effect", "cloud_card", "tiaodai", "weapon_sp_mesh", "motor_mesh")

# effect_materials.material_for -- masters whose fill already wrote the particle values (they reach the mesh as
# curve-group attributes): the copy is returned right after the fill.
OWN_PARTICLES = ("flash_diamond", "pbr_effect", "volume_cloud")

# effect_materials.material_for and particle_spawn.material -- `after_copy(ctx, material, info, where)` on a new copy.
AFTER_COPY = ("vertex_anim", "subuv", "vat_tools", "simple_cm", "vafog", "airwall", "fordragon")

# placer.build_step -- `apply(ctx, mesh, step, where)` on each placed mesh once its materials and curve group are on.
APPLY_BUILT = ("flash_diamond", "pbr_effect", "vat_tools", "foliage_vat", "vafog", "weapon_sp_mesh", "motor_mesh")

# placer.build_step -- `apply(ctx, mesh, step, where)` last on every placed mesh: modifiers that must end the stack.
APPLY_LAST = ("sky_effect", "m_effect", "batch_mp", "volume_cloud")

# row_engine.unhonoured_switches -- `honoured(master)`: switches a master maps onto other inputs, so a switch the
# group lacks is not reported as lost.
HONOURED = ("advanced_cm", "depth_fade", "sky_effect", "simple_cm", "batch_mp", "foliage_vat", "vafog", "airwall", "volume_cloud",
            "fordragon")

# base_ref.wants_curves -- besides Base_Ref's own rows: masters whose renderers read a curve group's attributes.
CURVE_GROUPS = ("vertex_anim", "flash_diamond", "pbr_effect", "m_effect", "m_distortion", "vat_tools")

# refraction_mp.distortion_material -- `after_twin(ctx, material, where)` on a new distortion copy.
AFTER_TWIN = ("vat_tools",)


def modules(names):
    """The master modules a hook list names, in order."""
    return [importlib.import_module("." + name, __name__) for name in names]


def first_handling(names, master):
    """The first master module of a list that handles `master`, else None."""
    return next((m for m in modules(names) if m.handles(master)), None)


def any_handles(names, master):
    return first_handling(names, master) is not None
