"""The mech's own effects (thruster flames, sword glow and charge, body lights) as entries of the State list's Buffs.

A mech is imported part by part, so its blueprint's effect list belongs to no single part. It is recorded once, on the
leader armature the State list and the effect placer read (`record`). The materials a buff changes are built by each
part's own import, from the buffs that reach that part (`states_for`), and listed on the leader (`collect`).

An effect on the sword hangs on the sword that is shown: another sword takes the placed effects over (`carry_over`).
"""

from pathlib import Path

from . import mech_rig, mech_slots

COMPONENT = "ww_component"          # on the shown props' meshes: the blueprint component the effects name
SWORD = "OtherCase1"
CUSTOM_PARTS = "CustomParts"


def blueprint(mech_row):
    return str((mech_row or {}).get("blueprint") or "")


def cues_path(export_root, mech_row):
    """The mech's effect list in the export, or None (an export made without the mech's effects)."""
    from ..core import export_layout
    package = blueprint(mech_row)
    return export_layout.cues_beside(export_root, Path(export_root) / (package + export_layout.ATTACHMENTS_SUFFIX)) \
        if export_root and package else None


def cues(export_root, mech_row):
    from ..core import json_read
    path = cues_path(export_root, mech_row)
    data = json_read.load(path) if path is not None else None
    return data if isinstance(data, dict) else None


def component_of(attach):
    return str((attach or {}).get("component") or "")


def names_parts(export_root, controller):
    """The controller names the slots it acts on, so it also reaches a prop that has them (the thrusters')."""
    from ..effects import effect_sources
    for entry in effect_sources.load_package(export_root, controller) or []:
        properties = entry.get("Properties") if isinstance(entry, dict) else None
        if isinstance(properties, dict):
            return bool((properties.get("Filter") or {}).get(CUSTOM_PARTS))
    return False


def states_for(data, component, body, reaches=lambda controller: False):
    """[{buff, name, controllers}] of the buffs that change this part's materials: on a body part the ones played on
    the body, on a prop the ones played on its component and the body's that name its slots (`reaches`)."""
    from ..effects import effect_sources
    on = {}
    for cue in (data or {}).get("cues") or []:
        group = effect_sources.norm(cue.get("group") or "")
        if group:
            on.setdefault(group, set()).add(str(cue.get("component")))
    found = []
    for state in effect_sources.buff_states(data):
        kept = [c for c in state["controllers"]
                if component in on.get(c, ()) or (on.get(c, set()) & set(effect_sources.BODY_COMPONENTS)
                                                  and (body or reaches(c)))]
        if kept:
            found.append(dict(state, controllers=kept))
    return found


def prepare_part(ctx, export_root, mech_row, mesh_package):
    """Before a part's import: the buffs whose materials it builds, and the component it is."""
    data = cues(export_root, mech_row)
    if data is None:
        return
    attach = mech_slots.attach_of(export_root, mesh_package)
    component = component_of(attach)
    ctx.blueprint_component = (blueprint(mech_row), component)
    ctx.buff_states = states_for(data, component, not attach.get("bone"),
                                 lambda controller: names_parts(export_root, controller))


def tag(top, members, attach):
    """Mark a prop's meshes with their blueprint component, by which the placer finds what an effect hangs on."""
    if (attach or {}).get("bone"):
        for obj in members:
            if obj.type == "MESH":
                obj[COMPONENT] = component_of(attach)


def record(leader, export_root, mech_row):
    """Put the mech's effect list on its leader. True when the export has one."""
    from ..effects import effect_sources, placer
    path = cues_path(export_root, mech_row)
    if leader is None or path is None:
        return False
    name = effect_sources.leaf(effect_sources.norm(blueprint(mech_row)))
    leader[effect_sources.CUES_FILE_PROPERTY] = str(path)
    leader[effect_sources.PLACER_ROOT_PROPERTY] = str(export_root)
    leader[effect_sources.BLUEPRINT_PROPERTY] = name
    from types import SimpleNamespace
    from ..core import multi
    suffix = placer.suffix_of(SimpleNamespace(character=multi.character_of(leader)))
    leader[effect_sources.CUE_HOME_PROPERTY] = name + placer.CUES_SUFFIX + suffix
    collect(leader, export_root, mech_row)
    return True


def collect(leader, export_root, mech_row):
    """List on the leader the buffs any of its parts has materials for; the one shown stays shown."""
    from types import SimpleNamespace
    from ..core.report import Report
    from ..effects import effect_sources
    from ..states import buff_states
    shown = buff_states.current(leader)
    data = cues(export_root, mech_row)
    if data is not None and buff_states.register_list(SimpleNamespace(armature=leader, report=Report()),
                                                      effect_sources.buff_states(data)):
        leader[buff_states.STATE_PROPERTY] = shown


def carry_over(leader, objects):
    """The effects on the prop these `objects` replace move to them: same component, same bone."""
    import bpy
    from ..effects import placer
    new = {o.get(COMPONENT): o.parent for o in objects
           if o.type == "MESH" and o.get(COMPONENT) and o.parent is not None and o.parent.type == "ARMATURE"}
    old = {o.parent: o.get(COMPONENT) for a in mech_rig.armatures(leader) for o in a.children
           if o.type == "MESH" and o.get(COMPONENT) in new and o.parent is not new[o.get(COMPONENT)]}
    moved = 0
    for obj in list(bpy.data.objects):
        carrier = new.get(old.get(obj.parent)) if obj.parent is not None else None
        if carrier is None or not obj.get(placer.CUE_PROPERTY):
            continue
        if obj.parent_type == "BONE" and obj.parent_bone not in carrier.data.bones:
            continue
        kept = obj.matrix_parent_inverse.copy()
        obj.parent = carrier
        obj.matrix_parent_inverse = kept
        moved += 1
    return moved


def shown_buffs(leader):
    from ..states import state_list
    return state_list.active_buffs(leader) if leader is not None else []


def around(leader, change):
    """Run `change()` with the mech's buffs taken off, then put them back on, so a part it brings in gets them too."""
    from ..states import state_list
    keys = shown_buffs(leader)
    if not keys:
        return change()
    state_list.buffs_off(leader, keys, [])
    try:
        return change()
    finally:
        state_list.buffs_on(leader, keys, [])
