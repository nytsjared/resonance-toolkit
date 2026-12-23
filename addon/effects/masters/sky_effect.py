"""`M_SkyEffect`, Daniya's witch sky.

One master, two static paths, both value sets on `WW_ES_Master` / `NG_ES_Master` (the row `M_SkyEffect`):

* **Path** -- the chain's `UseEffectSettings` (the row's `sky_effect_paths.switch`; off by default): off = the **sky**
  body (`MI_SkyBox_27003_MP` translucent, `_160002_MP` additive), on = the **effect** path (`_360001_MP`, `_MP2`):
  `M_SimpleEffect_MP` without the camera-distance fade, filled by the generic fill from the JSON (the row's own
  `force` covers both paths). `UseAllUV` on and `UseBase` off on the effect path are reported, not built.
* **Sky path** -- the sky-only parameter names onto the group (`params`: `NoiseUV` -> `UVParam` xyz / `UVParam A`,
  `BaseUV` -> `Base_UV` (R, G, 0) and `Base_UV_Offset` (B, A, 0), `Intensity` x 0.01 -> `Noise_Strength`, `Color` ->
  `Base_ColorTint`), then the path's `force`, the template node `Noise x BaseUV` (`Vector_001` = (BaseUV.R, BaseUV.G,
  1), found by name, input by identifier), the images (`CloudMask` -> `Image Base`, `NoiseTex` -> `Image Noise`; the
  other image nodes emptied, gated off), `UV1UV2` > 0 reported (UV index 2 is not built).
* **Particle values** -- the effect path keeps the usual particle values (DP0 bound); the sky path reads one: DP0.x
  -> `ParticleColor A`, `ParticleColor` (1, 1, 1, 1) from the force. The renderer's bound `Color` (`Emitter.Color2`) is
  the sky's `Base_ColorTint`. Values are the plan's static frame (`sky_curves_static`; the game's curves over time
  are not played).
* **Settings** -- Blended, Backface Culling off, Transparency Overlap on; the objects cast no shadow.
* **Facing** (`mesh_facing`) -- a camera-facing renderer drawn with this master is turned by `GN_ES_MeshFacing`, last in
  the stack: `UseCameraPosition` for `CameraPosition` (the hands), off for `CameraPlane`; `Mesh Orientation XYZ` / `W`
  the particle's `MeshOrientation`, `Pivot Offset` the renderer's `PivotOffset` (0, 0, 0 by default, not the
  interface's (0, 0, -1)), `Camera Offset` 0, `Unit Scale` 0.01. The object keeps the particle position and scale with
  no rotation and no `_Facing` empty (`geometry_facing`, the placer's hook).
* **Camera** -- a placed sky needs a camera clip end of 2000 m or more (the dome is 676-1259 m away):
  `clip_end_below_sky` otherwise.
"""

from ...core import naming, package
from .. import model_effects, row_engine
from ...shading import values

MASTER = "M_SkyEffect"
RULE_PATHS, RULE_FACING = "sky_effect_paths", "mesh_facing"
SKY, EFFECT = "sky", "effect"
FACING_GROUP = "GN_ES_MeshFacing"
FACING_MODES = ("CameraPosition", "CameraPlane")
NODE_INPUT = "Vector_001"
EMPTIED = ("Image Second", "Image Mask", "Image Dissolve")
DP0_X = "Dyn Base Offset"                       # DP0.x
PARTICLE_COLOR, PARTICLE_ALPHA = "ParticleColor", "ParticleColor A"
BOUND_COLOR = "Color"
CLIP_END = 2000.0                               # m
UNIT_SCALE = 0.01


def handles(master):
    return row_engine.has_rule(master, RULE_PATHS)


def honoured(master):
    """The switches this module answers for: the path switch, and the effect path's reported `UseAllUV` / `UseBase`."""
    if not handles(master):
        return ()
    return tuple(k for k in (paths(master).get("switch"), "UseAllUV", "UseBase") if k)


def paths(master):
    return row_engine.row_of(master).get(RULE_PATHS) or {}


def path_of(master, view):
    """`sky` or `effect`, from the chain's static switch (the row's default when the chain has none)."""
    switch = paths(master).get("switch")
    return EFFECT if switch and row_engine.switch_value(master, view, switch) else SKY


def info_path(info):
    from .. import effect_materials
    return path_of(info.master, effect_materials.merged(info.json))


# ---------------------------------------------------------------------- the fill hooks

def component(value, how):
    """One `params` read: `xyz` / `xy0` / `zw0` -> an RGBA, an int -> that component, `x<f>` -> times f."""
    if isinstance(how, int):
        return float(value[how]) if isinstance(value, (list, tuple)) and len(value) > how else None
    if how.startswith("x") and how[1:].replace(".", "", 1).isdigit():
        return float(value) * float(how[1:]) if isinstance(value, (int, float)) else None
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    picked = {"xyz": (value[0], value[1], value[2]), "xy0": (value[0], value[1], 0.0),
              "zw0": (value[2], value[3] if len(value) > 3 else 0.0, 0.0)}.get(how)
    return tuple(float(v) for v in picked) + (1.0,) if picked else None


def translate(ctx, view, info, where):
    """The sky path's parameter names onto the group's, in the view the fill writes from (the effect path is left
    alone). Returns the view."""
    if not handles(info.master) or path_of(info.master, view) != SKY:
        return view
    for socket_name, (key, how) in (paths(info.master).get(SKY, {}).get("params") or {}).items():
        source = view.colors.get(key, view.scalars.get(key))
        value = component(source, how) if source is not None else None
        if value is None:
            row_engine.code(ctx, "warn", "sky_param_missing", "%s: %s has no %s, so %s keeps the interface default"
                            % (where, info.name, key, socket_name))
            continue
        if isinstance(value, tuple):
            view.colors[socket_name] = value
        else:
            view.scalars[socket_name] = value
    return view


def after_fill(ctx, material, node, info, view, where):
    """After the generic fill: the sky path's force and template node, the effect path's reports, the settings."""
    if not handles(info.master):
        return
    row = paths(info.master)
    path = path_of(info.master, view)
    material["ww_sky_path"] = path
    if path == SKY:
        for socket_name, value in (row.get(SKY, {}).get("force") or {}).items():
            socket = node.inputs.get(socket_name)
            if socket is not None and not socket.is_linked:
                values.set_socket(socket, tuple(value) if isinstance(value, list) else value)
        for node_name, spec in (row.get(SKY, {}).get("node_values") or {}).items():
            node_value(ctx, material, node_name, spec, view, where)
        uv = row.get(SKY, {}).get("uv1uv2") or {}
        if uv and float(view.scalars.get(uv.get("param"), 0.0)) > float(uv.get("threshold", 0.0)):
            row_engine.code(ctx, "warn", uv.get("report", "uv1uv2_uv_index_2"), "%s: %s %s selects UV index 2; %s read "
                            "UV1 (not built)" % (where, uv.get("param"), view.scalars[uv["param"]],
                                                    " / ".join(uv.get("sockets") or ())))
    else:
        reports = row.get(EFFECT, {}).get("reports") or {}
        if view.switches.get("UseAllUV") and "UseAllUV" in reports:
            row_engine.code(ctx, "warn", reports["UseAllUV"], "%s: UseAllUV on, not supported" % where)
        if "UseBase" in view.switches and not view.switches["UseBase"] and "UseBase=false" in reports:
            row_engine.code(ctx, "warn", reports["UseBase=false"], "%s: UseBase off is not expressible on "
                            "NG_ES_Master; built as on" % where)
    # Blended, two-sided (the camera is inside the dome), Transparency Overlap on.
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = False
    material.use_transparency_overlap = True


def noise_node(material):
    """The template's `Noise x BaseUV` node on a copy, or None (other modules count around it)."""
    return next((n for n in material.node_tree.nodes if naming.strip_suffix(n.name) == "Noise x BaseUV"), None) \
        if material.node_tree is not None else None


def node_value(ctx, material, node_name, spec, view, where):
    """A template node's input from the row (`Noise x BaseUV`.`Vector_001` = (BaseUV.R, BaseUV.G, 1))."""
    target = next((n for n in material.node_tree.nodes if naming.strip_suffix(n.name) == node_name), None)
    socket = next((s for s in target.inputs if s.identifier == spec.get("input")), None) if target else None
    if socket is None:
        row_engine.code(ctx, "warn", "sky_node_missing", "%s: the template has no %s (%s); %s"
                        % (where, node_name, spec.get("input"), package.OLDER_COMPENDIUM))
        return False
    value = []
    for part in spec.get("value") or ():
        if isinstance(part, str):
            key, _, channel = part.partition(".")
            source = view.colors.get(key)
            if source is None:
                row_engine.code(ctx, "warn", "sky_param_missing", "%s: no %s, so %s keeps (1, 1, 1)"
                                % (where, key, node_name))
                return False
            value.append(float(source["RGBA".index(channel)]))
        else:
            value.append(float(part))
    socket.default_value = value
    return True


def after_images(ctx, material, info, view, where):
    """The sky path's images (`CloudMask`, `NoiseTex` into their nodes by the colour table's colour space; the row's
    space is the one the game's shader reads, a different one reported) and the other image nodes emptied (gated
    off)."""
    if not handles(info.master):
        return
    if material.get("ww_sky_path") != SKY:
        # `Image Dissolve` is empty on every path (gated off; not the default white).
        image_node = model_effects.image_node_named(material, "Image Dissolve")
        if image_node is not None:
            image_node.image = None
        return
    from ...core import json_read
    from .. import effect_sources
    from ...shading import textures
    root = effect_sources.root_of(ctx)
    for key, (node_name, space) in (paths(info.master).get(SKY, {}).get("textures") or {}).items():
        image_node = model_effects.image_node_named(material, node_name)
        written = view.textures.get(key)
        if image_node is None or not written:
            row_engine.code(ctx, "warn", "texture_missing", "%s: %s %s, so %s keeps the template's" % (
                where, key, "names nothing" if not written else "has no node", node_name))
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            row_engine.code(ctx, "warn", "texture_missing", "%s: no file for %s (%s)" % (
                where, key, effect_sources.leaf(effect_sources.norm(written))))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
            if image.colorspace_settings.name != space:
                row_engine.code(ctx, "note", "sky_colorspace", "%s: %s is %s by the texture's JSON / table, %s by the "
                                "decode" % (where, image.name, image.colorspace_settings.name, space))
        image_node.image = image
    for node_name in EMPTIED:
        image_node = model_effects.image_node_named(material, node_name)
        if image_node is not None:
            image_node.image = None


# ---------------------------------------------------------------------- particle values

def particle_values(ctx, info, particle, series, ages, bound):
    """(particle, series, ages, bound) for the copy: the sky path reads DP0.x as `ParticleColor A` and nothing else
    (the force writes `ParticleColor`), and the bound `Color` is its `Base_ColorTint`. The effect path keeps the usual
    particle values."""
    if not handles(info.master) or info_path(info) != SKY:
        return particle, series, ages, bound
    where = info.name
    if particle is not None:
        alpha = particle.get(DP0_X)
        particle = {PARTICLE_ALPHA: alpha} if alpha is not None else {}
        if alpha is None:
            row_engine.code(ctx, "note", "sky_dp0_unbound", "%s: no DP0.x, so ParticleColor A keeps 1" % where)
    # DP0.x drives the alpha alone: its samples move to the alpha socket (the last one when several match).
    if series:
        found = [v for (name, _index), v in series.items() if name == DP0_X]
        series = {(PARTICLE_ALPHA, None): found[-1]} if found else {}
    if ages:
        found = [v for (name, _index), v in ages.items() if name == DP0_X]
        ages = {(PARTICLE_ALPHA, None): found[-1]} if found else {}
    if bound and BOUND_COLOR in bound:
        bound = dict(bound)
        bound["Base_ColorTint"] = bound.pop(BOUND_COLOR)
    if particle or series:
        row_engine.code(ctx, "note", "sky_curves_static", "%s: the particle values are the plan's static frame (the "
                        "ramp, User.Alpha and camera fade curves are not played)" % where)
    return particle, series, ages, bound


# ---------------------------------------------------------------------- facing (mesh_facing)

def sky_masters(ctx, item):
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    found = []
    for mi in item["materials"] or [m for _s, m in effect_sources.mesh_slots(root, item["mesh"])]:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is not None and row_engine.has_rule(info.master, RULE_FACING):
            found.append(info.master)
    return found


def facing_group(ctx):
    from . import refraction_mp
    return refraction_mp.groups_named(ctx, (FACING_GROUP,)).get(FACING_GROUP)


def geometry_facing(ctx, item, plan):
    """The placer's hook: a camera-facing renderer drawn with a `mesh_facing` master is turned by `GN_ES_MeshFacing`
    (no `_Facing` empty, no rotation). Without the group in the compendium: the empty route, reported."""
    if plan is None or plan.get("facing") not in FACING_MODES or not sky_masters(ctx, item):
        return False
    if facing_group(ctx) is None:
        row_engine.code(ctx, "warn", "group_missing", "%s is not in the compendium, so %s faces the camera by the "
                        "_Facing empty (CameraPlane)" % (FACING_GROUP, item["mesh"]))
        return False
    return True


def apply(ctx, mesh, step, where):
    """`GN_ES_MeshFacing` last in the stack of a facing renderer's object; no shadow on any sky object. Returns the
    modifier or None."""
    plan = step.get("particle")
    masters = sky_masters(ctx, step["item"])
    if not masters:
        return None
    mesh.visible_shadow = False
    if not geometry_facing(ctx, step["item"], plan):
        return None
    from ...core import modifiers
    group = facing_group(ctx)
    modifier = mesh.modifiers.new(FACING_GROUP, "NODES")
    modifier.node_group = group
    q = plan.get("orientation")
    pivot = step["item"].get("pivot") or [0.0, 0.0, 0.0]
    settings = {"UseFacing": True, "UseCameraPosition": plan["facing"] == "CameraPosition",
                "Use Camera Override": False, "Camera Offset": 0.0, "Unit Scale": UNIT_SCALE,
                "Pivot Offset": tuple(float(v) for v in pivot)}
    if q is not None and len(q) == 4:
        settings["Mesh Orientation XYZ"] = tuple(float(v) for v in q[:3])
        settings["Mesh Orientation W"] = float(q[3])
    else:
        row_engine.code(ctx, "warn", "facing_orientation_missing", "%s: no constant MeshOrientation, so %s keeps the "
                        "group's default orientation" % (where, FACING_GROUP))
    ids = modifiers.input_identifiers(group)
    missing = [key for key in settings if key not in ids]
    for key, value in settings.items():
        if key in ids:
            modifiers.set_input(modifier, ids[key], value)
    if missing:
        row_engine.code(ctx, "warn", "sky_node_missing", "%s: %s has no %s; %s"
                        % (where, FACING_GROUP, ", ".join(missing), package.OLDER_COMPENDIUM))
    keep_last(mesh)
    row_engine.code(ctx, "note", "mesh_facing", "%s: %s (%s), Pivot Offset %s" % (
        where, FACING_GROUP, plan["facing"], settings["Pivot Offset"]))
    return modifier


def keep_last(mesh):
    """`GN_ES_MeshFacing` stays the last modifier."""
    for index, modifier in enumerate(mesh.modifiers):
        if modifier.type == "NODES" and modifier.node_group is not None \
                and naming.strip_suffix(modifier.node_group.name) == FACING_GROUP and index != len(mesh.modifiers) - 1:
            mesh.modifiers.move(index, len(mesh.modifiers) - 1)
            return


# ---------------------------------------------------------------------- the camera

def check_camera(ctx, objects, where):
    """`clip_end_below_sky` when a sky object was placed and the scene camera ends before 2000 m."""
    sky = [o for o in objects if o.type == "MESH" and any(
        s.material is not None and handles(s.material.get("ww_master")) for s in o.material_slots)]
    camera = ctx.scene.camera if getattr(ctx, "scene", None) is not None else None
    if sky and camera is not None and camera.data.clip_end < CLIP_END:
        row_engine.code(ctx, "warn", "clip_end_below_sky", "%s: %s ends at %.0f m; the sky dome is 676-1259 m away, so "
                        "set its Clip End to %.0f m or more" % (where, camera.name, camera.data.clip_end, CLIP_END))
        return True
    return False
