"""`M_VertexAnimation_MP`, the Simple_MP + 3-channel WPO permutation (Rover's Attack02 slash).

Seen on `MI_Trans_WPO_24001_MP`, emitter `Flash_Ground001` of `NS_Fx_ThunderNanzhu_R1a_attack02_DG1`. The added
material nodes and the camera offset are built here. The map row's `recipe`
`vertex_anim` names this module; the by-name fill, the row's `force`, the curve group (the curve-group table, `Curve
Set` `VertexAnim`) and the ten particle links come from the generic placer path, not from here.

* `refuse` -- a renderer whose MI's statics are not the rebuilt set is drawn with the placeholder: the
  true-VAT MIs (`MI_T_XYH_R2s_Lightning_*_VAT_MP`, `MI_Add_GatewayVATTrail_*`) are another permutation
  (`true_vat_not_decoded`).
* `after_copy` -- the Mask at mip 0 (the game's `SampleLevel(-1)`): the template's Mask node and three more taps of the
  same image, Closest, `Mask Taps` (`NG_TexelQuad`, Width / Height = the image's size) and `Mask Bilerp` (`NG_Bilerp4`)
  in the Main Textures frame, their Colour / Alpha into the closure's Mask outputs; `Vertex Alpha COL0` (an Attribute
  node) into `Vertex Alpha` (the vertex alpha is live: layers of 0.2 and 1.0).
* `camera_offset` -- the renderer's 20-unit `CameraOffset` (from the game's shader, not in the files: the table's `camera_offset`),
  baked once toward the scene camera in the system's axes (`camera_offset_baked`).
"""

from mathutils import Matrix, Vector

from ...core import naming
from .. import row_engine
from ...core import reroute

MASTER = "M_VertexAnimation_MP"
RECIPE = "vertex_anim"
# MI_Trans_WPO_24001_MP's statics, the ones the rebuilt shaders follow; another set is another permutation.
DECODED = {"UseBase": True, "UseMaskTex": True, "UseDissolve": True, "Use WPO": True,
           "Use3ChannelWpoTexture": True, "UseAllUV": True}
TEXEL_QUAD, BILERP = "NG_TexelQuad", "NG_Bilerp4"
MASK_NODE, MAIN_FRAME = "Image Mask", "Main Textures"
TAPS, BILERP_NODE, VERTEX_ALPHA = "Mask Taps", "Mask Bilerp", "Vertex Alpha COL0"
EXTRA_TAPS = ("Image Mask 10", "Image Mask 01", "Image Mask 11")
TAP_UV = ("UV00", "UV10", "UV01", "UV11")
TAP_IN = (("C00", "A00"), ("C10", "A10"), ("C01", "A01"), ("C11", "A11"))
REMOVED = (("Closure Input", "Mask UV", MASK_NODE, "Vector"), (MASK_NODE, "Color", "Closure Output", "Mask Tex"),
           (MASK_NODE, "Alpha", "Closure Output", "Mask Tex A"))
VERTEX_COLOUR = "COL0"
UNIT = 0.01                     # CameraOffset units (UE cm) -> system-local Blender units


def handles(master):
    return row_engine.row_of(master).get("recipe") == RECIPE


def statics(info):
    return {k: bool(v) for k, v in (getattr(info.json, "switches", {}) or {}).items()}


def decoded(info):
    return statics(info) == DECODED


def refuse(ctx, plan, mis):
    """A renderer drawing an MI of this master with other statics: drawn with the placeholder
    (`true_vat_not_decoded`)."""
    for mi in mis:
        info = ctx.placer.materials.get(mi)
        if info is None or not handles(info.master) or decoded(info):
            continue
        from .. import placeholder
        placeholder.mark(plan, "%s is a permutation of %s that is not supported (statics %s)"
                         % (info.name, info.master, sorted(k for k, v in statics(info).items() if v)))
        row_engine.code(ctx, "warn", "true_vat_not_decoded", "%s: statics %s, not the rebuilt set %s "
                        "(true VAT or another permutation); drawn with the placeholder"
                        % (info.name, sorted(k for k, v in statics(info).items() if v), sorted(DECODED)))
        return True
    return False


def _node(material, name):
    return next((n for n in material.node_tree.nodes if naming.same(n.name, name)), None)


def _socket(node, key, out):
    for s in (node.outputs if out else node.inputs):
        if s.identifier == key and s.enabled:
            return s
    return next((s for s in (node.outputs if out else node.inputs) if s.name == key and s.enabled), None)


def after_copy(ctx, material, info, where):
    """The mip-0 Mask pair and the vertex-alpha link on a filled copy. Returns True when built."""
    if not handles(info.master):
        return False
    return mask_mip0(ctx, material, where, vertex_alpha=True)


def mask_mip0(ctx, material, where, vertex_alpha=False):
    """The Mask sampled at mip 0 on a filled `WW_ES_Master` copy: the template's Mask node and three more taps of the
    same image, Closest, with `NG_TexelQuad` / `NG_Bilerp4` into the closure's Mask outputs; with `vertex_alpha`,
    `Vertex Alpha COL0` into the group's `Vertex Alpha` too. Returns True when built."""
    from . import refraction_mp
    nt = material.node_tree
    found = refraction_mp.groups_named(ctx, (TEXEL_QUAD, BILERP))
    mask = _node(material, MASK_NODE)
    frame = next((n for n in nt.nodes if n.bl_idname == "NodeFrame" and n.label == MAIN_FRAME), None)
    group = next((n for n in nt.nodes if naming.same(n.name, "Group")), None)
    missing = [n for n in (TEXEL_QUAD, BILERP) if found.get(n) is None]
    if missing or mask is None or group is None:
        row_engine.code(ctx, "warn", "mask_mip0_missing", "%s: %s; the Mask is mipped by EEVEE (a faint tail)"
                        % (where, "no %s in the compendium" % " / ".join(missing) if missing
                           else "the template has no %s / Group node" % MASK_NODE))
        return False
    made = {}
    kinds = ((TAPS, "ShaderNodeGroup"), (BILERP_NODE, "ShaderNodeGroup")) + (
        ((VERTEX_ALPHA, "ShaderNodeAttribute"),) if vertex_alpha else ()) + tuple(
        (n, "ShaderNodeTexImage") for n in EXTRA_TAPS)
    for name, kind in kinds:
        node = nt.nodes.new(kind)
        node.name = node.label = name
        if frame is not None and name != VERTEX_ALPHA:
            node.parent = frame
        made[name] = node
    made[TAPS].node_tree = found[TEXEL_QUAD]
    made[BILERP_NODE].node_tree = found[BILERP]
    width, height = tuple(mask.image.size) if mask.image is not None else (0, 0)
    if not (width and height):
        row_engine.code(ctx, "warn", "mask_mip0_missing", "%s: the Mask has no image, so the taps have no size"
                        % where)
    for key, size in (("Width", width), ("Height", height)):
        socket = _socket(made[TAPS], key, False)
        if socket is not None:
            socket.default_value = float(size)
    for tap in [mask] + [made[n] for n in EXTRA_TAPS]:
        tap.image = mask.image
        tap.interpolation, tap.extension, tap.projection = "Closest", "REPEAT", "FLAT"
    if vertex_alpha:
        made[VERTEX_ALPHA].attribute_type = "GEOMETRY"
        made[VERTEX_ALPHA].attribute_name = VERTEX_COLOUR
    # Layout: taps stacked beside the Mask node, the bilerp after them.
    mx, my = mask.location
    made[TAPS].location = (mx - 300.0, my)
    for k, node in enumerate([made[n] for n in EXTRA_TAPS]):
        node.location = (mx, my - 330.0 * (k + 1))
    made[BILERP_NODE].location = (mx + 330.0, my - 330.0)
    if vertex_alpha:
        gx, gy = group.location_absolute if group.parent else group.location
        made[VERTEX_ALPHA].location = (gx - 400.0, gy + 300.0)
    for fn, fs, tn, ts in REMOVED:
        link = next((l for l in reroute.links(nt) if naming.same(l.from_node.name, fn) and l.from_socket.name == fs
                     and naming.same(l.to_node.name, tn) and l.to_socket.name == ts), None)
        if link is None:
            row_engine.code(ctx, "warn", "mask_mip0_missing", "%s: the template has no link %s.%s -> %s.%s"
                            % (where, fn, fs, tn, ts))
        else:
            nt.links.remove(link.link)
            reroute.prune(nt)
    taps = [mask] + [made[n] for n in EXTRA_TAPS]
    links = [(_node(material, "Closure Input"), "Mask UV", made[TAPS], "UV")]
    links += [(made[TAPS], uv, tap, "Vector") for uv, tap in zip(TAP_UV, taps)]
    for (colour, alpha), tap in zip(TAP_IN, taps):
        links += [(tap, "Color", made[BILERP_NODE], colour), (tap, "Alpha", made[BILERP_NODE], alpha)]
    links += [(made[TAPS], "Fx", made[BILERP_NODE], "Fx"), (made[TAPS], "Fy", made[BILERP_NODE], "Fy"),
              (made[BILERP_NODE], "Color", _node(material, "Closure Output"), "Mask Tex"),
              (made[BILERP_NODE], "Alpha", _node(material, "Closure Output"), "Mask Tex A")]
    if vertex_alpha:
        links.append((made[VERTEX_ALPHA], "Alpha", group, "Vertex Alpha"))
    for a, fs, b, ts in links:
        source = _socket(a, fs, True) if a is not None else None
        target = _socket(b, ts, False) if b is not None else None
        if source is None or target is None:
            row_engine.code(ctx, "warn", "mask_mip0_missing", "%s: no %s.%s -> %s.%s to link"
                            % (where, getattr(a, "name", a), fs, getattr(b, "name", b), ts))
            continue
        nt.links.new(source, target)
    row_engine.code(ctx, "note", "mask_mip0", "%s: the Mask sampled at mip 0 (four Closest taps, %d x %d)%s"
                    % (where, width, height, ", Vertex Alpha from %s" % VERTEX_COLOUR if vertex_alpha else ""))
    return True


def camera_offset(ctx, top, attached, units, where):
    """The renderer's `CameraOffset` (`units` UE cm along the direction to the camera, in the system's axes), baked at placement. Returns the system-local offset or
    None."""
    camera = ctx.scene.camera
    if camera is None:
        row_engine.code(ctx, "warn", "camera_offset_baked", "%s: the scene has no camera, so the %s-unit camera "
                        "offset is not applied" % (where, units))
        return None
    import bpy
    bpy.context.view_layer.update()
    system = attached.matrix_world
    position = system @ top.matrix_basis.translation
    direction = (camera.matrix_world.translation - position).normalized()
    axes = [system.to_3x3().col[i].normalized() for i in range(3)]
    offset = Vector([axis.dot(direction) for axis in axes]) * (UNIT * float(units))
    top.matrix_basis = Matrix.Translation(offset) @ top.matrix_basis
    row_engine.code(ctx, "warn", "camera_offset_baked", "%s: CameraOffset %s units baked toward %s at placement "
                    "(%.3f system units); stale when the camera moves" % (where, units, camera.name,
                                                                          offset.length))
    return offset
