"""`M_AdvancedEffect_Depth_MP` (Lupa's liberation stand-in and ring).

Values go on `NG_ES_Master` through the map row (`defaults`, `force`, `base_uv_offset_prerot`, `mesh_wpo` for the
ring's spline thicken); this module holds the row's own rules:

* `vertex_alpha_attribute` -- an MI with `Opacity_bVertexAlphaToMask` set reads the mesh's vertex alpha: a `Vertex
  Alpha COL0` Attribute node (GEOMETRY, `COL0`), its Alpha into `Vertex Alpha` (as for `M_VertexAnimation_MP`). A mesh
  without a `COL0` attribute reads alpha 1 (the strip start does not fade): reported `vertex_alpha_missing`.
* `depth_test_off_report` -- the master's `bDisableDepthTest`, read from its JSON: `ww_depth_test_off` = 1 on the copy
  and `[depth_test_off]` once per material. Blender cannot turn the depth test off per material: not emulated. No row
  names it: the rows use `depth_test_off_front_layer` (`front_layer.py`), which routes the objects to the front layer.
* `gated_images` -- an image node whose static is off stays empty (the stand-in's Dissolve), not the default white.
* Particle values -- the renderer's from the transforms file, one frame (as for ClampY); none:
  `depth_particle_values_missing`. The ten links come with a curve group.
* A `BLEND_Masked` MI is not supported for this master: built, reported `depth_masked_unverified`. Statics the group has
  no input for (`UseFullScreen`, `Dissolve_UseGradient`, `UseDistanceNoise`) are reported by the fill
  (`switches_not_in_group`).
"""

from ...core import json_read, naming
from .. import model_effects, row_engine

RULE_VERTEX_ALPHA, RULE_DEPTH, RULE_GATED = "vertex_alpha_attribute", "depth_test_off_report", "gated_images"
VERTEX_ALPHA_SOCKET, VERTEX_ALPHA_NODE, VERTEX_COLOUR = "Vertex Alpha", "Vertex Alpha COL0", "COL0"
TO_MASK = "Opacity_bVertexAlphaToMask"
DEPTH_FLAG, DEPTH_PROPERTY = "bDisableDepthTest", "ww_depth_test_off"
# Image node -> the static that compiles its sampler in.
GATES = {"Image Second": "UseSecondTex", "Image Noise": "UseNoise", "Image Mask": "UseMaskTex",
         "Image Dissolve": "UseDissolve"}
MASKED = "BLEND_Masked"


def handles(master):
    from .. import front_layer
    return any(row_engine.has_rule(master, r) for r in (RULE_VERTEX_ALPHA, RULE_DEPTH, RULE_GATED, front_layer.RULE))


def master_flag(material_json, key):
    """A master property from the master JSON at the top of the chain (None when absent)."""
    for path in reversed(getattr(material_json, "parents", []) or []):
        data = json_read.load(path)
        entry = next((e for e in data if isinstance(e, dict) and e.get("Type") == "Material"), None) \
            if isinstance(data, list) else None
        if entry is not None:
            return (entry.get("Properties") or {}).get(key)
    return None


def link_vertex_alpha(ctx, material, node, where):
    """The `Vertex Alpha COL0` Attribute node into the group's `Vertex Alpha`. Returns the node or None."""
    socket = node.inputs.get(VERTEX_ALPHA_SOCKET)
    if socket is None:
        row_engine.code(ctx, "warn", "vertex_alpha_missing", "%s: the group has no %s input" % (where,
                                                                                              VERTEX_ALPHA_SOCKET))
        return None
    tree = material.node_tree
    attribute = next((n for n in tree.nodes if naming.same(n.name, VERTEX_ALPHA_NODE)), None)
    if attribute is None:
        attribute = tree.nodes.new("ShaderNodeAttribute")
        attribute.name = attribute.label = VERTEX_ALPHA_NODE
    attribute.attribute_type = "GEOMETRY"
    attribute.attribute_name = VERTEX_COLOUR
    gx, gy = node.location_absolute if node.parent else node.location
    attribute.location = (gx - 400.0, gy + 300.0)
    tree.links.new(attribute.outputs["Alpha"], socket)
    return attribute


def after_images(ctx, material, node, info, view, where):
    """The row's rules on one filled copy, after its images."""
    if not handles(info.master):
        return
    master = info.master
    if row_engine.has_rule(master, RULE_VERTEX_ALPHA) and float(view.scalars.get(TO_MASK) or 0.0) > 0.5:
        if link_vertex_alpha(ctx, material, node, where) is not None:
            material[VERTEX_ALPHA_NODE] = True
    if row_engine.has_rule(master, RULE_GATED):
        for image_name, switch in GATES.items():
            image_node = model_effects.image_node_named(material, image_name)
            if image_node is not None and not row_engine.switch_value(master, view, switch):
                image_node.image = None
    if row_engine.has_rule(master, RULE_DEPTH) and master_flag(info.json, DEPTH_FLAG):
        material[DEPTH_PROPERTY] = 1
        row_engine.code(ctx, "warn", "depth_test_off", "%s: depth test off in the game; Blender depth-tests Blended "
                        "surfaces against opaque geometry (the ring hidden behind legs and under the floor)" % where)
    from .. import front_layer
    front_layer.mark(ctx, material, info, where)            # the front layer stands in for the depth test off
    if info.blend == MASKED:
        row_engine.code(ctx, "warn", "depth_masked_unverified", "%s: BLEND_Masked -- not supported for %s; built "
                        "with the opaque / translucent recipe" % (where, master))


def particle_note(ctx, master, particle, label, where):
    """A placed copy without particle values from the transforms file: reported, not shipped black."""
    if not handles(master) or label is None:
        return
    if not particle:
        row_engine.code(ctx, "warn", "depth_particle_values_missing", "%s: the renderer has no particle values in "
                        "the transforms file, so the particle inputs keep the group's" % where)


def check_mesh(ctx, obj, material):
    """A copy that reads `COL0` on a mesh without it: alpha 1, the strip start does not fade."""
    if material is None or not material.get(VERTEX_ALPHA_NODE) or obj is None or obj.type != "MESH":
        return
    if VERTEX_COLOUR not in obj.data.attributes:
        row_engine.code(ctx, "warn", "vertex_alpha_missing", "%s: no %s on the mesh, so %s reads vertex alpha 1"
                        % (obj.name, VERTEX_COLOUR, material.name))
