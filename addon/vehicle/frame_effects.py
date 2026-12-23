"""A frame's default effects: the gameplay cues of the four buffs the game puts on the bike.

Each frame row lists `ModelBuff`, four buffs the game's bike preview adds to the bike model; each buff's cues play an
effect group on a bone of the bike (the signature effect, exhaust, wheels, lamps, shield and more). The vehicle table
lists them per frame (`effects`: buff, cue, group, bone, transform). A cue whose id equals a buff id belongs to another
frame's range and is left out (`same_id_cue`).

Some of them are presumably played only in their state in game (sparks while boosting, the shield, the night lamps);
which ones is not known, so every cue is placed and shown, as the preview adds them all, and each can be hidden on its
own. They are many (about twenty groups per frame), so they are placed on demand, not at import.
"""

import json
from pathlib import Path

from . import bike_effects, vehicle_import as build, vehicle_table as catalog

KIND = "buffs"
RECORD = "ww_frame_effects"             # on the bike: 1 when placed
HIDDEN = "ww_frame_effects_hidden"      # on the bike: JSON list of the cue ids the user hid
GROUP_PREFIXES = ("DA_Fx_Group_", "DA_Fx_")


def rows(root, frame_row):
    """The frame's cue rows that are played, in table order."""
    return [r for r in (frame_row or {}).get("effects") or () if r.get("group") and not r.get("same_id_cue")]


def label(row):
    """A cue's name for the panel: its group without the common prefix, and its bone."""
    name = (row.get("group") or "").rsplit("/", 1)[-1]
    for prefix in GROUP_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return "%s (%s)" % (name, row["bone"]) if row.get("bone") else name


def is_placed(bike):
    return bool(int(bike.get(RECORD, 0) or 0))


def hidden(bike):
    try:
        return set(json.loads(bike.get(HIDDEN) or "[]"))
    except ValueError:
        return set()


def cue_objects(bike, scene, cue_id):
    """The placed objects of one cue."""
    from ..effects import placer
    return [o for o in bike_effects.objects(bike, scene, KIND) if o.get(placer.CUE_PROPERTY) == str(cue_id)]


def objects_by_cue(bike, scene):
    """{cue id: [its placed objects]}."""
    from ..effects import placer
    found = {}
    for obj in bike_effects.objects(bike, scene, KIND):
        found.setdefault(obj.get(placer.CUE_PROPERTY), []).append(obj)
    return found


def is_shown(bike, cue_id):
    return str(cue_id) not in hidden(bike)


def show_cue(bike, scene, cue_id, shown):
    """Show or hide one cue's effect."""
    bike_effects.set_visible(cue_objects(bike, scene, cue_id), scene, shown)
    found = hidden(bike)
    (found.discard if shown else found.add)(str(cue_id))
    bike[HIDDEN] = json.dumps(sorted(found))


def remove(bike, scene):
    """Take the default effects off the bike. True when there were any."""
    import bpy
    from ..effects import placer
    target = bike_effects.part(bike, scene, KIND)
    bike[RECORD] = 0
    if target is None:
        return False
    placer.clear(target)            # with the objects placed for it elsewhere (distortion, depth-test-off)
    bpy.data.collections.remove(target)
    return True


def place(bike, root, shader_blend, compendium_blend, report, on_step=None):
    """Place every default effect of the bike's frame, shown except the ones the user hid before. `on_step(label,
    fraction)` gives a progress line per cue. Returns (ok, message)."""
    from ..effects import effect_sources
    root = Path(root)
    frame_row = catalog.frame(root, int(bike.get(build.FRAME, 0) or 0))
    found = rows(root, frame_row)
    if not found:
        return False, "the vehicle table lists no default effects for this frame"
    ctx = bike_effects.context(bike, root, shader_blend, compendium_blend, frame_row.get("blueprint"))
    target = bike_effects.new_part(ctx, bike, KIND, "DefaultEffects")
    remember = bike_effects.remover(ctx)
    cues = []
    for row in found:
        rotation = row.get("rotation_pyr") or (0.0, 0.0, 0.0)
        cue = {"id": row["cue"], "group": row["group"], "component": bike_effects.CARRIER, "bone": row.get("bone"),
               "location": row.get("location"),
               # a cue's rotation is a vector (Roll, Pitch, Yaw); the table's is (Pitch, Yaw, Roll)
               "rotation": (rotation[2], rotation[0], rotation[1]), "scale": row.get("scale")}
        cues.append(effect_sources.cue_entry(ctx, root, cue, remember))
    placed = bike_effects.place_cues(ctx, bike, target, cues, "default effect", report, on_step)
    bike[RECORD] = 1
    for cue_id in hidden(bike):
        bike_effects.set_visible(cue_objects(bike, ctx.scene, cue_id), ctx.scene, False)
    drawn = sum(1 for count in placed.values() if count)
    return True, "%d of %d default effects placed on %s" % (drawn, len(cues), bike.name)
