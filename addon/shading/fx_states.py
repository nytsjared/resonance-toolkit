"""Companion effects that follow a model's looks, from a per-model table (`data/fx_states.json`).

The game shows some companion effects only together with a look change, through the same buff: Aimisi's base look
wears the blue `HairFX2` with its outline `HairFX_OL2`, her Level2 look (`Up02`, `Down02`, Heart `Fx03`) the same,
her Level3 look (`Up02`, `Down02`, Heart `Fx02`) the orange `HairFX` with `HairFX_OL`. The looks themselves are the
model's row in `data/states.json` (`state_table`); this table names, per look in that row's order:

* `fx` -- the part's companion MI (after `MI_<model>`), or null for no effect: the node's `UseEffect` off;
* `outline` -- the part's outline MI; the part's outline copy and its `GN_Outlines` are refilled from it.

`fx.attach` orders the part's companions by the table (one per look), `fx.run` shows the first look's,
`apply_at_import` sets its outline once the modifiers exist, and `state_table.switch` moves them with the look
(`fx.go_to`).
"""

import functools
import json
from pathlib import Path

import bpy

from ..core import naming

TABLE = Path(__file__).resolve().parents[1] / "data" / "fx_states.json"
NONE = "NONE"                   # a look with no companion
TABLE_PROPERTY = "ww_fx_table"  # on the material: the model whose table orders its states
USE_EFFECT = "UseEffect"


@functools.lru_cache(maxsize=1)
def table():
    try:
        data = json.loads(TABLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_")}


def entry_for(model_path):
    """The table row of a model (its `.uemodel` path or stem), or None."""
    if model_path is None:
        return None
    return table().get(Path(str(model_path)).stem)


def mi_name(model_path, suffix):
    return "MI_%s%s" % (Path(str(model_path)).stem, suffix)


def order(model_path, material_name, companions):
    """The part's companion per look: [companion MaterialJson or None], or None when the table does not cover this
    material. A look whose companion is missing shows none."""
    entry = entry_for(model_path)
    if entry is None or not naming.same(material_name, mi_name(model_path, entry["part"])):
        return None
    by_name = {naming.strip_suffix(c.material): c for c in companions}
    return [by_name.get(mi_name(model_path, look["fx"])) if look.get("fx") else None for look in entry["looks"]]


def names_of(states):
    return [NONE if s is None else s.material for s in states]


def effect_off(node):
    socket = node.inputs.get(USE_EFFECT)
    if socket is not None and not socket.is_linked:
        socket.default_value = False


# ---------------------------------------------------------------------- outlines

def outline_parts(armature):
    """[(object, GN_Outlines modifier, outline copy)] of the character's outlined objects."""
    from . import outlines
    from ..core import modifiers
    found = []
    for obj in [o for o in armature.children_recursive if o.type == "MESH"]:
        for modifier in outlines.outline_modifiers(obj):
            ids = outlines.by_name(modifier.node_group)
            copy = modifiers.get_input(modifier, ids.get("Outline Material")) if "Outline Material" in ids else None
            if isinstance(copy, bpy.types.Material):
                found.append((obj, modifier, copy))
    return found


def context_for(armature, model_path, report):
    from ..core import pipeline
    ctx = pipeline.new_context(Path(model_path), Path(model_path))
    ctx.report = report
    ctx.armature = armature
    ctx.scene = bpy.context.scene
    return ctx


def refill(ctx, obj, modifier, copy, ol_name, source, material):
    """The outline copy and its modifier from the OL MI `ol_name`, in the model's folder. Returns the chain."""
    from . import outlines
    from ..core import json_read
    path = Path(ctx.model_path).parent / (ol_name + ".json")
    chain = outlines.resolve(ol_name, path, ctx.export_root) if path.is_file() else None
    if chain is None or not chain.accepted:
        ctx.report.warn("material", "%s: the outline %s is not in the export or not on an outline master; "
                                    "%s stays as it was" % (source, ol_name, copy.name))
        return None
    if source not in ctx.json:
        ctx.json[source] = json_read.read_material(source, Path(ctx.model_path).parent, ctx.export_root, None)
    outlines.fill_material(ctx, copy, chain, source)
    copy[outlines.SOURCE_PROPERTY] = ol_name
    outlines.fill_modifier(ctx, modifier, source, chain, material, copy)
    obj.update_tag()
    return chain


def show_outlines(armature, model_path, material_name, index, report):
    """The part's outline for look `index`."""
    from . import outlines
    entry = entry_for(model_path)
    if entry is None or not (0 <= index < len(entry["looks"])):
        return
    look = entry["looks"][index]
    if not look.get("outline"):
        return
    ctx = context_for(armature, model_path, report)
    for obj, modifier, copy in outline_parts(armature):
        source = next((s for s in list(copy.get(outlines.FOR_PROPERTY) or []) if naming.same(s, material_name)), None)
        if source is None:
            continue
        body = obj.material_slots[0].material if obj.material_slots else None
        refill(ctx, obj, modifier, copy, mi_name(model_path, look["outline"]), source, body)
        report.note("state: %s's outline is %s" % (material_name, mi_name(model_path, look["outline"])))


def apply_at_import(ctx):
    """The first look's outline on the tabled parts, once `GN_Outlines` is on the objects."""
    armature = getattr(ctx, "armature", None)
    if armature is None or entry_for(ctx.model_path) is None:
        return
    for name, material in (getattr(ctx, "materials", None) or {}).items():
        if material.get(TABLE_PROPERTY):
            show_outlines(armature, ctx.model_path, name, int(material.get("ww_fx_state", 0)), ctx.report)


def tabled(armature):
    """[(material, its source)] of the character's materials whose companions follow the looks."""
    from ..states import state_switch
    return [(m, s) for m, s in state_switch.materials_on(armature) if m.get(TABLE_PROPERTY)]
