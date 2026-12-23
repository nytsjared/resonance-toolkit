"""A frame's glow: the Niagara systems its blueprint carries as components, placed on the bike and shown.

Crystal Sky's blueprint carries two `NS_Fx_Motuo_Glow` components and Nightveil Piercer's one `NS_Fx_Motuo_Deng_Glow`.
They start with the bike and stay on whenever the frame is shown, standing or ridden; no script sets their user
parameters, the values stored on the components are what the game uses. The vehicle table lists them per frame
(`blueprint_niagara`: system, relative transform, user values). Where a component hangs comes from the blueprint's
own SCS node (the mesh component, and the bone when it names one): a component without a bone sits at the mesh's
origin.

Each component is placed as the effect placer places a gameplay cue: its system's mesh renderers and sprites, on the
bike's bone with the component's transform, the materials filled from their masters. Unlike a cue they stay shown.
The glow is the `glow` part of the bike's effects collection (`bike_effects.py`). The float user values override the system's defaults as a DataAsset's float parameters do; colour and vector values
are reported, not applied.
"""

from pathlib import Path

from . import bike_effects, frame_parts, vehicle_import as build, vehicle_table as catalog

RECORD = "ww_frame_glow"                # on the bike: 1 shown, 0 hidden


def rows(root, frame_row):
    """The frame's blueprint Niagara components, each with `bone` from the blueprint's SCS node."""
    found = []
    points = frame_parts.attach_points(root, frame_row.get("blueprint"))
    for row in frame_row.get("blueprint_niagara") or ():
        if not row.get("system") or row.get("auto_activate") is False:
            continue
        _parent, socket = points.get(row.get("component"), (None, None))
        found.append(dict(row, bone=row.get("socket") or socket))
    return found


def user_values(row):
    """({"User.<Key>": {"constant", "keys"}} for the float values, ["<key>"] for the others)."""
    floats, other = {}, []
    for key, value in (row.get("user_values") or {}).items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            floats[key] = {"constant": float(value), "keys": None}
        else:
            other.append("ColorParameters %s" % key.split(".", 1)[-1])
    return floats, other


def system_entry(root, row):
    """One component's system in the form the placer's cue steps take (a Niagara DataAsset entry)."""
    from ..effects import effect_sources
    system = effect_sources.norm(row["system"])
    renderers = effect_sources.niagara(root, system)
    user, other = user_values(row)
    entry = {"name": effect_sources.leaf(system), "kind": effect_sources.NIAGARA, "system": system,
             "items": [r for r in renderers if r["mesh"]], "particles": [r for r in renderers if r.get("kind")],
             "notes": [], "decals": [], "user": user, "user_other": other, "life": None, "delay": 0.0,
             "source": system, "location": None, "rotation": None, "scale": None}
    if not renderers:
        entry["notes"].append("%s is not in the export" % entry["name"])
    return entry


KIND = "glow"


def objects(bike, scene):
    return bike_effects.objects(bike, scene, KIND)


def show(bike, scene, shown):
    """Show or hide the bike's glow in the viewport and the render."""
    bike_effects.set_visible(objects(bike, scene), scene, shown)
    bike[RECORD] = 1 if shown else 0


def is_shown(bike):
    """Whether the glow is shown: on unless the user hid it."""
    return bool(int(bike.get(RECORD, 1)))


def place(bike, root, shader_blend, compendium_blend, report):
    """Place the frame's blueprint glow on the bike, shown. Returns the number of components placed."""
    from ..effects import effect_sources
    root = Path(root)
    frame_row = catalog.frame(root, int(bike.get(build.FRAME, 0) or 0))
    found = rows(root, frame_row) if frame_row is not None else []
    if not found:
        return 0
    ctx = bike_effects.context(bike, root, shader_blend, compendium_blend, frame_row.get("blueprint"))
    target = bike_effects.new_part(ctx, bike, KIND, "Glow")
    remember = bike_effects.remover(ctx)
    cues = []
    for row in found:
        entry = system_entry(root, row)
        for mi in effect_sources.step_materials(ctx, root, entry):
            remember(mi)
        rotation = row.get("rotation_pyr") or (0.0, 0.0, 0.0)
        cues.append({"id": row.get("component"), "group": entry["system"], "component": bike_effects.CARRIER,
                     "bone": row.get("bone"), "location": row.get("location"),
                     # a cue's rotation is a vector (Roll, Pitch, Yaw); the table's is (Pitch, Yaw, Roll)
                     "rotation": (rotation[2], rotation[0], rotation[1]), "scale": row.get("scale"),
                     "entries": [entry], "skip": None})
    placed = bike_effects.place_cues(ctx, bike, target, cues, "glow", report)
    bike[RECORD] = 1
    return sum(1 for count in placed.values() if count)
