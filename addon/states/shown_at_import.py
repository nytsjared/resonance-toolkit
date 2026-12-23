"""States switched on at import.

Some controllers play the whole time the character is on screen, yet the material instance holds the resting value
(Mornye's cloth: a black Second tint at rest, the glow tint from the controller). A static import would show the
rest, so `data/shown_at_import.json` names, per model, the controllers whose state starts switched on. The state
is the one the State list offers (`state_list.apply` with the controller's entry), so it is built by `controllers.py`
like any other and picking it again takes it off: the plain material values come back as they were. Default in
the State list puts them back on (`keys`), since Default is the character as imported.

A row only has an effect on the model it names; a controller that is not offered as a state on this model (not
built, or played by a group) is reported and left off.
"""

import json
from pathlib import Path

TABLE = Path(__file__).resolve().parents[1] / "data" / "shown_at_import.json"

_cache = {}


def rows(path=TABLE):
    """[{model, controller}] from the table, re-read when the file changes; [] when it is missing or unreadable."""
    path = Path(path)
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return []
    cached = _cache.get(str(path))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        with open(str(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    found = [r for r in (data.get("rows") if isinstance(data, dict) else None) or []
             if isinstance(r, dict) and r.get("model") and r.get("controller")]
    _cache[str(path)] = (stamp, found)
    return found


def wanted(model_path):
    """The controller names switched on for the model at `model_path`, in the table's order."""
    stem = Path(model_path).stem.lower() if model_path else ""
    return [r["controller"] for r in rows() if r["model"].lower() == stem]


def keys(armature):
    """The State list keys of the armature's states switched on at import that the list offers: what Default puts
    back on."""
    from . import state_list, state_switch
    names = wanted(state_switch.model_path_of(armature)) if armature is not None else []
    if not names:
        return []
    offered = {key for key, _label, _description, _heading in state_list.entries(armature)}
    found = [state_list.CONTROLLER + state_list.SEPARATOR + name for name in names]
    return [key for key in found if key in offered]


def run(ctx):
    """Switch on the model's listed states, each through the State list. Returns the keys switched on."""
    armature = getattr(ctx, "armature", None)
    if armature is None or getattr(ctx, "related", False):
        return []
    names = wanted(getattr(ctx, "model_path", None))
    if not names:
        return []
    from . import state_list
    offered = {key for key, _label, _description, _heading in state_list.entries(armature)}
    shown = []
    for name in names:
        key = state_list.CONTROLLER + state_list.SEPARATOR + name
        if key not in offered:
            ctx.report.note("state: %s is not offered as a state on %s, so it starts off" % (name, Path(ctx.model_path).stem))
            continue
        state_list.apply(armature, key)
        shown.append(key)
    if shown:
        ctx.report.note("state: %s switched on at import (State list: pick it again to take it off)"
                        % ", ".join(k.partition(state_list.SEPARATOR)[2] for k in shown))
    return shown
