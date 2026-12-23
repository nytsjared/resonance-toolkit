"""Effect blocks: one effect system, placed on its own and retimed with NLA strips.

**The unit is one system**: one entry of an EffectGroup, i.e. one effect DataAsset (a Niagara
system with its renderers, or a mesh, decal or light DataAsset). The catalog (`catalog`) lists every system the
character's clips start (`notifies.json`: the clip's effect notifies, their groups resolved), once each, labelled
`group > system` with the clip and time where the game uses it.

**Add** places that one system through the notify placer (`notifies.run` with `pick`: the notify's transform and
group timing, the user's socket when given), from the chosen frame, into `Effects/<BP>_Blocks/<system>`. Then the
placed objects' animation (the placer's keys: visibility, transform and DataAsset curves, modifier inputs) moves into
NLA strips on a track `Block <system>` per object, held both ways, so dragging the strips (several objects selected
together in the NLA editor) retimes the effect and scaling them changes its speed. The materials' own keys (per copy,
`effect_keys`) move into strips on their node trees the same way.

Not retimed (reported): values a master reads from Scene Time inside its groups (panners, flipbooks, decals, mesh WPO)
-- they need a local-time input per master. Not built here: the artist-layer controls (Opacity, Tint,
Intensity, per master row).
"""

import json

import bpy

from ..effects import effect_sources, placer
from ..core import reroute

REGISTRY = "ww_effect_blocks"
BLOCKS_SUFFIX = "_Blocks"
TRACK = "Block %s"


def registry(armature):
    try:
        return json.loads(armature.get(REGISTRY, "{}"))
    except ValueError:
        return {}


def save(armature, found):
    armature[REGISTRY] = json.dumps(found)


_catalogs = {}
CLIP, BULLET, CUE, KPOSE = "clip", "bullet", "cue", "kpose"
SOURCE_LABELS = {CLIP: "clip", BULLET: "bullet", CUE: "buff", KPOSE: "display pose"}
CUE_LENGTH = 3.0            # s: a cue's or display-pose effect's block, when its group names no lifetime
NOT_SHOWN = ("material", "nothing")     # a cue's `contents.places` that draws no effect of its own


def export_of(armature):
    """(export root, the character's folder) of an imported character, or (None, None): the model folder's
    grandparent (`.../Suoming` for `.../Suoming/R2T1SuomingMd10011/Model`)."""
    from ..core import paths
    from ..states import state_switch
    model = state_switch.model_path_of(armature) if armature is not None else None
    root = paths.find_export_root(model) if model is not None else None
    return (root, model.parent.parent.parent) if root is not None else (None, None)


def load_json(path):
    from ..core import json_read
    try:
        return json_read.load(path)
    except (OSError, ValueError):
        return None


def cue_rows(armature, root):
    """[(cue id, cue, buff label)] of the character's cues file whose group draws an effect (not a material
    controller, which is a state, nor a screen effect), each (group, bone) once; the buff label names the buffs that
    play it ("" when none does)."""
    path = effect_sources.cues_file(armature)
    data = load_json(path) if path is not None else None
    if not isinstance(data, dict):
        return []
    names = {}
    for state in data.get("states") or []:
        for cue_id in state.get("cues") or []:
            names.setdefault(str(cue_id), state.get("name") or str(state.get("buff") or ""))
    found, seen = [], set()
    for cue in data.get("cues") or []:
        group = effect_sources.norm(cue.get("group") or "")
        if not group or effect_sources.EFFECT_FOLDER not in group or (group, cue.get("bone")) in seen:
            continue
        if str(cue.get("component") or "").startswith(effect_sources.WEAPON_PREFIX):
            continue
        if (cue.get("contents") or {}).get("places") in NOT_SHOWN:
            continue
        seen.add((group, cue.get("bone")))
        found.append((str(cue.get("id")), dict(cue, group=group), names.get(str(cue.get("id")), "")))
    return found


def kpose_rows(armature, root):
    """[(row index, row)] of the display pose's permanent effects in the character's attachments file."""
    from ..core import export_layout
    blueprint = armature.get(effect_sources.BLUEPRINT_PROPERTY) if armature is not None else None
    path = export_layout.attachments_of(root, blueprint) if blueprint and root is not None else None
    data = load_json(path) if path is not None else None
    rows = (data.get("kposeEffects") or []) if isinstance(data, dict) else []
    return [(str(n), row) for n, row in enumerate(rows) if (row or {}).get("group")]


def sources(armature):
    """Every system the character can show, once per (group, system): [dict(key, source, group, entry, name, clip,
    time, socket, asset)]. Sources: the effect notifies of the clips below the character's folder (`clip`), the
    bullets their skill notifies spawn (`bullet`), the cues file's effect cues (`cue`, a buff's) and the display
    pose's permanent effects (`kpose`). `asset` is the system's DataAsset entry (`effect_sources.asset`).

    Keys: `<clip package>|<notify index>|<notify time>|<entry index>` for a clip or a bullet (a bullet's index is
    `<notify index>.b<n>` / `.h<n><m>`; a montage numbers its own notifies and its segments' each from 0, so the
    index alone is ambiguous); `cue|<cue id>|0|<entry index>`; `kpose|<row>|0|<entry index>`.
    Cached per character and the files' versions."""
    from . import bullets, notifies
    root, under = export_of(armature)
    if root is None:
        return []
    files = notifies.stamp(root, under)
    cues_path = effect_sources.cues_file(armature)
    try:
        cues_stamp = (str(cues_path), cues_path.stat().st_mtime) if cues_path is not None else None
    except OSError:
        cues_stamp = None
    stamp = (armature.name, files, cues_stamp, armature.get(effect_sources.BLUEPRINT_PROPERTY))
    if stamp in _catalogs:
        return _catalogs[stamp]
    found, seen, groups = [], set(), {}

    def add_group(key_of, source, group, clip, time, socket):
        if group not in groups:
            groups[group] = effect_sources.resolve_group(root, group) or []
        for index, entry in enumerate(groups[group]):
            name = entry.get("name") or effect_sources.leaf(entry.get("source") or "")
            if (group, name) in seen:
                continue
            seen.add((group, name))
            found.append({"key": key_of(index), "source": source, "group": group, "entry": index, "name": name,
                          "clip": clip, "time": time, "socket": socket, "asset": entry})

    for package, animation in sorted(notifies.all_animations(root, under), key=lambda item: item[0]):
        if animation.get("role") not in ("root", "montageSegment", None) or not notifies.belongs(armature, animation):
            continue
        clip = effect_sources.leaf(package)
        rate = float(animation.get("frameRate") or 30.0)
        for notify in animation.get("notifies") or []:
            time = float(notify.get("time") or 0.0)
            if notify.get("class") in bullets.CLASSES:
                made, _lines = bullets.notifies_for(root, package, notify, rate)
                for bullet in made:
                    group = effect_sources.norm((bullet.get("effect") or {}).get("group") or "")
                    if group:
                        add_group(lambda i, b=bullet, t=time, p=package: "%s|%s|%.4f|%d" % (p, b["index"], t, i),
                                  BULLET, group, clip, time, None)
                continue
            if notify.get("kind") != notifies.EFFECT:
                continue
            effect = notify.get("effect") or {}
            group = effect_sources.norm(effect.get("group") or "")
            if group:
                add_group(lambda i, n=notify, t=time, p=package: "%s|%s|%.4f|%d" % (p, n.get("index"), t, i), CLIP,
                          group, clip, time, effect.get("socket"))
    for cue_id, cue, buff in cue_rows(armature, root):
        add_group(lambda i, c=cue_id: "%s|%s|0|%d" % (CUE, c, i), CUE, cue["group"], buff, 0.0, cue.get("bone"))
    for row_id, row in kpose_rows(armature, root):
        add_group(lambda i, r=row_id: "%s|%s|0|%d" % (KPOSE, r, i), KPOSE, effect_sources.norm(row["group"]), "",
                  0.0, row.get("socket"))
    _catalogs.clear()
    _catalogs[stamp] = found
    return found


def where_of(item):
    """Where the game uses a system, for a label: "Burst01 1.23 s", "bullet of Attack03 0.40 s", "buff Fire",
    "display pose"."""
    if item["source"] in (CLIP, BULLET):
        return "%s%s %.2f s" % ("bullet of " if item["source"] == BULLET else "", item["clip"], item["time"])
    if item["source"] == CUE:
        return "buff %s" % item["clip"] if item["clip"] else "buff"
    return SOURCE_LABELS[item["source"]]


def catalog(armature):
    """[(key, label)] of every system the character can show (`sources`), labelled `system   (group, where)`."""
    return [(item["key"], "%s   (%s, %s)" % (item["name"], effect_sources.leaf(item["group"]), where_of(item)))
            for item in sources(armature)]


def notify_of(root, key, report):
    """(package, animation, notify, pick extras) a clip or bullet key places, or None with the reason in `report`. A
    clip notify is read from its folder's notifies file, a bullet from its skill notify (`bullets.notifies_for`)."""
    from . import bullets, notifies
    package, index, time, _entry = key.split("|")
    data, note = notifies.read(root, package)
    animation = notifies.animation_of(data, package) if data else None
    parent = index.split(".")[0]
    notify = next((n for n in (animation or {}).get("notifies") or [] if str(n.get("index")) == parent
                   and abs(float(n.get("time") or 0.0) - float(time)) < 1e-3
                   and (n.get("kind") == notifies.EFFECT if parent == index else n.get("class") in bullets.CLASSES)),
                  None)
    if notify is not None and parent != index:
        made, _lines = bullets.notifies_for(root, package, notify, float(animation.get("frameRate") or 30.0))
        notify = next((b for b in made if str(b.get("index")) == index), None)
    if notify is None:
        report.append("%s: not in %s (%s)" % (key, notifies.FOLDER_FILE, note or "no such notify"))
        return None
    return package, animation, notify, {}


def synthetic_of(armature, root, key, report):
    """A cue's or display-pose effect as a one-notify clip of its own (`notifies.place`'s synthetic pick): (package,
    animation, notify, pick extras), or None with the reason in `report`. It lasts its group's lifetime (start, loop
    and end), else `CUE_LENGTH`."""
    from . import bullets, notifies
    from ..effects import ue_space
    source, row_id, _time, _entry = key.split("|")
    if source == CUE:
        row = next((c for i, c, _b in cue_rows(armature, root) if i == row_id), None)
        local = ue_space.euler_local(row.get("location"), row.get("rotation"), row.get("scale")) if row else None
        socket = row.get("bone") if row else None
    else:
        row = next((r for i, r in kpose_rows(armature, root) if i == row_id), None)
        local = ue_space.quat_local(row.get("location"), row.get("rotation"), row.get("scale")) if row else None
        socket = row.get("socket") if row else None
    if row is None:
        report.append("%s: no longer in the character's %s file" % (key, "cues" if source == CUE else "attachments"))
        return None
    if socket and ue_space.find_bone(armature, socket) is None:
        # A bone of a prop the cue's component draws on (Calbrena's wing): the block starts at the origin.
        report.append("%s: the character has no bone %s (it is a part's), so the block starts at its origin; choose "
                      "a socket to move it" % (effect_sources.leaf(row.get("group") or ""), socket))
        socket = None
    group = effect_sources.norm(row.get("group") or "")
    times = [t for t in bullets.group_times(root, group) if t]
    length = sum(times) if times else CUE_LENGTH
    package = "%s_%s" % ("Cue" if source == CUE else "Kpose", row_id)
    notify = {"index": "0", "kind": notifies.EFFECT, "class": source, "time": 0.0, "frame": 0.0, "state": False,
              "endFrame": None, "ueanim": package + notifies.UEANIM,
              "effect": {"group": group, "socket": socket, "location": None, "rotation": None, "scale": None,
                         "timing": None}}
    animation = {"notifies": [notify], "frameRate": 30.0, "length": length}
    return package, animation, notify, {"animation": animation, "key": package, "local": local, "root": root}


def home_of(armature):
    """`Effects/<BP>_Blocks` (the multi-character `_2` after it), made when missing, never emptied."""
    from types import SimpleNamespace
    from . import notifies
    from ..core import multi, naming
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    effects = placer.effects_collection(bpy.context.scene)
    suffix = placer.suffix_of(SimpleNamespace(character=character))
    return placer.collection(effects, notifies.blueprint_of(armature, character) + BLOCKS_SUFFIX + suffix,
                             empty=False)


def push_down(obj, name):
    """The object's action into an NLA strip on track `name`, held both ways, at its own frames (nothing moves)."""
    data = obj.animation_data
    action = data.action if data is not None else None
    if action is None:
        return False
    slot = data.action_slot
    first = float(action.frame_range[0])
    track = data.nla_tracks.new()
    track.name = name
    strip = track.strips.new(name, int(first), action)
    if slot is not None:
        strip.action_slot = slot
    strip.frame_start_ui = first
    strip.extrapolation = "HOLD"
    data.action = None
    return True


def add(armature, key, start, socket, report):
    """Place catalog item `key` (`sources`) from frame `start` (on `socket` when given) as a block. The block id or
    None."""
    from . import notifies
    root, _under = export_of(armature)
    if root is None:
        report.append("%s: the character's export folder is not found" % key)
        return None
    entry = key.split("|")[3]
    facts = synthetic_of(armature, root, key, report) if key.split("|")[0] in (CUE, KPOSE) \
        else notify_of(root, key, report)
    if facts is None:
        return None
    package, animation, notify, extras = facts
    group = effect_sources.norm(notify["effect"]["group"])
    entries = effect_sources.resolve_group(root, group) or []
    if int(entry) >= len(entries):
        report.append("%s: its group has no entry %s" % (effect_sources.leaf(group), entry))
        return None
    name = entries[int(entry)].get("name") or effect_sources.leaf(group)
    found = registry(armature)
    block_id, n = name, 1
    while block_id in found:
        n += 1
        block_id = "%s.%d" % (name, n)
    home = home_of(armature)
    rate = float(animation.get("frameRate") or 30.0)
    offset = start - float(notify.get("frame") or 0.0)          # the notify lands on `start`
    pick = dict(extras, index=str(notify.get("index")), time=float(notify.get("time") or 0.0), entry=int(entry),
                home=home, label=block_id, socket=socket or None)
    anim_path = str(root / (package + notifies.UEANIM))
    end = start + float(animation.get("length") or 0.0) * rate
    placed = notifies.run(armature, anim_path, (offset, end), pick=pick) or []
    placed = [o for o in placed if o is not None and o.name in bpy.data.objects]
    collection = next((c for c in home.children if c.name.startswith(block_id)), None)
    objects = list(collection.all_objects) if collection is not None else placed
    if not objects:
        report.append("%s: nothing placed (see the %s report section)" % (block_id, block_id))
        if collection is not None:
            bpy.data.collections.remove(collection)
        return None
    from ..effects import material_share
    from . import block_handle
    shared = material_share.share(objects)[2]          # copies equal but their particle values and keys: one each
    converted, kept = materials_to_attributes(objects)  # before the push: the curves join the objects' actions
    converted += shared
    material_share.share(objects)                       # again: copies whose keys only that step could move
    socket = socket or notify["effect"].get("socket")
    identity = {"kind": "effect", "group": group, "system": name, "key": key}
    entry, counts = block_handle.make_block(armature, block_id, collection if collection is not None else home,
                                            objects, socket, identity, start=start)
    entry.update(key=key, group=group)
    found[block_id] = entry
    save(armature, found)
    block_handle.forget()
    ages = len(block_handle.scene_time_systems(entry, objects))
    report.append("%s: %d material input curve(s) moved to object attributes (%d left on the materials)"
                  % (block_id, converted, kept))
    report.append("%s: %d object(s) from frame %.1f on %s; %d NLA strip(s) on track `%s`. Select its handle (%s) "
                  "to retime it in the NLA editor%s"
                  % (block_id, len(objects), start, socket or "the character's origin", counts["strips"], block_id,
                     entry["handle"],
                     "; %d object(s) age with the scene time, so a speed change moves only their start" % ages
                     if ages else ""))
    if counts["local time gn"]:
        report.append("%s: %d object(s) read the block's time in geometry nodes: a retime moves and scales it"
                      % (block_id, counts["local time gn"]))
    return block_id


def from_clip(armature, anim, report):
    """The clip's placed effects (Import Effects) as blocks: one block per notify collection
    (`Effects/<BP>_Anim/<anim>/<frame>_<group>`), each with its handle, geometry-node visibility, NLA strips and
    marker (`block_handle.make_block`). Returns the number of blocks made."""
    from . import block_handle, notifies
    from ..core import multi, naming
    scene = bpy.context.scene
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    home = notifies.action_collection(scene, armature, character, anim, False)
    if home is None:
        return 0
    found = registry(armature)
    for block_id in [b for b, e in found.items() if e.get("clip") == anim]:
        block_handle.remove_marker(found.pop(block_id))      # an earlier import of the same clip
    totals = {"windows": 0, "strips": 0, "shared trees": 0, "never shown": 0, "local time": 0, "local time gn": 0}
    made, ages = 0, 0
    members, placed = {}, set()
    for child in home.children:                         # an object linked into two notify collections: the first's
        members[child.name] = [o for o in child.all_objects if not o.get(block_handle.HANDLE) and o not in placed]
        placed.update(members[child.name])
    for child in home.children:
        objects = members[child.name]
        # Objects placement moved out of the collection: the same notify of the same clip. `ww_notify` counts the
        # notifies of one clip file, so a prop's montage inside this clip numbers its own from 1: the tag alone would
        # pull the clip's objects into the montage's block too. An object belongs to one block only.
        tags = {(o.get("ww_anim"), o.get("ww_notify")) for o in objects if o.get("ww_notify") and o.get("ww_anim")}
        objects = objects + [o for o in bpy.data.objects if o not in placed and o.get("ww_anim")
                             and (o.get("ww_anim"), o.get("ww_notify")) in tags
                             and effect_sources.leaf(o["ww_anim"]) == anim]
        placed.update(objects)
        if not objects:
            continue
        sockets = [o.get("ww_socket") for o in objects if o.get("ww_socket")]
        socket = max(set(sockets), key=sockets.count) if sockets else None
        group = next((o.get("ww_group") for o in objects if o.get("ww_group")), "")
        block_id, n = "%s %s" % (anim, child.name), 1
        while block_id in found:
            n += 1
            block_id = "%s %s.%d" % (anim, child.name, n)
        identity = {"kind": "effect", "group": group, "clip": anim, "notify": child.name}
        entry, counts = block_handle.make_block(armature, block_id, child, objects, socket, identity)
        entry.update(clip=anim, group=group, key=None)
        found[block_id] = entry
        for name, value in counts.items():
            totals[name] += value
        ages += len(block_handle.scene_time_systems(entry, objects))
        made += 1
    save(armature, found)
    block_handle.forget()
    report.append("%s: %d block(s); %d object(s) shown over a keyed window, %d never shown (hidden, no keys); %d NLA "
                  "strip(s)" % (anim, made, totals["windows"], totals["never shown"], totals["strips"]))
    if totals["shared trees"]:
        report.append("%s: %d material(s) shared between blocks keep their keys on the clip's timing"
                      % (anim, totals["shared trees"]))
    if totals["local time"]:
        report.append("%s: %d object(s) read their own block's time in their materials: a retime moves and scales it"
                      % (anim, totals["local time"]))
    if totals["local time gn"]:
        report.append("%s: %d object(s) read their own block's time in geometry nodes: a retime moves and scales it"
                      % (anim, totals["local time gn"]))
    if ages:
        report.append("%s: %d object(s) age with the scene time in geometry nodes: a retime moves their start, not "
                      "their speed" % (anim, ages))
    return made


def set_visible(armature, block_id, visible):
    """The block's Visible control: every object of it shown or hidden (`block_handle.set_visible`), its windows kept.
    Returns the number of objects it reached."""
    from . import block_handle
    found = registry(armature)
    block = found.get(block_id)
    if block is None:
        return 0
    done = sum(1 for obj in block_handle.objects_of(block) if block_handle.set_visible(obj, visible))
    block["visible"] = bool(visible)
    save(armature, found)
    return done


def set_look(armature, block_id, values, report):
    """The block's look controls (`block_look`: Intensity, Tint, Opacity) on its objects. Returns the objects reached."""
    from . import block_handle, block_look
    found = registry(armature)
    block = found.get(block_id)
    if block is None:
        return 0
    reached, wired = block_look.apply(block_handle.objects_of(block), values)
    block["look"] = {k: list(v) if isinstance(v, (tuple, list)) else float(v) for k, v in values.items()}
    save(armature, found)
    report.append("%s: look on %d object(s) (%d material(s) newly wired)%s" % (
        block_id, reached, wired, "" if reached else "; its masters have no look controls"))
    return reached


def drop_clip(armature, anim):
    """The clip's blocks out of the registry, their markers gone (their objects go with the clip's collection)."""
    from . import block_handle
    found = registry(armature)
    mine = [b for b, e in found.items() if e.get("clip") == anim]
    for block_id in mine:
        block_handle.remove_marker(found.pop(block_id))
    if mine:
        save(armature, found)
        block_handle.forget()
    return len(mine)


ATTR_PREFIX = "ww_fx_"
ATTR_ON = "ww_fx_on"
ATTR_TAG = "ww_fx_attr"                 # on a wired material node: the attribute it reads


def attribute_name(node, socket):
    safe = "".join(c if c.isalnum() else "_" for c in node.name)
    return "%s%s_%s" % (ATTR_PREFIX, safe, socket.identifier)


def wired_of(tree):
    """{attribute name: its node} of the tree's block-attribute nodes, read once per tree (each node scan costs)."""
    found = {}
    for n in tree.nodes:
        tag = n.get(ATTR_TAG)
        if tag:
            found.setdefault(tag, n)
    return found


def wire_attribute(tree, node, socket, name, wired=None):
    """`socket` reads the object's `name` property where the object has `ww_fx_on` 1 (a Mix whose A input holds the
    material's own value), so other users of the material copy keep it. One `ww_fx_on` node per tree. `wired`
    (`wired_of`, kept current here) saves a node scan per call. Idempotent.
    Every node, link and value write sends an update through the file, so the nodes are few (Aimisi's AM_Attack04:
    3,653 inputs, 15 s with four nodes and five links each)."""
    wired = wired_of(tree) if wired is None else wired
    if name in wired:
        return True
    switch = wired.get(ATTR_ON)
    if switch is None:
        switch = tree.nodes.new("ShaderNodeAttribute")
        switch.attribute_type, switch.attribute_name = "OBJECT", ATTR_ON
        switch[ATTR_TAG] = ATTR_ON
        switch.label = "Effect Block On"
        switch.location = (node.location.x - 680, node.location.y)
        wired[ATTR_ON] = switch
    value = tree.nodes.new("ShaderNodeAttribute")
    value.attribute_type, value.attribute_name = "OBJECT", name
    mix = tree.nodes.new("ShaderNodeMix")
    current = socket.default_value
    if hasattr(current, "__len__"):
        mix.data_type = "RGBA"
        mix.inputs[6].default_value = (tuple(current) + (1.0,) * 4)[:4]
        tree.links.new(value.outputs["Color"], mix.inputs[7])
        result = mix.outputs[2]
    else:
        mix.inputs[2].default_value = float(current)
        tree.links.new(value.outputs["Fac"], mix.inputs[3])
        result = mix.outputs[0]
    tree.links.new(switch.outputs["Fac"], mix.inputs[0])
    tree.links.new(result, socket)
    count = sum(1 for n in wired.values() if n.type == "MIX")
    for made in (value, mix):
        made[ATTR_TAG] = name
        made.label = socket.name or socket.identifier       # the input it drives
    mix.location = (node.location.x - 280, node.location.y - 120 * count)
    wired[name] = mix
    return True


def curve_to_objects(curve, socket, name, owners):
    """A copy of `curve` (an input's F-curve) on each of `owners` as the object property `name`, whose value starts as
    the input's own; `ww_fx_on` 1 on each. Returns nothing."""
    from bpy_extras import anim_utils
    coords = [0.0] * (2 * len(curve.keyframe_points))
    curve.keyframe_points.foreach_get("co", coords)
    modes = [0] * len(curve.keyframe_points)
    curve.keyframe_points.foreach_get("interpolation", modes)
    size = len(socket.default_value) if hasattr(socket.default_value, "__len__") else 0
    for obj in owners:
        if name not in obj:
            obj[name] = list(socket.default_value) if size else float(socket.default_value)
        obj[ATTR_ON] = 1.0
        odata = obj.animation_data or obj.animation_data_create()
        if odata.action is None:
            odata.action = bpy.data.actions.new(obj.name)
        if odata.action_slot is None:
            odata.action_slot = odata.action.slots.new(id_type="OBJECT", name=obj.name)
        obag = anim_utils.action_ensure_channelbag_for_slot(odata.action, odata.action_slot)
        path = '["%s"]' % name
        index = curve.array_index if size else 0
        if obag.fcurves.find(path, index=index) is not None:
            continue
        target = obag.fcurves.new(path, index=index)
        target.keyframe_points.add(len(modes))
        target.keyframe_points.foreach_set("co", coords)
        target.keyframe_points.foreach_set("handle_left", coords)
        target.keyframe_points.foreach_set("handle_right", coords)
        target.keyframe_points.foreach_set("interpolation", modes)
        target.update()


def materials_to_attributes(objects):
    """The block's material animation as object attributes: every animated float / colour / vector input of a group
    node in a block object's material becomes the object property `ww_fx_<node>_<socket>` (its F-curves copied into
    the object's own action, `ww_fx_on` 1 on the object) and the input reads it with an Attribute (Object) node. The
    material's action loses those curves. Animated node trees cost the viewport dearly (Kmola's R1b01_01 block:
    4.3 fps as built, 22 fps with its 27 material tracks muted); attributes on objects do not.
    Returns (curves moved, curves left on the materials)."""
    from bpy_extras import anim_utils
    moved = kept = 0
    users = {}
    for obj in objects:
        for slot in getattr(obj, "material_slots", []):
            if slot.material is not None and slot.material.node_tree is not None:
                users.setdefault(slot.material.node_tree, []).append(obj)
    mine = set(objects)
    animated = {t for t in users if t.animation_data is not None and t.animation_data.action is not None}
    if not animated:
        return 0, 0
    everyone = {}                                       # every object of the file per animated tree, built once
    for obj in bpy.data.objects:
        for slot in getattr(obj, "material_slots", []):
            tree = slot.material.node_tree if slot.material is not None else None
            if tree in animated:
                everyone.setdefault(tree, set()).add(obj)
    for tree, owners in users.items():
        if tree not in animated:
            continue
        wired = wired_of(tree)
        data = tree.animation_data
        action = data.action
        outside = everyone.get(tree, set()) - mine
        if outside:                                     # a copy other effects use too: its animation stays its own
            kept += 1
            continue
        bag = anim_utils.action_get_channelbag_for_slot(action, data.action_slot)
        for curve in list(bag.fcurves if bag is not None else []):
            if not curve.data_path.endswith(".default_value"):
                kept += 1
                continue
            try:
                socket = tree.path_resolve(curve.data_path.rsplit(".", 1)[0])
            except ValueError:
                kept += 1
                continue
            node = socket.node
            name = attribute_name(node, socket) if node.type == "GROUP" else None
            ours = name is not None and name in wired
            if socket.type not in ("VALUE", "RGBA", "VECTOR") or node.type != "GROUP" or (socket.is_linked and not ours):
                kept += 1
                continue
            wire_attribute(tree, node, socket, name, wired)
            curve_to_objects(curve, socket, name, owners)
            bag.fcurves.remove(curve)
            moved += 1
        if bag is not None and not len(bag.fcurves):
            data.action = None
    return moved, kept


def remove(armature, block_id, report):
    """The block's collection and objects (with their material copies nothing else uses), its handle and marker."""
    from . import block_handle
    found = registry(armature)
    block = found.pop(block_id, None)
    if block is None:
        return False
    collection = bpy.data.collections.get(block.get("collection") or "")
    mine = set()                                        # the block's own strip actions, removed once unused
    for holder in block_handle.holders_of(block):
        data = getattr(holder, "animation_data", None)
        for track in [t for t in (data.nla_tracks if data else []) if t.name in (block_id, TRACK % block_id)]:
            mine.update(s.action for s in track.strips if s.action is not None)
            data.nla_tracks.remove(track)
    block_handle.remove_marker(block)
    if collection is not None:
        placer.clear(collection)
        for parent in [c for c in bpy.data.collections if collection.name in c.children]:
            parent.children.unlink(collection)
        bpy.data.collections.remove(collection)
    for name in (block.get("objects") or []) + [block.get("handle") or ""]:
        obj = bpy.data.objects.get(name)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    for action in [a for a in mine if a.name in bpy.data.actions and a.users == 0]:
        bpy.data.actions.remove(action)
    save(armature, found)
    block_handle.forget()
    report.append("%s: block removed" % block_id)
    return True


def strips_of(block_id, block):
    """Every NLA strip of the block: on its handle, its objects and their materials' node trees."""
    from . import block_handle
    found = []
    for holder in block_handle.holders_of(block):
        data = getattr(holder, "animation_data", None)
        for track in [t for t in (data.nla_tracks if data else []) if t.name in (block_id, TRACK % block_id)]:
            found.extend(track.strips)
    return list({s.as_pointer(): s for s in found}.values())


def retime(armature, block_id, offset, speed, report):
    """Move the block by `offset` frames and play it `speed` times as fast, around its start: its strips, the frames
    its static values hold (`block_handle.retime`) and its marker. One edit for what are often dozens of objects."""
    from . import block_handle
    found = registry(armature)
    block = found.get(block_id)
    if block is None or speed <= 0:
        return False
    start = float(block.get("start") or 0.0)
    block_handle.retime(block_id, block, start, start + offset, 1.0 / speed)
    save(armature, found)
    report.append("%s: moved %+.1f frames, speed x%.2f" % (block_id, offset, speed))
    return True


def unwire_attributes(material):
    """Take a material's block-attribute nodes out (Unkey Effects sets one value again): each input gets
    its own value back, unlinked. Returns the inputs freed."""
    tree = material.node_tree if material is not None else None
    if tree is None:
        return 0
    mine = [n for n in tree.nodes if n.get(ATTR_TAG)]
    freed = 0
    for mix in [n for n in mine if n.type == "MIX"]:
        for link in reroute.links_from(mix.outputs[0]) + reroute.links_from(mix.outputs[2]):
            socket = link.to_socket
            own = next((n for n in mine if n.get(ATTR_TAG) == mix.get(ATTR_TAG) and n.type in ("VALUE", "RGB")), None)
            tree.links.remove(link.link)
            # The material's own value: on the Mix's A input (older blocks hold a separate Value / RGB node).
            value = own.outputs[0].default_value if own is not None else                 mix.inputs[6 if mix.data_type == "RGBA" else 2].default_value
            socket.default_value = value[:len(socket.default_value)] if hasattr(value, "__len__") else value
            freed += 1
    names = {n.get(ATTR_TAG) for n in mine} - {ATTR_ON}
    for node in mine:
        tree.nodes.remove(node)
    reroute.prune(tree)
    drop_object_curves(material, names)
    return freed


def drop_object_curves(material, names):
    """The `ww_fx_*` curves `materials_to_attributes` moved onto the objects that wear `material`, and their
    properties: nothing reads them once the material is unwired (left, they would stay keyed in the Graph Editor).
    `ww_fx_on` goes when the object has no other moved curve."""
    if not names:
        return
    from bpy_extras import anim_utils
    paths = {'["%s"]' % name for name in names}
    for obj in bpy.data.objects:
        if not any(s.material == material for s in getattr(obj, "material_slots", [])):
            continue
        data = obj.animation_data
        bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)             if data is not None and data.action is not None else None
        for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path in paths]:
            bag.fcurves.remove(curve)
        for name in names:
            if name in obj:
                del obj[name]
        left = [c for c in (bag.fcurves if bag is not None else []) if c.data_path.startswith('["%s' % ATTR_PREFIX)]
        if not left and ATTR_ON in obj:
            del obj[ATTR_ON]
