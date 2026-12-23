"""A monster's SP distortion overlay.

UE draws some `M_CharMonster_SP` MIs as a second material over a section: Linren's
`MI_ML1LinrenMd00201BodyBT` over her Body. They are slots of the model with no faces of their own
(`MI_BodyBT` beside `MI_Body`), so the per-material split never sees them. An overlay is a faceless
slot whose MI

* reaches `M_CharMonster_SP` / `M_CharMonster` (`routing.is_monster`),
* is `BLEND_Translucent`, and
* turns `UseRefractMaskTex` on

(the only one in the export is Linren's BodyBT; `CornBT` is `M_WriteStencil`, the see-through stamp,
not this). Its section is its **Parent** when that is a worn material (BodyBT's is `..Body`), else
its name without `BT`.

The section's object is copied -- same vertices, Armature modifier and parent, so its depth is the
body's -- into the scene's `Distortion` collection, every geometry-node modifier dropped, with a copy
of the compendium's `WW - MonsterDistortion` (`NG_MonsterSPDistortion`, writing `DistortionOffset`;
the compendium's 29-node group is the canonical one). Values by JSON name (`X A` from a
colour's alpha); `Normal Tex` = `Normal_Roughness_Metallic`, `ID Tex` = `AOmap` (both Non-Color),
`Mask Tex` = `RefractMask` (sRGB, data though it is); `HalfFOV`, `ViewSizeX` from the scene camera
and render size. `distortion.scene_state` then uses the `Distortion` layer and turns the
compositor's `UseDistortion` on, as for Zanni's fire.
"""



from ...core import json_read, kinds, modifiers, naming, paths
from ...importer import mesh_split
from .. import routing, textures, values

TEMPLATE = "WW - MonsterDistortion"
GROUP = "NG_MonsterSPDistortion"
SWITCH = "UseRefractMaskTex"
TRANSLUCENT = "BLEND_Translucent"
BT_SUFFIX = "BT"
OBJECT_SUFFIX = "_Distortion"
# node -> (JSON key, colour space)
IMAGES = {"Normal Tex": ("Normal_Roughness_Metallic", textures.NON_COLOR),
          "ID Tex": ("AOmap", textures.NON_COLOR),
          "Mask Tex": ("RefractMask", textures.SRGB)}
HALF_FOV, VIEW_SIZE_X = "HalfFOV", "ViewSizeX"
EXPECTED_MISSES = (HALF_FOV, VIEW_SIZE_X, "Unit Scale")


def find(ctx):
    """[(overlay MI name, section MI name, its MaterialJson)] for this model."""
    if kinds.kind_of(ctx.model_path) != kinds.MONSTER:
        return []
    lent = getattr(ctx, "model_materials", None) or json_read.ModelMaterials()
    model_dir = paths.to_path(ctx.model_path).parent
    found = []
    for _slot, name in lent.slots.items():
        name = naming.strip_suffix(name)
        if name in ctx.json or name.endswith("_OL"):
            continue
        material_json = json_read.read_material(name, model_dir, ctx.export_root, None, lent)
        if material_json.raw is None or not routing.is_monster(material_json):
            continue
        if (material_json.overrides.get("BlendMode") != TRANSLUCENT
                or not material_json.switches.get(SWITCH)):
            continue
        parent = (naming.strip_suffix(material_json.parents[0].stem)
                  if material_json.parents else "")
        # The worn materials are known from stage 3 (`ctx.json`); their objects are built later.
        base = parent if parent in ctx.json else (
            name[:-len(BT_SUFFIX)] if name.endswith(BT_SUFFIX) else "")
        if base not in ctx.json:
            ctx.report.warn("effect", "%s is a distortion overlay, but no worn section is its "
                                      "Parent (%s), so it was left out" % (name, parent or "none"))
            continue
        found.append((name, base, material_json))
    return found


def prepare(ctx):
    """Stage 5 -- which overlays, and the template, once."""
    from .. import heart
    ctx.monster_overlays = find(ctx)
    ctx.monster_overlay_template = None
    if ctx.monster_overlays:
        ctx.monster_overlay_template = heart.append_material(
            ctx, TEMPLATE, "effect", "the monster's distortion overlay is not built")
    return ctx.monster_overlays


def camera_values(scene):
    """{HalfFOV (degrees, horizontal), ViewSizeX (pixels)} from the scene camera and render."""
    from ...core import camera_view
    found = {}
    fov = camera_view.half_fov(scene)
    if fov is not None:
        found[HALF_FOV] = fov
    found[VIEW_SIZE_X] = float(camera_view.pixels(scene)[0])
    return found


def fill(ctx, material, material_json, where):
    node = values.group_node(material, GROUP)
    if node is None:
        ctx.report.warn("effect", "%s has no %s node" % (material.name, GROUP))
        return
    _written, missed = values.write_matches(node, material_json, report=ctx.report, where=where)
    for name, value in camera_values(ctx.scene).items():
        if name in node.inputs:
            node.inputs[name].default_value = value
    # A manual row over the JSON (Linren's UseRefract).
    from .. import runtime_values
    runtime_values.apply_effect(ctx, material_json.material, material, node)
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("effect", "%s kept %d default(s): %s" % (where, len(real), ", ".join(real)))
    for node_name, (key, space) in IMAGES.items():
        image_node = material.node_tree.nodes.get(node_name)
        path = material_json.resolved.get(key)
        if image_node is None:
            continue
        if path is None:
            ctx.report.warn("texture", "%s: no file for %s, so %s keeps the template's"
                                       % (where, key, node_name))
            continue
        image = textures.load_image(path, ctx.report)
        if image is not None:
            textures.set_colorspace(image, space)
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
            image_node.image = image


def run(ctx):
    """After the collections are set up: one overlay object per overlay MI. Returns the objects."""
    from .. import distortion
    from ...importer import finish
    template = getattr(ctx, "monster_overlay_template", None)
    made = []
    for name, base, material_json in getattr(ctx, "monster_overlays", None) or ():
        source = mesh_split.object_for(ctx, base)
        home = distortion.scene_collection(ctx.scene)
        if template is None or source is None or home is None:
            ctx.report.warn("effect", "%s's overlay was not built (%s)" % (
                name, "no template" if template is None else "no %s object" % base
                if source is None else "no Distortion collection"))
            continue
        overlay = source.copy()
        overlay.data = source.data.copy()
        overlay.name = overlay.data.name = source.name + OBJECT_SUFFIX
        for collection in source.users_collection:
            collection.objects.link(overlay)
        for modifier in [m for m in overlay.modifiers if m.type == "NODES"]:
            modifiers.remove(overlay, modifier)
        finish.move(overlay, home)

        material = template.copy()
        material.name = "WW_MonsterDistortion_%s_%s" % (routing.part_of(base) or base,
                                                        ctx.character)
        material["ww_source"] = name
        overlay.data.materials.clear()
        overlay.data.materials.append(material)
        for polygon in overlay.data.polygons:
            polygon.material_index = 0
        fill(ctx, material, material_json, "%s/%s" % (material.name, GROUP))
        made.append(overlay)
        ctx.report.note("effect: %s laid over %s as %s, in %s"
                        % (name, base, overlay.name, home.name))
    ctx.monster_overlay_objects = made
    return made
