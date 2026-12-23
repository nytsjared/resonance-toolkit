"""Generic curve tables: the extractor's dense per-age tables (`<NS>.niagara_tables.json`, next to the transforms file)
as one table object per renderer, read on mesh renderers by `GN_NiagaraTable` and on spawners by `GN_PS_CurveTable`.

* The file: format `wuwa.niagara_tables`, version 1 (a newer version: the known fields are read, reported). `ages` rows
  per block (row i = normalized age i / (ages - 1)); per renderer (keyed by its export index in the system JSON) the
  `components` of each attribute, the `representative` (block 0) and `particles` (block b = particles[b - 1], each
  with its `uniqueId`, `lifetime`, `spawnTime`), every attribute a base64 float32 little-endian array, ages x
  components. A particle without an attribute takes the representative's rows. An attribute with a NaN anywhere (a
  component the extractor keeps symbolic) is not written; the consumer keeps its constant.
* The table object `CT_<system>_<emitter>_<renderer>`: a mesh of blocks x rows vertices at the origin, no faces;
  point = block x rows + row. POINT INT `ww_lut_rows` (the row count, on every point) and one POINT FLOAT_COLOR
  attribute per mapped key (`ATTRIBUTES`), components in the file's order, the rest 0, raw game values (cm, the game's
  quaternion); quaternion rows sign-continuous per block (a row whose dot with the previous is negative is negated:
  the same rotation, and the lerp between rows stays near the unit sphere). Identity transform, no modifiers.
* Where it lives: one table per renderer (its system and export index), shared by every clip and placement that uses
  it, in the neutral collection `WW_CurveTables`, hidden from the viewport and the render as `PS_UnitQuad` is (Geometry
  Nodes still evaluates an object a modifier reads). Removing placed objects removes a table only once no
  `GN_NiagaraTable` or `GN_ParticleSpawn` modifier reads it any more; a table found in a clip's own collection (an
  older file) moves to the neutral one.
* Migrated curve sets: a placer entry whose `group` is `GN_NiagaraTable` (`migrated`) takes the renderer's table
  through `apply_entry`: the entry's `table_inputs` (every constant, no master defaults), `table_rows` replacing
  attributes of the table object (`ww_table_overrides`; a table is reused only when its overrides match); a renderer
  with no tables file is reported `curve_table_missing` and gets no curve group.
* A mesh renderer with a table and no hand-made curve-group entry gets `GN_NiagaraTable` in the curve group's slot:
  the age inputs as the curve groups take them, `Table`, `Block` (0, or the particle's block for one object per
  particle, with that particle's lifetime), the transforms file's constants, the master's own Dynamic Parameter
  defaults for an unbound DP0 / DP1, and the modes: a default-facing renderer reads its rotation and position from
  the table (`Absolute`, the object keeps only the emitter frame); a camera-facing one reads only the turn since
  spawn (`Relative`, its facing carries the first row) and keeps its position on the object; a vertex-animation stack
  after it takes the scale as `ww_ParticleScale` (`Attribute`).
"""

import base64
import functools
import json

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import da_hold, effect_sources, row_engine
from ..core import json_read, modifiers, naming

SUFFIX = ".niagara_tables.json"
FORMAT, VERSION = "wuwa.niagara_tables", 1
GROUP, HELPER = "GN_NiagaraTable", "GN_CT_Channel"
EACH_GROUP = GROUP + "_Each"            # particle_merge's per-particle copy of GROUP on a merged object (EACH_SUFFIX)
RIBBON_GROUP = "GN_RibbonStrip"         # a ribbon renderer's table reader (`ribbon_group`)
ROWS_ATTR, LEGACY_ATTR = "ww_lut_rows", "ww_lut"
# file key -> (table attribute, components kept). Every other key is listed as skipped.
ATTRIBUTES = {
    "scale": ("ww_lut_scale", 3), "meshOrientation": ("ww_lut_rot", 4), "position": ("ww_lut_pos", 3),
    "color": ("ww_lut_color", 4), "dynamic0": ("ww_lut_dyn0", 4), "dynamic1": ("ww_lut_dyn1", 4),
    "dynamic2": ("ww_lut_dyn2", 4), "dynamic3": ("ww_lut_dyn3", 4),
    "spriteSize": ("ww_lut_size", 2), "spriteRotation": ("ww_lut_spin", 1), "ribbonWidth": ("ww_lut_width", 1),
}
ROTATION_KEY = "meshOrientation"
COLOR_KEY = "color"
SOURCE, ROWS, BLOCKS = "ww_table_source", "ww_table_rows", "ww_table_blocks"
HOME = "WW_CurveTables"                 # the neutral collection every shared table lives in
TABLE_INPUT, SPAWN_GROUP, SPAWN_TABLE = "Table", "GN_ParticleSpawn", "Curve Table"
ATTRIBUTES_PROPERTY, SKIPPED_PROPERTY = "ww_table_attributes", "ww_table_skipped"
OVERRIDES = "ww_table_overrides"        # JSON list of the attributes whose rows the placer data replaced (absent = none)
CURVE_GROUPS = ("GN_Niagara", GROUP)    # a mesh with a modifier on either has a curve group (the masters' "has curves" test)
PREFIX = "CT_"
# The age inputs, named as the curve groups name them (`base_ref.apply_group`).
AGE_INPUTS = {"age": "Normalized Age", "lifetime": "Lifetime", "scene_time": "UseSceneTimeAge",
              "spawn_time": "Spawn Time"}
# Groups after the table group that read the scale as `ww_ParticleScale` (a vertex-animation stack).
ATTRIBUTE_SCALE_AFTER = ("GN_ES_VAT", "GN_ES_ParticleScale", "GN_ES_PathDeform", "GN_ES_BatchBillboard")
MENUS = ("Scale Mode", "Orientation", "Position")
WHITE = (1.0, 1.0, 1.0, 1.0)


# ---------------------------------------------------------------------- the file

@functools.lru_cache(maxsize=32)
def _read(path, _mtime):
    return json_read.load(path)


def load(root, system, asset=None):
    """(the system's tables file or None, a note or None). A file in another format, or with no version, is skipped.
    `asset`: read the DataAsset's sibling `<NS>.<DA>.hold.niagara_tables.json` (evaluated where the effect holds) or
    else `<NS>.<DA>.niagara_tables.json` instead; None when both are missing."""
    held = False
    path = effect_sources.package_file(root, system, "." + asset + ".hold" + SUFFIX) if asset else None
    if path is not None and path.is_file():
        held = True
    else:
        path = effect_sources.package_file(root, system, ("." + asset if asset else "") + SUFFIX)
    if path is None or not path.is_file():
        return None, None
    data = _read(str(path), path.stat().st_mtime)
    leaf = effect_sources.leaf(system)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return None, "%s%s is not a %s file, so it is skipped" % (leaf, SUFFIX, FORMAT)
    version = data.get("version")
    if not isinstance(version, int) or version < 1:
        return None, "%s%s has no version, so it is skipped" % (leaf, SUFFIX)
    note = None
    if version > VERSION:
        note = "%s%s is version %d; its version-%d fields are read" % (leaf, SUFFIX, version, VERSION)
    if asset and not held:
        data = held_tables(root, system, asset, data)
    return data, note


TRANSFORMS = ".niagara_transforms.json"


def held_tables(root, system, asset, data):
    """The DataAsset's tables with the entries of the renderers `da_hold` takes from the system file replaced by the
    system's tables (the same renderers the transforms loader takes)."""
    paths = [effect_sources.package_file(root, system, suffix) for suffix in
             ("." + asset + TRANSFORMS, TRANSFORMS, SUFFIX)]
    if any(p is None or not p.is_file() for p in paths):
        return data
    asset_t, base_t, base_tables = (json_read.load(p) for p in paths)
    if not all(isinstance(x, dict) for x in (asset_t, base_t, base_tables)):
        return data
    taken, _left = da_hold.plan(asset_t, base_t)
    return da_hold.apply_tables(data, base_tables, taken)


def renderer_entry(data, export):
    """(emitter, renderer entry) for the renderer at `export` in the system JSON -- by index, never by name (renderer
    names repeat) -- or (None, None)."""
    key = str(export)
    for emitter in (data or {}).get("emitters") or []:
        found = (emitter.get("renderers") or {}).get(key)
        if isinstance(found, dict):
            return emitter, found
    return None, None


def decode(text, components):
    raw = base64.b64decode(text)
    return np.frombuffer(raw, "<f4").reshape(-1, components).copy()


def sign_continuous(rows):
    """Quaternion rows negated where needed so consecutive rows have a non-negative dot product."""
    rows = rows.copy()
    for i in range(1, len(rows)):
        if float(np.dot(rows[i].astype(np.float64), rows[i - 1].astype(np.float64))) < 0.0:
            rows[i] = -rows[i]
    return rows


def layout(data, emitter, entry, export):
    """The table of one renderer: {system, emitter, renderer, rows, blocks, attributes {name: float32 (blocks x rows,
    4)}, skipped {key: why}, held {key: why} (a colour whose runtime alpha is held at 1), notes, particles [uniqueId
    per block], lifetimes, spawn_times}."""
    rows = int(data["ages"])
    plist = [p for p in entry.get("particles") or [] if isinstance(p, dict)]
    blocks = 1 + len(plist)
    attributes, skipped, notes, held = {}, {}, [], {}
    components = entry.get("components") or {}
    for key, text in (entry.get("representative") or {}).items():
        if key not in ATTRIBUTES:
            skipped[key] = "not mapped"
            continue
        name, keep = ATTRIBUTES[key]
        count = len(components.get(key) or ())
        if not count:
            skipped[key] = "no components"
            continue
        representative = decode(text, count)
        if representative.shape[0] != rows:
            skipped[key] = "row count %d != ages %d" % (representative.shape[0], rows)
            continue
        per_block = [representative]
        for particle in plist:
            values = particle.get("values") or {}
            if key in values:
                block = decode(values[key], count)
                if block.shape[0] != rows:
                    skipped[key] = "particle %s: row count %d != ages %d" % (particle.get("uniqueId"),
                                                                              block.shape[0], rows)
                    break
                per_block.append(block)
            else:
                per_block.append(representative)
                notes.append("particle %s has no %s: the representative's rows" % (particle.get("uniqueId"), key))
        if key in skipped:
            continue
        if key == COLOR_KEY and count == 4 and any(np.isnan(b[:, 3]).any() for b in per_block) and not any(
                np.isnan(b[:, :3]).any() for b in per_block):
            # Only the alpha is symbolic (a runtime factor the extractor keeps open): the rgb rows are kept and the
            # alpha is held at 1, as `constants` does for a constant rgb with a runtime alpha.
            per_block = [np.concatenate([b[:, :3], np.ones((rows, 1), b.dtype)], axis=1) for b in per_block]
            held[key] = "alpha runtime, held 1"
        if any(np.isnan(b).any() for b in per_block):
            skipped[key] = "symbolic (NaN)"
            continue
        if key == ROTATION_KEY:
            per_block = [sign_continuous(b) for b in per_block]
        padded = []
        for block in per_block:
            out = np.zeros((rows, 4), np.float32)
            out[:, :min(keep, count)] = block[:, :min(keep, count)]
            padded.append(out)
        attributes[name] = np.concatenate(padded, axis=0)
    return {"system": data.get("system"), "emitter": (emitter or {}).get("name"), "renderer": str(export),
            "rows": rows, "blocks": blocks, "attributes": attributes, "skipped": skipped, "held": held, "notes": notes,
            "particles": [None] + [p.get("uniqueId") for p in plist],
            "lifetimes": [None] + [p.get("lifetime") for p in plist],
            "spawn_times": [None] + [p.get("spawnTime") for p in plist]}


def find(ctx, system, export, step=None):
    """The layout of a renderer's table, or None. Read once per run and renderer. Reports a skipped or newer file.
    `step`: its DataAsset's User.* overrides (`user_rows`) replace the components they rewrite."""
    if not system or export is None:
        return None
    cache = getattr(ctx, "curve_table_layouts", None)
    if cache is None:
        cache = ctx.curve_table_layouts = {}
    asset = (step or {}).get("user_asset")
    if asset:
        # The DataAsset's own tables: a table object of its own (`overrides` [the DataAsset]).
        key = (str(system), str(export), "DA:" + asset)
        if key not in cache:
            data, note = load(effect_sources.root_of(ctx), system, asset)
            found = None
            if data is None:
                row_engine.code(ctx, "warn", "curve_table_file", "%s: no %s.%s%s beside its transforms file; the "
                                "system's own table (default User.*)" % (asset, effect_sources.leaf(system), asset,
                                                                         SUFFIX))
                found = find(ctx, system, export)
            elif isinstance(data.get("ages"), int) and data["ages"] > 1:
                emitter, entry = renderer_entry(data, export)
                if entry is not None:
                    found = layout(data, emitter, entry, export)
                    found["overrides"] = [asset]
            if note:
                row_engine.code(ctx, "note", "curve_table_file", note)
            cache[key] = found
        return cache[key]
    user = (step or {}).get("user_rows")
    if user:
        key = (str(system), str(export), user["tag"])
        if key not in cache:
            from . import user_params
            cache[key] = user_params.with_rows(find(ctx, system, export), user, ATTRIBUTES)
        return cache[key]
    key = (str(system), str(export))
    if key in cache:
        return cache[key]
    data, note = load(effect_sources.root_of(ctx), system)
    if note:
        row_engine.code(ctx, "note", "curve_table_file", note)
    found = None
    if data is not None and isinstance(data.get("ages"), int) and data["ages"] > 1:
        emitter, entry = renderer_entry(data, export)
        if entry is not None:
            found = layout(data, emitter, entry, export)
    cache[key] = found
    return found


def source_of(lay):
    return " / ".join(str(lay.get(k)) for k in ("system", "emitter", "renderer"))


def name_of(lay):
    return "%s%s_%s_%s%s" % (PREFIX, lay.get("system"), lay.get("emitter"), lay.get("renderer"),
                             "_" + "_".join(lay["overrides"]) if lay.get("overrides") else "")


# ---------------------------------------------------------------------- the table object

def legacy_rows(rows, count, blocks):
    """A spawner's own four-channel rows resampled to `count` rows (row j at age j / (count - 1)) and repeated per
    block, so they share the table's layout. No rows: the legacy reading's identity (1, 1, 1, age), since a table
    without `ww_lut` would read size and alpha 0."""
    if not rows:
        ages = np.linspace(0.0, 1.0, count, dtype=np.float32)
        out = np.stack([np.ones(count, np.float32)] * 3 + [ages], axis=1)
        return np.tile(out, (blocks, 1))
    table = np.asarray([(list(r) + [0.0] * 4)[:4] for r in rows], np.float64)
    if len(table) == 1:
        out = np.repeat(table, count, axis=0)
    else:
        at = np.linspace(0.0, 1.0, count) * (len(table) - 1)
        low = np.floor(at).astype(int)
        high = np.minimum(low + 1, len(table) - 1)
        frac = (at - low)[:, None]
        out = table[low] * (1.0 - frac) + table[high] * frac
    return np.tile(out.astype(np.float32), (blocks, 1))


def write_attribute(mesh, name, array):
    found = mesh.attributes.get(name)
    if found is not None:
        mesh.attributes.remove(found)
    attribute = mesh.attributes.new(name, "FLOAT_COLOR", "POINT")
    attribute.data.foreach_set("color", np.ascontiguousarray(array, np.float32).reshape(-1))


def renderer_key(source):
    """(system, renderer export) of a `ww_table_source` ("system / emitter / renderer")."""
    parts = [p.strip() for p in str(source or "").split(" / ")]
    return (parts[0], parts[-1]) if len(parts) >= 2 else None


def existing(lay):
    """The renderer's table, found by its system and export index, whatever clip made it."""
    key = (str(lay.get("system")), str(lay.get("renderer")))
    return next((o for o in bpy.data.objects if o.get(SOURCE) and renderer_key(o[SOURCE]) == key and o.type == "MESH"
                 and len(o.data.vertices) == lay["rows"] * lay["blocks"]
                 and overrides_of(o) == list(lay.get("overrides") or [])), None)


def overrides_of(obj):
    """The attribute names a table object had replaced by placer data (`ww_table_overrides`), [] when none."""
    try:
        found = json.loads(obj.get(OVERRIDES) or "[]")
    except (TypeError, ValueError):
        return []
    return sorted(str(n) for n in found) if isinstance(found, list) else []


def home(scene=None):
    """The neutral collection `WW_CurveTables`, linked to the scene."""
    scene = scene or bpy.context.scene
    found = bpy.data.collections.get(HOME)
    if found is None:
        found = bpy.data.collections.new(HOME)
    if found.name not in scene.collection.children and not any(found.name in c.children for c in bpy.data.collections):
        scene.collection.children.link(found)
    return found


def settle(obj, scene=None):
    """A table in the neutral collection alone, hidden from the viewport and the render."""
    collection = home(scene)
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    for other in [c for c in obj.users_collection if c != collection]:
        other.objects.unlink(obj)
    obj.hide_viewport = obj.hide_render = True


def is_table(obj):
    return obj is not None and obj.type == "MESH" and bool(obj.get(SOURCE))


def tables_of(obj):
    """The shared tables `obj`'s `GN_NiagaraTable` / `GN_ParticleSpawn` / `GN_RibbonStrip` modifiers read, and a merged
    object's `GN_NiagaraTable_Each` (particle_merge: the group once per particle, the same `Table` input)."""
    found = []
    for modifier in getattr(obj, "modifiers", ()):
        if modifier.type != "NODES" or modifier.node_group is None:
            continue
        name = naming.strip_suffix(modifier.node_group.name)
        socket = {GROUP: TABLE_INPUT, EACH_GROUP: TABLE_INPUT, SPAWN_GROUP: SPAWN_TABLE,
                  RIBBON_GROUP: TABLE_INPUT}.get(name)
        ids = modifiers.input_identifiers(modifier.node_group) if socket else {}
        value = modifiers.get_input(modifier, ids[socket]) if socket in ids else None
        if is_table(value) and value not in found:
            found.append(value)
    return found


def readers(table):
    """The objects whose modifiers read `table`."""
    return [o for o in bpy.data.objects if o != table and table in tables_of(o)]


def drop_unread(tables):
    """Remove each of `tables` that no modifier reads any more, with its mesh. Returns how many went."""
    gone = 0
    for table in tables:
        if table.name not in bpy.data.objects or readers(table):
            continue
        data = table.data
        bpy.data.objects.remove(table, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
        gone += 1
    return gone


def table_object(ctx, lay, legacy=None):
    """The renderer's table object, made once and reused. `legacy` (a spawner's, None for a mesh renderer): its own
    four-channel rows, written as `ww_lut` resampled to the table's layout; an empty list writes the identity rows.
    Returns (object, made)."""
    from . import placer
    count = lay["rows"] * lay["blocks"]
    obj = existing(lay)
    made = obj is None
    if made:
        mesh = bpy.data.meshes.new(name_of(lay))
        mesh.vertices.add(count)
        rows = mesh.attributes.new(ROWS_ATTR, "INT", "POINT")
        rows.data.foreach_set("value", np.full(count, lay["rows"], np.int32))
        for name, array in lay["attributes"].items():
            write_attribute(mesh, name, array)
        mesh.update()
        obj = bpy.data.objects.new(name_of(lay), mesh)
        obj[placer.PLACED] = True
        obj[SOURCE] = source_of(lay)
        obj[ROWS] = lay["rows"]
        obj[BLOCKS] = lay["blocks"]
        obj[ATTRIBUTES_PROPERTY] = json.dumps(sorted(lay["attributes"]))
        obj[SKIPPED_PROPERTY] = json.dumps(lay["skipped"] or {})
        if lay.get("overrides"):
            obj[OVERRIDES] = json.dumps(sorted(lay["overrides"]))
    settle(obj, getattr(ctx, "scene", None))            # also moves an older file's table out of its clip
    if legacy is not None and LEGACY_ATTR not in obj.data.attributes:
        write_attribute(obj.data, LEGACY_ATTR, legacy_rows(legacy, lay["rows"], lay["blocks"]))
        obj.data.update()
    return obj, made


# ---------------------------------------------------------------------- the placement

def block_of(lay, step):
    """(block, lifetime or None, spawn time or None): the particle's block for one object per particle, else 0."""
    uid = step.get("particle_uid")
    if step.get("particle_index") is None or uid is None:
        return 0, None, None
    for block, found in enumerate(lay["particles"]):
        if block and found == uid:
            return block, lay["lifetimes"][block], lay["spawn_times"][block]
    return 0, None, None


def plan(ctx, step, geometry_facing, camera_facing, frame_on_object=False):
    """How a mesh renderer with a table is placed: {layout, block, lifetime, orientation, position, scale_on_group,
    scale}. `camera_facing`: a `_Facing` empty turns it; `geometry_facing`: `GN_ES_MeshFacing` does.
    `frame_on_object`: a later stage reads the mesh's tangent frame (`GN_ES_MeshWPO`), so the table group must not turn
    or move the vertices: Orientation and Position Off, the object carries them; the group still scales."""
    from . import niagara_values
    lay = find(ctx, step.get("system"), step["item"].get("export"), step)
    if lay is None:
        return None
    block, lifetime, spawn = block_of(lay, step)
    if not block and step.get("particle_index") is not None and lay["blocks"] > 1:
        row_engine.code(ctx, "warn", "curve_table_block", "%s: particle UniqueID %s is not in the table's list; "
                        "Block 0 (the representative)" % (step["item"].get("mesh"), step.get("particle_uid")))
    attrs = lay["attributes"]
    facing = geometry_facing or camera_facing
    orientation = ("Relative" if facing else "Absolute") if "ww_lut_rot" in attrs and not frame_on_object else "Off"
    position = "Absolute" if "ww_lut_pos" in attrs and not facing and not frame_on_object else "Off"
    record = (step.get("particle") or {}).get("record") or {}
    constant_scale = niagara_values.steady(record.get("scale"))
    return {"layout": lay, "block": block, "lifetime": lifetime, "spawn": spawn, "orientation": orientation,
            "position": position, "scale_on_group": "ww_lut_scale" in attrs or constant_scale is not None,
            "scale": list(constant_scale[:3]) if constant_scale else [1.0, 1.0, 1.0],
            "geometry_facing": bool(geometry_facing)}


def object_keys(table, keys):
    """The object's keys once the table group carries what it reads: no location under `Absolute` position, no
    rotation under `Absolute` orientation, the first row's rotation under `Relative`, scale 1 when the group scales.
    One key (age None) when nothing left changes over the age."""
    first_rotation = keys[0][2]
    out = []
    for age, location, rotation, scale in keys:
        if table["position"] == "Absolute":
            location = Vector()
        if table["orientation"] == "Absolute":
            rotation = Matrix.Identity(4)
        elif table["orientation"] == "Relative":
            rotation = first_rotation
        if table["scale_on_group"]:
            scale = Vector((1.0, 1.0, 1.0))
        out.append((age, location, rotation, scale))
    head = out[0]
    if all(k[1] == head[1] and k[2] == head[2] and k[3] == head[3] for k in out):
        return [(None,) + tuple(head[1:])]
    return out


def entry_of(table, plan_):
    """The curve-group entry `base_ref.apply_group` takes: the table group, its age inputs, the scene-time age, and the
    particle's own lifetime for one object per particle."""
    entry = {"group": GROUP, "helper": HELPER, "inputs": dict(AGE_INPUTS), "scene_time": True}
    if table["block"] and table["lifetime"]:
        entry["lifetime"] = float(table["lifetime"])
    return entry


def master_defaults(material):
    """{n: (x, y, z, w)} the master's own Dynamic Parameter defaults (its group's interface defaults on the sockets
    DynamicParameter n feeds), for n = 0, 1; a parameter whose four sockets the master lacks is left out."""
    from . import effect_materials, niagara_values
    node = effect_materials.group_node(material) if material is not None else None
    if node is None or node.node_tree is None:
        return {}
    items = {i.name: i for i in node.node_tree.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    found = {}
    for n in (0, 1):
        names = niagara_values.PARTICLE_SOCKETS["dynamic%d" % n]
        if all(name in items and hasattr(items[name], "default_value") for name in names):
            found[n] = tuple(float(items[name].default_value) for name in names)
    return found


def constants(ctx, record, material, lay, where):
    """The group's constant inputs from the transforms file: {input: value}, and the report parts."""
    from . import niagara_values
    inputs = (record or {}).get("materialInputs") if isinstance((record or {}).get("materialInputs"), dict) else {}
    values, lines = {}, []
    colour = inputs.get("color") if isinstance(inputs.get("color"), dict) else None
    value = niagara_values.constant(colour)
    if colour is None or colour.get("source") in niagara_values.UNBOUND:
        values["Particle Color"] = WHITE
    elif value is not None:
        values["Particle Color"] = tuple((list(value) + [1.0] * 4)[:4])
        lines.append("Particle Color %s" % (niagara_values.rounded(values["Particle Color"]),))
    elif "ww_lut_color" not in lay["attributes"] and rgb_constant(colour):
        # A constant rgb with a runtime alpha (the table drops the whole colour as symbolic): rgb kept, alpha 1.
        values["Particle Color"] = rgb_constant(colour) + (1.0,)
        lines.append("Particle Color %s (alpha runtime, held 1)" % (niagara_values.rounded(values["Particle Color"]),))
    else:
        values["Particle Color"] = WHITE
        if "ww_lut_color" not in lay["attributes"]:
            row_engine.code(ctx, "warn", "curve_table_constant", "%s: the colour is neither constant nor in the "
                            "table; Particle Color white" % where)
    values["Write Particle Color"] = True
    defaults = master_defaults(material)
    for n in (0, 1):
        key = "dynamic%d" % n
        entry = inputs.get(key) if isinstance(inputs.get(key), dict) else None
        driven = "ww_lut_dyn%d" % n in lay["attributes"]
        value = niagara_values.constant(entry)
        unbound = entry is None or entry.get("source") in niagara_values.UNBOUND or entry.get("bindingInJson") is False
        if value is not None and not unbound:
            values["DP%d" % n] = tuple((list(value) + [0.0] * 4)[:4])
            values["Write DP%d" % n] = True
            lines.append("DP%d %s" % (n, niagara_values.rounded(values["DP%d" % n])))
        elif n in defaults:
            values["DP%d" % n] = defaults[n]
            values["Write DP%d" % n] = True
            if not driven:
                row_engine.code(ctx, "note", "curve_table_dp_default", "%s: DP%d %s: the material's default %s"
                                % (where, n, "unbound" if unbound else "runtime", niagara_values.rounded(defaults[n])))
        else:
            values["Write DP%d" % n] = driven
            if not driven:
                row_engine.code(ctx, "warn", "curve_table_dp_default", "%s: DP%d %s and the master has no Dynamic "
                                "Parameter %d sockets, so it is not written" % (where, n, "unbound" if unbound
                                                                                 else "runtime", n))
    values["Write DP2"] = False         # a bound DP2 is written by the masters that read it
    return values, lines


def rgb_constant(colour):
    """A colour input's rgb when it is the same at spawn and every sampled age (its alpha may be runtime), else
    None: from `value`, else from `atAge` (a DataAsset sibling file keeps it there)."""
    from . import user_params
    rgb = [user_params.default_component(colour or {}, c) for c in range(3)]
    return None if None in rgb else tuple(rgb)


def apply(ctx, mesh, table, step, keyed, where):
    """`GN_NiagaraTable` on `mesh` in the curve group's slot, its age inputs, table, block and constants. The menus
    are set by item name and read back. Returns the modifier or None (reported)."""
    from .masters import base_ref
    plan_ = step.get("particle") or {}
    lay = table["layout"]
    entry = entry_of(table, plan_)
    modifier = base_ref.apply_group(ctx, mesh, entry, plan_, keyed, where, step)
    if modifier is None:
        return None
    # Made (or found) only now that a modifier reads it: a renderer drawn otherwise leaves no table behind.
    obj = table.get("object")
    if obj is None:
        obj = table["object"] = table_object(ctx, lay)[0]
    material = next((s.material for s in mesh.material_slots if s.material is not None), None)
    values, lines = constants(ctx, plan_.get("record"), material, lay, where)
    # The renderer's pivot shift, applied by the group before the particle's scale and rotation.
    from . import placer
    pivot = placer.mesh_pivot(ctx, step["item"], where)         if step.get("item") and not table.get("geometry_facing") else None     # a facing group carries its own
    values.update({"Table": obj, "Block": int(table["block"]), "Scale": tuple(table["scale"]), "Life Gate": True,
                   "Pivot Offset": tuple(pivot) if pivot is not None else (0.0, 0.0, 0.0), "Unit Scale": 0.01})
    set_inputs(ctx, modifier, values, where)
    set_menus(ctx, modifier, {"Scale Mode": "Transform", "Orientation": table["orientation"],
                              "Position": table["position"]}, where)
    table["constants"] = lines
    return modifier


def migrated(entry):
    """A placer entry that names the table group: a migrated curve set. Recognised only by `group`."""
    return isinstance(entry, dict) and entry.get("group") == GROUP


def with_rows(lay, entry):
    """A copy of the layout with the entry's `table_rows` ({attribute: {"rows": [[x, y, z, w] x rows]}}) replacing
    those attributes (tiled over the blocks), `overrides` listing them. A row count that is not the layout's is not
    replaced and is listed in `skipped`."""
    rows = (entry or {}).get("table_rows") or {}
    if not rows:
        return lay
    out = dict(lay)
    out["attributes"] = dict(lay["attributes"])
    out["skipped"] = dict(lay["skipped"])
    done = []
    for name, spec in sorted(rows.items()):
        array = np.asarray((spec or {}).get("rows") or [], np.float32)
        if array.ndim != 2 or array.shape[1] != 4 or array.shape[0] != lay["rows"]:
            out["skipped"][name] = "table_rows has %s rows, the table %d" % (array.shape[0] if array.ndim else 0,
                                                                              lay["rows"])
            continue
        out["attributes"][name] = np.tile(array, (lay["blocks"], 1))
        done.append(name)
    out["overrides"] = list(lay.get("overrides") or []) + done
    return out


def migrated_choice(ctx, step, curves, table, where):
    """The placer's rule for a migrated entry: (the entry, the plan) when the renderer has a table, else the
    `curve_table_missing` report and (None, None): no curve group."""
    if table is None:
        missing(ctx, step, where)
        return None, None
    return curves, table


def has_curve_group(mesh):
    """A modifier on `GN_Niagara` or `GN_NiagaraTable`: the masters' "has a curve group" test."""
    return any(m.type == "NODES" and m.node_group is not None and naming.strip_suffix(m.node_group.name) in CURVE_GROUPS
               for m in mesh.modifiers)


def missing(ctx, step, where):
    """A migrated entry whose renderer has no tables file: no curve group (reported)."""
    leaf = effect_sources.leaf(step.get("system") or "")
    row_engine.code(ctx, "warn", "curve_table_missing", "%s: %s / renderer %s has a migrated curve set but no tables "
                    "file beside the export (%s%s); no curve group" % (where, leaf, (step.get("item") or {}).get("export"),
                                                                       leaf, SUFFIX))


def apply_entry(ctx, mesh, table, entry, step, keyed, where):
    """A migrated entry on `mesh`: `GN_NiagaraTable` in the curve group's slot with the entry's age inputs, the table
    object (the layout with the entry's `table_rows` applied), `Block`, `Lifetime`, then the entry's `table_inputs`
    only (menus by item name, read back). No master Dynamic Parameter defaults, no stack-based Scale Mode."""
    from .masters import base_ref
    plan_ = step.get("particle") or {}
    lay = table["layout"] = with_rows(table["layout"], entry)
    group_entry = dict(entry, inputs=dict(AGE_INPUTS))
    if table["block"] and table["lifetime"]:
        group_entry["lifetime"] = float(table["lifetime"])
    modifier = base_ref.apply_group(ctx, mesh, group_entry, plan_, keyed, where, step)
    if modifier is None:
        return None
    obj = table.get("object")
    if obj is None:
        obj = table["object"] = table_object(ctx, lay)[0]
    inputs = dict(entry.get("table_inputs") or {})
    menus = {k: inputs.pop(k) for k in MENUS if k in inputs}
    values = {k: tuple(v) if isinstance(v, (list, tuple)) else v for k, v in inputs.items()}
    values.update({"Table": obj, "Block": int(table["block"])})
    set_inputs(ctx, modifier, values, where)
    set_menus(ctx, modifier, menus, where)
    table["migrated"] = True
    table["menus"] = menus
    table["constants"] = ["%s %s" % (k, v) for k, v in sorted(inputs.items())
                          if k not in ("Write Particle Color", "Write DP0", "Write DP1", "Write DP2")]
    return modifier


def set_inputs(ctx, modifier, values, where):
    ids = modifiers.input_identifiers(modifier.node_group)
    lost = [name for name, value in values.items()
            if name not in ids or not modifiers.set_input(modifier, ids[name], value)]
    if lost:
        row_engine.code(ctx, "warn", "curve_table_input_missing", "%s: %s has no %s" % (
            where, modifier.node_group.name, ", ".join(lost)))
    modifier.id_data.update_tag()
    return lost


def set_menus(ctx, modifier, menus, where):
    """Menu inputs by item name, then read back (an index or an empty string leaves the interface default)."""
    ids = modifiers.input_identifiers(modifier.node_group)
    for name, value in menus.items():
        if name not in ids:
            continue
        try:
            modifiers.set_input(modifier, ids[name], value)
        except (TypeError, ValueError):
            pass
        if modifiers.get_input(modifier, ids[name]) != value:
            row_engine.code(ctx, "warn", "curve_table_menu", "%s: %s %s did not take; the interface default stands"
                            % (where, name, value))
    modifier.id_data.update_tag()


def table_modifier(mesh):
    return next((m for m in mesh.modifiers if m.type == "NODES" and m.node_group is not None
                 and naming.strip_suffix(m.node_group.name) == GROUP), None)


def finish(ctx, mesh, table, where):
    """Once the stack is complete: `Scale Mode` `Attribute` when a vertex-animation stage follows the group; then the
    renderer's report line. A migrated entry keeps its own `Scale Mode`; a disagreement with the stack rule is reported
    `curve_table_mode_mismatch`."""
    modifier = table_modifier(mesh)
    if modifier is None:
        return
    stack = list(mesh.modifiers)
    after = [naming.strip_suffix(m.node_group.name) for m in stack[stack.index(modifier) + 1:]
             if m.type == "NODES" and m.node_group is not None]
    rule = "Attribute" if any(name in ATTRIBUTE_SCALE_AFTER for name in after) else "Transform"
    ids = modifiers.input_identifiers(modifier.node_group)
    mode = rule
    if table.get("migrated"):
        mode = (table.get("menus") or {}).get("Scale Mode", rule)
        if mode != rule:
            row_engine.code(ctx, "warn", "curve_table_mode_mismatch", "%s: the entry's Scale Mode %s, the stack's "
                            "rule %s; the entry's stands" % (where, mode, rule))
    elif mode != "Transform":
        set_menus(ctx, modifier, {"Scale Mode": mode}, where)
    lay = table["layout"]
    lifetime = modifiers.get_input(modifier, ids["Lifetime"]) if "Lifetime" in ids else None
    menus = table.get("menus") or {}
    orientation = menus.get("Orientation", table.get("orientation"))
    position = menus.get("Position", table.get("position"))
    code = "curve_table_migrated" if table.get("migrated") else "curve_table"
    row_engine.code(ctx, "note", code, "%s: %s on %s (%d rows x %d blocks; %s), Block %d, Lifetime %s s, "
                    "Scale Mode %s, Orientation %s, Position %s%s%s%s%s" % (
                        where, GROUP, table["object"].name, lay["rows"], lay["blocks"],
                        ", ".join(sorted(lay["attributes"])) or "no attributes", table["block"],
                        round(float(lifetime), 4) if lifetime is not None else "?", mode, orientation,
                        position, "; constants " + ", ".join(table.get("constants") or [])
                        if table.get("constants") else "",
                        "; overrides " + ", ".join(lay["overrides"]) if lay.get("overrides") else "",
                        "; skipped " + ", ".join("%s (%s)" % kv for kv in sorted(lay["skipped"].items()))
                        if lay["skipped"] else "",
                        "; " + ", ".join("%s (%s)" % kv for kv in sorted((lay.get("held") or {}).items()))
                        if lay.get("held") else ""))


def no_table(ctx, step, where, why):
    """The report line of a mesh renderer that stays on its curve-group item or its constants."""
    row_engine.code(ctx, "note", "curve_table_not_used", "%s: %s" % (where, why))
