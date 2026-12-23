"""`M_PBREffect_Paint_MP` (Aimisi plunge pit): the Niagara material-parameter bindings as a table channel.

A Paint renderer binds `Base_Alpha_Multiply` (the fade) and, on one leaf, `MeshPaintMaskUVScaleBias` (the mask pulse) to emitter
curves of its system. The extractor writes no `.niagara_tables.json` for such a system, so the converter reads the curves itself:

* `<system>.niagara_transforms.json`: the renderer's `materialParameters` (the bound parameter names and their `atAge` samples at
  five times) and the emitter's `lifetime`; the renderer is found by its override material's name.
* `<system>.json`: the `SystemUpdateScript`'s `CachedDefaultDataInterfaces` name `<emitter>.<name>.FloatCurve` and point at an export
  whose `ShaderLUT` is UE's curve LUT (`LUTMinTime`, `LUTInvTimeRange`, `LUTNumSamplesMinusOne`). Sampling is UE's, in float32:
  `x = sat((t - min) inv) (N - 1)`, a lerp of the two neighbours. `Base_Alpha_Multiply` is the curve of that name;
  `MeshPaintMaskUVScaleBias` .R / .G are the curve `ScalePaintMaskUVFLoat` x 0.001 (the factor is checked against the `atAge`
  samples before use: a sample that differs by more than 1e-6 refuses the table and warns).
* The table object holds `ROWS` (2201) rows at u = i / (ROWS - 1) of the emitter lifetime: that grid contains every LUT knot of both
  curves, so the table reader's row lerp equals the LUT law. Attribute `ww_lut_mat0` = (Base_Alpha_Multiply, mask .R, mask .G, 0)
  and `ww_lut_rows` = ROWS on every point; `GN_NiagaraTable` (`Write Mat Params` on) writes it as `ww_MatParam0`, which the template's
  `Attr MatParam0` feeds to the group's `Bound Params`.
* The copy's `UseBoundAlphaMultiply` / `UseBoundMaskUVScale` go on only for the parameters the leaf's renderer binds, and only
  together with a modifier that reads the table; the template's `Effect Age` takes the same `Spawn Time` as the modifier.
"""

import numpy as np

from .. import curve_tables, effect_sources, row_engine
from ...core import json_read, modifiers

ROWS = 2201
ALPHA, MASK = "Base_Alpha_Multiply", "MeshPaintMaskUVScaleBias"
MASK_CURVE, MASK_FACTOR = "ScalePaintMaskUVFLoat", 0.001
CHANNEL, ATTRIBUTE = "ww_lut_mat0", "ww_MatParam0"
CHECK_TOLERANCE = 1e-6
TABLE_GROUP = "GN_NiagaraTable"
SWITCHES = {ALPHA: "UseBoundAlphaMultiply", MASK: "UseBoundMaskUVScale"}
AGE_NODE = "Effect Age"


def load(root, system, suffix):
    path = effect_sources.package_file(root, system, suffix)
    return json_read.load(path) if path is not None and path.is_file() else None


def renderer_of(transforms, leaf):
    """(emitter, renderer) of the mesh renderer whose first override material is `leaf`, else (None, None)."""
    for emitter in (transforms or {}).get("emitters") or []:
        for renderer in emitter.get("meshRenderers") or []:
            materials = renderer.get("overrideMaterials") or []
            if materials and str(materials[0]).rsplit("/", 1)[-1] == leaf:
                return emitter, renderer
    return None, None


def bound_parameters(transforms, leaf):
    """{parameter name: its `materialParameters` entry} of the leaf's renderer ({} when it has none)."""
    _emitter, renderer = renderer_of(transforms, leaf)
    return {p["parameter"]: p for p in (renderer or {}).get("materialParameters") or [] if isinstance(p, dict) and p.get("parameter")}


def curves_of(system_json, emitter):
    """{curve name: LUT record} of the `<emitter>.<name>.FloatCurve` data interfaces of the SystemUpdateScript."""
    exports = system_json if isinstance(system_json, list) else []
    script = next((e for e in exports if isinstance(e, dict) and e.get("Name") == "SystemUpdateScript"), None)
    found = {}
    prefix = emitter + "."
    for item in ((script or {}).get("Properties") or {}).get("CachedDefaultDataInterfaces") or []:
        name = item.get("Name") or ""
        if not (name.startswith(prefix) and name.endswith(".FloatCurve")):
            continue
        try:
            index = int(str(item["DataInterface"]["ObjectPath"]).rsplit(".", 1)[1])
            props = exports[index]["Properties"]
            found[name[len(prefix):-len(".FloatCurve")]] = {
                "lut": np.asarray(props["ShaderLUT"], np.float32), "min": np.float32(props.get("LUTMinTime", 0.0)),
                "inv": np.float32(props.get("LUTInvTimeRange", 1.0)), "last": int(props["LUTNumSamplesMinusOne"])}
        except (KeyError, IndexError, ValueError, TypeError):
            continue
    return found


def sample(curve, t):
    """UE's curve LUT sampling in float32."""
    f = np.float32
    x = f(min(max((f(t) - curve["min"]) * curve["inv"], 0.0), 1.0)) * f(curve["last"])
    a = int(np.floor(x))
    b = min(a + 1, curve["last"])
    w = f(x - f(a))
    return float(f(curve["lut"][a] + (curve["lut"][b] - curve["lut"][a]) * w))


def model(curves, t):
    """(Base_Alpha_Multiply, mask .R, mask .G) at emitter age t; a missing curve gives None for its entries."""
    alpha = sample(curves[ALPHA], t) if ALPHA in curves else None
    mask = float(np.float32(np.float32(sample(curves[MASK_CURVE], t)) * np.float32(MASK_FACTOR))) if MASK_CURVE in curves else None
    return alpha, mask, mask


def check(curves, bound):
    """[] when the curve model equals every bound parameter's `atAge` samples within CHECK_TOLERANCE, else the differences."""
    bad = []
    for name, entry in bound.items():
        at = entry.get("atAge") if isinstance(entry.get("atAge"), dict) else None
        if name not in (ALPHA, MASK) or not at:
            continue
        for t, value in zip(at.get("times") or [], at.get("values") or []):
            alpha, mask, _m = model(curves, float(t))
            want = [alpha] if name == ALPHA else [mask, mask]
            for got, ref in zip(want, value):
                if got is None or ref is None or abs(got - float(ref)) > CHECK_TOLERANCE:
                    bad.append("%s at %s s: curve %s, transforms file %s" % (name, t, got, ref))
    return bad


def rows(curves, lifetime):
    """The table channel: float32 (ROWS, 4) = (Base_Alpha_Multiply, mask .R, mask .G, 0) at u = i / (ROWS - 1) of `lifetime` seconds.
    A parameter without a curve is written as 1 (alpha) / 0 (mask)."""
    out = np.zeros((ROWS, 4), np.float32)
    for i in range(ROWS):
        alpha, mask, _m = model(curves, i / (ROWS - 1.0) * lifetime)
        out[i, 0] = 1.0 if alpha is None else alpha
        out[i, 1] = out[i, 2] = 0.0 if mask is None else mask
    return out


def plan(ctx, system, leaves):
    """What the Paint renderers of `leaves` ({leaf name: material}) bind, from the system's files:
    {"rows", "lifetime", "emitter", "bound": {leaf: set of bound parameter names}} or None (nothing to build; reported when refused)."""
    root = effect_sources.root_of(ctx)
    transforms = load(root, system, ".niagara_transforms.json")
    bound, emitter, lifetime = {}, None, 1.0
    for leaf in leaves:
        found_emitter, _renderer = renderer_of(transforms, leaf)
        names = {n for n in bound_parameters(transforms, leaf) if n in (ALPHA, MASK)}
        others = sorted(n for n in bound_parameters(transforms, leaf) if n not in (ALPHA, MASK))
        if others:
            row_engine.code(ctx, "warn", "paint_binding_unbuilt", "%s: the renderer binds %s, which this build does not carry (only %s and %s)"
                            % (leaf, ", ".join(others), ALPHA, MASK))
        if names and found_emitter is not None:
            bound[leaf] = names
            emitter = emitter or found_emitter
    if not bound:
        return None
    system_json = load(root, system, ".json")
    curves = curves_of(system_json, emitter["name"])
    lifetime = float(emitter.get("lifetime") or 1.0) if not isinstance(emitter.get("lifetime"), dict) else 1.0
    every = {}
    for leaf in bound:
        every.update(bound_parameters(transforms, leaf))
    missing = [n for n in {m for names in bound.values() for m in names} if (n == ALPHA and ALPHA not in curves) or (n == MASK and MASK_CURVE not in curves)]
    bad = check(curves, every) if not missing else ["no curve for %s" % ", ".join(missing)]
    if bad:
        row_engine.code(ctx, "warn", "paint_binding_refused", "%s: the bindings are not built (%s); the copies keep the leaf's values"
                        % (effect_sources.leaf(system), "; ".join(bad[:2])))
        return None
    return {"rows": rows(curves, lifetime), "lifetime": lifetime, "emitter": emitter["name"], "bound": bound}


def table_object(ctx, system, plan_, export):
    """The shared table object of the renderer (made once), in the neutral collection."""
    import bpy
    from .. import placer
    source = "%s / %s / %s" % (system, plan_["emitter"], export)
    name = "%s%s_%s_%s_mat0" % (curve_tables.PREFIX, effect_sources.leaf(system), plan_["emitter"], export)
    found = next((o for o in bpy.data.objects if o.type == "MESH" and o.get(curve_tables.SOURCE) == source and CHANNEL in o.data.attributes
                  and len(o.data.vertices) == ROWS), None)
    if found is None:
        mesh = bpy.data.meshes.new(name)
        mesh.vertices.add(ROWS)
        rows_attr = mesh.attributes.new(curve_tables.ROWS_ATTR, "INT", "POINT")
        rows_attr.data.foreach_set("value", np.full(ROWS, ROWS, np.int32))
        curve_tables.write_attribute(mesh, CHANNEL, plan_["rows"])
        mesh.update()
        found = bpy.data.objects.new(name, mesh)
        found[placer.PLACED] = True
        found[curve_tables.SOURCE] = source
        found[curve_tables.ROWS] = ROWS
        found[curve_tables.BLOCKS] = 1
        found[curve_tables.ATTRIBUTES_PROPERTY] = '["%s"]' % CHANNEL
    curve_tables.settle(found, getattr(ctx, "scene", None))
    return found


def apply(ctx, mesh, step, where, add_group):
    """The binding stack of a Paint mesh: `GN_NiagaraTable` with `Write Mat Params` (when no table modifier reads the renderer yet),
    the copies' `UseBound*` switches for exactly the bound slots and the shared `Spawn Time`. `add_group` is pbr_effect's.
    Returns the modifiers added."""
    from .. import effect_materials
    slots = {s.material.get(effect_materials.MI_PROPERTY): s.material for s in mesh.material_slots
             if s.material is not None and s.material.get("ww_master") == "M_PBREffect_Paint_MP"}
    system = step.get("system")
    if not slots or not system:
        return []
    found = plan(ctx, system, list(slots))
    if found is None:
        return []
    # Scene seconds, as every scene-time table reads them: the on frame (which already holds the particle's own
    # spawn delay) over the frame rate. A step with no on frame falls back to the delay after the system start.
    if step.get("spawn_frame") is not None:
        scene = ctx.scene
        spawn = float(step["spawn_frame"]) / (scene.render.fps / (scene.render.fps_base or 1.0))
    else:
        spawn = float(step.get("particle_spawn") or 0.0)
    export =(step.get("item") or {}).get("export")
    existing = curve_tables.table_modifier(mesh)
    made = []
    obj = table_object(ctx, system, found, export)
    if existing is None:
        settings = {"Table": obj, "Block": 0, "UseSceneTimeAge": True, "Spawn Time": spawn, "Lifetime": float(found["lifetime"]),
                    "Write Mat Params": True, "Write Particle Color": False, "Write DP0": False, "Write DP1": False, "Write DP2": False,
                    "Write DP3": False, "Write Orientation": False, "Write Position": False}
        modifier = add_group(ctx, mesh, TABLE_GROUP, settings, where)
        if modifier is not None:
            made.append(modifier)
    else:
        ids = modifiers.input_identifiers(existing.node_group)
        tables = curve_tables.tables_of(mesh)
        if not tables or CHANNEL not in tables[0].data.attributes:
            row_engine.code(ctx, "warn", "paint_binding_table_conflict", "%s: the mesh's %s reads a table without %s, so the bindings are "
                            "not built" % (where, TABLE_GROUP, CHANNEL))
            return []
        if "Write Mat Params" in ids:
            modifiers.set_input(existing, ids["Write Mat Params"], True)
        spawn = float(modifiers.get_input(existing, ids["Spawn Time"]) or 0.0) if "Spawn Time" in ids else spawn
    for leaf, material in slots.items():
        node = next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                     and n.node_tree.name.split(".")[0] == "NG_PBRShadingEffect01"), None)
        if node is None or leaf not in found["bound"]:
            continue
        for parameter, switch in SWITCHES.items():
            if switch in node.inputs:
                node.inputs[switch].default_value = parameter in found["bound"][leaf]
        age = material.node_tree.nodes.get(AGE_NODE)
        if age is not None:
            age.inputs[1].default_value = spawn
        row_engine.code(ctx, "note", "paint_binding", "%s: %s bound through %s (%d rows, %s s lifetime, Spawn Time %s s)" % (
            material.name, ", ".join(sorted(found["bound"][leaf])), obj.name, ROWS, found["lifetime"], spawn))
    return made
