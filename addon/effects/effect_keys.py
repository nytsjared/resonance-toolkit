"""Particle material inputs over a particle's age, keyed or not.

A material input with a complete `atAge` (version-3 transforms) can be keyed over the particle's
life on the renderer's material copy. Keys on many copies make a scene slow, so:

* **Animate effect materials** (`Scene.ww_animate_materials`, off by default): on, the inputs are
  keyed where there is a timeline (notifies), one copy per placed object; off, every input gets
  one value and the copies merge back to one per (material instance, values).
* **Effect material age** (`Scene.ww_material_age`): which value "one value" is -- the file's
  `atAge.spawn` (the default) or one of its five sampled ages.
* **Remove effect material keys** -- for a scene built with keys: each keyed input gets its value
  at the chosen age (from what the copy stored when it was keyed), the keys go, and identical
  copies merge.

Only material sockets: object visibility and transform keys are not touched.
"""

import json

import bpy

AGES = (0.0, 0.25, 0.5, 0.75, 1.0)
SPAWN = "SPAWN"
CHOICES = ((SPAWN, "Spawn", "The particle's value when it is spawned (the file's atAge.spawn)"),
           ("0", "Age 0", "At normalized age 0 (after the first update)"),
           ("0.25", "Age 0.25", "A quarter through the particle's life"),
           ("0.5", "Age 0.5", "Half way through the particle's life"),
           ("0.75", "Age 0.75", "Three quarters through the particle's life"),
           ("1", "Age 1", "At the end of the particle's life"))
STORED = "ww_particle_ages"     # on a keyed copy: {"<socket>|<index>": {"spawn": v, "ages": [...]}}
KEYED = "ww_keyed"              # on a keyed copy
SPRITE_SOCKETS = ("UseSubUV", "SubImageSize", "SubImageIndex", "System Age")


def animate(ctx):
    return bool(getattr(ctx, "animate_materials", False))


def choice(ctx):
    return getattr(ctx, "material_age", SPAWN) or SPAWN


def label(value):
    return "spawn" if value == SPAWN else "age %s" % value


def at_choice(value, spawn, column):
    """One component's value at the chosen age: the spawn value, or the sample at that age
    (the spawn value when that sample is unknown)."""
    if value == SPAWN or not column:
        return spawn
    index = AGES.index(float(value))
    sample = column[index] if index < len(column) else None
    return sample if sample is not None else spawn


def stored_key(socket, index):
    return "%s|%s" % (socket, "" if index is None else index)


def parse_key(key):
    socket, _, index = key.rpartition("|")
    return socket, (int(index) if index else None)


def key_sockets(material, node, series, keyed):
    """Key {(socket, index): [(age, value)]} on the copy's group at keyed(age).
    Returns the keyed names. Linear, `SubImageIndex` constant (a cell does not blend).
    The F-curves are written whole (`sprites.key_points`) and the socket set once, to its last sample: a socket write
    sends an update through the file, and one write plus one `keyframe_insert` per key cost ~30 s on Aimisi's
    AM_Attack04 (762 copies, 75,000 keys)."""
    from . import sprites
    done = []
    tree = node.id_data                                 # the tree the socket is in (keyframe_insert keyed there)
    for (name, index), samples in sorted(series.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        socket = node.inputs.get(name)
        if socket is None or socket.is_linked or not samples:
            continue
        sprites.key_points(tree, "NODETREE", socket.path_from_id("default_value"), index or 0,
                           [(keyed(age), v) for age, v in samples])
        last = samples[-1][1]
        if index is None:
            if socket.default_value != last:
                socket.default_value = last
        elif socket.default_value[index] != last:
            socket.default_value[index] = last
        done.append(name if index is None else "%s[%d]" % (name, index))
    cell = node.inputs.get("SubImageIndex")
    sprites.linear(material.node_tree, {cell.path_from_id("default_value")}
                   if cell is not None else ())
    material[KEYED] = True
    return done


def store(material, ages):
    """What the remove operator needs: every keyed input's spawn and per-age values."""
    material[STORED] = json.dumps({stored_key(s, i): v for (s, i), v in ages.items()})


def signature_of(material, node):
    """The values that tell two copies of one MI apart: the particle and sprite inputs."""
    from . import niagara_values
    names = [n for sockets in niagara_values.PARTICLE_SOCKETS.values() for n in sockets if n]
    found = {}
    for name in names + list(SPRITE_SOCKETS):
        socket = node.inputs.get(name) if node is not None else None
        if socket is None or socket.is_linked or not hasattr(socket, "default_value"):
            continue
        value = socket.default_value
        found[name] = (tuple(round(float(v), 5) for v in value)
                       if hasattr(value, "__len__") else round(float(value), 5))
    return json.dumps(found, sort_keys=True)


def unkey(material, value):
    """Turn a keyed copy back to one value per input. Returns how many inputs were set."""
    from . import effect_materials
    from ..shading import values
    from ..animation import effect_blocks
    from . import material_share
    if material.get(material_share.SHARED):
        return unkey_shared(material, value)
    effect_blocks.unwire_attributes(material)          # inputs moved to object attributes read the material again
    node = effect_materials.group_node(material)
    done = 0
    data = json.loads(material.get(STORED) or "{}")
    for key, entry in data.items():
        name, index = parse_key(key)
        socket = node.inputs.get(name) if node is not None else None
        v = at_choice(value, entry.get("spawn"), entry.get("ages"))
        if socket is None or socket.is_linked or v is None:
            continue
        if index is None:
            values.set_socket(socket, v)
        else:
            socket.default_value[index] = v
        done += 1
    if material.node_tree is not None:
        material.node_tree.animation_data_clear()
    for prop in (KEYED, STORED):
        if prop in material:
            del material[prop]
    return done


def unkey_shared(material, value):
    """A shared copy (`material_share`): its inputs keep reading the objects' attributes, and each object's keyed
    attributes get one value, at `value`, from the values over age it carries. Returns how many inputs were set."""
    from bpy_extras import anim_utils
    from . import effect_materials, material_share
    from ..animation import effect_blocks
    node = effect_materials.group_node(material)
    done = 0
    for obj in [o for o in bpy.data.objects if any(s.material == material for s in getattr(o, "material_slots", []))]:
        data = json.loads(obj.get(material_share.OBJECT_AGES) or "{}")
        # The object's own action, and an effect block's: its keys sit in NLA strips.
        anim = obj.animation_data
        held = [(anim.action, anim.action_slot)] if anim is not None and anim.action is not None else []
        held += [(strip.action, strip.action_slot) for track in (anim.nla_tracks if anim is not None else [])
                 for strip in track.strips if strip.action is not None]
        bags = [b for b in (anim_utils.action_get_channelbag_for_slot(a, slot) for a, slot in held) if b is not None]
        for key, entry in data.items():
            name, index = parse_key(key)
            socket = node.inputs.get(name) if node is not None else None
            v = at_choice(value, entry.get("spawn"), entry.get("ages"))
            if socket is None or v is None:
                continue
            attribute = effect_blocks.attribute_name(node, socket)
            for bag in bags:
                curve = bag.fcurves.find('["%s"]' % attribute, index=index or 0)
                if curve is not None:
                    bag.fcurves.remove(curve)
            if attribute not in obj:
                continue
            if index is None:
                obj[attribute] = float(v)
            elif index < len(obj[attribute]):
                obj[attribute][index] = float(v)
            else:
                continue                                # a colour's alpha: the material's own value, not keyed
            done += 1
        if material_share.OBJECT_AGES in obj:
            del obj[material_share.OBJECT_AGES]
    for prop in (KEYED, STORED):
        if prop in material:
            del material[prop]
    return done


def draw_key(material):
    """Everything else a render reads from `material` (`material_share.shape`) with the values of its group nodes'
    free inputs, as text: two copies merge only when they draw the same. None when the copy cannot be compared."""
    from . import material_share
    shape = material_share.shape(material)
    if shape is None:
        return None
    free = tuple((node.name, socket.identifier, material_share._value(socket.default_value))
                 for node in sorted(material.node_tree.nodes, key=lambda n: n.name) if node.type == "GROUP"
                 for socket in node.inputs if not socket.is_linked and hasattr(socket, "default_value"))
    return repr((shape, free))


def collapse(materials):
    """Merge copies of one MI that draw the same into one. Returns the number
    removed."""
    from . import effect_materials
    groups = {}
    from . import material_share
    for material in materials:
        if material.get(KEYED) or material.get(material_share.SHARED):
            continue                                    # a shared copy's values are on its objects
        drawn = draw_key(material)
        if drawn is None:
            continue                                    # a copy that cannot be compared stays as it is
        key = (material.get(effect_materials.MI_PROPERTY), signature_of(material,
                                                             effect_materials.group_node(material)), drawn)
        groups.setdefault(key, []).append(material)
    removed = 0
    for (_mi, signature, _drawn), found in groups.items():
        found.sort(key=lambda m: (len(m.name), m.name))   # `WW_<MI>` before its suffixed copies
        keep = found[0]
        keep[effect_materials.PARTICLE_PROPERTY] = signature
        for other in found[1:]:
            other.user_remap(keep)
            bpy.data.materials.remove(other)
            removed += 1
    return removed


def keyed_copies():
    """The effect copies whose inputs are keyed."""
    from . import effect_materials
    return [m for m in bpy.data.materials if m.get(effect_materials.MI_PROPERTY)
            and (m.get(KEYED) or (m.node_tree is not None and m.node_tree.animation_data is not None))]


def remove_keys(value):
    """The operator's work, on every effect copy in the file. Returns (copies unkeyed,
    inputs set, copies merged)."""
    from . import effect_materials
    keyed = keyed_copies()
    inputs = sum(unkey(m, value) for m in keyed)
    merged = collapse([m for m in bpy.data.materials if m.get(effect_materials.MI_PROPERTY)])
    return len(keyed), inputs, merged


class WW_OT_remove_effect_material_keys(bpy.types.Operator):
    """Remove the keys on the placed effects' materials: each input keeps one value (at the Effect material age chosen above), and identical copies merge"""

    bl_idname = "ww.remove_effect_material_keys"
    bl_label = "Unkey Effects"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not keyed_copies():
            cls.poll_message_set("No keyed effect materials")
            return False
        return True

    def execute(self, context):
        value = getattr(context.scene, "ww_material_age", SPAWN)
        copies, inputs, merged = remove_keys(value)
        self.report({"INFO"}, "%d effect material(s) unkeyed (%d input(s) at %s), %d merged"
                              % (copies, inputs, label(value), merged))
        return {"FINISHED"}


CLASSES = (WW_OT_remove_effect_material_keys,)
