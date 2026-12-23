"""The mech's paint zones: five parts, four colours each, picked on a colour wheel.

Each colour lives as a colour property on the mech's root object (`ww_dye_<part>_<zone>`). The objects of a part carry
a copy, refreshed when the colour changes, and the part's material reads that copy through an Attribute node (object) in front of the dye
group's `<zone>_DyeColor` input. A colour change therefore moves one value; no material is touched or rebuilt.
White is the identity: a zone left white changes nothing.
"""

PARTS = ("head", "torso", "legs", "thrusters", "weapon")
PART_LABELS = {"head": "Head", "torso": "Torso", "legs": "Legs", "thrusters": "Thrusters", "weapon": "Weapon"}
PART_ICONS = {"head": "USER", "torso": "ARMATURE_DATA", "legs": "BONE_DATA", "thrusters": "FORCE_WIND",
              "weapon": "TOOL_SETTINGS"}
ZONES = (0, 1, 2, 3)
ZONE_LABEL = "Paint Zone %d"
WHITE = (1.0, 1.0, 1.0, 1.0)
DYE_NODE = "NG_JaegerDye"
READER = "Dye %d"
# Slot name stem -> part. Arms and the shoulder launchers hang on the torso.
SLOT_PARTS = (("Head", "head"), ("Body", "torso"), ("Arms", "torso"), ("Shoulder", "torso"), ("Hand", "torso"),
              ("Down", "legs"), ("Aircraft", "thrusters"), ("Sword", "weapon"))


def prop_name(part, zone):
    return "ww_dye_%s_%d" % (part, zone)


def attribute_name(zone):
    return "ww_dye_%d" % zone


def part_of_slot(material_name):
    """The part a mech material name belongs to, or None."""
    for stem, part in SLOT_PARTS:
        if stem.lower() in material_name.lower():
            return part
    return None


def zone_color(root, part, zone):
    value = getattr(root, prop_name(part, zone), None)
    return tuple(value) if value is not None else WHITE


PART_MARK = "ww_mech_part"


def push(root, part, zone):
    """Copy one zone's colour onto the objects of the part, where the Attribute node reads it."""
    value = zone_color(root, part, zone)
    for obj in root.children_recursive:
        if obj.get(PART_MARK) == part:
            obj[attribute_name(zone)] = list(value)
            obj.update_tag()


def _updater(part, zone):
    def update(self, _context):
        push(self, part, zone)
    return update


def register_props():
    """The 20 colour properties on Object, shown as colour wheels; a change copies the colour to the part's objects."""
    import bpy
    for part in PARTS:
        for zone in ZONES:
            setattr(bpy.types.Object, prop_name(part, zone), bpy.props.FloatVectorProperty(
                name=ZONE_LABEL % (zone + 1), subtype="COLOR", size=4, min=0.0, max=1.0, default=WHITE,
                description="%s, %s" % (PART_LABELS[part], ZONE_LABEL % (zone + 1)),
                update=_updater(part, zone)))


def unregister_props():
    import bpy
    for part in PARTS:
        for zone in ZONES:
            if hasattr(bpy.types.Object, prop_name(part, zone)):
                delattr(bpy.types.Object, prop_name(part, zone))


def drive(obj, root, part):
    """Mark `obj` as a part object and give it the four attribute copies."""
    obj[PART_MARK] = part
    for zone in ZONES:
        name = attribute_name(zone)
        obj[name] = list(zone_color(root, part, zone))
        obj.id_properties_ui(name).update(subtype="COLOR", min=0.0, max=1.0)


def wire_material(material):
    """Attribute nodes in front of the dye group's four colour inputs. Returns True when wired."""
    tree = material.node_tree if material is not None else None
    node = tree.nodes.get(DYE_NODE) if tree is not None else None
    if node is None:
        return False
    for zone in ZONES:
        socket = node.inputs.get("%d_DyeColor" % zone)
        if socket is None:
            continue
        reader = tree.nodes.get(READER % zone)
        if reader is None:
            reader = tree.nodes.new("ShaderNodeAttribute")
            reader.name = reader.label = READER % zone
            reader.attribute_type = "OBJECT"
            reader.location = (node.location.x - 220, node.location.y - 120 * zone)
        reader.attribute_name = attribute_name(zone)
        if not socket.is_linked:
            tree.links.new(reader.outputs["Color"], socket)
    return True


def setup_part(root, part, objects):
    """Wire every object of `part`: its attribute copies, driven, and its materials' readers."""
    wired = 0
    for obj in objects:
        drive(obj, root, part)
        for slot in obj.material_slots:
            wired += bool(wire_material(slot.material))
    return wired


def reset(root, part=None):
    for p in ((part,) if part else PARTS):
        for zone in ZONES:
            setattr(root, prop_name(p, zone), WHITE)
