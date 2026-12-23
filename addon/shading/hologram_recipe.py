"""The hologram's nodes: the compendium's two frames, `Hologram` and `Hologram Outline`, read as a recipe, checked,
and rebuilt in a material.

**Reading.** The compendium's material `Compendium` is linked, its two frames copied into plain data (each node's
type, label, group, settings, unlinked input values, closure items and pairing, the image's file, and the frame's
inner links), and the library is removed again, so nothing of the compendium stays.

**Checking** against `data/hologram_recipe.json`, the frames as the mode expects them: node names and types, labels,
groups, settings, closure items and pairing, the image's colour space, the inner links, and no link leaving a frame.
Values are not checked. A recipe that fails refuses the whole mode, before anything changes.

**Groups.** The ten groups the nodes use come in through `multi.append_groups`, reused when the file has them.

**Building** one role's nodes of a frame in a material, inside a frame of the same label, names kept (the wiring finds
them by name): the closure pair first, then its items, then values and links.
"""

import json
from pathlib import Path

import bpy

from ..core import naming

MATERIAL = "Compendium"
FRAMES = ("Hologram", "Hologram Outline")
GROUPS = ("NG_HologramRT3", "NG_HologramScan", "NG_HologramRT0", "NG_DitherCell", "NG_DitherTable3x3",
          "NG_DitherKeep", "NG_FlatCharacterClip", "NG_HologramClip", "NG_HologramApply", "GN_HologramJitter")
TABLE = Path(__file__).resolve().parents[1] / "data" / "hologram_recipe.json"
# Node properties that are layout or bookkeeping, not settings.
NOT_SETTINGS = {"location", "width", "height", "dimensions", "select", "show_options", "show_preview", "show_texture",
                "hide", "mute_dummy", "location_absolute", "is_active_output", "color", "use_custom_color",
                "bl_idname", "rna_type", "bl_label", "bl_description", "bl_icon", "bl_static_type",
                "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default", "bl_height_min",
                "bl_height_max", "type", "internal_links", "inputs", "outputs", "parent", "node_tree", "image_user",
                "layer", "view", "warning_propagation", "color_tag", "panel_states", "active_input_index",
                "active_output_index", "paired_output", "image", "name", "label", "mute", "define_signature"}
CLOSURES = ("NodeClosureInput", "NodeClosureOutput", "NodeEvaluateClosure")


def expected():
    return json.loads(TABLE.read_text(encoding="utf-8"))["frames"]


def plain(value):
    if hasattr(value, "__len__") and not isinstance(value, str):
        return [plain(v) for v in value]
    return value


def socket(node, key, output=False):
    """A node's socket by identifier, else by name, among the enabled ones."""
    sockets = [s for s in (node.outputs if output else node.inputs) if s.enabled and s.type != "CUSTOM"]
    found = next((s for s in sockets if s.identifier == key), None) or next((s for s in sockets if s.name == key), None)
    if found is None:
        raise KeyError("%s: no %s %r" % (node.name, "output" if output else "input", key))
    return found


def set_socket(sock, value):
    kind = sock.type
    if kind == "RGBA":
        value = tuple(float(v) for v in value) if hasattr(value, "__len__") else (value, value, value, 1.0)
        value = value + (1.0,) if len(value) == 3 else value
    elif kind == "VECTOR":
        value = tuple(float(v) for v in value)[:3] if hasattr(value, "__len__") else (value, value, value)
    elif kind == "VALUE":
        value = float(value)
    elif kind == "BOOLEAN":
        value = bool(value)
    elif kind == "INT":
        value = int(value)
    sock.default_value = value


# ---------------------------------------------------------------------- reading

def copy_frames(material):
    """The two frames of the linked material as plain data, and what is wrong with their shape."""
    tree = material.node_tree
    recipe = {"frames": {}, "image": None, "errors": []}
    for name in FRAMES:
        frame = tree.nodes.get(name)
        if frame is None or frame.bl_idname != "NodeFrame":
            recipe["errors"].append("frame %s missing in the compendium" % name)
            continue
        kids = [n for n in tree.nodes if n.parent == frame]
        if not kids:
            recipe["errors"].append("frame %s is empty" % name)
            continue
        x0, y0 = min(n.location[0] for n in kids), max(n.location[1] for n in kids)
        nodes = {}
        for node in kids:
            entry = {"idname": node.bl_idname, "label": node.label,
                     "tree": naming.strip_suffix(node.node_tree.name) if getattr(node, "node_tree", None) else None,
                     "loc": (node.location[0] - x0, node.location[1] - y0), "width": node.width, "settings": {},
                     "inputs": {}, "out": None, "items": None, "pair": None}
            for prop in node.bl_rna.properties:
                if prop.identifier in NOT_SETTINGS or prop.type in ("POINTER", "COLLECTION"):
                    continue
                try:
                    value = getattr(node, prop.identifier)
                except AttributeError:
                    continue
                if isinstance(value, (int, float, str, bool)):
                    entry["settings"][prop.identifier] = value
            for sock in node.inputs:
                if sock.enabled and hasattr(sock, "default_value") and sock.type != "CUSTOM":
                    entry["inputs"][sock.identifier] = plain(sock.default_value)
            if node.bl_idname == "ShaderNodeValue":
                entry["out"] = float(node.outputs[0].default_value)
            if node.bl_idname in CLOSURES:
                entry["items"] = ([(i.socket_type, i.name) for i in getattr(node, "input_items", [])],
                                  [(i.socket_type, i.name) for i in getattr(node, "output_items", [])],
                                  bool(getattr(node, "define_signature", False)))
                paired = getattr(node, "paired_output", None)
                entry["pair"] = paired.name if paired else None
            if node.bl_idname == "ShaderNodeTexImage" and node.image is not None:
                image = node.image
                entry["image"] = {"name": image.name, "colorspace": image.colorspace_settings.name,
                                  "alpha_mode": image.alpha_mode,
                                  "filepath": bpy.path.abspath(image.filepath, library=image.library)
                                  if image.filepath else ""}
                recipe["image"] = recipe["image"] or entry["image"]
            nodes[node.name] = entry
        links = []
        for link in tree.links:
            if link.from_node.name in nodes and link.to_node.name in nodes:
                a = link.from_socket.name if link.from_node.bl_idname == "ShaderNodeGroup" else link.from_socket.identifier
                b = link.to_socket.name if link.to_node.bl_idname == "ShaderNodeGroup" else link.to_socket.identifier
                links.append((link.from_node.name, a, link.to_node.name, b))
        outside = sum(1 for link in tree.links if (link.from_node.name in nodes) != (link.to_node.name in nodes))
        recipe["frames"][name] = {"label": frame.label, "nodes": nodes, "links": sorted(links),
                                  "outside_links": outside, "label_size": frame.label_size}
    return recipe


def same_file(library, path):
    return Path(bpy.path.abspath(library.filepath)).resolve() == Path(path).resolve()


def drop_empty_libraries(path):
    """A library entry for `path` that holds nothing: an append leaves one, and a later link would land in it and stay.
    A library the file still uses is left alone."""
    for library in [lib for lib in bpy.data.libraries if same_file(lib, path)]:
        holds = any(block.library == library for collection in (bpy.data.materials, bpy.data.node_groups,
                                                                 bpy.data.images, bpy.data.objects, bpy.data.meshes,
                                                                 bpy.data.textures, bpy.data.collections)
                    for block in collection)
        if not holds:
            bpy.data.libraries.remove(library)


def read(compendium):
    """The recipe from the compendium, through a link that is removed again."""
    drop_empty_libraries(compendium)
    before = set(bpy.data.libraries)
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            if MATERIAL not in source.materials:
                return {"frames": {}, "image": None, "errors": ["the compendium has no material %s" % MATERIAL]}
            target.materials = [MATERIAL]
        material = target.materials[0]
        if material is None or material.node_tree is None:
            return {"frames": {}, "image": None, "errors": ["the material %s did not load" % MATERIAL]}
        return copy_frames(material)
    finally:
        for library in [lib for lib in bpy.data.libraries if lib not in before]:
            bpy.data.libraries.remove(library)


def check(recipe):
    """What is wrong with the recipe's shape: [] when the mode can use it."""
    errors = list(recipe.get("errors", []))
    for name, wanted in expected().items():
        frame = recipe["frames"].get(name)
        if frame is None:
            continue
        if frame["label"] != name:
            errors.append("frame %s labelled %r" % (name, frame["label"]))
        errors += ["extra node %s in %s" % (n, name) for n in sorted(set(frame["nodes"]) - set(wanted["nodes"]))]
        for node_name, want in wanted["nodes"].items():
            have = frame["nodes"].get(node_name)
            if have is None:
                errors.append("missing node %s" % node_name)
                continue
            if have["idname"] != want["idname"]:
                errors.append("%s: type %s, not %s" % (node_name, have["idname"], want["idname"]))
                continue
            if have["label"] != want["label"]:
                errors.append("%s: label %r, not %r" % (node_name, have["label"], want["label"]))
            if want["tree"] and have["tree"] != want["tree"]:
                errors.append("%s: group %s, not %s" % (node_name, have["tree"], want["tree"]))
            for key, value in want["settings"].items():
                if have["settings"].get(key) != value:
                    errors.append("%s: %s is %r, not %r" % (node_name, key, have["settings"].get(key), value))
            if want["idname"] in ("NodeClosureOutput", "NodeEvaluateClosure"):
                items = have["items"]
                if not items or [list(x) for x in items[0]] != [list(x) for x in want["in_items"]] \
                        or [list(x) for x in items[1]] != [list(x) for x in want["out_items"]] or items[2]:
                    errors.append("%s: closure items %s" % (node_name, items))
            if want["idname"] == "NodeClosureInput" and have["pair"] != want["pair"]:
                errors.append("%s: paired with %s, not %s" % (node_name, have["pair"], want["pair"]))
            if want["idname"] == "ShaderNodeTexImage":
                # The compendium may hold no image: the mask comes from the export, as every texture does.
                image = have.get("image")
                if image is not None and (image["colorspace"] != "sRGB" or image["alpha_mode"] != "CHANNEL_PACKED"):
                    errors.append("%s: image colour space %s, alpha %s" % (node_name, image["colorspace"],
                                                                          image["alpha_mode"]))
        if sorted(map(tuple, frame["links"])) != sorted(map(tuple, wanted["links"])):
            errors.append("the links of %s differ" % name)
        if frame["outside_links"]:
            errors.append("%s has %d link(s) leaving the frame" % (name, frame["outside_links"]))
    return errors


def groups(compendium, report=None):
    """{name: group} of the ten groups, appended once and reused; the names missing from the compendium."""
    from ..core import multi
    found = multi.append_groups(compendium, GROUPS, report)
    drop_empty_libraries(compendium)
    return found, [name for name in GROUPS if name not in found]


# ---------------------------------------------------------------------- building

def build(material, frame_name, names, recipe, anchor, groups_found):
    """The role's nodes `names` of the recipe frame, in a frame of the same label in `material`. Returns {name: node}."""
    tree = material.node_tree
    wanted = recipe["frames"][frame_name]
    frame = tree.nodes.new("NodeFrame")
    frame.name = frame.label = frame_name
    frame.label_size = wanted["label_size"]
    others = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    x = anchor.location[0] - 1400.0 if anchor is not None else min([n.location[0] for n in others] or [0.0])
    y = min([n.location[1] for n in others] or [0.0]) - 900.0
    made = {}
    for name in names:
        entry = wanted["nodes"][name]
        node = tree.nodes.new(entry["idname"])
        node.name, node.label = name, entry["label"]
        node.parent = frame
        node.location = (x + entry["loc"][0], y + entry["loc"][1])
        node.width = entry["width"]
        for key, value in entry["settings"].items():
            try:
                setattr(node, key, value)
            except (AttributeError, TypeError, ValueError):
                pass                # a read-only setting the type already has
        if entry["tree"]:
            node.node_tree = groups_found.get(entry["tree"])
        made[name] = node
    for name in names:              # the closure: pair first, then its items
        entry = wanted["nodes"][name]
        if entry["idname"] == "NodeClosureInput" and entry["pair"] in made:
            made[name].pair_with_output(made[entry["pair"]])
    for name in names:
        entry = wanted["nodes"][name]
        if entry["idname"] in ("NodeEvaluateClosure", "NodeClosureOutput") and entry["items"]:
            made[name].define_signature = False
            for kind, item in entry["items"][0]:
                made[name].input_items.new(kind, item)
            for kind, item in entry["items"][1]:
                made[name].output_items.new(kind, item)
    for name in names:
        entry, node = wanted["nodes"][name], made[name]
        for identifier, value in entry["inputs"].items():
            sock = next((s for s in node.inputs if s.identifier == identifier), None)
            if sock is not None and hasattr(sock, "default_value") and not sock.is_linked:
                try:
                    set_socket(sock, value)
                except (TypeError, ValueError):
                    pass            # a socket the closure items changed
        if entry["out"] is not None:
            node.outputs[0].default_value = entry["out"]
    for from_name, from_key, to_name, to_key in wanted["links"]:
        if from_name in made and to_name in made:
            tree.links.new(socket(made[from_name], from_key, output=True), socket(made[to_name], to_key))
    return made
