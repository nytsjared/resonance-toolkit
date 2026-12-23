"""Nightmare: Red -- Adam Smasher's red hologram overlay, a stackable toggle of the State list on any imported model.

The overlay is a geometry-node shell inside each part's own object: a Nodes modifier `WW_NightmareRed` (group
`GN_HologramV1`) outputs the part unchanged plus a copy of its faces in the material `WW_HologramV1`, the copy pushed
into glitch spikes along the camera's right axis. The values are Adam's (`MI_Character_AdamBuff_<variant>_CM` over its
master) whatever the model.

**On**, for one armature (a refusal changes nothing):

1. refused without an active scene camera (the spikes read it), without a compendium holding `GN_HologramV1` and
   `WW_HologramV1`, without the variant's material JSON, or when one of its three images is not in the export;
2. the group and the material appended once per file and reused after (tagged; one material for every model and
   both variants, kept with a fake user);
3. the material's images (`Main_Tex`; one `Mask` image on the four mask taps, the taps' quad sized to it), its
   `Holo` and `Mask UV` values by name from the variant's chain, the view size in whole pixels;
4. on every part object of the model that draws a base pass (its body parts and weapons; not placed effects, face
   shadow casters, distortion copies or helpers): the modifier, directly before the first `GN_Outlines` modifier
   (the outline shell then leaves the overlay alone), else before a hologram jitter, else last; its `Material`,
   `Noise` and `UV0 Attr`, and the chain's values by name. A part without a `UV0` layer is skipped and reported (every
   vertex would read the same spike hash);
5. the variant and the objects that got the modifier recorded on the armature.

**Variant.** One material per file, so picking 870009 or 870010 rewrites its values for every model with the toggle on
(870010 differs only in the rim range).

**Off** removes exactly the recorded modifiers (checked by name and group) and clears the record. The material, its
images and the groups stay in the file for the next time.

**Again** (`reapply`): after anything that rebuilds part objects or their stacks, the parts without the modifier get
it; parts that carry it are left alone.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import multi, naming, package

PROPERTY = "ww_nightmare_red"                   # on the armature: the variant on
OBJECTS = "ww_nightmare_red_objects"            # on the armature: the objects that got the modifier
MODIFIER = "WW_NightmareRed"
GROUP = "GN_HologramV1"
MATERIAL = "WW_HologramV1"
VARIANTS = ("870009", "870010")
DEFAULT_VARIANT = VARIANTS[0]
VARIANT_LABELS = {"870009": "870009", "870010": "870010 (wide rim)"}
PACKAGE = "Client/Content/Aki/Effect/Materials/MI_Character/MI_Character_AdamBuff_%s_CM"
UV0 = "UV0"
# Material nodes the addon fills.
HOLO, MASK_UV, MAIN_TEX, MASK_QUAD = "Holo", "Mask UV", "Main_Tex", "Mask Quad"
MASK_TAPS = ("Mask 00", "Mask 10", "Mask 01", "Mask 11")
VALUE_NODES = (HOLO, MASK_UV)
# JSON texture -> where it goes.
IMAGES = ("Main_Tex", "Mask", "Noise")
# Modifier inputs the addon sets itself, never from the JSON.
OWN_INPUTS = ("Material", "Noise", "UV0 Attr")
SOCKET_KINDS = {"NodeSocketFloat": "VALUE", "NodeSocketInt": "INT", "NodeSocketBool": "BOOLEAN",
                "NodeSocketVector": "VECTOR", "NodeSocketColor": "RGBA"}
OUTLINES, JITTER = "GN_Outlines", "GN_HologramJitter"
# Objects that are not a part's base pass.
NOT_PARTS = ("ww_placer", "ww_cue", "ww_combiner_source", "ww_spawner", "ww_distortion_only", "ww_helper",
             "ww_related_model")
NOT_PART_COLLECTIONS = ("WW_FaceShadowMesh", "Distortion")
NOT_PART_SUFFIXES = ("_FS", "_Distortion")
TITLE = "Nightmare: Red"


# ---------------------------------------------------------------------- the model

def variant_of(armature):
    """The variant on, or None when the toggle is off."""
    value = armature.get(PROPERTY) if armature is not None else None
    return str(value) if value else None


def is_on(armature):
    return variant_of(armature) is not None


def file_variant():
    """The variant the file's material shows: any model's that has the toggle on, else the default."""
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and is_on(obj):
            return variant_of(obj)
    return DEFAULT_VARIANT


def recorded(armature):
    try:
        return list(json.loads(armature.get(OBJECTS, "[]")))
    except ValueError:
        return []


def part_objects(armature):
    """The model's meshes that draw a base pass: body parts and weapons, in name order."""
    found = []
    for obj in armature.children_recursive:
        if obj.type != "MESH" or any(obj.get(key) for key in NOT_PARTS):
            continue
        if any(naming.strip_suffix(c.name) in NOT_PART_COLLECTIONS for c in obj.users_collection):
            continue
        if naming.strip_suffix(obj.name).endswith(NOT_PART_SUFFIXES):
            continue
        if not any(slot.material is not None for slot in obj.material_slots):
            continue
        found.append(obj)
    return sorted(found, key=lambda o: o.name)


def is_ours(modifier):
    return modifier.type == "NODES" and modifier.name == MODIFIER and modifier.node_group is not None \
        and naming.strip_suffix(modifier.node_group.name) == GROUP


def group_name_of(modifier):
    group = getattr(modifier, "node_group", None) if modifier.type == "NODES" else None
    return naming.strip_suffix(group.name) if group is not None else None


def insert_index(obj):
    """Where the modifier goes: before the first `GN_Outlines`, else before a hologram jitter, else last."""
    names = [group_name_of(m) for m in obj.modifiers]
    for wanted in (OUTLINES, JITTER):
        if wanted in names:
            return names.index(wanted)
    return len(names)


# ---------------------------------------------------------------------- sources

def compendium():
    from . import hologram
    return hologram.compendium()


def compendium_holds(path):
    """(has the group, has the material), read without appending anything."""
    with bpy.data.libraries.load(str(path), link=False) as (source, _target):
        return GROUP in source.node_groups, MATERIAL in source.materials


def chain(armature, variant):
    """The variant's material JSON over its master, or None."""
    from . import hologram
    from ..effects import effect_sources
    _model, root = hologram.model_and_root(armature)
    if root is None:
        return None
    info = effect_sources.material_info(root, PACKAGE % variant)
    return info.json


def image_files(material_json):
    """{JSON texture: file on disk or None}."""
    resolved = getattr(material_json, "resolved", {}) or {}
    return {key: resolved.get(key) for key in IMAGES}


def json_view(material_json):
    from ..core import json_read
    return json_read.with_master_defaults(material_json)


def sources(armature, variant, scene):
    """What On needs, checked before anything changes: (sources, None) or (None, why)."""
    if scene is None or scene.camera is None:
        return None, "no active scene camera (the spikes follow it); set one and pick it again"
    path = compendium()
    if path is None:
        return None, "no effect compendium chosen"
    has_group, has_material = compendium_holds(path)
    if not (has_group and has_material):
        missing = [n for n, there in ((GROUP, has_group), (MATERIAL, has_material)) if not there]
        return None, "the compendium %s has no %s (%s)" % (
            Path(path).name, " or ".join(missing), package.OLDER_COMPENDIUM)
    material_json = chain(armature, variant)
    if material_json is None or getattr(material_json, "path", None) is None:
        return None, "the export has no %s.json" % (PACKAGE % variant).rsplit("/", 1)[-1]
    files = image_files(material_json)
    missing = [key for key, found in files.items() if found is None or not Path(found).is_file()]
    if missing:
        return None, "the export lacks the texture(s) %s of %s" % (
            ", ".join("%s (%s)" % (k, material_json.textures.get(k, "unnamed")) for k in missing),
            material_json.material)
    return SimpleNamespace(compendium=path, json=material_json, view=json_view(material_json), files=files), None


# ---------------------------------------------------------------------- the file's group and material

def append_material(path):
    """The tagged material, else one of that exact name already in the file, else appended (its groups folded onto
    identical ones the file has)."""
    from . import fur
    template = multi.tagged(bpy.data.materials, MATERIAL) or bpy.data.materials.get(MATERIAL)
    if template is None:
        before_groups = {group.name: group for group in bpy.data.node_groups}
        before = set(bpy.data.materials)
        with bpy.data.libraries.load(str(path), link=False) as (_source, target):
            target.materials = [MATERIAL]
        template = next((m for m in bpy.data.materials if m not in before
                         and naming.strip_suffix(m.name) == MATERIAL), None)
        if template is None:
            return None
        for group in [g for g in bpy.data.node_groups if g.name not in before_groups]:
            original = before_groups.get(naming.strip_suffix(group.name))
            if original is not None and fur.same(original, group):
                group.user_remap(original)
                bpy.data.node_groups.remove(group)
    template[multi.APPENDED] = True
    template.use_fake_user = True
    return template


def library(path):
    """(group, material): appended once per file, reused after."""
    material = append_material(path)
    group = multi.append_groups(path, (GROUP,)).get(GROUP)
    if group is not None:
        group.use_fake_user = True
    return group, material


def load_image(path):
    from . import textures
    existing = any(textures.key(image.filepath_from_user()) == textures.key(path)
                   for image in bpy.data.images if image.source == "FILE")
    image = textures.load_image(Path(path))
    if image is not None:
        textures.apply_settings(image, Path(path), existing=existing)
    return image


def fill_material(material, found, scene, lines):
    """Images, the chain's values on `Holo` and `Mask UV`, the view size. Rewritten on every On, so a material a
    Refresh Materials replaced gets them back."""
    from . import hologram, values
    tree = material.node_tree
    nodes = tree.nodes
    images = {key: load_image(found.files[key]) for key in ("Main_Tex", "Mask")}
    if nodes.get(MAIN_TEX) is not None:
        nodes[MAIN_TEX].image = images["Main_Tex"]
    mask = images["Mask"]
    for name in MASK_TAPS:
        if nodes.get(name) is not None:
            nodes[name].image = mask
    quad = nodes.get(MASK_QUAD)
    if quad is not None and mask is not None and mask.size[0] and mask.size[1]:
        for key, size in (("Width", mask.size[0]), ("Height", mask.size[1])):
            sock = quad.inputs.get(key)
            if sock is not None and not sock.is_linked:
                values.write(sock, float(size))
    absent = [name for name in (HOLO, MASK_UV, MAIN_TEX, MASK_QUAD) + MASK_TAPS if nodes.get(name) is None]
    if absent:
        lines.append("%s: %s has no node(s) %s, not filled" % (TITLE, material.name, ", ".join(absent)))
    for name in VALUE_NODES:
        node = nodes.get(name)
        if node is not None:
            values.write_matches(node, found.view)
    write_view(material, hologram.view_values(scene))


def write_view(material, view):
    node = material.node_tree.nodes.get(MASK_UV) if material.node_tree else None
    if node is None:
        return
    for key in ("ViewSizeX", "ViewSizeY"):
        sock = node.inputs.get(key)
        if sock is not None and not sock.is_linked and key in view:
            sock.default_value = view[key]


def set_variant(variant, found=None, scene=None, lines=None):
    """The file's material at `variant`'s values; every model with the toggle on records it."""
    lines = lines if lines is not None else []
    material = multi.tagged(bpy.data.materials, MATERIAL)
    if material is None:
        return False
    if found is None:
        armature = next((o for o in bpy.data.objects if o.type == "ARMATURE" and is_on(o)), None)
        if armature is None:
            return False
        found, why = sources(armature, variant, scene or bpy.context.scene)
        if found is None:
            lines.append("%s variant %s not built: %s" % (TITLE, variant, why))
            return False
    fill_material(material, found, scene or bpy.context.scene, lines)
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and is_on(obj):
            obj[PROPERTY] = variant
    return True


# ---------------------------------------------------------------------- objects

def modifier_inputs(group):
    return {i.name: i for i in group.interface.items_tree
            if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}


def fill_modifier(modifier, view, material, noise, uv_name):
    """The plumbing inputs and the chain's values by name (vectors as xyz plus `<name> A`)."""
    from ..core import modifiers
    from . import values
    inputs = modifier_inputs(modifier.node_group)
    for name, value in (("Material", material), ("Noise", noise), ("UV0 Attr", uv_name)):
        if name in inputs:
            modifiers.set_input(modifier, inputs[name].identifier, value)
    for name, item in inputs.items():
        kind = SOCKET_KINDS.get(item.socket_type)
        if kind is None or name in OWN_INPUTS:
            continue
        value = values.value_for(SimpleNamespace(type=kind), view, name)
        if value is values.MISSING:
            continue
        if kind == "VECTOR":
            value = tuple(value)[:3]
        elif kind == "RGBA":
            value = tuple(value)[:4]
        elif kind == "BOOLEAN":
            value = bool(value)
        elif kind == "INT":
            value = int(round(value))
        else:
            value = float(value)
        modifiers.set_input(modifier, item.identifier, value)


def object_on(obj, group, material, noise, view, lines):
    """The modifier on one part; True when the part has it afterwards."""
    if any(is_ours(m) for m in obj.modifiers):
        return True
    if UV0 not in [layer.name for layer in obj.data.uv_layers]:
        lines.append("%s skipped on %s: no UV map %s (every vertex would spike alike)" % (TITLE, obj.name, UV0))
        return False
    index = insert_index(obj)
    modifier = obj.modifiers.new(MODIFIER, "NODES")
    modifier.node_group = group
    if modifier.name != MODIFIER:
        modifier.name = MODIFIER
    fill_modifier(modifier, view, material, noise, UV0)
    modifier.show_viewport = modifier.show_render = True
    obj.modifiers.move(len(obj.modifiers) - 1, index)
    from . import outlines
    outlines.sync_time(obj)             # its hologram motion follows the frame while it is on
    obj.update_tag()
    return True


def object_off(obj):
    from ..core import modifiers
    removed = 0
    for modifier in [m for m in obj.modifiers if is_ours(m)]:
        modifiers.remove(obj, modifier)
        removed += 1
    if removed:
        obj.update_tag()
    return removed


# ---------------------------------------------------------------------- on and off

def switch_on(armature, variant=None, lines=None, scene=None):
    """Nightmare: Red on (module docstring). Returns True when it is on."""
    lines = lines if lines is not None else []
    scene = scene or bpy.context.scene
    variant = variant or variant_of(armature) or file_variant()
    if variant not in VARIANTS:
        lines.append("%s not built: no variant %s" % (TITLE, variant))
        return False
    found, why = sources(armature, variant, scene)
    if found is None:
        lines.append("%s not built: %s" % (TITLE, why))
        return False
    group, material = library(found.compendium)
    if group is None or material is None:
        lines.append("%s not built: %s did not arrive from %s" % (
            TITLE, GROUP if group is None else MATERIAL, Path(found.compendium).name))
        return False
    noise = load_image(found.files["Noise"])
    fill_material(material, found, scene, lines)
    armature[PROPERTY] = variant
    on = []
    for obj in part_objects(armature):
        if object_on(obj, group, material, noise, found.view, lines):
            on.append(obj.name)
    armature[OBJECTS] = json.dumps(on)
    for other in bpy.data.objects:
        if other.type == "ARMATURE" and is_on(other):
            other[PROPERTY] = variant
    if not on:
        lines.append("%s: no part of %s could take it" % (TITLE, armature.name))
    return True


def switch_off(armature, lines=None):
    """Nightmare: Red off: the recorded modifiers removed, the record cleared."""
    if armature is None or (not is_on(armature) and OBJECTS not in armature):
        return True
    for name in recorded(armature):
        obj = bpy.data.objects.get(name)
        if obj is not None:
            object_off(obj)
    armature.pop(PROPERTY, None)
    armature.pop(OBJECTS, None)
    return True


def reapply(armature, lines=None):
    """With the toggle on: the parts that lost the modifier (a rebuilt or replaced object) get it again; the rest
    are left alone. Returns the number of parts that got it."""
    lines = lines if lines is not None else []
    if not is_on(armature):
        return 0
    group = multi.tagged(bpy.data.node_groups, GROUP)
    material = multi.tagged(bpy.data.materials, MATERIAL)
    parts = part_objects(armature)
    lacking = [o for o in parts if not any(is_ours(m) for m in o.modifiers)]
    if not lacking:
        armature[OBJECTS] = json.dumps([o.name for o in parts if any(is_ours(m) for m in o.modifiers)])
        return 0
    if group is None or material is None:
        return 0 if not switch_on(armature, variant_of(armature), lines) else len(lacking)
    found, why = sources(armature, variant_of(armature), bpy.context.scene)
    if found is None:
        lines.append("%s not put back on %d part(s): %s" % (TITLE, len(lacking), why))
        return 0
    noise = load_image(found.files["Noise"])
    added = sum(1 for obj in lacking if object_on(obj, group, material, noise, found.view, lines))
    armature[OBJECTS] = json.dumps([o.name for o in parts if any(is_ours(m) for m in o.modifiers)])
    return added


def toggle(armature, lines, variant=None):
    """The State list's entry: off when on, else on (with `variant`, else the file's)."""
    from . import see_through
    if is_on(armature):
        switch_off(armature, lines)
        see_through.refresh(armature)       # the see-through copies follow the part's material
        return False
    done = switch_on(armature, variant, lines)
    see_through.refresh(armature)
    return done


def pick_variant(armature, variant, lines):
    """A variant entry: on with it when off; the file's material switched when on."""
    from . import see_through
    if not is_on(armature):
        done = switch_on(armature, variant, lines)
        see_through.refresh(armature)
        return done
    if variant == variant_of(armature):
        return True
    found, why = sources(armature, variant, bpy.context.scene)
    if found is None:
        lines.append("%s variant %s not built: %s" % (TITLE, variant, why))
        return False
    done = set_variant(variant, found, bpy.context.scene, lines)
    see_through.refresh(armature)
    return done
