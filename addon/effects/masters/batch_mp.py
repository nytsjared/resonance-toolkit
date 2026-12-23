"""The `*_MPBatched` masters (`M_SimpleEffect_MPBatched`, `M_SimpleEffect_Fog_MPBatched`): the placer
side of a batch mesh (`Effect\\Mesh\\BatchParticles\\Mod_Batch*`), whose vertex shader turns every element of the mesh into
a small camera-facing card.

The material copies are the master rows' ordinary values-only `WW_ES_Master` path. Here:

* `geometry_facing` -- a renderer drawn with a batch master is turned by `GN_ES_BatchBillboard` (no `_Facing` empty, no
  object rotation), when the compendium has the group.
* `object_keys` -- the object carries the emitter frame only: no particle scale (the batch group applies it; a second
  one in the object matrix would scale the element centres but not the cards), no rotation; no location when the table
  writes `ww_ParticlePosition`. Without a table position a constant location becomes the batch group's `Particle
  Position` (UE cm, e.g. the ring's (0, 0, 150)); a keyed one stays keyed on the object (the same rule: X = W x_p
  is affine in W). The table group reads no orientation or position (`Off`).
* `apply` (last in the stack, `APPLY_LAST`) on a mesh that wears a batch master:
  1. exact `COL0` (`col0_exact`): FLOAT_COLOR POINT, byte / 255 read from the `.uemodel` itself (UEFormat's
     deserializer), on every mesh under `Effect/Mesh/BatchParticles/` (the importer's BYTE_COLOR CORNER read through
     the linear property is up to 1.05 byte off; one byte turns an element 0.48 of a turn);
  2. `GN_NiagaraTable` in `Attribute` mode, `Orientation` / `Position` Off, `Pivot Offset` 0; `Write Orientation` /
     `Write Position` on when the table has the channel; `Write DP2` / `Write DP3` on when the table has the channel or
     the transforms file a bound constant (else off: the batch group's own unbound fallback, the VS's); a renderer with
     no table gets the group with no table, its constants, `Life Gate` off;
  3. `GN_ES_BatchBillboard` last: `UseBatch` on, `UV0` / `COL0`, `Unit Scale` 0.01, `Particle Scale` (the particle
     scale when no table group writes `ww_ParticleScale`, else 1), `MaterialRandom` 0.5 (the midpoint of the game's
     per-particle random), `Velocity` (below), `SourceSize` / `MiddleOffset` / `b_UseRandomRotation` /
     `RotationFixLockZ` and, when the group has them, `UseCameraScaleDown` + the four `CameraScaleDown*` values from
     the MI chain over the master's defaults (the group's interface defaults where neither has one), the scene camera;
  4. no shadow; no `GN_ES_ParticleScale` / `GN_ES_MeshFacing` (removed if a hook added one: reported).
* `Velocity` (the card's up axis, UE axes, direction only): the transforms file's `velocity` when constant, else the
  direction the particle's table position moves over its life (first to last row; *reasoned*: Niagara solves the
  position from the velocity), else (0, 0, 1) (+Z: what the VS does with an unbound velocity).
* Reports: `batch_stack` (one note per renderer), `batch_unverified` (statics not checked against the game: `LockZ` off,
  `BatchParticleUseDebug` on, noise scatter, Speed, ZFade; drawn as the checked permutation),
  `batch_camera_scale_down_missing` (the chain turns it on and the group has no input), `batch_uv1_missing`,
  `batch_col0` (no colour in the `.uemodel`, or a vertex count that does not match), `batch_orientation_dropped`.
"""

import numpy as np

from ...core import modifiers, naming, package
from .. import row_engine

MASTERS = ("M_SimpleEffect_MPBatched", "M_SimpleEffect_Fog_MPBatched")
GROUP, TABLE_GROUP = "GN_ES_BatchBillboard", "GN_NiagaraTable"
FORBIDDEN = ("GN_ES_ParticleScale", "GN_ES_MeshFacing")     # the batch group applies the scale and the facing
MESH_FOLDER = "effect/mesh/batchparticles/"
VERTEX_COLOUR, UV0, UV1 = "COL0", "UV0", "UV1"
EXACT_TAG = "ww_col0_exact"         # on the mesh data: COL0 already rewritten from the file
# Inputs from the MI chain (scalar or vector parameter -> group input), then the camera scale-down (Fog_MPBatched).
CHAIN_VECTORS = ("SourceSize", "MiddleOffset")
CHAIN_SCALARS = ("b_UseRandomRotation", "RotationFixLockZ")
CAMERA_SWITCH = "UseCameraScaleDown"
CAMERA_SCALARS = ("CameraScaleDownFrom", "CameraScaleDownRange", "CameraScaleDownMin", "CameraScaleDownMax")
# Statics not checked against the game: reported, drawn as the checked permutation.
UNVERIFIED_ON = ("BatchParticleUseDebug", "UseNoiseScatter", "UseSpeed", "LocalSpeed", "UseZFade", "ZFade",
                 "FadeWithWater", "UseSphereMask", "UseDitherMask", "UseAllUV")
LOCK_Z = "LockZ"
MATERIAL_RANDOM = 0.5
HONOURED_STATICS = (LOCK_Z, CAMERA_SWITCH)  # the batch group answers for these (no `NG_ES_Master` input)


def handles(master):
    return master in MASTERS


def honoured(master):
    """The statics the batch group honours (not `switches_not_in_group`)."""
    return HONOURED_STATICS if handles(master) else ()


# ---------------------------------------------------------------------- which renderers

def infos(ctx, step):
    """The material infos of a step's MIs (override materials, else the mesh's own slots)."""
    from .. import effect_sources
    item = step.get("item") or {}
    mis = item.get("materials") or ([m for _s, m in effect_sources.mesh_slots(effect_sources.root_of(ctx), item["mesh"])]
                                    if item.get("mesh") else [])
    return [ctx.placer.materials.get(mi) for mi in mis if mi and ctx.placer.materials.get(mi) is not None]


def batch_info(ctx, step):
    """The first batch-master material info of the step, or None."""
    if step.get("particle") is None or step.get("kind"):
        return None
    return next((i for i in infos(ctx, step) if handles(getattr(i, "master", None))), None)


def group(ctx, name=GROUP):
    from . import refraction_mp
    return refraction_mp.groups_named(ctx, (name,)).get(name)


def geometry_facing(ctx, step):
    """The placer's hook: a batch renderer faces the camera by `GN_ES_BatchBillboard` (no `_Facing` empty)."""
    if batch_info(ctx, step) is None:
        return False
    if group(ctx) is None:
        row_engine.code(ctx, "warn", "group_missing", "%s is not in the compendium, so the batch mesh %s is drawn raw"
                        % (GROUP, step["item"]["mesh"]))
        return False
    return True


def object_keys(ctx, step, table, keys):
    """The object's keys for a batch renderer (`geometry_facing` true): rotation identity, scale 1, no location when
    the table writes the position. The table plan's menus are set Off here. The particle scale and the
    dropped rotation are kept on the step for `apply`."""
    from mathutils import Matrix, Vector
    write_position = table is not None and "ww_lut_pos" in table["layout"]["attributes"]
    step["batch_table"] = table
    if table is not None:
        table["orientation"], table["position"] = "Off", "Off"
        table["scale_on_group"] = True
    first = keys[0]
    step["batch_scale"] = tuple(float(v) for v in first[3])
    turned = first[2]
    step["batch_rotation_dropped"] = turned is not None and not _identity(turned)
    out = [(age, Vector() if write_position else Vector(location), Matrix.Identity(4), Vector((1.0, 1.0, 1.0)))
           for age, location, _rotation, _scale in keys]
    head = out[0]
    if all(k[1] == head[1] for k in out):
        if not write_position:
            # A constant position: the batch group's `Particle Position` (UE cm, component space).
            step["batch_position"] = (head[1].x * 100.0, -head[1].y * 100.0, head[1].z * 100.0)
        return [(None, Vector(), head[2], head[3]) if not write_position else (None,) + tuple(head[1:])]
    return out


def _identity(matrix, tol=1e-6):
    from mathutils import Matrix
    m = matrix.to_4x4() if hasattr(matrix, "to_4x4") else Matrix(matrix)
    rot = m.to_3x3()
    ident = Matrix.Identity(3)
    return all(abs(rot[i][j] - ident[i][j]) < tol for i in range(3) for j in range(3))


# ---------------------------------------------------------------------- exact COL0

def under_folder(package):
    return MESH_FOLDER in str(package or "").replace("\\", "/").lower()


def exact_colours(ctx, path, count):
    """The `.uemodel`'s first vertex colour as (count, 4) float32 byte / 255, from UEFormat's deserializer (the LOD
    whose vertex count is `count`), cached per file; None (with the reason) when it has none."""
    cache = getattr(ctx, "batch_colours", None)
    if cache is None:
        cache = ctx.batch_colours = {}
    key = str(path)
    if key not in cache:
        from ...importer import ueformat
        try:
            dto = ueformat.parse(path)
        except Exception as error:       # noqa: BLE001 -- any reader failure is reported, the import keeps its COL0
            cache[key] = (None, "UEFormat could not read it (%s)" % error)
        else:
            lods = list(getattr(dto, "lods", None) or [])
            cache[key] = (lods, None)
    lods, why = cache[key]
    if lods is None:
        return None, why
    for lod in lods:
        vertices = getattr(lod, "vertices", None)
        colours = getattr(lod, "colors", None) or []
        if vertices is not None and len(vertices) == count:
            if not colours:
                return None, "no vertex colour in the file"
            data = np.asarray(colours[0].data, dtype=np.float64)
            # Byte / 255 from the bytes themselves (UEFormat divides in float64): exact float32 of each byte.
            return (np.rint(data * 255.0) / 255.0).astype(np.float32), None
    return None, "no LOD with %d vertices in the file" % count


def col0_exact(ctx, mesh, path, where):
    """`COL0` as FLOAT_COLOR POINT with the file's bytes / 255. True when written."""
    data = mesh.data
    if data.get(EXACT_TAG):
        return True
    count = len(data.vertices)
    colours, why = exact_colours(ctx, path, count)
    if colours is None:
        row_engine.code(ctx, "warn", "batch_col0", "%s: COL0 stays the import's BYTE_COLOR: %s" % (where, why))
        return False
    old = data.color_attributes.get(VERTEX_COLOUR)
    if old is not None:
        if old.domain == "CORNER" and len(old.data) == len(data.loops):
            # Check the import against the file: each corner within the importer's error (<= 1.05 byte).
            got = np.empty(len(old.data) * 4, np.float32)
            old.data.foreach_get("color", got)
            corners = np.empty(len(data.loops), np.int32)
            data.loops.foreach_get("vertex_index", corners)
            if corners.size and np.abs(got.reshape(-1, 4) - colours[corners]).max() > 1.5 / 255.0:
                row_engine.code(ctx, "warn", "batch_col0", "%s: the imported COL0 does not match the file's colours "
                                "point by point (vertex order changed?); COL0 kept as imported" % where)
                return False
        data.color_attributes.remove(old)
    new = data.color_attributes.new(VERTEX_COLOUR, "FLOAT_COLOR", "POINT")
    new.data.foreach_set("color", colours.reshape(-1))
    data[EXACT_TAG] = True
    data.update()
    return True


# ---------------------------------------------------------------------- the stack

def chain_values(info):
    """{input: value} for the batch group from the MI chain over the master's defaults; the switches."""
    from ...core import json_read
    material = getattr(info, "json", None)
    if material is None:
        return {}, {}
    view = json_read.with_master_defaults(material)
    values = {}
    for name in CHAIN_VECTORS:
        if name in view.colors:
            values[name] = tuple(float(v) for v in list(view.colors[name])[:3])
        elif name in view.scalars:
            v = float(view.scalars[name])
            values[name] = (v, v, v)
    for name in CHAIN_SCALARS + CAMERA_SCALARS:
        if name in view.scalars:
            values[name] = float(view.scalars[name])
    return values, dict(view.switches)


def velocity(step, table):
    """The card's up axis (UE axes): constant file velocity, else the table position's travel, else 0 (+Z)."""
    from .. import niagara_values
    record = ((step.get("particle") or {}).get("record")) or {}
    value = niagara_values.constant(record.get("velocity"))
    if value is not None and sum(v * v for v in value[:3]) > 0.0:
        return tuple(value[:3]), "the file's constant velocity"
    if table is not None and "ww_lut_pos" in table["layout"]["attributes"]:
        lay = table["layout"]
        rows = lay["rows"]
        block = int(table.get("block") or 0)
        array = np.asarray(lay["attributes"]["ww_lut_pos"], np.float64)[block * rows:(block + 1) * rows, :3]
        if len(array) > 1:
            travel = array[-1] - array[0]
            length = float(np.linalg.norm(travel))
            if length > 1e-6:
                return tuple(float(v) for v in travel / length), "the table position's travel (reasoned)"
    return (0.0, 0.0, 1.0), "unbound: +Z"


def dp_constant(record, n):
    """A bound constant DP n from the transforms file, else None."""
    from .. import niagara_values
    inputs = (record or {}).get("materialInputs") if isinstance((record or {}).get("materialInputs"), dict) else {}
    entry = inputs.get("dynamic%d" % n) if isinstance(inputs.get("dynamic%d" % n), dict) else None
    if entry is None or entry.get("source") in niagara_values.UNBOUND or entry.get("bindingInJson") is False:
        return None
    value = niagara_values.constant(entry)
    return tuple((list(value) + [0.0] * 4)[:4]) if value is not None else None


def table_group(ctx, mesh, step, where):
    """The mesh's `GN_NiagaraTable`, or a new one with no table (its constants, ageless). (modifier, made)."""
    from .. import curve_tables
    found = curve_tables.table_modifier(mesh)
    if found is not None:
        return found, False
    if curve_tables.has_curve_group(mesh):
        row_engine.code(ctx, "warn", "batch_stack", "%s: a hand-made curve group writes the attributes; no %s added "
                        "(DP2 / DP3 / position not written for the batch group)" % (where, TABLE_GROUP))
        return None, False
    tree = group(ctx, TABLE_GROUP)
    if tree is None:
        return None, False
    modifier = mesh.modifiers.new(TABLE_GROUP, "NODES")
    modifier.node_group = tree
    plan = step.get("particle") or {}
    material = next((s.material for s in mesh.material_slots if s.material is not None), None)
    lay = {"attributes": {}}
    values, _lines = curve_tables.constants(ctx, plan.get("record"), material, lay, where)
    values.update({"Block": 0, "Life Gate": False, "UseSceneTimeAge": False, "Normalized Age": 0.0, "Lifetime": 1.0,
                   "Spawn Time": 0.0, "Scale": tuple(step.get("batch_scale") or (1.0, 1.0, 1.0))})
    curve_tables.set_inputs(ctx, modifier, values, where)
    return modifier, True


def apply(ctx, mesh, step, where):
    """The batch stack on a mesh that wears a batch master (see the module docstring). Returns the batch modifier."""
    if step.get("particle") is None or step.get("kind"):
        return None
    masters = {s.material.get("ww_master") for s in mesh.material_slots if s.material is not None}
    if not any(handles(m) for m in masters):
        return None
    info = batch_info(ctx, step)
    tree = group(ctx)
    if info is None or tree is None:
        return None
    from .. import curve_tables, effect_sources
    item = step["item"]
    mesh.visible_shadow = False
    # 1. Exact COL0.
    exact = False
    if under_folder(item.get("mesh")):
        path = effect_sources.package_file(effect_sources.root_of(ctx), item["mesh"], ".uemodel")
        exact = path is not None and col0_exact(ctx, mesh, path, where)
    else:
        row_engine.code(ctx, "warn", "batch_col0", "%s: %s is not under Effect/Mesh/BatchParticles/; COL0 kept as "
                        "imported" % (where, item.get("mesh")))
    values, switches = chain_values(info)
    if (switches.get("UseMaskTex") or switches.get("UseAllUV")) and UV1 not in mesh.data.uv_layers:
        row_engine.code(ctx, "warn", "batch_uv1_missing", "%s: the chain reads UV1 and the mesh has no UV1" % where)
    # 2. The table group.
    removed = []
    for modifier in list(mesh.modifiers):
        if modifier.type == "NODES" and modifier.node_group is not None \
                and naming.strip_suffix(modifier.node_group.name) in FORBIDDEN:
            removed.append(naming.strip_suffix(modifier.node_group.name))
            mesh.modifiers.remove(modifier)
    table_mod, made = table_group(ctx, mesh, step, where)
    lines = []
    if table_mod is not None:
        table = None if made else step.get("batch_table")
        attributes = set(table["layout"]["attributes"]) if table is not None else set()
        record = (step.get("particle") or {}).get("record")
        group_values = {"Pivot Offset": (0.0, 0.0, 0.0), "Write Orientation": "ww_lut_rot" in attributes,
                        "Write Position": "ww_lut_pos" in attributes}
        for n in (2, 3):
            driven = "ww_lut_dyn%d" % n in attributes
            constant = dp_constant(record, n)
            if constant is not None:
                group_values["DP%d" % n] = constant
            group_values["Write DP%d" % n] = driven or constant is not None
            lines.append("DP%d %s" % (n, "table" if driven else (row_engine_round(constant) if constant is not None
                                                                  else "unbound (group fallback)")))
        curve_tables.set_inputs(ctx, table_mod, group_values, where)
        curve_tables.set_menus(ctx, table_mod, {"Scale Mode": "Attribute", "Orientation": "Off", "Position": "Off"},
                               where)
        lines.append("Write Position %s, Write Orientation %s" % (
            "on" if group_values["Write Position"] else "off", "on" if group_values["Write Orientation"] else "off"))
        if made:
            lines.append("%s with no table (constants)" % TABLE_GROUP)
    # 3. The batch group, last.
    batch = mesh.modifiers.new(GROUP, "NODES")
    batch.node_group = tree
    ids = modifiers.input_identifiers(tree)
    up, why_up = velocity(step, step.get("batch_table"))
    inputs = {"UseBatch": True, "UV0 Attr": UV0, "VCol Attr": VERTEX_COLOUR, "Unit Scale": 0.01,
              "Particle Scale": (1.0, 1.0, 1.0) if table_mod is not None
              else tuple(step.get("batch_scale") or (1.0, 1.0, 1.0)),
              "Particle Position": tuple(step.get("batch_position") or (0.0, 0.0, 0.0)), "Velocity": up, "MaterialRandom": MATERIAL_RANDOM,
              "Use Camera Override": False}
    for name in CHAIN_VECTORS + CHAIN_SCALARS:
        if name in values:
            inputs[name] = values[name]
        elif name in ids:
            inputs[name] = _default(tree, name)
    camera_on = bool(switches.get(CAMERA_SWITCH))
    if CAMERA_SWITCH in ids:
        inputs[CAMERA_SWITCH] = camera_on
        for name in CAMERA_SCALARS:
            inputs[name] = values.get(name, _default(tree, name))
    elif camera_on:
        row_engine.code(ctx, "warn", "batch_camera_scale_down_missing", "%s: the chain turns on %s and %s has no "
                        "input for it (%s); drawn without it"
                        % (where, CAMERA_SWITCH, GROUP, package.OLDER_COMPENDIUM))
    lost = [name for name, value in inputs.items()
            if name not in ids or not modifiers.set_input(batch, ids[name], value)]
    if lost:
        row_engine.code(ctx, "warn", "group_input_missing", "%s: %s has no %s" % (where, GROUP, ", ".join(lost)))
    batch.id_data.update_tag()
    # Report.
    unverified = [k for k in UNVERIFIED_ON if switches.get(k)]
    if switches.get(LOCK_Z) is False:
        unverified.insert(0, "LockZ off")
    if unverified:
        row_engine.code(ctx, "warn", "batch_unverified", "%s: %s (%s) turns on statics not checked against the game: %s; "
                        "drawn as the checked permutation" % (where, info.name, info.master, ", ".join(unverified)))
    if step.get("batch_rotation_dropped"):
        row_engine.code(ctx, "warn", "batch_orientation_dropped", "%s: the particle's constant orientation is not "
                        "drawn (no table orientation; the batch group turns each element itself)" % where)
    if removed:
        row_engine.code(ctx, "note", "batch_stack", "%s: removed %s (the batch group applies them)"
                        % (where, ", ".join(removed)))
    row_engine.code(ctx, "note", "batch_stack", "%s: %s (%s): COL0 %s; %s; %s last: SourceSize %s, MiddleOffset %s, "
                    "b_UseRandomRotation %s, RotationFixLockZ %s, MaterialRandom %s, Velocity %s (%s)%s" % (
                        where, info.name, info.master, "exact" if exact else "as imported", "; ".join(lines) or
                        "no %s" % TABLE_GROUP, GROUP, row_engine_round(inputs.get("SourceSize")),
                        row_engine_round(inputs.get("MiddleOffset")), inputs.get("b_UseRandomRotation"),
                        inputs.get("RotationFixLockZ"), MATERIAL_RANDOM, row_engine_round(up), why_up,
                        ", UseCameraScaleDown on (%s)" % ", ".join(
                            "%s %s" % (n[len("CameraScaleDown"):], inputs.get(n)) for n in CAMERA_SCALARS)
                        if camera_on and CAMERA_SWITCH in ids else ""))
    return batch


def _default(tree, name):
    item = next((i for i in tree.interface.items_tree if getattr(i, "item_type", "") == "SOCKET"
                 and i.in_out == "INPUT" and i.name == name), None)
    value = getattr(item, "default_value", None)
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(value)
    return value


def row_engine_round(value):
    if value is None:
        return None
    return tuple(round(float(v), 6) for v in value)
