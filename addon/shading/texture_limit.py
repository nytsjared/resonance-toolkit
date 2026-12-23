"""Scene Settings > Scene Texture Size Limit, and the inactive-state release.

**Scene Texture Size Limit.** Blender's `preferences.system.gl_texture_limit` clamps every texture
the viewport uploads -- the cure for a VRAM overflow on a weaker machine, where a scene of
many characters slows the viewport down. The preference is Blender-wide, so the choice
is kept on the scene (`ww_texture_limit`) and put into the preference when a file that chose one
loads. The user's own value is remembered (in the add-on's preferences, so it survives a restart)
and put back when a file that never chose a limit loads, so the add-on leaves every other file's
setting alone. Only the viewport is affected; a Cycles or EEVEE render reads the full images
either way.

**Free inactive state textures** (default off). Switch State keeps both states'
images loaded, so four Qingxiao states cost the union of their textures. With the option on,
the images the switch stopped using are released from GPU memory (`Image.gl_free`); the
datablocks stay, and Blender uploads them again the moment something draws them.
"""

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty

PROPERTY = "ww_texture_limit"
FREE_PROPERTY = "ww_free_inactive_textures"
OFF = "OFF"
# (scene value, preference value, label)
LIMITS = ((OFF, "CLAMP_OFF", "Off"), ("4096", "CLAMP_4096", "4k"), ("2048", "CLAMP_2048", "2k"),
          ("1024", "CLAMP_1024", "1k"), ("512", "CLAMP_512", "512"),
          ("256", "CLAMP_256", "256"))
PREFERENCE = {value: preference for value, preference, _label in LIMITS}


def label_of(scene):
    """`Off`, `4k`, ... -- the scene's choice as the dropdown shows it."""
    value = getattr(scene, PROPERTY, OFF)
    return next((label for v, _preference, label in LIMITS if v == value), value)


def _addon_prefs():
    from ..core import prefs
    return prefs.get()


def apply(value):
    """Put a scene value into Blender's preference, remembering the user's own value the first time it is changed.
    Returns the preference value set."""
    preference = PREFERENCE.get(value, "CLAMP_OFF")
    system = bpy.context.preferences.system
    if system.gl_texture_limit != preference:
        addon = _addon_prefs()
        if addon is not None and not addon.own_texture_limit:
            addon.own_texture_limit = system.gl_texture_limit
        system.gl_texture_limit = preference
    return preference


def restore():
    """Put back the user's own texture limit, if a file's choice replaced it. Returns the value put back, or None."""
    addon = _addon_prefs()
    own = addon.own_texture_limit if addon is not None else ""
    if not own:
        return None
    system = bpy.context.preferences.system
    try:
        system.gl_texture_limit = own
    except TypeError:
        pass
    addon.own_texture_limit = ""
    return own


def _update(self, _context):
    apply(getattr(self, PROPERTY))


@persistent
def _on_load(_dummy):
    """The file's own choice; for a file that never made one, the user's own value."""
    scene = bpy.context.scene
    if scene is not None and scene.is_property_set(PROPERTY):
        apply(getattr(scene, PROPERTY))
    else:
        restore()


# ------------------------------------------------------------------ inactive-state release

def images_of(tree, seen=None):
    """Every image a node tree reaches, through its groups."""
    seen = set() if seen is None else seen
    found = set()
    if tree is None or tree.as_pointer() in seen:
        return found
    seen.add(tree.as_pointer())
    for node in tree.nodes:
        image = getattr(node, "image", None)
        if image is not None:
            found.add(image)
        if node.type == "GROUP":
            found |= images_of(node.node_tree, seen)
    return found


def images_in_use(material_list):
    found = set()
    for material in material_list:
        if material is not None and material.node_tree is not None:
            found |= images_of(material.node_tree)
    return found


def release(before):
    """Free the GPU copy of every image in `before` that no local material reaches now.
    Returns the names freed."""
    still = images_in_use(m for m in bpy.data.materials if m.library is None)
    freed = []
    for image in before:
        try:
            if image in still:
                continue
            image.gl_free()
        except ReferenceError:
            continue
        freed.append(image.name)
    return sorted(freed)


def register():
    bpy.types.Scene.ww_texture_limit = EnumProperty(
        name="Scene Texture Size Limit",
        description="Limit the size of the textures the viewport loads, for this file only. "
                    "For weaker machines: less video memory, faster viewport. Renders are "
                    "not affected",
        items=[(value, label, "") for value, _preference, label in LIMITS],
        default=OFF,
        update=_update,
    )
    bpy.types.Scene.ww_free_inactive_textures = BoolProperty(
        name="Free Inactive Look Textures",
        description="On a look change, release from video memory the textures of the look "
                    "that was switched away from. They load again when shown",
        default=False,
    )
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    del bpy.types.Scene.ww_texture_limit
    del bpy.types.Scene.ww_free_inactive_textures
