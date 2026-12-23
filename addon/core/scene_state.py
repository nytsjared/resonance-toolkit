"""The scene's settings as they are, to put back when a long job is cancelled (`core/steps.py on_cancel`).

Kept: the scene's own settings (its custom and add-on properties, frame range, render, EEVEE and colour settings, its
world and camera), the custom properties and hide switches of every world, collection and object already in the file,
and each view layer's collection switches (excluded, hidden, held out). What the job made itself is removed by the
runner; this covers what it changed on what was already there.
"""

import bpy

STRUCTS = ("render", "eevee", "view_settings", "display_settings")
SCENE_POINTERS = ("world", "camera")
HIDE = ("hide_viewport", "hide_render", "hide_select")
LAYER_SWITCHES = ("exclude", "hide_viewport", "holdout", "indirect_only")


def plain(value):
    """`value` with ID property groups and arrays turned into plain Python, so later changes don't reach it."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if hasattr(value, "to_list"):
        return value.to_list()
    return value


def custom(block):
    return {key: plain(block[key]) for key in block.keys()}


def settings(struct):
    """The writable plain settings of an RNA struct: {name: value}."""
    found = {}
    for prop in struct.bl_rna.properties:
        if prop.is_readonly or prop.type not in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"):
            continue
        try:
            value = getattr(struct, prop.identifier)
        except (AttributeError, TypeError):
            continue
        if getattr(prop, "is_array", False):
            value = tuple(value)
        elif isinstance(value, set):
            value = set(value)
        found[prop.identifier] = value
    return found


def put_settings(struct, found):
    now = settings(struct)
    for name, value in found.items():
        if name in now and now[name] != value:
            try:
                setattr(struct, name, value)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass


def put_custom(block, found):
    for key in [k for k in block.keys() if k not in found]:
        try:
            del block[key]
        except (KeyError, TypeError):
            pass
    for key, value in found.items():
        try:
            if key not in block or plain(block[key]) != value:
                block[key] = value
        except (TypeError, ValueError):
            pass


def layer_switches(layer):
    found = {}
    todo = [layer.layer_collection]
    while todo:
        item = todo.pop()
        found[item.name] = {name: getattr(item, name) for name in LAYER_SWITCHES}
        todo.extend(item.children)
    return found


def put_layer_switches(layer, found):
    todo = [layer.layer_collection]
    while todo:
        item = todo.pop()
        values = found.get(item.name)
        for name, value in (values or {}).items():
            if getattr(item, name) != value:
                try:
                    setattr(item, name, value)
                except (AttributeError, TypeError, RuntimeError):
                    pass
        todo.extend(item.children)


def remember(scene):
    """The settings now. Returns a function that puts them back (on what still exists)."""
    kept_scene = {"custom": custom(scene), "settings": settings(scene),
                  "structs": {name: settings(getattr(scene, name)) for name in STRUCTS},
                  "pointers": {name: getattr(scene, name) for name in SCENE_POINTERS},
                  "layers": {layer.name: layer_switches(layer) for layer in scene.view_layers}}
    blocks = []
    for collection in (bpy.data.worlds, bpy.data.collections, bpy.data.objects):
        for block in collection:
            blocks.append((block, custom(block), {name: getattr(block, name) for name in HIDE if hasattr(block, name)}))

    def put_back():
        put_custom(scene, kept_scene["custom"])
        put_settings(scene, kept_scene["settings"])
        for name, found in kept_scene["structs"].items():
            put_settings(getattr(scene, name), found)
        for name, value in kept_scene["pointers"].items():
            try:
                if getattr(scene, name) != value:
                    setattr(scene, name, value)
            except (ReferenceError, TypeError, AttributeError):
                pass
        for layer in scene.view_layers:
            found = kept_scene["layers"].get(layer.name)
            if found is not None:
                put_layer_switches(layer, found)
        for block, found, hides in blocks:
            try:
                put_custom(block, found)
                for name, value in hides.items():
                    if getattr(block, name) != value:
                        setattr(block, name, value)
            except ReferenceError:              # removed by the job: nothing to put back
                continue
    return put_back


# -- hidden while a job builds ------------------------------------------------------------------------------------
# Between the steps of a job Blender redraws the viewport; what the job is still building would be drawn (and its
# materials compiled) at every pause. These keep it out of view until it is complete.

def _walk(layer_collection):
    todo = [layer_collection]
    while todo:
        item = todo.pop()
        if item is None:
            continue
        yield item
        todo.extend(item.children)


def find_layer_collection(view_layer, collection):
    return next((item for item in _walk(view_layer.layer_collection) if item.collection == collection), None)


class Hidden:
    """`collection` hidden in the viewport of each of the scene's view layers until `show` puts back each layer's own
    switch and shows the collections made inside it meanwhile (Blender hides a collection made under a hidden one)."""

    def __init__(self, scene, collection):
        self.collection = collection
        self.before = {c.session_uid for c in bpy.data.collections}
        self.layers = []
        for layer in scene.view_layers:
            found = find_layer_collection(layer, collection)
            if found is not None:
                self.layers.append((layer, found.hide_viewport))
                if not found.hide_viewport:
                    found.hide_viewport = True

    def show(self):
        for layer, was in self.layers:
            try:
                top = find_layer_collection(layer, self.collection)
            except ReferenceError:              # cancelled: the collection is gone
                continue
            if top is None:
                continue
            for item in _walk(top):
                if item is top:
                    if item.hide_viewport != was:
                        item.hide_viewport = was
                elif item.collection.session_uid not in self.before and item.hide_viewport:
                    item.hide_viewport = False


class Holding:
    """A collection hidden in the viewport, made the active one of `view_layer` while a job imports: an importer links
    what it makes to the active collection. `close` makes the earlier active collection active again, moves anything
    still in this one there (where a run at once leaves it) and removes this one."""

    def __init__(self, view_layer, name):
        self.layer = view_layer
        self.before = view_layer.active_layer_collection.collection
        self.collection = bpy.data.collections.new(name)
        view_layer.layer_collection.collection.children.link(self.collection)
        found = view_layer.layer_collection.children.get(self.collection.name)
        found.hide_viewport = True
        view_layer.active_layer_collection = found

    def close(self):
        if self.collection is None:
            return
        try:
            found = find_layer_collection(self.layer, self.before)
            if found is not None:
                self.layer.active_layer_collection = found
        except ReferenceError:                  # the view layer or the earlier collection went with a cancel
            pass
        try:
            for obj in list(self.collection.objects):
                if self.before is not None and self.before.objects.get(obj.name) is None:
                    self.before.objects.link(obj)
            bpy.data.collections.remove(self.collection)
        except ReferenceError:
            pass
        self.collection = None
