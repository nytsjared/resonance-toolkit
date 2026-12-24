"""Per-group controls for Bake Physics: each of the model's physics groups switched on or off and scaled.

The list lives on the imported armature (`ww_physics_groups`), one row per node of the blueprint (or per
estimated group, `physics_source`), filled when Bake Physics opens and kept between bakes. Every value starts at the
game's: on, and every factor at 1, so a bake without changes is the game's tuning. An estimate's loose parts start
switched off. The factors multiply the game's values rather than replace them, so a group's curves along its chains
keep their shape:

* Strength multiplies the node's weight (its `Alpha`, or the clip's weight curve), up to full weight;
* Stiffness and Damping multiply the node's settings before its curves scale them along the chain;
* Wind multiplies the node's own wind scale.
"""

import re

import bpy
from bpy.props import BoolProperty, CollectionProperty, FloatProperty, IntProperty, StringProperty

LIST = "ww_physics_groups"
ACTIVE = "ww_physics_group_index"
FACTORS = ("strength", "stiffness", "damping", "wind")


class WW_PhysicsGroup(bpy.types.PropertyGroup):
    """One physics group of the character: its node, a readable name, and the bake's switches for it."""

    node: StringProperty(name="Node", description="The group's node in the game's physics blueprint")
    estimated: BoolProperty(name="Estimated", default=False,
                            description="Typical values, not the game's settings for this model")
    starts: BoolProperty(name="Starts On", default=True, description="Whether the group is simulated when unchanged")
    use: BoolProperty(name="Simulate", default=True, description="Bake this group; off, its chains keep the "
                                                                  "animated pose")
    strength: FloatProperty(name="Strength", default=1.0, min=0.0, soft_max=2.0,
                            description="Multiplies the game's weight for this group (its Alpha, or the clip's weight "
                                        "curve), up to full weight")
    stiffness: FloatProperty(name="Stiffness", default=1.0, min=0.0, soft_max=4.0,
                             description="Multiplies how strongly the chains pull back to the animated pose")
    damping: FloatProperty(name="Damping", default=1.0, min=0.0, soft_max=4.0,
                           description="Multiplies how quickly the chains lose their swing")
    wind: FloatProperty(name="Wind", default=1.0, min=0.0, soft_max=4.0,
                        description="Multiplies how much the wind moves this group")
    alpha: FloatProperty(name="Game Weight", description="The node's own Alpha")
    curve: StringProperty(name="Weight Curve", description="The clip curve the node reads its weight from")


CLASSES = (WW_PhysicsGroup,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.ww_physics_groups = CollectionProperty(type=WW_PhysicsGroup)
    bpy.types.Object.ww_physics_group_index = IntProperty(name="Physics Group", default=0)


def unregister():
    del bpy.types.Object.ww_physics_group_index
    del bpy.types.Object.ww_physics_groups
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


def label(group):
    """A readable name: the estimate's own title, else the root bones' families without `Bone_` (`Hair`, `Piao_L_yiLing`) and how many roots."""
    if group.get("title"):
        return "%s (%d)" % (group["title"], len(group["roots"]))
    families = []
    for root in group["roots"]:
        match = re.match(r"\D+", root)
        name = (match.group(0) if match else root).rstrip("_")
        name = name[len("Bone_"):] if name.startswith("Bone_") else name
        if name not in families:
            families.append(name)
    return "%s (%d)" % (", ".join(families) or group["node"], len(group["roots"]))


def sync(armature, groups):
    """The armature's list matched to `groups`: rows kept by node, new ones added at the game's values (an estimate's
    loose parts switched off), rows of nodes no longer there removed."""
    rows = getattr(armature, LIST)
    wanted = [g["node"] for g in groups]
    for index in reversed(range(len(rows))):
        if rows[index].node not in wanted:
            rows.remove(index)
    have = {row.node for row in rows}
    names = {}
    for group in groups:
        name = label(group)
        names[name] = names.get(name, 0) + 1
        if names[name] > 1:
            name = "%s %d" % (name, names[name])
        if group["node"] not in have:
            row = rows.add()
            row.node, row.use = group["node"], group.get("use", True)
            row.starts, row.estimated = row.use, bool(group.get("title"))
        row = next(r for r in rows if r.node == group["node"])
        row.name, row.alpha, row.curve = name, group["alpha"], group["alpha_curve"] or ""
    order = {node: i for i, node in enumerate(wanted)}
    for target in range(len(rows)):
        current = next(i for i in range(target, len(rows)) if order[rows[i].node] == target)
        if current != target:
            rows.move(current, target)
    setattr(armature, ACTIVE, min(getattr(armature, ACTIVE), max(len(rows) - 1, 0)))


def fill(armature):
    """Read the model's groups (from its physics blueprint, or the estimate) into its list (`sync`). Run Setup, Bake
    Physics and the panel's Read Groups call it; a draw cannot write the list. Returns how many groups, or None when
    the model has no physics."""
    from . import physics_source
    groups, kind, _path, _missing = physics_source.groups(armature)
    if kind is None:
        return None
    sync(armature, groups)
    return len(groups)


def changed(armature):
    """How many rows differ from how they start (switched on or off, or a factor not 1)."""
    return sum(1 for row in getattr(armature, LIST, ())
               if row.use != row.starts or any(abs(getattr(row, name) - 1.0) > 1e-6 for name in FACTORS))


def summary(armature):
    """The Bake Physics dialog's line: `2 changed`, `Game values` or `Estimated values`."""
    count = changed(armature)
    if count:
        return "%d changed" % count
    return "Estimated values" if any(row.estimated for row in getattr(armature, LIST, ())) else "Game values"


def overrides(armature):
    """{node: {"use", "strength", "stiffness", "damping", "wind"}} from the armature's list, or {}."""
    rows = getattr(armature, LIST, None)
    if not rows:
        return {}
    return {row.node: dict(use=row.use, **{name: getattr(row, name) for name in FACTORS}) for row in rows}


def apply(group, values):
    """The group with its row's values: settings scaled before the chains are built; `skipped` when switched off."""
    if not values:
        return group if group.get("use", True) else dict(group, skipped=True)
    settings = dict(group["settings"])
    settings["stiffness"] *= values["stiffness"]
    settings["damping"] *= values["damping"]
    return dict(group, settings=settings, skipped=not values["use"], strength=values["strength"],
                wind_scale=group["wind_scale"] * values["wind"])
