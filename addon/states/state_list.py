"""The State list: one dropdown per character.

Every state the character has, read from the user's own export when the list opens (nothing of the game ships):

* **Default** -- the character as imported: no other look, group, buff or part, and no mode.
* **Looks** -- one numbered list, each entry labelled by the parts it changes against the import ("2. Up + Down"),
  the game's names (the MIs, a table row's state, a variant's game name and blueprint) in its tooltip. A model with
  variants (`importer.variants`: other blueprints on its body, Kernel Puppet's emotions) lists them, switched by
  `variant_switch`; otherwise State Switch's numbered parts (`Up01` -> `Up02`, `state_table`'s rows): entry 1 is the
  import's, entry 2 one press of `state_switch.switch` from it, entry 3 two. Entry 1 is listed so the look can go
  back without dropping the buffs and parts.
* **Controllers** -- the character's material-controller groups (`controller_states`) and its `DA_Character`
  controllers that no buff plays (`controllers.folder_states`, built as buff materials).
* **Buffs** -- every buff of the cues file that shows something (`states` with `places`), a buff folded into
  another of its name that plays all its cues: Aimisi's ten one-bone `Wing_Run` buffs are one entry. A buff's
  materials are the ones `controllers.run` built at import, its dissolve controllers go through
  `controller_states.apply_dissolve`, and its effects are placed on its **first pick** (`placer.place_cues_later`,
  hidden as the import places them) and shown and hidden after that.
* **Parts** -- the blueprint attachments the placer put on the character whose visibility the game switches (`parts`),
  each shown or hidden by a pick.
* **Mode** -- a state over everything else: a monster's Nightmare (`nightmare`), any model's Hologram (`hologram`,
  one entry per hologram controller when the model has several). One at a time, or Off. Every change takes the mode
  off first and puts it back last, so a look swap never leaves the mode's saved values on the old materials.
* **Overlay** -- Nightmare: Red (`nightmare_red`), Adam Smasher's red hologram overlay on any model: a toggle that
  stacks with everything else, and its variant (one per file). It changes no material of the model, only adds a
  modifier per part, so the other picks leave it on; after each it is put back on parts that lost it. Default takes
  it off.

A look or a group is shown one at a time; buffs and lone controllers **stack** over it (picked again, one comes off),
the later one winning on a part (Changli's last Heart Fire stack). Every change takes everything off and puts it back
in order. What a pick could not build is kept on the armature (`ww_state_notes`), shown under the dropdown and written
to the character's report text. The state survives a save: the armature keeps the look or group (`ww_state_pick`),
the buffs on (`ww_state_buffs`), the look (`ww_look`) and the parts switched (`ww_state_parts`).
"""

import json
import math
from pathlib import Path

import bpy

from ..effects import effect_fog
from ..core import json_read, naming

PICK_PROPERTY, NOTES_PROPERTY, LOOK_PROPERTY = "ww_state_pick", "ww_state_notes", "ww_look"
LABEL_PROPERTY = "ww_state_label"
BUFFS_PROPERTY = "ww_state_buffs"     # the buffs on, in the order picked
DEFAULT = "DEFAULT"
LOOK, GROUP, CONTROLLER, BUFF, PART, MODE = "LOOK", "GROUP", "CTRL", "BUFF", "PART", "MODE"
VARIANT = "VARIANT"
NIGHTMARE, HOLOGRAM, OFF = "NIGHTMARE", "HOLOGRAM", "OFF"
OVERLAY, RED = "OVERLAY", "NightmareRed"
PARTS_PROPERTY = "ww_state_parts"       # the blueprint parts switched away from their blueprint visibility
SEPARATOR = ":"
RED_KEY = OVERLAY + SEPARATOR + RED                       # the toggle; `RED_KEY:<variant>` picks a variant
SECTION = "== State: %s =="
# A note that says something was left out (the panel counts these; the report text has every line).
# Most telling first: the panel shows the first three.
SKIPPED_WORDS = ("not built", "no Loop value", "not in the export", "not placed", "skipped", "no template",
                 "not supported", "keep their imported", "keeps the imported", "no input")

_cues_cache = {}            # cues file -> (mtime, parsed)
_looks_cache = {}           # (armature session id, name, model) -> [(look label, description)]
_items_cache = []           # Blender keeps no reference to dynamic enum strings


# ---------------------------------------------------------------------- whose

def character_of(obj):
    """The imported armature of whatever part of a character is selected: the body or a part mesh, an attachment,
    a placed effect (up its parents), the generated rig."""
    from ..importer import finish
    from ..mech import mech_rig
    from ..rig import skeleton
    mech = mech_rig.leader_of(obj)
    if mech is not None:
        return mech                 # a mech is several armatures; its states sit on the leader
    seen = obj
    while seen is not None:
        if seen.type == "ARMATURE" and finish.MODEL_PROPERTY in seen:
            return seen
        seen = seen.parent
    return skeleton.imported_of(obj) if obj is not None else None


def chosen(context=None):
    from ..ui import selection
    context = context or bpy.context
    return character_of(getattr(context, "active_object", None)) or selection.chosen_animated()


# ---------------------------------------------------------------------- what

def cues_of(armature):
    """The parsed cues file the import recorded, or None (cached by its time stamp)."""
    from ..core import json_read
    from ..effects import effect_sources
    found = effect_sources.cues_file(armature)
    if found is None:
        from ..effects import weapon_cues
        return weapon_cues.for_armature(armature)      # a weapon: its own clips' effects (no cues file)
    path = str(found)
    try:
        stamp = Path(path).stat().st_mtime
    except OSError:
        return None
    cached = _cues_cache.get(path)
    if cached is None or cached[0] != stamp:
        data = json_read.load(Path(path))
        cached = (stamp, data if isinstance(data, dict) else None)
        _cues_cache[path] = cached
    return cached[1]


def cues_missing(armature):
    """True when the import recorded a cues file and it cannot be found now (the export moved), so the Buffs are
    not shown."""
    from ..effects import effect_sources
    return bool(armature.get(effect_sources.CUES_FILE_PROPERTY)) and cues_of(armature) is None


def buffs(armature):
    """The Buffs entries: [{buff, label, cues, merged, description}] (module docstring)."""
    from ..effects import placer, effect_sources
    data = cues_of(armature)
    if data is None:
        return []
    by_id = {}
    for cue in data.get("cues") or []:
        try:
            by_id[int(cue.get("id"))] = cue
        except (TypeError, ValueError):
            pass
    candidates = []
    for order, state in enumerate(data.get("states") or []):
        if not state.get("places"):
            continue
        ids = []
        for cue_id in state.get("cues") or []:
            try:
                ids.append(int(cue_id))
            except (TypeError, ValueError):
                pass
        cues = [by_id[i] for i in ids if i in by_id]
        signature = frozenset((effect_sources.norm(c["group"]) or "", str(c.get("component")), str(c.get("bone")))
                              for c in cues if c.get("group"))
        candidates.append({"buff": int(state["buff"]), "name": state.get("name") or str(state["buff"]), "cues": ids,
                           "pose": state.get("pose"),
                           "merged": [], "places": state["places"], "signature": signature, "order": order,
                           "controllers": [effect_sources.norm(c["group"]) for c in cues if c.get("group")
                                           and (c.get("contents") or {}).get("places") == "material"],
                           "shows": ["%s%s" % (effect_sources.leaf(effect_sources.norm(c["group"]) or ""),
                                               " on %s" % c["bone"] if c.get("bone") not in placer.NO_BONE else "")
                                     for c in cues if c.get("group")]})
    # Same name: a buff whose effects another one of that name all plays is folded into it (Aimisi's ten one-bone
    # Wing_Run buffs are pieces of 1210041002, which plays all ten).
    kept = []
    for entry in sorted(candidates, key=lambda e: (-len(e["signature"]), e["order"])):
        into = next((k for k in kept if k["name"] == entry["name"] and entry["signature"] <= k["signature"]
                     and set(entry["places"]) <= set(k["places"])), None)
        if into is not None:
            into["merged"].append(entry["buff"])
        else:
            kept.append(entry)
    found = sorted(kept, key=lambda e: e["order"])
    counts = {}
    for entry in found:
        counts[entry["name"]] = counts.get(entry["name"], 0) + 1
        entry["label"] = entry["name"] if counts[entry["name"]] == 1 else "%s (%d)" % (
            entry["name"], counts[entry["name"]])
        entry["description"] = "Buff %d%s: %s. %s" % (
            entry["buff"], " (and %d more like it)" % len(entry["merged"]) if entry["merged"] else "",
            ", ".join(entry["places"]), "; ".join(sorted(set(entry["shows"])))[:400])
    return found


def looks(armature):
    """[(label, description)] of the looks, the import's first ("Default"), each other labelled by the parts it changes
    against the import ("Up + Down"); [] when there are fewer than two (cached per model)."""
    from . import state_switch, state_table
    model = state_switch.model_path_of(armature)
    if model is None:
        return []
    # The session id is new for every armature, so a character deleted and imported again under the same name does
    # not get the old one's looks.
    key = (getattr(armature, "session_uid", None), armature.name, str(model))
    if key not in _looks_cache:
        entry = state_table.entry_for(armature)
        found = table_looks(armature, model, entry) if entry is not None else switch_looks(armature)
        _looks_cache[key] = found if len(found) > 1 else []
    return _looks_cache[key]


def part_name(source):
    """`Up` from `MI_R2T1TaidaonvMd10011Up01`: the material's part without its state number."""
    from ..shading import routing
    part = routing.part_of(source) or naming.strip_suffix(source)
    return part.rstrip("0123456789_") or part


def parts_label(parts):
    unique = []
    for part in parts:
        if part and part not in unique:
            unique.append(part)
    return " + ".join(unique) or "Same parts"


def switch_looks(armature):
    """State Switch's looks: look n is n presses from the import; a part changes in it when its own cycle has not
    come round again."""
    from . import state_switch
    from ..shading import fx
    start = int(armature.get(LOOK_PROPERTY, 0))
    cycles = []                     # [(part, [sources from the import's on])]
    for entry in state_switch.switchable(armature):
        first = (entry.current - start) % len(entry.states)
        cycles.append((part_name(entry.source), entry.states[first:] + entry.states[:first]))
    for material, source in state_switch.materials_on(armature):
        names = list(material.get(fx.STATES) or [])
        if len(names) > 1:
            first = (int(material.get(fx.STATE, 0)) - start) % len(names)
            cycles.append((part_name(source) + " FX", names[first:] + names[:first]))
    # Every part steps together, so the looks come round to the import only after the least common multiple of the
    # cycle lengths (2 hair and 3 face variants: 6 looks, not 3).
    count = math.lcm(*[len(states) for _part, states in cycles]) if cycles else 0
    found = [("Default", "The look as imported, keeping the buffs and parts on")]
    for number in range(1, count):
        moved = [(part, states[0], states[number % len(states)]) for part, states in cycles
                 if states[number % len(states)] != states[0]]
        found.append((parts_label(p for p, _a, _b in moved),
                      "Look %d, %d press(es) of State Switch from the import: %s" % (
                          number + 1, number, "; ".join("%s -> %s" % (a, b) for _p, a, b in moved)[:400])))
    return found


def table_looks(armature, model, entry):
    """A table row's looks (`data/states.json`), each labelled by the parts its textures, materials or JSONs change."""
    from . import state_switch
    found = []
    for index, state in enumerate(entry["states"]):
        name = str(state.get("name") or "State %d" % (index + 1))
        if not index:
            found.append(("Default", "The look as imported (state %s), keeping the buffs and parts on" % name))
            continue
        parts, names = [], []
        for texture, other in (state.get("textures") or {}).items():
            parts.append(texture.rsplit("_", 1)[0].rstrip("0123456789_") or texture)
            names.append("%s -> %s" % (texture, other))
        for material, other in (state.get("materials") or {}).items():
            parts.append(material.rstrip("0123456789_") or material)
            names.append("%s -> %s" % (material, other))
        if state.get("json"):
            folder = model.parent / state.get("folder", "")
            for _material, source in state_switch.materials_on(armature):
                origin = source
                for other in entry["states"]:
                    if other.get("json") and source.endswith(other["json"]):
                        origin = source[:-len(other["json"])]
                if (folder / (origin + state["json"] + ".json")).is_file():
                    parts.append(part_name(origin))
            names.append("the %s JSONs%s" % (state["json"], " in %s" % state["folder"] if state.get("folder") else ""))
        found.append((parts_label(parts), "State %s: %s" % (name, "; ".join(names)[:400])))
    return found


def look_now(armature):
    from . import state_table
    entry = state_table.entry_for(armature)
    if entry is not None:
        return state_table.index_of(armature, entry)
    return int(armature.get(LOOK_PROPERTY, 0))


def entries(armature):
    """[(key, label, description, heading)] for the dropdown, Default first."""
    if armature is None:
        return []
    from . import buff_states, controller_states, controllers
    found = [(DEFAULT, "Default", "The character as imported", None)]
    from ..importer import variants
    listed = variants.listed(armature)
    if listed:
        for number, (key, label, description) in enumerate(listed, 1):
            found.append((VARIANT + SEPARATOR + key, "%d. %s" % (number, label), description, "Looks"))
    else:
        for index, (label, description) in enumerate(looks(armature)):
            found.append((LOOK + SEPARATOR + str(index), "%d. %s" % (index + 1, label), description, "Looks"))
    grouped = set()
    for name, members in controller_states.groups(armature):
        grouped |= {p.stem for p in members}
        found.append((GROUP + SEPARATOR + name, name.replace("DA_Fx_Group_", "").replace("DA_Fx_", ""),
                      "Controller group: %s, at its Loop phase" % ", ".join(p.stem for p in members), "Controllers"))
    for entry in buff_states.listed(armature):
        # A controller a group plays is that group's entry (Changli's Fight_Diss is FightDiss's).
        if entry.get("name") == controllers.FOLDER_STATE and str(entry["buff"]) not in grouped:
            found.append((CONTROLLER + SEPARATOR + str(entry["buff"]), str(entry["buff"]).replace("DA_Fx_", ""),
                          "Controller %s (no buff plays it), at its Loop phase" % entry["buff"], "Controllers"))
    for entry in buffs(armature):
        if entry["places"] == ["material"] and not has_materials(armature, entry["buff"]) \
                and not dissolving(armature, entry):
            continue        # another model's, or undecoded: the import report says which
        found.append((BUFF + SEPARATOR + str(entry["buff"]), entry["label"], entry["description"], "Buffs"))
    for component, (label, default) in parts(armature).items():
        found.append((PART + SEPARATOR + component, label, "Blueprint part %s, %s by default (the blueprint's flag); "
                      "pick to show or hide it" % (component, "shown" if default else "hidden"), "Parts"))
    modes = modes_of(armature)
    if modes:
        found.append((MODE + SEPARATOR + OFF, "Off", "No mode: the character as its look and buffs make it", "Mode"))
        found += [(MODE + SEPARATOR + mode, label, description, "Mode") for mode, label, description in modes]
    found += overlays(armature)
    return found


def overlays(armature):
    """The Overlay entries: the Nightmare: Red toggle, then its variants (any imported model)."""
    from ..shading import hologram, nightmare_red
    if not hologram.available(armature):
        return []
    found = [(RED_KEY, nightmare_red.TITLE, "Adam Smasher's red hologram overlay (scanlines, red rim, glitch spikes) "
              "on every part, with Adam's values; stacks with the look, buffs and mode. Pick again to take it off",
              "Overlay")]
    for variant in nightmare_red.VARIANTS:
        found.append((RED_KEY + SEPARATOR + variant, nightmare_red.VARIANT_LABELS[variant],
                      "Nightmare: Red with MI_Character_AdamBuff_%s_CM's values%s; one variant per file, so every "
                      "model with the overlay on shows it" % (
                          variant, " (the default)" if variant == nightmare_red.DEFAULT_VARIANT else ""), "Overlay"))
    return found


def overlay_on(armature, key, lines):
    """The toggle (on or off) or a variant (on with it, or the file's switched to it)."""
    from ..shading import nightmare_red
    variant = key[len(RED_KEY) + 1:] if key.startswith(RED_KEY + SEPARATOR) else None
    if variant:
        nightmare_red.pick_variant(armature, variant, lines)
    else:
        nightmare_red.toggle(armature, lines)


def is_radio(key):
    """A variant entry of an overlay: one of them is on."""
    return key.startswith(RED_KEY + SEPARATOR)


# ---------------------------------------------------------------------- modes

def modes_of(armature):
    """[(mode, label, description)] the character has: Nightmare for a monster; Hologram for any model, one entry per
    hologram controller when it has several (Lucy's Quanxi, Quanxi1, Quanxi2), the first by name the default."""
    from ..shading import hologram, hologram_controller
    from ..shading.monster import nightmare
    found = []
    if armature is None:
        return found
    if nightmare.armature_of(armature) is not None:
        found.append((NIGHTMARE, "Nightmare", "The monster's Nightmare state, over its look"))
    if hologram.available(armature):
        own = hologram.controllers(armature)
        if len(own) > 1:
            for path in own:
                found.append((HOLOGRAM + SEPARATOR + Path(path).stem, "Hologram (%s)" % hologram_controller.label(path),
                              "The hologram with the values of %s" % Path(path).name))
        else:
            found.append((HOLOGRAM, "Hologram", "The hologram, with %s values" % (
                "this model's own controller's" if own else "Luosela's TouYing")))
    return found


def mode_now(armature):
    """The mode on: `NIGHTMARE`, `HOLOGRAM` or `HOLOGRAM:<controller>` (as its entry's key names it), or None."""
    from ..shading import hologram
    from ..shading.monster import nightmare
    if armature is None:
        return None
    if nightmare.armature_of(armature) is not None and nightmare.is_on(armature):
        return NIGHTMARE
    if hologram.is_on(armature):
        named = HOLOGRAM + SEPARATOR + str(armature.get(hologram.CONTROLLER, ""))
        return named if named in [m for m, _l, _d in modes_of(armature)] else HOLOGRAM
    return None


def mode_off(armature, lines):
    from ..shading import hologram
    from ..shading.monster import nightmare
    mode = mode_now(armature)
    if mode == NIGHTMARE:
        nightmare.switch_off(armature)
    elif mode is not None and mode.startswith(HOLOGRAM):
        hologram.mode_off(armature, lines)


def mode_on(armature, mode, lines):
    from ..shading import hologram
    from ..shading.monster import nightmare
    if mode_now(armature) is not None:
        return
    if mode == NIGHTMARE:
        nightmare.switch_on(armature, lines)
    elif mode.startswith(HOLOGRAM):
        stem = mode.partition(SEPARATOR)[2]
        chosen = next((p for p in hologram.controllers(armature) if Path(p).stem == stem), None) if stem else None
        hologram.mode_on(armature, lines, controller=chosen)


# ---------------------------------------------------------------------- blueprint parts

def part_meshes(armature, component):
    return [o for o in armature.children_recursive if o.type == "MESH" and o.get("ww_component") == component
            and not o.get("ww_cue") and o.get("ww_mesh")]


def parts(armature):
    """{component: (label, shown by default)} -- the blueprint attachments the placer put on the character,
    whose visibility the game switches at runtime (Lupa's fire ears and arms, her Tail2; Daniya's Up2)."""
    from ..effects import effect_sources
    found = {}
    for obj in armature.children_recursive:
        component = obj.get("ww_component")
        if obj.type != "MESH" or not component or obj.get("ww_cue") or not obj.get("ww_mesh") or component in found \
                or obj.get("ww_group") or obj.get("ww_combiner_source"):
            continue            # a cue's object (a combiner source too), not a blueprint attachment
        found[component] = ("%s (%s)" % (effect_sources.leaf(obj["ww_mesh"]), component), bool(obj.get("ww_visible_default", True)))
    return found


def switched_parts(armature):
    try:
        return list(json.loads(armature.get(PARTS_PROPERTY, "[]")))
    except ValueError:
        return []


def part_shown(armature, component, switched=None, found=None):
    """Is the part shown now: its blueprint default, flipped when the State list switched it. `found`: `parts()`,
    when the caller already has it (it walks every object under the armature)."""
    default = (found if found is not None else parts(armature)).get(component, ("", True))[1]
    return default != (component in (switched if switched is not None else switched_parts(armature)))


def show_parts(armature, switched):
    found = parts(armature)
    for component in found:
        show(part_meshes(armature, component), part_shown(armature, component, switched, found))
    from ..shading import black_hole
    black_hole.follow(armature)             # the black hole's portals read the star only while it is drawn


def label_of(armature, key):
    return next((label for k, label, _d, _h in entries(armature) if k == key), "Default")


# ---------------------------------------------------------------------- showing

def owned(armature, obj):
    from ..effects import combiner
    if obj.get(combiner.OWNER_PROPERTY) == armature:
        return True                 # a combiner has no parent
    seen = obj.parent
    while seen is not None:
        if seen == armature:
            return True
        seen = seen.parent
    return False


def cue_objects(armature, cue_ids):
    """The objects the cues placed on this character (pivots and distortion twins included)."""
    from ..effects import placer
    wanted = {str(i) for i in cue_ids}
    return [o for o in bpy.data.objects if o.get(placer.CUE_PROPERTY) in wanted and owned(armature, o)]


def show(objects, on, disable=False):
    """Eye and render, as the placer hides them. `disable`: also Disable in Viewports while off (a buff's effects:
    out of the scene's evaluation until the buff is picked, `placer.hide`)."""
    from ..effects import placer
    scene = bpy.context.scene
    for obj in objects:
        obj.hide_render = not on
        if not on and disable and not obj.hide_viewport:
            obj.hide_viewport = True
            obj[placer.STATE_DISABLED] = True
        elif on and obj.get(placer.STATE_DISABLED):
            obj.hide_viewport = False
            del obj[placer.STATE_DISABLED]
        for layer in scene.view_layers:
            try:
                obj.hide_set(not on, view_layer=layer)
            except RuntimeError:
                pass            # the object's collection is excluded from that layer


def buff_entry(armature, buff):
    return next((e for e in buffs(armature) if str(e["buff"]) == str(buff)), None)


def has_materials(armature, buff):
    from . import buff_states
    return any(str(e["buff"]) == str(buff) for e in buff_states.listed(armature))


def press(armature, times, lines):
    from . import state_switch, state_table
    from ..core.report import Report
    for _ in range(times):
        report = Report()
        moved, report = state_switch.switch(armature, report)
        lines += ["[%s] %s" % w for w in report.warnings]
    if state_table.entry_for(armature) is None and looks(armature):
        armature[LOOK_PROPERTY] = (int(armature.get(LOOK_PROPERTY, 0)) + times) % len(looks(armature))


def take_off(armature, key, lines):
    """The shown look or controller group off (the buffs are `buffs_off`'s)."""
    kind, _, _value = key.partition(SEPARATOR)
    from . import controller_states
    if kind == LOOK:
        count = len(looks(armature))
        if count:
            press(armature, (count - look_now(armature)) % count, lines)
    elif kind == GROUP:
        controller_states.apply(armature, controller_states.NONE)


def put_on(armature, key, lines):
    kind, _, value = key.partition(SEPARATOR)
    from . import controller_states
    if kind == LOOK:
        count = len(looks(armature))
        if count:
            press(armature, (int(value) - look_now(armature)) % count, lines)
    elif kind == GROUP:
        _changed, notes = controller_states.apply(armature, value)
        lines += notes


# ---------------------------------------------------------------------- buffs (stacked)

_controller_cache = {}


def controller(armature, package):
    """A controller's `Properties` (cached), or None."""
    from . import controller_states
    from ..effects import effect_sources
    root = effect_sources.placer_root(armature) or controller_states.export_root(armature)[0]
    key = (str(root), package)
    if key not in _controller_cache:
        exports = effect_sources.load_package(root, package) if root else None
        _controller_cache[key] = next((e.get("Properties") for e in exports or [] if isinstance(e, dict)
                                       and isinstance(e.get("Properties"), dict)), None)
    return _controller_cache[key]


def dissolving(armature, entry):
    """[(controller leaf, properties)] of a buff's controllers that dissolve."""
    from ..effects import effect_sources
    found = []
    for package in entry.get("controllers") or []:
        properties = controller(armature, package)
        if properties and properties.get("bUseDissolve"):
            found.append((effect_sources.leaf(package), properties))
    return found


def active_buffs(armature):
    try:
        return list(json.loads(armature.get(BUFFS_PROPERTY, "[]")))
    except ValueError:
        return []


def buffs_off(armature, keys, lines):
    """Every buff of `keys` off: dissolves (last on, first off), state materials, effects hidden."""
    from . import buff_states, controller_states
    for key in reversed(keys):
        kind, _, value = key.partition(SEPARATOR)
        entry = buff_entry(armature, value) if kind == BUFF else None
        if entry is None:
            continue
        for leaf, properties in reversed(dissolving(armature, entry)):
            controller_states.apply_dissolve(armature, properties, False, [], leaf)
        show(cue_objects(armature, entry["cues"]), False, disable=True)
        effect_fog.switch(armature, entry["cues"], False)
        if entry.get("pose"):
            from ..effects import weapon_cues
            weapon_cues.pose_off(armature)
    if buff_states.current(armature) != buff_states.NONE:
        buff_states.apply(armature, buff_states.NONE)


def buffs_on(armature, keys, lines):
    """Every buff of `keys` on, in order (on one part the later one wins): state materials, dissolves, effects
    (placed on first pick)."""
    from . import buff_states, controller_index, controller_states, controllers, state_switch
    from ..effects import placer, effect_sources
    model = state_switch.model_path_of(armature)
    materials = []
    for key in keys:
        kind, _, value = key.partition(SEPARATOR)
        if kind == CONTROLLER:
            materials.append(value)
            continue
        entry = buff_entry(armature, value)
        if entry is None:
            lines.append("buff %s is not in the cues file any more" % value)
            continue
        built = has_materials(armature, value)
        if built:
            materials.append(value)
        for package in entry.get("controllers") or []:
            if not built and has_materials(armature, effect_sources.leaf(package)):
                # A weapon clip's controller: its state material is the controller's own (a folder state).
                materials.append(effect_sources.leaf(package))
        for package in entry.get("controllers") or []:
            properties = controller(armature, package) or {}
            leaf = effect_sources.leaf(package)
            replace = properties.get("MaterialApplyType") == controller_states.REPLACE
            if properties.get("bUseDissolve"):
                controller_states.apply_dissolve(armature, properties, True, lines, leaf)
            elif not built and (replace or properties.get("bUseCustom") or controllers.rim_state(model, properties)):
                lines.append("%s: %s not built (the import report says why)" % (
                    leaf, "its replacement material" if replace else "its custom parameters"
                    if properties.get("bUseCustom") else "its E rim state"))
            for _flag, label in controller_index.unbuilt_kinds(properties, model):
                lines.append("%s: %s not built (no addon feature yet)" % (leaf, label))
        if set(entry["places"]) - {"material"}:
            if _announce is not None and not cue_objects(armature, entry["cues"]):
                _announce("placing the effects of %s" % value)      # a first pick: this part takes seconds
            _collections, notes = placer.place_cues_later(armature, entry["cues"])
            lines += [n for n in notes if n.startswith("[") or any(word in n for word in SKIPPED_WORDS)]  # warnings, skips
            objects = cue_objects(armature, entry["cues"])
            show(objects, True)
            effect_fog.switch(armature, entry["cues"], True)       # in pick order: the last picked wins a tie
            if not objects:
                lines.append("buff %s placed nothing" % value)
        if entry.get("pose"):
            from ..effects import weapon_cues
            weapon_cues.pose_on(armature, entry["pose"], lines)     # a weapon clip state: the clip's shape
    if materials:
        buff_states.apply(armature, buff_states.KEYS.join(reversed(materials)))     # the last picked first


@json_read.cached
def apply(armature, key, keep_variant=False):
    """Default clears everything but the states switched on at import, the parts and the variant included (`keep_variant`: not the variant, for the
    rebuilds that take the shown state off themselves); a look or a controller group replaces the shown one (one at
    a time); a variant rebuilds the model with its blueprint and puts the rest back over it; a buff or a lone
    controller is toggled on or off over them (they stack); a part is toggled shown or hidden. Returns the report
    lines."""
    lines = []
    if armature is None:
        return ["no character selected"]
    kind, _, value = key.partition(SEPARATOR)
    if kind == VARIANT:
        return show_variant(armature, value, lines)
    from ..shading import nightmare_red
    if kind == OVERLAY:
        overlay_on(armature, key, lines)
        armature[LABEL_PROPERTY] = shown_label(armature)
        armature[NOTES_PROPERTY] = json.dumps(lines)
        write_section(armature, armature[LABEL_PROPERTY], lines)
        return lines
    if key == DEFAULT:
        nightmare_red.switch_off(armature, lines)
    if kind == MODE:
        mode_off(armature, lines)
        if value != OFF:
            mode_on(armature, value, lines)
        from ..shading import env_lights
        env_lights.reapply(armature)
        nightmare_red.reapply(armature, lines)
        armature[LABEL_PROPERTY] = shown_label(armature)
        armature[NOTES_PROPERTY] = json.dumps(lines)
        write_section(armature, armature[LABEL_PROPERTY], lines)
        return lines
    if kind == PART or key == DEFAULT:
        component = key.partition(SEPARATOR)[2]
        switched = switched_parts(armature)
        switched = [] if key == DEFAULT else [c for c in switched if c != component] + (
            [] if component in switched else [component])
        armature[PARTS_PROPERTY] = json.dumps(switched)
        show_parts(armature, switched)
        if kind == PART:
            nightmare_red.reapply(armature, lines)
            armature[LABEL_PROPERTY] = shown_label(armature)
            return lines
    current = str(armature.get(PICK_PROPERTY, DEFAULT))
    stacked = active_buffs(armature)
    wanted_pick, wanted_buffs = current, list(stacked)
    if key == DEFAULT:
        # Default is the character as imported: the states switched on at import come back on.
        from . import shown_at_import
        wanted_pick, wanted_buffs = DEFAULT, shown_at_import.keys(armature)
    elif kind in (BUFF, CONTROLLER):
        wanted_buffs = [k for k in stacked if k != key] + ([] if key in stacked else [key])
    else:
        wanted_pick = key
    # Everything comes off and goes back on in order: the dissolves keep one snapshot per material, a look or group
    # under a buff is rewritten by it, and the mode keeps its own snapshot of the materials it changes.
    mode = mode_now(armature)
    mode_off(armature, lines)
    buffs_off(armature, stacked, lines)
    if current != DEFAULT:
        take_off(armature, current, lines)
    if wanted_pick != DEFAULT:
        put_on(armature, wanted_pick, lines)
    buffs_on(armature, wanted_buffs, lines)
    if mode is not None and key != DEFAULT:
        mode_on(armature, mode, lines)
    effect_fog.refresh(bpy.context.scene)                           # one fog per scene
    fog = effect_fog.winner_line(bpy.context.scene)
    if fog:
        lines.append(fog)
    effect_fog.follow(bpy.context.scene)
    armature[PICK_PROPERTY] = wanted_pick
    armature[BUFFS_PROPERTY] = json.dumps(wanted_buffs)
    if key == DEFAULT and not keep_variant and variant_shown(armature):
        return show_variant(armature, "", lines)
    nightmare_red.reapply(armature, lines)
    armature[LABEL_PROPERTY] = shown_label(armature)
    armature[NOTES_PROPERTY] = json.dumps(lines)
    write_section(armature, armature[LABEL_PROPERTY], lines)
    from ..shading import env_lights
    env_lights.reapply(armature)
    return lines


def variant_shown(armature):
    """The shown variant's entry key, or None for the default variant or a model without variants."""
    from ..importer import variants
    if not variants.listed(armature) or not variants.shown(armature):
        return None
    return VARIANT + SEPARATOR + variants.shown(armature)


def show_variant(armature, value, lines):
    """The variant `value` (a blueprint package, "" the default), built by `variant_switch` with the shown look,
    buffs, parts and mode put back over it."""
    from ..importer import variants
    from . import variant_switch
    if value != variants.shown(armature):
        _done, more = variant_switch.switch(armature, value)
        lines += more
    armature[LABEL_PROPERTY] = shown_label(armature)
    armature[NOTES_PROPERTY] = json.dumps(lines)
    write_section(armature, armature[LABEL_PROPERTY], lines)
    return lines


def shown_label(armature):
    """`Look 2 + 3 buffs`, `Prop_Yanzhao_Start` (one buff alone), `Look 2 + 1 buff + Nightmare` (the mode last),
    `Nightmare` (the mode alone over the import), `Look 2 + Nightmare: Red` (an overlay after the mode), `Default`."""
    from ..shading import nightmare_red
    pick = str(armature.get(PICK_PROPERTY, DEFAULT))
    if pick == DEFAULT:
        pick = variant_shown(armature) or DEFAULT
    stacked = active_buffs(armature)
    labels = dict((k, l) for k, l, _d, _h in entries(armature))
    mode = mode_now(armature)
    mode_label = labels.get(MODE + SEPARATOR + mode, mode.partition(SEPARATOR)[0].title()) if mode else ""
    switched = switched_parts(armature)
    red = nightmare_red.TITLE if nightmare_red.is_on(armature) else ""
    if pick == DEFAULT and len(stacked) == 1 and not switched:
        return " + ".join(x for x in (labels.get(stacked[0], "1 buff"), mode_label, red) if x)
    head = labels.get(pick, "Default") if pick != DEFAULT or not (stacked or switched or mode or red) else ""
    tail = "%d buff%s" % (len(stacked), "s" if len(stacked) > 1 else "") if stacked else ""
    more = "%d part%s" % (len(switched), "s" if len(switched) > 1 else "") if switched else ""
    return " + ".join(x for x in (head, tail, more, mode_label, red) if x) or "Default"


def notes_of(armature):
    try:
        return json.loads(armature.get(NOTES_PROPERTY, "[]")) if armature is not None else []
    except ValueError:
        return []


def skipped(lines):
    rank = lambda line: next((n for n, word in enumerate(SKIPPED_WORDS) if word in line), None)    # noqa: E731
    return sorted((line for line in lines if rank(line) is not None), key=rank)


def write_section(armature, label, lines):
    """The pick's lines in the character's report text, replacing the previous pick's."""
    from ..core import multi, report
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    name = report.text_name(character)
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    body = text.as_string()
    start = body.find(SECTION.split("%")[0])
    if start >= 0:
        after = body.find("\n== ", start + 1)
        body = body[:start] + (body[after + 1:] if after >= 0 else "")
    section = [SECTION % label] + (["  " + line for line in lines] or ["  everything built"])
    text.clear()
    text.write(body.rstrip("\n") + ("\n\n" if body.strip() else "") + "\n".join(section) + "\n")
    text.use_fake_user = True


# ---------------------------------------------------------------------- UI

def shown_keys(armature):
    """The entries on now: the look or group, the buffs, the parts shown."""
    if armature is None:
        return set()
    pick = str(armature.get(PICK_PROPERTY, DEFAULT))
    shown = {pick} | set(active_buffs(armature))
    from ..importer import variants
    if variants.listed(armature):
        shown.add(VARIANT + SEPARATOR + variants.shown(armature))
    elif pick == DEFAULT and looks(armature):
        shown.add(LOOK + SEPARATOR + "0")          # the import's look
    if modes_of(armature):
        shown.add(MODE + SEPARATOR + (mode_now(armature) or OFF))
    from ..shading import nightmare_red
    if nightmare_red.is_on(armature):
        shown.add(RED_KEY)
    shown.add(RED_KEY + SEPARATOR + (nightmare_red.variant_of(armature) or nightmare_red.file_variant()))
    switched, found = switched_parts(armature), parts(armature)
    return shown | {PART + SEPARATOR + c for c in found if part_shown(armature, c, switched, found)}


def state_items(self, context):
    """The operator's choices: headings, and a tick on the shown look or group and on every buff that is on."""
    armature = chosen(context)
    shown = shown_keys(armature)
    items, heading = [], None
    for number, (key, label, description, group) in enumerate(entries(armature), 1):
        if group != heading and group is not None:
            items.append(("", group + (" (they stack: pick again to take one off)" if group == "Buffs" else ""),
                          "", "NONE", 1000 + number))
            heading = group
        stacks = key.partition(SEPARATOR)[0] in (BUFF, CONTROLLER, PART, OVERLAY) and not is_radio(key)
        icon = ("CHECKBOX_HLT" if key in shown else "CHECKBOX_DEHLT") if stacks else \
            ("RADIOBUT_ON" if key in shown else "RADIOBUT_OFF")
        items.append((key, label, description, icon, number))
    _items_cache[:] = items
    return items or [(DEFAULT, "Default", "The character as imported", "NONE", 0)]


_announce = None                # while a pick runs from the pop-over: shows a progress line


class WW_OT_state(bpy.types.Operator):
    """Show one of the character's states: a look or a controller group (one at a time), and game buffs on top (they stack; pick one again to take it off; effects placed on first pick). Default is the character as imported"""

    bl_idname = "ww.state"
    bl_label = "State"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "state"

    state: bpy.props.EnumProperty(name="State", items=state_items)

    @classmethod
    def poll(cls, context):
        return chosen(context) is not None

    @classmethod
    def description(cls, context, properties):
        """The entry's own tooltip on the pop-over's buttons: the game's names behind a look, a buff's places."""
        key = getattr(properties, "state", "")
        text = next((d for k, _l, d, _h in entries(chosen(context)) if k == key), "") if key != DEFAULT else ""
        return text or cls.__doc__

    def execute(self, context):
        global _announce
        armature = chosen(context)
        found = []

        def announce(label):
            # The status bar's progress line, made only when a pick places effects (the first pick of a buff).
            if not found and context.window is not None and not bpy.app.background:
                from ..ui import ops_setup
                found.append(ops_setup.Progress(context, naming.strip_suffix(armature.name), "State"))
            if found:
                found[0].step(label, 0.5)

        _announce = announce
        try:
            lines = apply(armature, self.state)
        finally:
            _announce = None
            if found:
                found[0].end()
                context.workspace.status_text_set(None)
        if self.state == DEFAULT or self.state.partition(SEPARATOR)[0] in (LOOK, GROUP):
            from ..shading import see_through
            see_through.refresh(armature)       # a look or a group swaps the part's material: the copies follow it
        left = skipped(lines)
        self.report({"WARNING"} if left else {"INFO"}, "State %s%s" % (
            shown_label(armature), ": %d thing(s) not built, see the report text" % len(left) if left else ""))
        return {"FINISHED"}


KIND_LABELS = {"role": "Character", "npc": "NPC", "weapon": "Weapon", "prop": "Prop", "monster": "Monster"}
PICK_COLUMNS = ("Looks", "Controllers")         # one at a time, together
STACK_COLUMNS = ("Buffs", "Parts", "Overlay")  # each on or off (an overlay's variant: one of them)


def column_of(key, heading):
    """The pop-over column an entry is drawn in: lone controllers stack, so they sit with the buffs."""
    kind = key.partition(SEPARATOR)[0]
    if kind == CONTROLLER:
        return "Buffs"
    return heading


def heading_name(armature):
    """(name, kind label) for the pop-over's top row."""
    from ..core import kinds, multi
    from ..importer import finish
    name = multi.character_of(armature) or naming.strip_suffix(armature.name)
    return name, KIND_LABELS.get(kinds.kind_of(armature.get(finish.MODEL_PROPERTY)), "")


class WW_PT_state_list(bpy.types.Panel):
    """The State list as a pop-over: it stays open while picking (a dropdown closes on each pick).

    The top row names the character and holds Default. Below, the "pick one" columns: Looks and Controllers share one
    radio group, Mode is its own. After a line, the "stack" columns with checkboxes: Buffs (with lone controllers),
    Parts and Overlay (its variants as radio buttons under the toggle). A column only appears when it has entries.
    What a pick could not build, then the scene's texture option, close it."""

    bl_idname = "WW_PT_state_list"
    bl_label = "State"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 28

    def draw_header(self, context):
        self.layout.label(text="", icon="UV_SYNC_SELECT")

    def draw(self, context):
        armature = chosen(context)
        layout = self.layout
        if armature is None:
            layout.label(text="Select a character, or any part of one", icon="INFO")
            return
        shown = shown_keys(armature)
        columns = {}
        for key, label, _description, heading in entries(armature):
            if key == DEFAULT:
                continue
            columns.setdefault(column_of(key, heading), []).append((key, label))
        name, kind = heading_name(armature)
        top = layout.row()
        left = top.row()
        left.alignment = "LEFT"
        left.label(text=name, icon="ARMATURE_DATA" if kind != "Monster" else "GHOST_ENABLED")
        grey = left.row()
        grey.active = False
        grey.label(text=kind)
        right = top.row()
        right.alignment = "RIGHT"
        right.operator(WW_OT_state.bl_idname, text="Default", icon="LOOP_BACK").state = DEFAULT

        picks = [c for c in PICK_COLUMNS if c in columns]
        if picks or "Mode" in columns:
            tier = layout.row()
            for heading in picks:
                self.column(tier, heading, columns[heading], shown, radio=True)
            if "Mode" in columns:
                if picks:
                    tier.separator(type="LINE")
                self.column(tier, "Mode", columns["Mode"], shown, radio=True)
        stacks = [c for c in STACK_COLUMNS if c in columns]
        if stacks:
            if picks or "Mode" in columns:
                layout.separator(type="LINE")
            tier = layout.row()
            for heading in stacks:
                self.column(tier, heading, columns[heading], shown, radio=False)
        if cues_missing(armature):
            box = layout.box()
            box.label(text="Buffs: the cues file was not found", icon="ERROR")
            box.label(text="If the export moved, choose its folder again in the Preferences")
        left = skipped(notes_of(armature))
        if left:
            box = layout.box()
            box.label(text="%d thing(s) not built (the report text has them all):" % len(left), icon="INFO")
            for line in left[:3]:
                box.label(text=line[:110])
        from ..shading import texture_limit
        layout.separator(type="LINE")
        layout.prop(context.scene, texture_limit.FREE_PROPERTY)

    @staticmethod
    def column(row, heading, items, shown, radio):
        column = row.column(align=True)
        column.label(text="Look" if heading == "Looks" else heading)
        for key, label in items:
            # Each entry in a row of its own, aligned left: its text beside its icon, not centred away from it.
            on = key in shown
            icon = ("RADIOBUT_ON" if on else "RADIOBUT_OFF") if radio or is_radio(key) else (
                "CHECKBOX_HLT" if on else "CHECKBOX_DEHLT")
            entry = column.row()
            entry.alignment = "LEFT"
            entry.operator(WW_OT_state.bl_idname, text=label, icon=icon, emboss=False).state = key


CLASSES = (WW_OT_state, WW_PT_state_list)
