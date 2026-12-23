"""`M_AdvancedEffect_MP` vertex stage: `GN_ES_MeshWPO` on placed meshes.

Seen on Daniya's `Dg01` blade `MI_Trans_Dny_Daoguang_790017_MP`; the group is the compendium's `GN_ES_MeshWPO`. Rule
`mesh_wpo` of the map row:

* A placed mesh whose MI turns on `UseWPO` or `UseSplineThicken` (static) gets `GN_ES_MeshWPO`, last in its stack (it
  displaces the final mesh). Its inputs by name from the MI chain (as the fill: `X A` from a colour's alpha, the
  `WPOMask_UVSwitch` one-hot onto `WPOMask_UVSwitch G`), the `WPO_Mask` image (colour table), `System Age` 0 (as the
  materials; the group reads Scene Time inside), `DP2 Bound` and DP2.y / z / w (`Dyn WPO Gain`, `Dyn DP2 Z`, `Dyn DP2
  W`) from the renderer's `materialInputs.dynamic2` at the material inputs' age (one value, not keyed; the roles of
  DP2.z / w are assumed). Unbound: gain 1, offsets 0 -- an identity.
* The row's `mesh_wpo` block (`block`): `names`, `force` (group inputs written last; `M_SpLineOffset_Base` has no
  static for its spline thicken, so `UseSplineThicken` comes from here) and `switch_scalars` (a bool static onto a
  float input: `Width U or V` -> `SplineThicken_bExpandUorV`). With `SplineThicken_UseDP0Gain` forced on, the mesh
  gets `ww_DynParam0` (POINT FLOAT_COLOR, the renderer's DP0 at the material age; the group reads .z as the width
  gain per point); unbound DP0 writes none (gain 1). With the renderer's curve table (`GN_NiagaraTable`, `Write DP0`) in the
  stack, the table writes it over the particle's age instead.
* On those meshes (and `flash_diamond`'s VAT meshes), the tangent frame as POINT FLOAT_VECTOR attributes
  `ww_TangentZ` / `ww_TangentX` / `ww_TangentB` (the spline-thicken path needs them too): UEFormat skips the
  `.uemodel`'s `TANGENTS` chunk, so LOD0's `NORMALS` (binormal sign w, then the normal) and `TANGENTS` are read here,
  read-only; B = cross(Z, X) w in UE space; every vector into
  Blender space (y mirrored). The mesh's vertices are the file's, one to one (UEFormat's `from_pydata`); a count that
  differs is reported and nothing is written.
* `UseLocalSpace` / `LocalSpaceDirection` (`M_VertexAnimation_Fog_MP`'s reference permutation): by name from the
  MI like the rest; the direction is the UE mesh-local vector (the group mirrors Y itself). The WPO-mask noise: `Noise_*`
  by name, `Noise_UVSwitch G` from the one-hot `Noise_UVSwitch`, `UseWPOMaskNoise` = the MI static `UseNoise` with
  `WPOMask_NoiseStrength` != 0, then `WPO_Noise` = the MI's `Noise` image and `WPO_Noise sRGB` from its texture JSON
  (read from the game files, not checked in a game frame: `wpo_noise_unverified`). Under a curve table the particle scale stays after this group
  (`vafog.scale_after_wpo`: the table's scale mode becomes `Attribute`).
"""

import gzip
import io
import struct


from ...core import json_read, modifiers
from .. import model_effects, row_engine
from ...shading import textures

RULE = "mesh_wpo"
GROUP = "GN_ES_MeshWPO"
SWITCHES = ("UseWPO", "UseSplineThicken")
# M_VertexAnimation_MP spells the static `Use WPO`; its 3-channel mode needs the texture as signed float.
ALIASES = {"Use WPO": "UseWPO"}
THREE_CHANNEL = "Use3ChannelWpoTexture"
FLOAT_SUFFIXES = (".exr",)
MAGIC = b"UEFORMAT"
ATTRIBUTE_FORMAT = 10                  # EUEFormatVersion.AttributeFormatRestructure
TANGENT_Z, TANGENT_X, TANGENT_B = "ww_TangentZ", "ww_TangentX", "ww_TangentB"
IMAGE_INPUT, IMAGE_KEY = "WPO_Mask", "WPO_Mask"
DP0_GAIN, DP0_ATTRIBUTE = "SplineThicken_UseDP0Gain", "ww_DynParam0"
UV_SWITCH, UV_SWITCH_INPUT = "WPOMask_UVSwitch", "WPOMask_UVSwitch G"
NOISE_SWITCH, NOISE_SWITCH_INPUT = "Noise_UVSwitch", "Noise_UVSwitch G"
NOISE_GATE, NOISE_IMAGE, NOISE_SRGB = "UseWPOMaskNoise", "WPO_Noise", "WPO_Noise sRGB"
NOISE_STRENGTH, NOISE_STATIC, NOISE_KEY = "WPOMask_NoiseStrength", "UseNoise", "Noise"
DP2 = {"Dyn WPO Gain": 1, "Dyn DP2 Z": 2, "Dyn DP2 W": 3}
UNBOUND_DP2 = {"Dyn WPO Gain": 1.0, "Dyn DP2 Z": 0.0, "Dyn DP2 W": 0.0}
SET_HERE = {"Geometry", IMAGE_INPUT, "System Age", "DP2 Bound", UV_SWITCH_INPUT, NOISE_SWITCH_INPUT, NOISE_GATE,
            NOISE_IMAGE, NOISE_SRGB} | set(DP2) | set(SWITCHES)
# The group's own names (attribute names, unit scale): never from the JSON.
GROUP_OWN = ("UV0 Attr", "UV1 Attr", "VCol Attr", "Normal Attr", "Tangent Attr", "Bitangent Attr",
             "Unit Scale")


def block(master):
    """The row's `mesh_wpo` block: `names` {MI name: group input}, `force` {group input: value} (written last; a
    switch it turns on asks for the stage although the chain has no static for it), `switch_scalars` {MI static:
    group float input} (on 1, off 0, unset the group's default)."""
    return row_engine.row_of(master).get(RULE) or {}


def wants(info):
    """The MI's master has the rule and the MI (or the row's `force`) turns the vertex stage on."""
    if info is None or not row_engine.has_rule(info.master, RULE):
        return False
    forced = block(info.master).get("force") or {}
    return any(switches_of(info).get(s) or forced.get(s) for s in SWITCHES)


def switches_of(info):
    """The chain's statics, `M_VertexAnimation_MP`'s spellings folded onto `M_AdvancedEffect_MP`'s."""
    switches = dict(getattr(info.json, "switches", {}) or {})
    for alias, name in ALIASES.items():
        if alias in switches:
            switches.setdefault(name, switches[alias])
    return switches


# ------------------------------------------------------------------------- the tangent frame

class _Reader:
    def __init__(self, data):
        self.f = io.BytesIO(data)

    def read(self, n):
        return self.f.read(n)

    def int(self):
        return struct.unpack("<i", self.f.read(4))[0]

    def fstring(self):
        return self.f.read(self.int()).decode("utf-8", "replace").rstrip("\0")

    def attributes(self):
        for _ in range(self.int()):
            name = self.fstring()
            size = self.int()
            yield name, _Reader(self.f.read(size))


def tangent_frame(path):
    """LOD0's (normals with sign [(w, x, y, z)], tangents [(x, y, z)]) in UE space, or (None, why)."""
    data = open(path, "rb").read()
    ar = _Reader(data)
    if ar.read(len(MAGIC)) != MAGIC:
        return None, "not a UEFormat file"
    ar.fstring()                                   # identifier
    version = ar.read(1)[0]
    ar.fstring()                                   # object name
    if version < ATTRIBUTE_FORMAT:
        return None, "UEFormat version %d (before the attribute format)" % version
    ar.fstring()                                   # object path
    if ar.read(1)[0]:
        kind = ar.fstring()
        ar.int()
        ar.int()
        if kind != "GZIP":
            return None, "%s-compressed (not read here)" % kind
        ar = _Reader(gzip.decompress(ar.read(len(data))))
    for name, payload in ar.attributes():
        if name != "LODS":
            continue
        if payload.int() < 1:
            return None, "no LOD"
        payload.fstring()                          # LOD0's name
        normals = tangents = None
        for part, chunk in payload.attributes():
            if part == "NORMALS":
                count = chunk.int()
                values = struct.unpack("<%df" % (count * 4), chunk.read(count * 16))
                normals = [values[i:i + 4] for i in range(0, len(values), 4)]
            elif part == "TANGENTS":
                count = chunk.int()
                values = struct.unpack("<%df" % (count * 3), chunk.read(count * 12))
                tangents = [values[i:i + 3] for i in range(0, len(values), 3)]
        if normals is None or tangents is None:
            return None, "LOD0 has no %s" % ("NORMALS" if normals is None else "TANGENTS")
        return (normals, tangents), None
    return None, "no LODS"


def write_tangents(ctx, obj, path, orthogonal=False):
    """`ww_TangentZ` / `ww_TangentX` / `ww_TangentB` on `obj` from its `.uemodel`. Returns True when written.
    `orthogonal` (M_FlashDiamond_MP: its vertex shader's frame): X' = cross(B, Z) w in place of the file's X."""
    found, why = tangent_frame(path)
    mesh = obj.data
    if found is None or len(found[0]) != len(mesh.vertices) or len(found[1]) != len(mesh.vertices):
        row_engine.code(ctx, "warn", "mesh_wpo_tangents", "%s: no tangent frame written (%s)" % (
            obj.name, why or "%d vertices, the file has %d" % (len(mesh.vertices), len(found[0]))))
        return False
    normals, tangents = found
    z_flat, x_flat, b_flat = [], [], []
    for (w, nx, ny, nz), (tx, ty, tz) in zip(normals, tangents):
        bx, by, bz = ny * tz - nz * ty, nz * tx - nx * tz, nx * ty - ny * tx       # cross(Z, X)
        if orthogonal:
            # X' = cross(B, Z) w with B = cross(Z, X) w: w twice, so cross(cross(Z, X), Z).
            tx, ty, tz = by * nz - bz * ny, bz * nx - bx * nz, bx * ny - by * nx
        z_flat += (nx, -ny, nz)
        x_flat += (tx, -ty, tz)
        b_flat += (bx * w, -by * w, bz * w)
    for name, flat in ((TANGENT_Z, z_flat), (TANGENT_X, x_flat), (TANGENT_B, b_flat)):
        layer = mesh.attributes.get(name)
        if layer is not None:
            mesh.attributes.remove(layer)
        mesh.attributes.new(name, "FLOAT_VECTOR", "POINT").data.foreach_set("vector", flat)
    return True


# ------------------------------------------------------------------------- the modifier

def dp2_values(record, choice=None):
    """(bound, {input: value}) from the renderer's `materialInputs.dynamic2` at the material inputs' age (`choice`,
    `effect_keys.choice`; None: the spawn value)."""
    from .. import effect_keys, niagara_values
    entry = ((record or {}).get("materialInputs") or {}).get("dynamic2")
    if not isinstance(entry, dict) or entry.get("source") in niagara_values.UNBOUND \
            or entry.get("bindingInJson") is False:
        return False, dict(UNBOUND_DP2), []
    value = list(entry.get("value") or [None] * 4)
    at = entry.get("atAge") or {}
    rows, spawn = at.get("values") or [], at.get("spawn") or []
    found, missing = {}, []
    for socket_name, c in DP2.items():
        if entry.get("constant") and c < len(value) and value[c] is not None:
            found[socket_name] = float(value[c])
            continue
        column = [r[c] if r is not None and c < len(r) else None for r in rows]
        first = spawn[c] if c < len(spawn) and spawn[c] is not None else (
            value[c] if c < len(value) else None)
        picked = effect_keys.at_choice(effect_keys.SPAWN if choice is None else choice, first, column) \
            if first is not None \
            else next((v for v in column if v is not None), None)
        if picked is None:
            missing.append(socket_name)
            found[socket_name] = UNBOUND_DP2[socket_name]
        else:
            found[socket_name] = float(picked)
    return True, found, missing


def inputs_by_name(group):
    return {i.name: i for i in group.interface.items_tree
            if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}


def json_value(item, view):
    """An input's value from the MI chain, by name (a colour's alpha into `X A`), or None."""
    name, kind = item.name, item.socket_type
    if kind == "NodeSocketBool":
        return bool(view.switches[name]) if name in view.switches else None
    if kind == "NodeSocketVector":
        colour = view.colors.get(name)
        return [float(c) for c in tuple(colour)[:3]] if colour is not None else None
    if kind == "NodeSocketFloat":
        if name in view.scalars:
            return float(view.scalars[name])
        if name.endswith(" A") and view.colors.get(name[:-2]) is not None:
            return float(tuple(view.colors[name[:-2]])[3])
    return None


def apply(ctx, obj, info, record, path, system_age=None):
    """The vertex stage on one placed mesh. Returns the modifier or None. `system_age`: the placement's (minus the
    system start) where the master runs its WPO on the system age, else 0. The row's `mesh_wpo.names` map the MI's
    own parameter names onto the group's."""
    from .. import effect_materials
    from . import refraction_mp
    if obj.type != "MESH" or not wants(info):
        return None
    if switches_of(info).get(THREE_CHANNEL):
        # The 3-channel stage is not built (it needs the texture as signed float): reported, left out.
        found = float_texture(ctx, info)
        row_engine.code(ctx, "warn", "wpo_texture_float_required", "%s: %s's 3-channel WPO needs %s as signed "
                        "float; %s, so the vertex stage is left out" % (
                            obj.name, info.name, IMAGE_KEY,
                            "%s is there but the 3-channel stage is not built yet" % found.name if found
                            else "the export has none (its .hdr / .png lose the negative texels)"))
        return None
    group = refraction_mp.groups_named(ctx, (GROUP,)).get(GROUP)
    if group is None:
        ctx.report.warn("effect", "%s: %s is not in the compendium, so its vertex stage is not built"
                                  % (obj.name, GROUP))
        return None
    write_tangents(ctx, obj, path)
    modifier = obj.modifiers.new(GROUP, "NODES")
    modifier.node_group = group
    items = inputs_by_name(group)
    view = effect_materials.merged(info.json)
    row = block(info.master)
    for old, new in (row.get("names") or {}).items():
        for table in (view.scalars, view.colors):
            if old in table:
                table.setdefault(new, table[old])
    written, kept = [], []
    for name, item in items.items():
        if name in SET_HERE or name in GROUP_OWN:
            continue
        value = json_value(item, view)
        if value is None:
            kept.append(name)
            continue
        modifiers.set_input(modifier, item.identifier, value)
        written.append(name)
    folded = switches_of(info)
    for switch in SWITCHES:
        if switch in items:
            modifiers.set_input(modifier, items[switch].identifier, bool(folded.get(switch)))
    if UV_SWITCH_INPUT in items and view.colors.get(UV_SWITCH) is not None:
        hot = effect_materials.one_hot(view.colors[UV_SWITCH])
        if hot is None:
            ctx.report.warn("effect", "%s: %s %s is not one-hot, %s keeps the group's" % (
                obj.name, UV_SWITCH, tuple(view.colors[UV_SWITCH]), UV_SWITCH_INPUT))
        else:
            modifiers.set_input(modifier, items[UV_SWITCH_INPUT].identifier, hot[0])
    if NOISE_SWITCH_INPUT in items and view.colors.get(NOISE_SWITCH) is not None:
        hot = effect_materials.one_hot(view.colors[NOISE_SWITCH])
        if hot is None:
            ctx.report.warn("effect", "%s: %s %s is not one-hot, %s keeps the group's" % (
                obj.name, NOISE_SWITCH, tuple(view.colors[NOISE_SWITCH]), NOISE_SWITCH_INPUT))
        else:
            modifiers.set_input(modifier, items[NOISE_SWITCH_INPUT].identifier, hot[0])
    wpo_noise(ctx, obj, modifier, items, info, view, folded)
    if "System Age" in items:
        modifiers.set_input(modifier, items["System Age"].identifier, 0.0 if system_age is None else system_age)
    from .. import effect_keys
    bound, dp2, missing = dp2_values(record, effect_keys.choice(ctx))      # the age the material copy shows
    if "DP2 Bound" in items:
        modifiers.set_input(modifier, items["DP2 Bound"].identifier, bound)
    for name, value in dp2.items():
        if name in items:
            modifiers.set_input(modifier, items[name].identifier, value)
    if missing:
        row_engine.code(ctx, "warn", "mesh_wpo_dp2", "%s: DP2 bound but %s has no value in the "
                        "transforms file; the neutral value stands in" % (obj.name, ", ".join(missing)))
    image = mask_image(ctx, info, view)
    if image is not None and IMAGE_INPUT in items:
        modifiers.set_input(modifier, items[IMAGE_INPUT].identifier, image)
    on = {s for s in SWITCHES if folded.get(s)}
    for static, name in (row.get("switch_scalars") or {}).items():
        if static in folded and name in items:
            modifiers.set_input(modifier, items[name].identifier, 1.0 if folded[static] else 0.0)
            written.append(name)
    for name, value in (row.get("force") or {}).items():
        if name not in items:
            row_engine.code(ctx, "warn", "mesh_wpo_force_missing", "%s: the row forces %s, which %s has no input "
                            "for" % (obj.name, name, GROUP))
            continue
        modifiers.set_input(modifier, items[name].identifier, value)
        if name in SWITCHES:
            on = (on | {name}) if value else (on - {name})
    if row.get("force", {}).get(DP0_GAIN):
        if table_writes_dp0(obj):
            row_engine.code(ctx, "note", "spline_gain_table", "%s: the width gain DP0.z over the particle's age from "
                            "GN_NiagaraTable's ww_DynParam0" % obj.name)
        else:
            dp0_attribute(ctx, obj, record)
    from . import vafog
    if vafog.handles(info.master):
        vafog.scale_after_wpo(ctx, obj, obj.name)               # the table's scale after the offset
    obj.data.update()
    row_engine.code(ctx, "note", "mesh_wpo", "%s: %s (%s), %d input(s) from the MI, %d the group's; "
                    "DP2 %s" % (obj.name, GROUP, ", ".join(s for s in SWITCHES if s in on),
                                len(written), len(kept),
                                "bound (%s)" % ", ".join("%s %s" % (k, round(v, 4))
                                                         for k, v in dp2.items())
                                if bound else "unbound"))
    return modifier


def wpo_noise(ctx, obj, modifier, items, info, view, folded):
    """The WPO-mask noise gate and image (`GN_ES_MeshWPO` frame H): on with the MI static `UseNoise` and a non-zero
    `WPOMask_NoiseStrength` (compiled out otherwise), `WPO_Noise` the MI's `Noise` image, `WPO_Noise sRGB` from its
    texture JSON. Off: the gate False, no image. Returns whether it is on."""
    if NOISE_GATE not in items:
        return False
    strength = float(view.scalars.get(NOISE_STRENGTH) or 0.0)
    on = bool(folded.get(NOISE_STATIC)) and strength != 0.0
    modifiers.set_input(modifier, items[NOISE_GATE].identifier, on)
    if not on:
        return False
    row_engine.code(ctx, "note", "wpo_noise_unverified", "%s: the WPO-mask noise is on (%s %s); read from the game files, the "
                    "reference vertex shader has it at 0 (unverified)" % (obj.name, NOISE_STRENGTH, round(strength, 5)))
    image, srgb = noise_image(ctx, info, view)
    if image is None:
        row_engine.code(ctx, "warn", "wpo_noise_image_missing", "%s: no file for the MI's %s; the noise samples none"
                        % (obj.name, NOISE_KEY))
        return True
    if NOISE_IMAGE in items:
        modifiers.set_input(modifier, items[NOISE_IMAGE].identifier, image)
    if NOISE_SRGB in items:
        modifiers.set_input(modifier, items[NOISE_SRGB].identifier, srgb)
    return True


def noise_image(ctx, info, view):
    """(the MI's `Noise` image, whether its texture JSON says sRGB) or (None, False). An 8-bit PNG read by a Geometry
    Nodes tap returns the encoded byte / 255: the group converts it to linear when `WPO_Noise sRGB` is set."""
    from types import SimpleNamespace
    from .. import effect_sources
    written = view.textures.get(NOISE_KEY)
    if not written:
        return None, False
    path = info.json.resolved.get(NOISE_KEY) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
    image = model_effects.image_for(ctx, SimpleNamespace(name=info.name), written, path)
    if image is None or path is None:
        return None, False
    space = textures.colorspace_for(path, ctx.report)
    textures.set_colorspace(image, space)
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image, space == textures.SRGB


def table_writes_dp0(obj):
    """GN_NiagaraTable is in the stack with `Write DP0` on: it writes `ww_DynParam0` over the age."""
    from .. import curve_tables
    modifier = curve_tables.table_modifier(obj)
    if modifier is None:
        return False
    ids = modifiers.input_identifiers(modifier.node_group)
    return "Write DP0" in ids and bool(modifiers.get_input(modifier, ids["Write DP0"]))


def dp0_attribute(ctx, obj, record):
    """`ww_DynParam0` (POINT FLOAT_COLOR) on every point: the renderer's DP0 at the material inputs' age, as the
    material copy gets it; the group's `SplineThicken_UseDP0Gain` reads its .z per point. Unbound (or no DP0.z): no
    attribute, the group's gain 1 (the game's unbound DP0). Returns the DP0 written or None."""
    from .. import effect_keys, niagara_values
    names = niagara_values.PARTICLE_SOCKETS["dynamic0"]
    found = niagara_values.particle_inputs(record, effect_keys.choice(ctx)) if record else None
    values, series = (found[0], found[3]) if found else ({}, {})
    if names[2] not in values:
        row_engine.code(ctx, "note", "spline_gain_unbound", "%s: no DP0.z for the width gain (DP0 unbound or not "
                        "in the transforms file); the gain is 1" % obj.name)
        return None
    dp0 = tuple(float(values.get(n, 0.0)) for n in names)
    mesh = obj.data
    layer = mesh.attributes.get(DP0_ATTRIBUTE)
    if layer is not None:
        mesh.attributes.remove(layer)
    mesh.attributes.new(DP0_ATTRIBUTE, "FLOAT_COLOR", "POINT").data.foreach_set("color", dp0 * len(mesh.vertices))
    if any(key[0] == names[2] for key in series):
        row_engine.code(ctx, "note", "spline_gain_held", "%s: the width gain DP0.z %s is held at the material age "
                        "(%s); its change over the particle's life is not keyed on the geometry" % (
                            obj.name, round(dp0[2], 6), effect_keys.label(effect_keys.choice(ctx))))
    return dp0


def float_texture(ctx, info):
    """The WPO texture as a float file beside the export's (`<name>.exr`), or None."""
    from pathlib import Path
    from .. import effect_materials, effect_sources
    view = effect_materials.merged(info.json)
    written = view.textures.get(IMAGE_KEY)
    path = (info.json.resolved.get(IMAGE_KEY) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
            if written else None)
    if path is None:
        return None
    for suffix in FLOAT_SUFFIXES:
        found = Path(path).with_suffix(suffix)
        if found.is_file():
            return found
    return None


def mask_image(ctx, info, view):
    from .. import effect_sources
    written = view.textures.get(IMAGE_KEY)
    if not written:
        return None
    from types import SimpleNamespace
    path = info.json.resolved.get(IMAGE_KEY) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
    image = model_effects.image_for(ctx, SimpleNamespace(name=info.name), written, path)
    if image is None:
        ctx.report.warn("texture", "%s: no file for %s (%s); the vertex stage samples none"
                                   % (info.name, IMAGE_KEY, effect_sources.leaf(effect_sources.norm(written))))
        return None
    if path is not None:
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image
