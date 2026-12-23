"""Append the template scene, bring the user's prepared scene into it, and make it the active one.

The scene that was active stays in the file as it was, and what the user prepared in it comes along (`bring`): its
collections and loose objects are linked into `WW_Scene` (the same objects, not copies), and its camera, world,
frame range, frame rate, resolution and output path are taken over. The template's render engine, view layers and
compositor stay: the look needs them. A file that already holds `WW_Scene` imports into it: nothing is appended, and
the templates the first character left are used.
"""

import bpy

from ..core import naming
from ..core.context import SetupError
from ..core.prechecks import TEMPLATE_SCENE

COMPOSITOR_GROUP = "WW_Compositor"
VIEW_LAYERS = ("Complete",)


def _windows():
    return [window for manager in bpy.data.window_managers for window in manager.windows]


def append_template_scene(ctx):
    """Append `WW_Scene` by name (data API, not link).

    The scene is identified by the before/after diff rather than by name, so a `.001`
    suffix cannot lose it.
    """
    before = set(bpy.data.scenes.keys())
    with bpy.data.libraries.load(str(ctx.shader_blend), link=False) as (source, target):
        if TEMPLATE_SCENE not in source.scenes:
            raise SetupError("%s holds no scene named %s"
                             % (ctx.shader_blend, TEMPLATE_SCENE))
        target.scenes = [TEMPLATE_SCENE]

    appended = [s for s in bpy.data.scenes if s.name not in before]
    if len(appended) != 1:
        raise SetupError("appending %s produced %d scenes, expected 1"
                         % (TEMPLATE_SCENE, len(appended)))

    scene = appended[0]
    if scene.name != TEMPLATE_SCENE:
        ctx.report.warn("setup", "the appended scene is named %s, not %s"
                                 % (scene.name, TEMPLATE_SCENE))
    return scene


def activate(ctx, scene):
    """Make the template scene active in every window. The scene that was active stays in the file, untouched:
    the user's camera, lights or set are theirs, and the report names the scene to switch back to.
    """
    windows = _windows()
    previous = bpy.context.window.scene if bpy.context.window is not None else (
        windows[0].scene if windows else bpy.context.scene)

    # ⚠ The window shows whichever layer the template was last saved on (Distortion, say), so
    # the one to work in is set, not inherited.
    working = scene.view_layers.get(VIEW_LAYERS[0])
    for window in windows:
        window.scene = scene
        if working is not None:
            window.view_layer = working

    if previous is not None and previous != scene:
        brought = bring(previous, scene)
        ctx.report.note("%s is now the active scene. %s Your scene %s stays in the file as it was."
                        % (scene.name, brought, previous.name))


# The objects of Blender's own startup scene, as it comes: left out, so a new file does not bring its cube along.
STARTUP_OBJECTS = {"Cube": "MESH", "Light": "LIGHT", "Camera": "CAMERA"}
STARTUP_COLLECTION = "Collection"


def is_startup(scene):
    """The scene is Blender's startup scene untouched: one `Collection` holding the cube, the light and the camera,
    each on its own data of the same name, the cube still eight vertices."""
    objects = list(scene.objects)
    if {o.name: o.type for o in objects} != STARTUP_OBJECTS or scene.collection.objects:
        return False
    children = list(scene.collection.children)
    if len(children) != 1 or children[0].name != STARTUP_COLLECTION or children[0].children:
        return False
    cube = scene.objects["Cube"]
    return all(o.data is not None and o.data.name == o.name for o in objects) and len(cube.data.vertices) == 8


def bring(previous, scene):
    """What the user prepared in `previous`, into `scene`: its collections and its loose objects (in a collection
    named after the scene) linked, kept out of the view layers that render one thing alone; its camera, world,
    frames, frame rate, resolution and output path. Returns a sentence for the report."""
    from . import finish
    if is_startup(previous):
        return "Blender's startup cube, light and camera were left in %s." % previous.name
    linked = []
    for child in previous.collection.children:
        if child.name not in scene.collection.children:
            scene.collection.children.link(child)
            linked.append(child)
    loose = list(previous.collection.objects)
    if loose:
        holder = bpy.data.collections.new(previous.name)
        for obj in loose:
            holder.objects.link(obj)
        scene.collection.children.link(holder)
        linked.append(holder)
    # The layers that draw the eyes, the distortion or the effect space alone keep the set out, as they keep the
    # characters' other parts out.
    alone = set(finish.main_exclusions(scene))
    for view_layer in scene.view_layers:
        if view_layer.name not in alone:
            continue
        for collection in linked:
            held = finish.layer_for(view_layer.layer_collection, collection)
            if held is not None:
                held.exclude = True
    taken = []
    if previous.camera is not None:
        scene.camera = previous.camera
        taken.append("the camera %s" % previous.camera.name)
    if previous.world is not None:
        scene.world = previous.world
        taken.append("the world")
    scene.frame_start, scene.frame_end = previous.frame_start, previous.frame_end
    scene.frame_current = previous.frame_current
    scene.render.fps, scene.render.fps_base = previous.render.fps, previous.render.fps_base
    scene.render.resolution_x, scene.render.resolution_y = previous.render.resolution_x, previous.render.resolution_y
    scene.render.resolution_percentage = previous.render.resolution_percentage
    scene.render.filepath = previous.render.filepath
    taken.append("the frame range, frame rate, resolution and output path")
    from ..maps import map_scene
    if map_scene.carry(previous, scene):
        taken.append("the map's settings (its layers, hour, grass and shadow settings)")
    count = len({o for c in linked for o in c.all_objects})
    return "From your scene %s: %d object(s) in %d collection(s), linked (the same objects, not copies), and %s." % (
        previous.name, count, len(linked), ", ".join(taken))


def check_compositor(ctx, scene):
    """`WW_Compositor` should arrive with the scene and already be assigned, or the split stack (entries
    `WW_HETACloth` / `WW_Rim` ..., no `WW_Compositor`), which is accepted as it is.

    If neither arrived on an empty stack, `WW_Compositor` is appended on its own and assigned. It is never appended twice.
    """
    from . import compositor
    group = compositor.compositor_tree(scene)
    effects = scene.compositor_effects
    split = group is None and len(effects) and compositor.is_split_stack(scene)
    if group is None and len(effects) and not split:
        # A stack without WW_Compositor. Assigning `compositing_node_group` would replace the active entry's group,
        # so it is reported, not assigned. On an empty stack the assignment adds the first entry.
        ctx.report.warn("setup", "the compositor stack has no %s entry (%s)" % (COMPOSITOR_GROUP, ", ".join(
            e.node_group.name if e.node_group else "empty" for e in effects)))
        return
    if group is None and not split:
        ctx.report.warn("setup", "%s did not arrive with the scene; appending it on its own"
                                 % COMPOSITOR_GROUP)
        existing = naming.find(bpy.data.node_groups, COMPOSITOR_GROUP)
        if existing is None:
            with bpy.data.libraries.load(str(ctx.shader_blend), link=False) as (src, dst):
                if COMPOSITOR_GROUP not in src.node_groups:
                    ctx.report.warn("setup", "%s is not in %s either"
                                             % (COMPOSITOR_GROUP, ctx.shader_blend))
                    return
                dst.node_groups = [COMPOSITOR_GROUP]
            existing = naming.find(bpy.data.node_groups, COMPOSITOR_GROUP)
        scene.compositing_node_group = existing
        group = existing

    if group is None and not split:
        return

    if not split and not naming.same(group.name, COMPOSITOR_GROUP):
        ctx.report.warn("setup", "the scene's compositing node group is %s, not %s"
                                 % (group.name, COMPOSITOR_GROUP))

    layer_names = {vl.name for vl in scene.view_layers}
    render_layers = [n for n in group.nodes if n.type == "R_LAYERS"] if group is not None else []
    if not render_layers and group is not None:
        ctx.report.warn("setup", "%s holds no Render Layers node" % group.name)
    # The distortion and effect-space blocks are stack entries of their own, each with its Render Layers:
    # every entry's are checked.
    for effect in scene.compositor_effects:
        if effect.node_group is not None and effect.node_group != group:
            render_layers += [n for n in effect.node_group.nodes if n.type == "R_LAYERS"]
    if split and not render_layers:
        ctx.report.warn("setup", "the split compositor stack holds no Render Layers node")
    for node in render_layers:
        if node.scene is None:
            ctx.report.warn("setup", "Render Layers node %s resolves to no scene" % node.name)
        elif node.layer not in layer_names:
            ctx.report.warn("setup", "Render Layers node %s reads view layer %s, which the "
                                     "scene does not have" % (node.name, node.layer))


def check_view_layers(ctx, scene):
    """Both template view layers should be there, each with its AOVs."""
    present = {vl.name: vl for vl in scene.view_layers}
    for name in VIEW_LAYERS:
        view_layer = present.get(name)
        if view_layer is None:
            ctx.report.warn("setup", "the template scene has no %s view layer" % name)
            continue
        if not len(view_layer.aovs):
            ctx.report.warn("setup", "view layer %s has no AOVs" % name)
        else:
            ctx.report.note("view layer %s: AOVs %s"
                            % (name, ", ".join(a.name for a in view_layer.aovs)))


def use_scene_collection(ctx, scene):
    """The import links into the active collection, so point it at the scene root."""
    view_layer = bpy.context.view_layer
    if view_layer is None or view_layer.id_data != scene:
        view_layer = scene.view_layers[0]
    view_layer.active_layer_collection = view_layer.layer_collection


def existing_scene():
    """The file's `WW_Scene`, or None for a file with no character yet."""
    return bpy.data.scenes.get(TEMPLATE_SCENE)


def template_names():
    """The template materials the shader `.blend` brings with `WW_Scene`."""
    from ..shading import routing
    return (routing.EYE, routing.OUTLINE, routing.OLD_CHARACTER, routing.NEW_CHARACTER,
            routing.XINGSTAR_TEMPLATE, routing.GLASS, routing.MONSTER)


def ensure_templates(ctx):
    """Every template material in the file, with a fake user so the end-of-run purge leaves
    it for the next character. One that is missing (a file set up by an older version, or
    deleted by hand) is appended on its own, its groups folded onto the file's identical ones."""
    from ..core import multi
    missing = [name for name in template_names()
               if naming.find(bpy.data.materials, name) is None]
    if missing:
        ctx.report.warn("setup", "the file had no %s; appended from %s"
                                 % (", ".join(missing), ctx.shader_blend.name))
        groups_before = list(bpy.data.node_groups)
        with bpy.data.libraries.load(str(ctx.shader_blend), link=False) as (src, dst):
            dst.materials = [name for name in missing if name in src.materials]
        for group in [g for g in bpy.data.node_groups if g not in groups_before]:
            older = next((g for g in groups_before
                          if naming.strip_suffix(g.name) == naming.strip_suffix(group.name)
                          and multi.signature(g) == multi.signature(group)), None)
            if older is not None:
                group.user_remap(older)
                bpy.data.node_groups.remove(group)
    multi.keep(naming.find(bpy.data.materials, name) for name in template_names())


def join_scene(ctx, scene):
    """A later character: the scene in front, on its working layer, nothing
    appended and nothing deleted."""
    working = scene.view_layers.get(VIEW_LAYERS[0])
    for window in _windows():
        window.scene = scene
        if working is not None:
            window.view_layer = working
    ctx.report.note("%s is already in the file: the character joins it" % TEMPLATE_SCENE)


# On the template scene: the geometry-node groups that came with it, by name.
GEOMETRY_GROUPS = "ww_template_geometry_groups"


def keep_geometry_groups(scene, appended):
    """The geometry-node groups the template scene brought, kept with a fake user and listed on the scene. A model
    whose parts use none of them (a monster's swords) would otherwise lose them to the end-of-run purge, and the next
    model, joining the scene, would find no `GN_LightVectors` or `GN_Outlines` to add."""
    from ..core import multi
    groups = [g for g in appended if g.bl_idname == "GeometryNodeTree"]
    multi.keep(groups)
    scene[GEOMETRY_GROUPS] = sorted(naming.strip_suffix(g.name) for g in groups)


def restore_geometry_groups(ctx, scene):
    """A later model: the template's geometry-node groups that are no longer in the file (purged by an earlier run, or
    deleted by hand) appended again by name from the shader file, kept like the rest."""
    from ..core import multi
    listed = list(scene.get(GEOMETRY_GROUPS) or ())
    missing = [name for name in listed if naming.find(bpy.data.node_groups, name) is None]
    if not missing:
        return []
    groups_before = list(bpy.data.node_groups)
    with bpy.data.libraries.load(str(ctx.shader_blend), link=False) as (src, dst):
        dst.node_groups = [name for name in missing if name in src.node_groups]
    added = [g for g in bpy.data.node_groups if g not in groups_before]
    for group in list(added):
        # A nested group the file still has comes in again as `.001`: folded onto the file's own.
        older = next((g for g in groups_before
                      if naming.strip_suffix(g.name) == naming.strip_suffix(group.name)
                      and multi.signature(g) == multi.signature(group)), None)
        if older is not None:
            group.user_remap(older)
            bpy.data.node_groups.remove(group)
            added.remove(group)
    multi.keep(g for g in added if g.bl_idname == "GeometryNodeTree")
    ctx.report.warn("setup", "the file had lost %s; appended again from %s"
                             % (", ".join(missing), ctx.shader_blend.name))
    return missing


TEMPLATE_SPHERE = "ww_template_sphere"


def tag_template_sphere(scene):
    """Mark the template's own sphere, found among the appended scene's objects before the user's collections are
    brought in, so the end of the run deletes that object and never a user's object of the same name."""
    from .finish import SPHERE
    for obj in scene.objects:
        if naming.strip_suffix(obj.name) == SPHERE:
            obj[TEMPLATE_SPHERE] = True
            return obj
    return None


def run(ctx):
    """Set up the template scene. Returns the template scene and stores it on the context."""
    scene = existing_scene()
    if scene is None:
        groups_before = set(bpy.data.node_groups)
        scene = append_template_scene(ctx)
        tag_template_sphere(scene)
        activate(ctx, scene)
        keep_geometry_groups(scene, [g for g in bpy.data.node_groups if g not in groups_before])
    else:
        join_scene(ctx, scene)
        restore_geometry_groups(ctx, scene)
    ensure_templates(ctx)
    check_compositor(ctx, scene)
    from ..maps import map_grading
    map_grading.setup(scene, ctx.report, ctx.export_root)
    check_view_layers(ctx, scene)
    use_scene_collection(ctx, scene)
    ctx.scene = scene
    return scene
