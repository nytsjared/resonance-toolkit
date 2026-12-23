"""What is not supported is placed with a flat placeholder.

A renderer whose material the addon cannot build is placed where and when the game draws it, with one obvious flat
material instead of its look: `WW_Undecoded`, semi-transparent magenta, Blended, no shadow. The object is tagged
`ww_undecoded` with the reason, and the report says so. It covers

* a material instance whose master has no row (`unmapped`) or no template yet -- meshes (which would otherwise keep
  UEFormat's imported material), sprites and ribbons (which would otherwise not be placed);
* a supported master's unsupported permutation: `M_Distortion_MP`'s unsupported ones, `M_VertexAnimation_MP` true VAT,
  `M_FlashDiamond_MP` rigid-body VAT and unsupported statics.

Not covered (missing data or a missing install, not an unsupported master; still not placed): an MI without its JSON or with
its chain incomplete, `M_SubUV_MP` / `M_Ray_S` without their compendium install, FlashDiamond chunks without a value set
or a float VAT, and renderers whose position or scale the game computes at runtime (the export does not carry them).
"""

import bpy

MATERIAL = "WW_Undecoded"
PROPERTY = "ww_undecoded"          # on an object drawn with the placeholder: why
OWN = "ww_placeholder"             # on the material
COLOUR = (1.0, 0.0, 1.0, 1.0)
ALPHA = 0.35
KEY = "undecoded"                  # on a renderer's plan: the reason
UNBUILT = "unmapped"
# On the scene: every placeholder fully transparent, in the viewport and in renders (its one material's mix), and
# the block catalog's "Not recreated yet" tiles off the shelf.
HIDE_PROPERTY = "ww_hide_placeholders"


def material():
    """The one placeholder material, made on first use."""
    found = next((m for m in bpy.data.materials if m.get(OWN)), None)
    if found is not None:
        return found
    made = bpy.data.materials.new(MATERIAL)
    made[OWN] = True
    made.use_nodes = True
    tree = made.node_tree
    tree.nodes.clear()
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = COLOUR
    emission.inputs["Strength"].default_value = 1.0
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = ALPHA
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(transparent.outputs["BSDF"], mix.inputs[1])
    tree.links.new(emission.outputs["Emission"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    for x, node in enumerate((emission, transparent, mix, output)):
        node.location = (x * 220.0, 0.0 if node is not transparent else -160.0)
    made.surface_render_method = "BLENDED"
    made.use_backface_culling = False
    made.use_transparency_overlap = True
    made.diffuse_color = (COLOUR[0], COLOUR[1], COLOUR[2], ALPHA)    # the viewport's solid colour
    scene = bpy.context.scene
    if scene is not None and getattr(scene, HIDE_PROPERTY, False):
        set_hidden(True)
    return made


def present():
    """Whether anything in the file draws with the placeholder (cheap enough for a panel: the materials only)."""
    return any(m.users and m.get(OWN) for m in bpy.data.materials)


def set_hidden(hidden):
    """The placeholder shown (its 0.35 magenta) or fully transparent. Returns how many objects draw with it."""
    found = next((m for m in bpy.data.materials if m.get(OWN)), None)
    if found is None:
        return 0
    alpha = 0.0 if hidden else ALPHA
    mix = next((n for n in found.node_tree.nodes if n.type == "MIX_SHADER"), None) if found.node_tree else None
    if mix is not None:
        mix.inputs["Fac"].default_value = alpha
    found.diffuse_color = (COLOUR[0], COLOUR[1], COLOUR[2], alpha)
    return sum(1 for o in bpy.data.objects if o.get(PROPERTY))


def hide_changed(scene, context):
    """The scene's Hide Placeholders switch."""
    set_hidden(bool(getattr(scene, HIDE_PROPERTY, False)))
    from ..ui import ops_catalog
    ops_catalog.forget_view()


def unbuilt(info):
    """The reason an MI's master cannot be built, or None: no row, or a row without a template yet."""
    status = getattr(info, "status", None) or ""
    if status == UNBUILT or status.endswith("(no template yet)"):
        return "master %s not supported (%s)" % (getattr(info, "master", None) or "unknown", status)
    return None


def mark(plan, reason):
    """A renderer that is placed with the placeholder instead of being refused."""
    if plan is not None:
        plan[KEY] = reason
        plan["notes"] = list(plan.get("notes") or []) + ["drawn with %s: %s" % (MATERIAL, reason)]


def apply(obj, reason):
    """Every slot of `obj` (one when it has none) to the placeholder; the object tagged, no shadow."""
    from ..importer import finish
    found = material()
    if not obj.material_slots:
        obj.data.materials.append(found)
    for slot in obj.material_slots:
        finish.swap_material(slot, found)
    obj[PROPERTY] = reason
    obj.visible_shadow = False
    return found


SKIPPED_MATERIAL = "WW_Skipped"
SKIPPED_PROPERTY = "ww_skipped"     # on an object with a slot on a master skipped on purpose: why
SKIPPED_OWN = "ww_skipped_material"


def skipped_material():
    """One fully transparent material for slots whose master is skipped on purpose, made on first use."""
    found = next((m for m in bpy.data.materials if m.get(SKIPPED_OWN)), None)
    if found is not None:
        return found
    made = bpy.data.materials.new(SKIPPED_MATERIAL)
    made[SKIPPED_OWN] = True
    made.use_nodes = True
    tree = made.node_tree
    tree.nodes.clear()
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (220.0, 0.0)
    tree.links.new(transparent.outputs["BSDF"], output.inputs["Surface"])
    made.surface_render_method = "BLENDED"
    made.diffuse_color = (0.0, 0.0, 0.0, 0.0)
    return made


def skip_slot(obj, slot, reason):
    """A slot on a skipped master: invisible, the object tagged and casting no shadow."""
    from ..importer import finish
    finish.swap_material(slot, skipped_material())
    obj[SKIPPED_PROPERTY] = reason
    obj.visible_shadow = False


def hide_if_all_skipped(obj):
    """An object whose every slot is skipped: hidden (viewport and render), as `M_Empty` parts are."""
    if obj.material_slots and all(s.material is not None and s.material.get(SKIPPED_OWN) for s in obj.material_slots):
        obj.hide_viewport = obj.hide_render = True
        return True
    return False


def apply_slot(obj, slot, reason):
    from ..importer import finish
    finish.swap_material(slot, material())
    obj[PROPERTY] = reason
    obj.visible_shadow = False
