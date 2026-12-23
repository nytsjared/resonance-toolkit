"""Effects a character wears all the time, placed at import.

The game hangs some of a character's lasting effects on its animation clips instead of the blueprint (Mornye's legs:
the flow, sparkles and snowflakes inside the glass), so a plain import would leave them out. `data/effects_at_import.json`
names, per model, one clip that starts them and the effect groups; socket and transform come from the clip's own
notifies in the export. They are placed like the display-pose effects (`placer.place_cue`), shown and on the bone, but
their particles run: each emitter is a spawner whose clock repeats (`particle_spawn.choose_lasting`).

A clip imported later that starts the same group on the same socket does not place it a second time (`has`).
"""

import json
from pathlib import Path

from . import effect_sources, ue_space

TABLE = Path(__file__).resolve().parents[1] / "data" / "effects_at_import.json"
PROPERTY = "ww_effects_at_import"           # on the armature: [[group, socket]] of what is placed


def rows(model_path):
    """The table's rows for the model at `model_path`."""
    stem = Path(model_path).stem.lower() if model_path else ""
    try:
        data = json.loads(TABLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in data.get("rows") or [] if str(r.get("model") or "").lower() == stem]


def entries(ctx, root):
    """[a display-pose entry without its resolved group] for the model `ctx` imports."""
    from ..animation import notifies
    found = []
    for row in rows(getattr(ctx, "model_path", None)):
        data, _note = notifies.read(root, row["clip"])
        animation = notifies.animation_of(data, row["clip"]) if data else None
        wanted, seen = set(row["groups"]), set()
        for notify in (animation or {}).get("notifies") or []:
            effect = notify.get("effect") or {}
            group = effect_sources.norm(effect.get("group") or "")
            key = (group, effect.get("socket"))
            if notify.get("kind") != notifies.EFFECT or effect_sources.leaf(group) not in wanted or key in seen:
                continue
            seen.add(key)
            found.append({"id": "Kpose", "group": group, "component": effect_sources.BODY_COMPONENTS[0],
                          "bone": effect.get("socket"), "attach": True, "at_import": True,
                          "local": ue_space.ue_local(effect.get("location"), effect.get("rotation"),
                                                     effect.get("scale")),
                          "tag": None, "entries": None, "skip": None})
        if not seen:
            ctx.report.warn(effect_sources.CATEGORY, "%s: not placed, the export has no timing file for %s: export the "
                            "character with All animations on" % (str(row.get("about") or "").partition(":")[0]
                                                                  or "effects", effect_sources.leaf(row["clip"])))
    return found


def record(armature, placed):
    """Note on the armature which (group, socket) pairs are placed."""
    if placed:
        armature[PROPERTY] = json.dumps(sorted([e["group"], e["bone"]] for e in placed))


def has(armature, group, socket):
    """Whether the armature already wears `group` on `socket` from its import."""
    try:
        worn = json.loads(armature.get(PROPERTY, "[]")) if armature is not None else []
    except ValueError:
        return False
    return [group, socket] in worn
