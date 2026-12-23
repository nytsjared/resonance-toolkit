"""`M_Ray_S`: the no-statics permutation (Changli's `Flare_Glow` starburst `MI_Ray_50001_S`) and the
`UseSecondTex` + `UseMaskTex` one (Lili's `XiezouBuff02` flare `MI_Ray_750002_S`).

Not a value set only: the `WW_ES_Master` copy gets the Ray front end and a four-tap Base lookup.

* `ray_front_end` -- the row's `front_end` group (`NG_ES_Ray`): the template's node is reused (`WW_ES_Master` holds
  one, `UV Map UV0 -> UV` linked; found by its group, never by node name), else added. Its inputs: interface
  defaults, then the JSON by name (`Ray_UV` xyz / `Ray_UV A`, `Ray_Range`, `Ray_bClamp`, `Ray_ColorTint`), then the
  renderer's Niagara-bound values (`effect_materials.apply_bound`). The polar UV goes in on `UV1` (`Ray UV -> UV1`,
  replacing the template's `UV Map UV1` link; the row forces `Base_UVSwitch G` 1, so only the Base / Ray texture reads
  it) and `UV Map UV0 -> Group.UV0` stays the sprite UV for the Second and Mask slots: seven `Ray -> Group` links
  (`Radial Gain -> Base_Alpha_Multiply`). One wiring for every permutation (the no-statics copy renders the same).
* `ray_taps` -- `Image Base` reads the MI's `Ray` texture at exact mip 0: `Base Taps` (`NG_TexelQuad`, Width / Height
  = the image's own size), `Image Base 10` / `01` / `11` on the same datablock, `Base Bilerp` (`NG_Bilerp4`); all four
  Closest, Repeat, Flat. 44 links on the copy.
* `fold_bindings` -- the renderer's `MaterialParameterBindings` win over the MI (the general path,
  `niagara_values.bound_params`): a binding without a value in the transforms file is reported there.
* DP2 -- bound: `DP2 Bound` on, `DP2.x` / `DP2.y` linked from `NG_ES_ParticleInputs`, `ww_DynParam2` on the quad,
  reported unverified; unbound: off, unlinked, no attribute (an absent attribute reads DP2.y 0).
* `System Age` -- the system age at Scene Time 0, minus the spawn time in the scene (the pan runs on Scene Time +
  System Age); 0 without a timeline. This row only (the sprite route's 0 elsewhere).
* A compendium without `NG_ES_Ray`, `NG_TexelQuad` or `NG_Bilerp4` leaves these renderers unplaced, reported (no abort).
* `UseSecondTex` + `UseMaskTex` (both, nothing else): rebuilt, translucent and additive (the additive ones checked in
  game only); Second and Mask are the group's own slots, filled by name, DP0.w / DP0.y the
  ordinary `Dyn Second Offset` / `Dyn Mask Offset` particle inputs. `Second_UV_Offset` != 0 has no input: reported.
* Other statics (`UseMaskTex` or `UseSecondTex` alone, `UseDepthFade`) and translucent no-statics children are
  unverified permutations, built and reported.
"""

from ...core import naming, package
from .. import model_effects, row_engine
from ...shading import values
from ...core import reroute

RULE_FRONT, RULE_TAPS, RULE_BINDINGS = "ray_front_end", "ray_taps", "fold_bindings"
FRONT_END = "NG_ES_Ray"
TAPS_GROUP, BILERP_GROUP = "NG_TexelQuad", "NG_Bilerp4"
GROUPS = (FRONT_END, TAPS_GROUP, BILERP_GROUP)
RAY_TEXTURE = "Ray"
IMAGE_BASE = "Image Base"
TAP_NAMES = ("Image Base 10", "Image Base 01", "Image Base 11")
TAPS_NODE, BILERP_NODE, RAY_NODE = "Base Taps", "Base Bilerp", "Ray"
FRAME = "Main Textures"
# Ray -> Group.
RAY_LINKS = (("Ray UV", "UV1"), ("Base_UV", "Base_UV"), ("Base_UV A", "Base_UV A"), ("Base_bClamp", "Base_bClamp"),
             ("Dyn Base Offset", "Dyn Base Offset"), ("Base_ColorTint", "Base_ColorTint"),
             ("Radial Gain", "Base_Alpha_Multiply"))
SET_HERE = ("UV", "DP2 Bound", "DP2.x", "DP2.y")
DP2_LINKS = (("DP2.x", "DP2.x"), ("DP2.y", "DP2.y"))
PARTICLE_GROUP = "NG_ES_ParticleInputs"
AGE = "System Age"
ADDITIVE = "BLEND_Additive"
# The rebuilt statics sets: none (additive), and Second + Mask (any blend).
DECODED_STATICS = (frozenset(), frozenset({"UseSecondTex", "UseMaskTex"}))
INSTALL = package.OLDER_COMPENDIUM


def handles(master):
    return row_engine.has_rule(master, RULE_FRONT) or row_engine.has_rule(master, RULE_TAPS)


def front_end(master):
    return row_engine.row_of(master).get("front_end") or FRONT_END


def groups(ctx):
    """{name: group or None}: the three groups, from the file or appended from the compendium (once per run)."""
    found = getattr(ctx, "ray_groups", None)
    if found is None:
        from . import refraction_mp
        found = refraction_mp.groups_named(ctx, GROUPS)
        ctx.ray_groups = found
    return found


def missing_groups(ctx):
    return [name for name, group in groups(ctx).items() if group is None]


def refuse(ctx, plan, mis):
    """A renderer drawing an `M_Ray_S` MI without the installed groups: not placed, reported once."""
    if not any(handles(getattr(ctx.placer.materials.get(mi), "master", None)) for mi in mis if mi):
        return False
    missing = missing_groups(ctx)
    if not missing:
        return False
    plan.update(placed=False, reason="the compendium has no %s (%s)" % (", ".join(missing), INSTALL))
    if not getattr(ctx, "ray_reported", False):
        row_engine.code(ctx, "warn", "ray_compendium_unpatched", "M_Ray_S: the compendium has no %s -- %s; its "
                        "renderers are not placed" % (", ".join(missing), INSTALL))
        ctx.ray_reported = True
    return True


def ray_node(material, master=None):
    """The copy's front-end node, by its group."""
    name = front_end(master)
    return next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == name), None)


def nodes_to_fill(material, master):
    """The nodes a JSON or bound value may land on: the master group, then the front end."""
    from .. import effect_materials
    found = [effect_materials.group_node(material)]
    if handles(master):
        found.append(ray_node(material, master))
    return [n for n in found if n is not None]


def fill(ctx, material, node, info, view, obj, where):
    """The row's front end and taps on a filled copy (after its images). Returns the Ray node or None."""
    if not handles(info.master):
        return None
    tree = material.node_tree
    found = groups(ctx)
    ray = ray_node(material, info.master)
    if ray is None:
        if found.get(FRONT_END) is None:
            row_engine.code(ctx, "warn", "ray_compendium_unpatched", "%s: no %s group -- %s" % (where, FRONT_END, INSTALL))
            return None
        ray = tree.nodes.new("ShaderNodeGroup")
        ray.node_tree = found[FRONT_END]
        ray.location = (node.location.x - 450.0, node.location.y - 600.0)
    ray.name = ray.label = RAY_NODE
    # Interface defaults (the template's node may hold anything), then the JSON by name.
    for item in ray.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and hasattr(item, "default_value"):
            socket = next((s for s in ray.inputs if s.identifier == item.identifier), None)
            if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
                try:
                    socket.default_value = item.default_value
                except (TypeError, ValueError, AttributeError):
                    pass
    written, _missed = values.write_matches(ray, view, set(SET_HERE), report=ctx.report, where="%s/%s" % (where, RAY_NODE))
    for socket_name in written:
        socket = ray.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    wire_front_end(ctx, material, node, ray, where)
    if row_engine.has_rule(info.master, RULE_TAPS):
        taps(ctx, material, info, view, found, where)
    from . import depth_mp
    for image_name, switch in depth_mp.GATES.items():
        # Compiled out in this permutation: empty, not the default white.
        image_node = model_effects.image_node_named(material, image_name)
        if image_node is not None and switch in node.inputs and not node.inputs[switch].default_value:
            image_node.image = None
    # Culling off whatever the JSON (no TwoSided; moot on a camera-facing quad, and off keeps it visible whatever
    # winding the UE -> Blender mirror gives).
    material.use_backface_culling = False
    if obj is not None:
        obj.visible_shadow = False
    report_permutation(ctx, info, where, view)
    return ray


def wire_front_end(ctx, material, node, ray, where):
    """`UV Map UV0 -> Ray.UV` (kept or made), `UV Map UV0 -> Group.UV0` kept, the seven Ray -> Group links (`Ray UV`
    replaces whatever fed `Group.UV1`)."""
    links = material.node_tree.links
    uv_in = node.inputs.get("UV0")
    source = None
    if uv_in is not None and reroute.source(uv_in) is not None:
        source = reroute.source(uv_in)
        if source.node.type != "UVMAP":
            source = None
    ray_uv = ray.inputs.get("UV")
    if ray_uv is not None and reroute.source(ray_uv) is not None:
        source = source or reroute.source(ray_uv)
    if source is None:
        row_engine.code(ctx, "warn", "ray_links", "%s: no UV Map node feeds UV0 or %s.UV" % (where, RAY_NODE))
    elif ray_uv is not None and not ray_uv.is_linked:
        links.new(source, ray_uv)
    for output, socket_name in RAY_LINKS:
        out, into = ray.outputs.get(output), node.inputs.get(socket_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "ray_links", "%s: %s.%s -> %s is missing" % (where, RAY_NODE, output, socket_name))
            continue
        reroute.unlink(material.node_tree, into)
        links.new(out, into)


def frame_named(material, label):
    return next((n for n in material.node_tree.nodes if n.type == "FRAME"
                 and label in (naming.strip_suffix(n.name), n.label)), None)


def taps(ctx, material, info, view, found, where):
    """`Image Base` -> four Closest taps of the `Ray` texture through `NG_TexelQuad` and `NG_Bilerp4`."""
    tree, links = material.node_tree, material.node_tree.links
    base = model_effects.image_node_named(material, IMAGE_BASE)
    if base is None or found.get(TAPS_GROUP) is None or found.get(BILERP_GROUP) is None:
        row_engine.code(ctx, "warn", "ray_taps", "%s: no %s node or no %s / %s -- %s"
                        % (where, IMAGE_BASE, TAPS_GROUP, BILERP_GROUP, INSTALL))
        return False
    vector = base.inputs["Vector"]
    uv_from = reroute.source(vector)
    colour_to = reroute.targets(base.outputs["Color"])
    alpha_to = reroute.targets(base.outputs["Alpha"])
    if uv_from is None or len(colour_to) != 1 or len(alpha_to) != 1:
        row_engine.code(ctx, "warn", "ray_taps", "%s: %s is not wired as the template's (UV in, Color / Alpha out)"
                        % (where, IMAGE_BASE))
        return False
    reroute.unlink(tree, vector)
    reroute.unlink_out(tree, base.outputs["Color"])
    reroute.unlink_out(tree, base.outputs["Alpha"])
    frame = frame_named(material, FRAME)
    x, y = base.location

    def add(kind, name, offset):
        made = tree.nodes.new(kind)
        made.name = made.label = name
        made.parent = base.parent or frame
        made.location = (x + offset[0], y + offset[1])
        return made

    quad = add("ShaderNodeGroup", TAPS_NODE, (-300.0, 0.0))
    quad.node_tree = found[TAPS_GROUP]
    bilerp = add("ShaderNodeGroup", BILERP_NODE, (300.0, 0.0))
    bilerp.node_tree = found[BILERP_GROUP]
    images = [base] + [add("ShaderNodeTexImage", name, (0.0, -280.0 * (i + 1))) for i, name in enumerate(TAP_NAMES)]
    image = ray_image(ctx, material, info, view, where)
    for image_node in images:
        image_node.image = image
        image_node.interpolation, image_node.extension, image_node.projection = "Closest", "REPEAT", "FLAT"
    if image is not None:
        width, height = image.size[:]
        if not width or not height:
            row_engine.code(ctx, "warn", "ray_taps", "%s: %s has no pixel size; Base Taps keeps %s x %s"
                            % (where, image.name, quad.inputs["Width"].default_value, quad.inputs["Height"].default_value))
        else:
            quad.inputs["Width"].default_value, quad.inputs["Height"].default_value = float(width), float(height)
    links.new(uv_from, quad.inputs["UV"])
    for image_node, tap in zip(images, ("00", "10", "01", "11")):
        links.new(quad.outputs["UV" + tap], image_node.inputs["Vector"])
        links.new(image_node.outputs["Color"], bilerp.inputs["C" + tap])
        links.new(image_node.outputs["Alpha"], bilerp.inputs["A" + tap])
    links.new(quad.outputs["Fx"], bilerp.inputs["Fx"])
    links.new(quad.outputs["Fy"], bilerp.inputs["Fy"])
    links.new(bilerp.outputs["Color"], colour_to[0])
    links.new(bilerp.outputs["Alpha"], alpha_to[0])
    return True


def ray_image(ctx, material, info, view, where):
    """The MI's `Ray` texture (the colour table's colour space, Channel Packed), or None (reported; the taps stay empty)."""
    from ...core import json_read
    from .. import effect_sources
    from ...shading import textures
    written = view.textures.get(RAY_TEXTURE)
    if not written:
        row_engine.code(ctx, "warn", "ray_texture", "%s: no %s texture in the chain, the taps stay empty" % (where, RAY_TEXTURE))
        return None
    path = info.json.resolved.get(RAY_TEXTURE) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
    image = model_effects.image_for(ctx, material, written, path)
    if image is None:
        ctx.report.warn("texture", "%s: no file for %s (%s), so the taps stay empty"
                                   % (material.name, RAY_TEXTURE, effect_sources.leaf(effect_sources.norm(written))))
        return None
    if path is not None:
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def report_permutation(ctx, info, where, view=None):
    """Statics and translucency outside the rebuilt permutations (no statics additive; Second + Mask any blend):
    built, reported. A Second + Mask copy with a `Second_UV_Offset` (no input) is reported too."""
    statics = sorted(k for k, v in (getattr(info.json, "switches", {}) or {}).items()
                     if v and not k.endswith("InMobile"))
    if frozenset(statics) == DECODED_STATICS[1]:
        offset = tuple((view.colors.get("Second_UV_Offset") if view is not None else None) or (0.0, 0.0))[:2]
        if any(abs(v) > 1e-6 for v in offset):
            row_engine.code(ctx, "warn", "second_uv_offset", "%s: Second_UV_Offset %s has no input, left out"
                            % (where, offset))
        return
    if statics:
        row_engine.code(ctx, "warn", "ray_permutation", "%s: static %s -- unsupported permutation of M_Ray_S; built from "
                        "the values that map" % (where, ", ".join(statics)))
    elif info.blend != ADDITIVE:
        row_engine.code(ctx, "warn", "ray_permutation", "%s: %s -- unverified permutation (only additive no-statics is "
                        "supported); Additive off" % (where, info.blend))


def dp2(ctx, material, obj, plan, master, where):
    """A renderer that binds DynamicMaterialParameter2: DP2 Bound on, the two links, the attribute."""
    if not handles(master):
        return None
    from . import subuv
    ray = ray_node(material, master)
    entry = (((plan or {}).get("record") or {}).get("materialInputs") or {}).get("dynamic2")
    if ray is None or subuv.unbound(entry):
        return None
    source = values.group_node(material, PARTICLE_GROUP)
    if source is None:
        row_engine.code(ctx, "warn", "ray_links", "%s: no %s node for the DP2 links" % (where, PARTICLE_GROUP))
        return None
    ray.inputs["DP2 Bound"].default_value = True
    for output, socket_name in DP2_LINKS:
        out, into = source.outputs.get(output), ray.inputs.get(socket_name)
        if out is not None and into is not None:
            material.node_tree.links.new(out, into)
    value = subuv.dp2_value(ctx, plan, where)
    if value is not None and obj is not None and obj.type == "MESH":
        subuv.write(ctx, obj, value, where)
    row_engine.code(ctx, "warn", "ray_dp2_unverified", "%s: DynamicMaterialParameter2 bound -- the DP2 path of "
                    "NG_ES_Ray is not checked against the game; ww_DynParam2 %s" % (where, value))
    return value


def system_age(ctx, master, keyed):
    """`System Age` for one placement: minus the spawn time in the scene (seconds), 0 without a timeline."""
    if not handles(master) or keyed is None:
        return None
    scene = ctx.scene
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    return -float(keyed(0.0)) / fps
