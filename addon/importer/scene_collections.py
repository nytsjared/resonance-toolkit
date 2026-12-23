"""Put back the setup scene's own collections when one was deleted (Update Scene Dependencies).

The template scene of the shader .blend holds the scene's collections (`Characters` with `Bangs` and
`WW_FaceShadowMesh`, `Distortion`, `WW_AlwaysFront`, `FacePanel` with its two children) and what each
view layer excludes of them. Deleting one in the Outliner either moves its contents to its parent (Delete) or removes
them too (Delete Hierarchy). For every template collection the scene no longer has:

* it is made again under the template's parent (that parent first, when it is gone too);
* its template children that still exist elsewhere move back into it, and the things the addon put in it: the
  character collections into `Characters`, the `<Char>_Bangs` objects into `Bangs`, the face-shadow lights and
  `_FS` casters into `WW_FaceShadowMesh`, the distortion shells into `Distortion`, the objects the front layer moved
  into `WW_AlwaysFront`, and the template's own objects by name;
* each view layer excludes, holds out and uses it indirectly as the template does; a character collection is excluded
  where the template's `Main` was;
* the face-shadow lights' light linking points at `Characters` again.

`Main` is not made again: it became the first character's `<Char>_Main`. A face-panel collection (`FacePanel` and its
two children) is made again only when some of its own objects are still in the file; when Delete Hierarchy took them,
Setup Face Panel appends the panel anew. Only the setup scene is checked (the template scene's name, or a scene that
still has one of its collections).
Objects Delete Hierarchy removed are gone; the report names what could not come back.
"""

import bpy

from ..core import naming
from . import finish

MAIN = finish.TEMPLATE_MAIN
FACE_PANEL = "FacePanel"
# The old black-hole layer's collection and its children: the black-hole conversion removes them, so they are never
# made again.
OLD_BLACK_HOLE = "EffectSpace"
BANGS_SUFFIX = "_" + finish.BANGS_PART
CASTER_SUFFIX = "_FS"


class Template:
    """The template scene's collections: {name: parent name}, {name: [object names]}, and per view layer
    {name: (exclude, holdout, indirect only)}; the names without Blender's suffixes."""

    def __init__(self):
        self.parent, self.objects, self.flags, self.order = {}, {}, {}, []


def read_template(shader_blend):
    """The template scene, read through a link so nothing lands in the file. None when it cannot be read."""
    from ..core.prechecks import TEMPLATE_SCENE
    template = Template()
    from ..core import linked
    before = linked.begin(shader_blend)     # what the file links already stays
    try:
        with bpy.data.libraries.load(str(shader_blend), link=True) as (source, target):
            if TEMPLATE_SCENE not in source.scenes:
                return None
            target.scenes = [TEMPLATE_SCENE]
        scene = target.scenes[0]

        def walk(collection, parent):
            for child in collection.children:
                name = naming.strip_suffix(child.name)
                template.parent[name] = parent
                template.objects[name] = [naming.strip_suffix(o.name) for o in child.objects]
                template.order.append(name)
                walk(child, name)
        walk(scene.collection, None)

        def layer_flags(layer, out):
            for child in layer.children:
                out[naming.strip_suffix(child.name)] = (child.exclude, child.holdout, child.indirect_only)
                layer_flags(child, out)
            return out
        for view_layer in scene.view_layers:
            template.flags[view_layer.name] = layer_flags(view_layer.layer_collection, {})
    finally:
        linked.end(before)
    return template


def find(scene, name):
    return naming.find(scene.collection.children_recursive, name)


def contents(scene, name, template):
    """(objects, collections) of the scene that belong in the template collection `name`."""
    from ..shading import distortion, face_shadow
    from ..effects import front_layer
    objects, collections = [], []
    listed = {o for names in template.objects.values() for o in names}
    for obj in scene.objects:
        stem = naming.strip_suffix(obj.name)
        if stem in listed:
            # An object the template holds goes back where the template holds it, and nowhere else.
            if stem in template.objects.get(name, ()):
                objects.append(obj)
        elif name == finish.TEMPLATE_BANGS and obj.type == "MESH" and stem.endswith(BANGS_SUFFIX):
            objects.append(obj)
        elif name == face_shadow.COLLECTION and (stem in face_shadow.LIGHTS or stem.endswith(CASTER_SUFFIX)):
            objects.append(obj)
        elif name == distortion.COLLECTION and any(
                m.type == "NODES" and m.node_group is not None
                and naming.strip_suffix(m.node_group.name) == distortion.WPO_GROUP for m in obj.modifiers):
            objects.append(obj)
        elif name == front_layer.FRONT_COLLECTION and obj.get(front_layer.HOME):
            objects.append(obj)
    for collection in scene.collection.children_recursive:
        stem = naming.strip_suffix(collection.name)
        if template.parent.get(stem) == name:
            collections.append(collection)
        elif name == finish.CHARACTERS and collection.get(finish.CHARACTER_TAG):
            collections.append(collection)
    return objects, collections


def apply_flags(scene, collection, flags):
    """`collection`'s exclude / holdout / indirect only in every view layer, from {view layer: (e, h, i)}."""
    for view_layer in scene.view_layers:
        layer = finish.layer_for(view_layer.layer_collection, collection)
        wanted = flags.get(view_layer.name)
        if layer is None or wanted is None:
            continue
        layer.exclude, layer.holdout, layer.indirect_only = wanted


def restore(scene, report, shader_blend=None):
    """Make every missing template collection again (see the module text). Returns the names made."""
    from ..core import prefs
    shader_blend = shader_blend or prefs.shader_blend()
    if shader_blend is None:
        report.warn("setup", "no shader .blend is set, so the scene's collections were not checked")
        return []
    template = read_template(shader_blend)
    if template is None:
        report.warn("setup", "the shader .blend has no template scene, so the scene's collections were not checked")
        return []
    from ..core.prechecks import TEMPLATE_SCENE
    if not naming.same(scene.name, TEMPLATE_SCENE) and not any(find(scene, n) for n in template.order if n != MAIN):
        return []           # not a setup scene: nothing of ours to put back
    made, gone = [], []
    face_panel_names = {n for n, p in template.parent.items() if n == FACE_PANEL or p == FACE_PANEL}
    present = {naming.strip_suffix(o.name) for o in scene.objects}
    for name in template.order:
        if name == MAIN or find(scene, name) is not None:
            continue
        if name == OLD_BLACK_HOLE or template.parent.get(name) == OLD_BLACK_HOLE:
            continue        # the old black-hole layer: not made again, the shader file's install script removes it
        own = template.objects.get(name, ())
        if name in face_panel_names and own and not any(o in present for o in own):
            gone.append("%s (its objects were deleted; Setup Face Panel appends the panel again)" % name)
            continue
        parent_name = template.parent.get(name)
        parent = scene.collection if parent_name is None else find(scene, parent_name)
        if parent is None:
            continue        # its parent could not be made either
        collection = bpy.data.collections.new(name)
        parent.children.link(collection)
        objects, children = contents(scene, name, template)
        for obj in objects:
            finish.move(obj, collection)
        for child in children:
            if child is not collection and not any(child is a for a in collection.children_recursive):
                finish.unlink_elsewhere(scene, child, collection)
        flags = {layer: values[name] for layer, values in template.flags.items() if name in values}
        apply_flags(scene, collection, flags)
        for child in collection.children:
            stem = naming.strip_suffix(child.name)
            if any(stem in values for values in template.flags.values()):
                apply_flags(scene, child, {layer: values[stem] for layer, values in template.flags.items()
                                           if stem in values})
            elif child.get(finish.CHARACTER_TAG):
                excluded = list(scene.get(finish.MAIN_EXCLUDED, ()))
                apply_flags(scene, child, {layer: (layer in excluded, False, False) for layer in template.flags})
        made.append("%s (%d object(s), %d collection(s) put back)" % (name, len(objects), len(children)))
    relink_lights(scene, report)
    if made:
        report.warn("setup", "scene collection(s) made again: %s" % "; ".join(made))
    if gone:
        report.warn("setup", "not made again: %s" % "; ".join(gone))
    return [m.split(" (")[0] for m in made]


def relink_lights(scene, report):
    """The face-shadow lights reach `Characters` again (their blocker collection; their receiver is
    `WW_FSM_Receivers` once it has members, `Characters` until then)."""
    from ..shading import face_shadow
    characters = find(scene, finish.CHARACTERS)
    if characters is None:
        return 0
    done = 0
    for name in face_shadow.LIGHTS:
        obj = naming.find(scene.objects, name)
        linking = getattr(obj, "light_linking", None)
        if linking is None:
            continue
        if linking.receiver_collection is None:
            linking.receiver_collection = characters
            done += 1
        if linking.blocker_collection is None:
            linking.blocker_collection = characters
            done += 1
    _members, moved = face_shadow.sync_receivers(scene)
    done += len(moved)
    if done:
        report.note("setup: the face-shadow lights reach %s again" % characters.name)
    return done
