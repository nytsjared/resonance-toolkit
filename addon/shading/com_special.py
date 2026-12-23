"""`M_Char_Com_Special` StarrySky materials (the left pistol's effect slot,
`MI_R5Gun503Md20001Effect` of `R5Gun503_L_Md20001`).

Only an MI on that master **with `UseStarrySky` on** is touched: `sparkle.py` has already put
`NG_StarrySkyFX_Final` in its chain; this adds what the master needs on top of V1, matching the
hand-built `WW_PistolL_Effect`:

* values: the master's `CachedExpressionData` defaults, then the chain (child wins), by name --
  both `NormalStrength` inputs take the JSON's (FX and Sources);
* fixed inputs, where unlinked: `UseNormalRaw` on, `UV0 Sign` 1, `UseCommonNoiseMap` on,
  `UseCustomTime` off (the group reads its own Scene Time), `FinalLerp` 0, `TimeOfDay` 12;
  `HalfFOV` half the scene camera's horizontal angle at import (it does not follow the camera);
* the `CommonNoiseMap` closure zone: its image node `CommonNoise` holds the chain's
  `CommonNoiseMap` (else the master's), sRGB, Linear, Repeat; items `Vector` -> `Color`;
* V1's `UseMatCap` on when the chain leaves it unset (the master compiles the matcap anyway);
* Backface Culling on, Dithered.

The E_ layer (`NG_ERim`, the weapon UI state) is not built.
"""

from pathlib import Path

from ..core import json_read, naming
from . import textures, values

MASTER = "M_Char_Com_Special"
STARRY_KEY = "UseStarrySky"
FIXED = {"UseNormalRaw": True, "UV0 Sign": 1.0, "UseCommonNoiseMap": True,
         "UseCustomTime": False, "FinalLerp": 0.0, "TimeOfDay": 12.0}
HALF_FOV = "HalfFOV"
NOISE_KEY, NOISE_INPUT = "CommonNoiseMap", "CommonNoiseMap"
CLOSURE_IN, IMAGE_NODE, CLOSURE_OUT = "CommonNoise Closure In", "CommonNoise", \
    "CommonNoiseMap Closure"
USE_MATCAP = "UseMatCap"
UV_SWITCH, UV_SWITCH_A = "StarrySky_UV_Switch", "StarrySky_UV_Switch_A"
V1 = "NG_Shader_Character_V1"


def applies(material_json):
    return (material_json is not None and bool(material_json.switches.get(STARRY_KEY))
            and any(naming.strip_suffix(Path(p).stem) == MASTER
                    for p in getattr(material_json, "parents", ())))


def noise_image(ctx, material_json, view):
    written = view.textures.get(NOISE_KEY)
    if not written:
        return None
    path = material_json.resolved.get(NOISE_KEY) or json_read.resolve_texture(
        written, ctx.export_root, getattr(material_json, "model_dir", None))
    if path is None:
        ctx.report.warn("texture", "%s: no file for %s (%s); the StarrySky has no spark"
                                   % (material_json.material, NOISE_KEY,
                                      json_read.clean_texture_path(written)))
        return None
    image = textures.load_image(path, ctx.report)
    if image is not None:
        textures.set_colorspace(image, textures.SRGB)
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def closure(ctx, material, starry, image):
    """The noise closure zone into `CommonNoiseMap`."""
    tree = material.node_tree
    if NOISE_INPUT not in starry.inputs:
        ctx.report.warn("effect", "%s/%s has no %s" % (material.name, starry.name, NOISE_INPUT))
        return None
    closure_in = tree.nodes.new("NodeClosureInput")
    closure_out = tree.nodes.new("NodeClosureOutput")
    closure_in.pair_with_output(closure_out)
    closure_out.define_signature = False
    closure_out.input_items.new("VECTOR", "Vector")
    closure_out.output_items.new("RGBA", "Color")
    tex = tree.nodes.new("ShaderNodeTexImage")
    closure_in.name = closure_in.label = CLOSURE_IN
    tex.name = tex.label = IMAGE_NODE
    closure_out.name = closure_out.label = CLOSURE_OUT
    tex.image = image
    tex.interpolation, tex.extension, tex.projection = "Linear", "REPEAT", "FLAT"
    x, y = starry.location.x, starry.location.y
    for node, dx in ((closure_in, -700), (tex, -480), (closure_out, -200)):
        node.location = (x + dx, y - 520)
    tree.links.new(closure_in.outputs["Vector"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], closure_out.inputs["Color"])
    tree.links.new(closure_out.outputs[0], starry.inputs[NOISE_INPUT])
    return tex


def half_fov(ctx):
    from ..core import camera_view
    return camera_view.half_fov(ctx.scene) if getattr(ctx, "scene", None) is not None else None


def apply(ctx, name, material, main, starry):
    """Fill one material that sparkle.py gave a StarrySky, when it is on `M_Char_Com_Special`."""
    material_json = ctx.json[name]
    if not applies(material_json):
        return False
    where = "%s/%s" % (material.name, starry.name)
    view = json_read.with_master_defaults(material_json)
    handled = set(FIXED) | {HALF_FOV, NOISE_INPUT, UV_SWITCH_A}
    written, missed = values.write_matches(starry, view, handled, report=ctx.report, where=where)
    for socket_name in written:
        # RGB from the chain, alpha 1, as `effect_materials.fill` does.
        socket = starry.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    for socket_name, value in FIXED.items():
        if socket_name in starry.inputs and not starry.inputs[socket_name].is_linked:
            values.set_socket(starry.inputs[socket_name], value)
    switch = view.colors.get(UV_SWITCH)
    if switch is not None and UV_SWITCH_A in starry.inputs:
        starry.inputs[UV_SWITCH_A].default_value = float(tuple(switch)[3])
    fov = half_fov(ctx)
    if fov is not None and HALF_FOV in starry.inputs:
        starry.inputs[HALF_FOV].default_value = fov
        ctx.report.note("effect: %s HalfFOV %.3f from %s at import; it does not follow the "
                        "camera" % (where, fov, ctx.scene.camera.name))
    elif fov is None:
        ctx.report.warn("effect", "%s: no scene camera, so HalfFOV keeps the group's" % where)
    else:
        ctx.report.warn("effect", "%s: the StarrySky group has no %s input, so the camera's is not used"
                        % (where, HALF_FOV))
    image = noise_image(ctx, material_json, view)
    if image is not None:
        closure(ctx, material, starry, image)
    v1 = values.group_node(material, V1)
    if v1 is not None and USE_MATCAP in v1.inputs and USE_MATCAP not in material_json.switches:
        v1.inputs[USE_MATCAP].default_value = True
    material.use_backface_culling = True
    material.surface_render_method = "DITHERED"
    missed = [m for m in missed if m != "Time"]
    if missed:
        ctx.report.warn("effect", "%s kept %d default(s): %s" % (where, len(missed),
                                                                ", ".join(missed)))
    ctx.report.note("effect: %s on %s" % (MASTER, material.name))
    return True
