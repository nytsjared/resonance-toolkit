"""Scene materials: one shared material per game material instance, copied from its master's template in the world
.blend and filled from the instance's chain.

* Routing: a material instance goes to the row of `data/master_map.json` whose `map.master` is the full package path
  of the master at the top of its chain (two masters share a name); a master without a row, or whose template the
  world .blend lacks, keeps the flat stand-in (`WW_MapUndecoded`), counted per master in the report.
* Values: the master's own defaults under the chain (the child wins); a switch the chain leaves out takes the row's
  `switch_defaults`, a colour neither the chain nor the master holds its `color_defaults`. Each value goes, by name (or
  the row's `map.renames`), to every free input of that name on the row's `map.nodes`; the inputs start from their
  group's defaults.
* Pictures: the row's `images` {image node: texture parameter}, from the user's export, in the colour space each
  file's sidecar gives, channel packed, repeating. With the row's array switch on, the `<parameter>Array` texture's
  layers (listed in the manifest, else the files beside the package) are joined into one atlas (layer 0 top left, row
  by row, ceil(sqrt(N)) columns), kept in the add-on's user folder, and the grid goes on the array node. A picture that
  is not in the export leaves the group's own value (its node unlinked) and is reported.
* Picture size (`ww_map_picture_size`, 512 / 1024 / 2048): Blender keeps 8-bit pictures uncompressed on the GPU. A
  picture the game stores as DXT1 or DXT5 loads from its `.dds` when the export has one (kept compressed, full
  size); any other larger than the size loads from a smaller copy (normal maps half the size), and an atlas's layers
  are built at half the size. The copies are made once and kept in the add-on's user folder. A material keeps the
  size it was filled at; an import at another size fills its pictures again.
* A row's `map.flat_normal` switch, when on, unlinks the normal picture: the flat normal colour shows. With
  `invert` the switch being off does it; `also_when` [switch] does it as well while any of those is on.
* A row's `map.image_interpolation` {image node: filter} keeps a master's own filter (fixed pictures load Linear).
* A row's `map.lut_atlas` and `map.clip_value_node` (`map_lut_atlas`): a bush's colour table picture and grid from the
  export's colour table picture, and its alpha clip value on a value node of the template.
* A row's `map.normal_only_switch` {image, node, input} (`map_normal_only`): the input is on for a material whose picture on
  `image` is a normal map in the game, else off.
* A row's `map.uv_fallback` {UV map: source map}: a mesh wearing its materials that lacks the map gets a copy of the
  source map under that name.
* A row's `map.area_cube` {node, parameter, folder}: when the instance's own texture `parameter` names a picture under
  `folder` (an area's reflection cube, an artist's pick), that cube from the user's export goes on the template's
  environment `node` (the water's sky reflection) instead of the weather's sky picture, which the weather change then
  leaves alone. An instance without one keeps the weather's sky; with `required` the instance counts as one that names
  no picture (the report's unnamed picture slots).
* A row's `map.renames` {game parameter: input}: the input may be a list, one parameter driving several inputs (a
  tiling that goes to both axes).
* A row's `map.split` {vector parameter: [inputs]}: the parameter's components (x, y, z, w) written in order to the
  listed float inputs of the row's nodes (a tiling and a scroll speed held in one game vector).
* A row's `map.split_inputs` {vector parameter: {components: input}}: the named components ("xy", "zw") of the
  parameter written to that vector input of the row's nodes (a tiling and a scroll speed held in one game vector);
  with `node` in it, on that node only.
* A row's `map.fan_out` {game parameter: [{node, input}]}: the instance's value of the parameter written to that input of
  that node (one value driving inputs of several nodes, or an input that shares its name with another node's), after the
  name-matched fill; a linked input is left alone.
* A row's `map.value_nodes`: plain Value nodes of the template, each set to the instance's value of its name (or
  of the source the row's `map.renames` gives it); written as {node: {"law": formula}} the value is that formula of the
  instance's values (a scaled value).
* A row's `map.force_inputs` {template: {node: {input: value}}}: inputs written last on materials made from that
  template. `map.unlink_inputs` {template: [{node, input}]}: links into that input removed before the fill, so it
  shows its own value. `map.derived` {node: {input: law}}: an input set from a small formula of the instance's
  values (`+ - * /`, `lerp(a, b, t)`, colours componentwise); `<law> if <switch>` applies only while that switch
  is on. A law whose names the instance lacks leaves the input as filled. `map.texture_cap` (pixels, or {image node: pixels}) caps the
  row's pictures below the scene's picture size.
* A row's `map.switch_renames` {switch: {source: target}} and `map.switch_images` {switch: {image node: parameter}}
  give an input or a picture node another source while the instance's switch is on.
* A row's `map.switch_templates` {switch: template}: an instance with that switch on is made from that template (the
  far grass of a near/far pair), else from the row's `template`.
* A row's `map.template_when` {switch, is, use}: an instance whose `switch` has the value `is` is made from `use`
  (the far landscape copies that never hide: the switch is off), else from the row's `template`.
* A row's `map.opaque_template` {image, template, clip, size}: an instance whose `image` parameter's picture has alpha
  at or above `clip` everywhere is made from `template` (the same row without the alpha clip), else from the row's.
* A row's `map.solid_shadow_templates` [template]: materials made from these cast solid shadows instead of
  shadows cut by their alpha (far foliage, where the card shape does not show and the render is faster).
* A row's `map.shadowless_templates` [template]: materials made from these cast no shadow (far grass levels, whose
  large cards would throw solid shapes on the ground).
* A row's `map.shadow` {"transparent_when_on": [template]}: materials made from these cast see-through shadows only
  while grass wearing them casts (the grass shadow setting, `map_grass`), so their cards throw blade shapes, not
  rectangles; solid while none casts.
* Shadows follow the sides: a one-sided material skips its back faces when casting shadows too, as the game's shadow
  pass does, so a window pane or a panel facing into a room lets the sun through from outside.
* A row's `map.off_when_empty` [{image, node, input, unlink}]: when the image node has no picture after the fill, the
  group input `input` of `node` is turned off (a flicker switch whose picture the export lacks); with `unlink`
  true the empty node's outputs are unlinked as well, so what it fed shows its own value (an empty environment
  picture node otherwise blanks the whole material).
* A row's `map.unbuilt_switches` {reason: [switch]}: switches of the instance that are on but not built in the
  recreation are counted per master and reason in the report; the material shows without them.
* A row's `map.override_pictures` [picture parameters]: a placement whose own material override names another picture
  for one of them than its instance's chain gets a material copy per distinct picture (`picture_packages`: the slot's
  package with `#Parameter=texture` after it), shared by every placement naming the same one.
* A row's `map.stand_in_masters` [master paths]: masters of `also_masters` that are only drawn with the row's look
  (the closest recreated master, its own wind, snow or glow layers not built); counted in the report.
* A row's `map.image_alternates` {image node: [parameters]}: other picture names a sibling master calls the same
  picture, tried when the node's own parameter names none; `map.optional_images` [image nodes]: a master that has no
  such picture leaves the node empty without counting a gap.
* A row's `map.cut_template` {blend, template, image, clip, size}: an instance whose blend mode is `blend` and whose
  `image` picture really cuts (alpha below `clip` somewhere, or not readable) is made from `template` (the twin with
  the alpha clip), else from the row's plain template.
* A row's `map.blend_templates` {blend mode: template}: an instance whose resolved blend mode is a key gets that
  template instead of the row's plain template (a translucent version of an opaque master).
* A row's `map.blocked_by` [{reason, switch, scalar, below, above, blend}]: an instance matching a rule (any listed
  switch on, and the scalar below / above the bound, and the blend mode) stays on the flat stand-in and is counted
  per master and reason in the report: a permutation the template does not build.
* A row's `map.unmute_node_when` {node, any: [[names]]}: the template keeps `node` muted; an instance where every
  name of one list is non-zero (a switch on, a scalar or colour not 0) gets it unmuted.
* A row's `map.white_colour` (colour attribute name): a mesh wearing the material that has no colour attribute gets
  one filled with white, as the game's missing stream reads.
* Back faces: hidden unless the instance is two-sided, or as the row's `map.object.backface_culling` says.
* Placements that give a mesh other materials get a copy of the mesh's object (the same mesh data, the materials on
  the object), one per distinct set (`ctx.material_meshes`).
"""

import glob
import math
import re
import traceback
import zlib
from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import json_read
from ..effects import effect_sources
from . import map_environment, map_lean_cleanup, map_files, map_lod_materials, map_laws, map_lods, map_lut_atlas, map_materials, map_media, map_meshes, map_normal_only

TAG = "ww_map_material"                 # on a material: the instance package it was filled from
SIZE_TAG = "ww_map_picture_size"        # on a material: the picture size it was filled at
TEMPLATE_TAG = "ww_map_template"        # on a material: the template it was made from
NO_SHADOW = "ww_map_no_shadow"         # on a material: it casts no shadow
SHADOW_FOLLOWS = "ww_map_shadow_follows_grass"  # on a material: see-through shadows only while its grass casts
ALSO = "ww_map_material_also"           # on a material: other instance packages that look the same, one per line
ATLAS_FOLDER = "map_atlases"
PICTURE_FOLDER = "map_pictures"
SIZE = "ww_map_picture_size"            # the scene's picture size
SIZES = (("512", "512", "Pictures at most 512 pixels (normal maps 256): the least memory"),
         ("1024", "1024", "Pictures at most 1024 pixels (normal maps 512)"),
         ("2048", "2048", "Pictures at most 2048 pixels (normal maps 1024): the most detail and memory"))
DXT = (b"DXT1", b"DXT3", b"DXT5")
COPY_SUFFIX = "~m%06x"                  # an override copy's name: the mesh object's name + this
FLAT_NORMAL = (0.5, 0.5, 1.0, 1.0)


# ------------------------------------------------------------------- rows

def rows():
    """{master package path: (master name, row)} for every row with a `map` block."""
    found = {}
    for name, row in (effect_sources.master_map().get("masters") or {}).items():
        block = row.get("map") if isinstance(row, dict) else None
        if isinstance(block, dict) and block.get("master"):
            found[json_read.clean_texture_path(block["master"])] = (name, row)
            for other in block.get("also_masters") or ():        # same-named masters of another folder, the same look
                found.setdefault(json_read.clean_texture_path(other), (name, row))
    return found


# The keys a row's `map` block may carry. READ_KEYS are read by the import; NOTE_KEYS only describe the row for the
# reader of the file; a key in neither is not read by anything and is reported when its row is used.
READ_KEYS = frozenset((
    "alpha_suffix", "also_masters", "area_cube", "array", "blend_templates", "blocked_by", "bp_properties", "clip_value_node",
    "color_nodes", "cut_template", "derived", "fan_out", "fixed_atlases", "fixed_images", "fixed_inputs",
    "flat_normal", "force_inputs", "full_size_images", "image_alternates", "image_extension", "image_interpolation",
    "link_outputs", "lut_atlas", "master", "media", "nodes", "normal_only_switch", "object", "off_when_empty",
    "opaque_template", "optional_images", "override_pictures", "point_attributes", "renames", "report", "shadow",
    "shadow_proxy", "shadowless_templates", "shown_label", "solid_shadow_templates", "split", "split_inputs",
    "srgb_images", "stand_in_masters", "switch_images", "switch_renames", "switch_templates", "template_when",
    "texture_cap", "unbuilt_switches", "unlink_inputs", "unlink_nodes", "unmute_node_when", "uv_fallback",
    "value_nodes", "vertex_color", "white_colour", "wind"))
NOTE_KEYS = frozenset(("children_of_other_master", "ignored", "local_time", "not_built", "statics", "unbuilt",
                       "unmute_rule", "uv_group", "vertex_shadow_uv"))


def unread_keys(row):
    """The keys of a row's `map` block that nothing reads and that are not notes: they have no effect."""
    return sorted(k for k in (row.get("map") or {}) if k not in READ_KEYS and k not in NOTE_KEYS)


def templates():
    """The template material names the rows need from the world .blend."""
    found = set()
    for _name, row in rows().values():
        if row.get("template"):
            found.add(row["template"])
        found.update((row["map"].get("switch_templates") or {}).values())
        if (row["map"].get("template_when") or {}).get("use"):
            found.add(row["map"]["template_when"]["use"])
        if (row["map"].get("opaque_template") or {}).get("template"):
            found.add(row["map"]["opaque_template"]["template"])
        if (row["map"].get("cut_template") or {}).get("template"):
            found.add(row["map"]["cut_template"]["template"])
        found.update((row["map"].get("blend_templates") or {}).values())
    return sorted(found)


def template_of(row, values):
    """The row's template name for an instance: the first `map.switch_templates` {switch: template} whose switch the
    instance has on; else `map.template_when` {switch, is, use}: that template while the switch has the value `is`;
    else the row's `template`."""
    for switch, name in (row["map"].get("switch_templates") or {}).items():
        if values.switches.get(switch):
            return name
    rule = row["map"].get("template_when") or {}
    if rule.get("switch") in values.switches and bool(values.switches[rule["switch"]]) == bool(rule.get("is")):
        return rule.get("use") or row.get("template")
    return row.get("template")


LAYER_FILE = re.compile(r"_LAYER(\d+)(_max\d+)?\.png$")      # what follows a texture array's name in its layers' files
_OPAQUE = {}        # (picture, probe size) -> its lowest alpha (None: unreadable); cleared by `prepare`


def is_opaque(ctx, rule, values):
    """Whether the picture `rule["image"]` names has alpha at or above the row's clip value everywhere, so the clip
    would keep every pixel. Read once per picture, at a small size; a picture that cannot be read is not opaque."""
    texture = values.textures.get(rule.get("image", ""))
    if not texture:
        return False
    size = int(rule.get("size", 64))
    key = (json_read.clean_texture_path(texture), size)
    if key not in _OPAQUE:
        image = picture(ctx.manifest, ctx.export_root, texture, False, size)
        lowest = None
        if image is not None and image.size[0] and image.size[1]:
            lowest = float(_pixels(image)[..., 3].min())
        if image is not None and image.users == 0:
            bpy.data.images.remove(image)               # the probe only
        _OPAQUE[key] = lowest
    return _OPAQUE[key] is not None and _OPAQUE[key] >= float(rule.get("clip", 0.3333))


def blocked_reason(row, values, blend=None):
    """The reason of the first `map.blocked_by` rule this instance matches, else None."""
    for rule in row["map"].get("blocked_by") or ():
        names = rule.get("switch") or ()
        names = [names] if isinstance(names, str) else names
        if names and not any(values.switches.get(name) for name in names):
            continue
        if rule.get("blend") and rule["blend"] != blend:
            continue
        if rule.get("scalar"):
            value = values.scalars.get(rule["scalar"])
            if value is None or ("below" in rule and not value < rule["below"]) or (
                    "above" in rule and not value > rule["above"]):
                continue
        return rule.get("reason") or "not built"
    return None


def _non_zero(values, name):
    if name in values.switches:
        return bool(values.switches[name])
    if name in values.scalars:
        return bool(values.scalars[name])
    return any(abs(c) > 1e-9 for c in (values.colors.get(name) or ())[:3])


def unmute_nodes(material, block, values):
    """The row's `map.unmute_node_when` node, unmuted when one name list of the rule holds for the instance."""
    rule = block.get("unmute_node_when") or {}
    node = material.node_tree.nodes.get(rule.get("node", ""))
    if node is not None and any(clause and all(_non_zero(values, n) for n in clause) for clause in rule.get("any") or ()):
        node.mute = False


def master_of(package, export_root, cache):
    """The package path of the master at the top of the material's chain, or None when the chain is not exported."""
    if package not in cache:
        chain = map_materials.chain_of(package, export_root)
        top = (chain.parents[-1] if chain.parents else chain.path) if chain is not None else None
        try:
            cache[package] = None if top is None else Path(top).relative_to(export_root).as_posix()[:-len(".json")]
        except ValueError:                  # a material with no parent that is a copy of one object of a package
            cache[package] = None
    return cache[package]


# ------------------------------------------------------------------- pictures

def _sidecar(path):
    sidecar = Path(str(path)[:-4] + ".json")
    data = json_read.load(sidecar) if sidecar.is_file() else None
    return data if isinstance(data, dict) else {}


def _sidecar_srgb(path):
    data = _sidecar(path)
    return bool(data["srgb"]) if "srgb" in data else None


def _settings(image, srgb):
    space = "sRGB" if srgb else "Non-Color"
    if image.colorspace_settings.name != space:
        image.colorspace_settings.name = space
    if image.alpha_mode != "CHANNEL_PACKED":
        image.alpha_mode = "CHANNEL_PACKED"
    return image


def _texture_entry(manifest, package):
    package = json_read.clean_texture_path(package)
    for entry in manifest.block("textures"):
        if json_read.clean_texture_path(entry.get("package") or "") == package:
            return entry
    return None


def layer_files(manifest, export_root, package):
    """The files of a texture array's layers, in order: those the manifest lists, else the ones beside the package (an
    export at full size lists no textures). A set with a layer missing is not used; none found gives []."""
    listed = (_texture_entry(manifest, package) or {}).get("layer_files")
    if listed:
        return [Path(export_root) / name for name in listed]
    stem = Path(export_root) / json_read.clean_texture_path(package)
    found = {}
    for path in stem.parent.glob(glob.escape(stem.name) + "_LAYER*.png"):
        match = LAYER_FILE.match(path.name[len(stem.name):])
        if match:
            found.setdefault(match[2] or "", {})[int(match[1])] = path
    count = max((max(layers) + 1 for layers in found.values()), default=0)
    whole = {size: layers for size, layers in found.items() if len(layers) == count}
    if not whole:
        return []
    layers = whole.get("_max2048") or whole.get("") or next(iter(whole.values()))    # as for a single picture
    return [layers[n] for n in range(count)]


def picture_size(scene=None):
    scene = scene or bpy.context.scene
    return int(getattr(scene, SIZE, "1024") or 1024)


def is_normal(meta):
    """Whether a picture's sidecar says it is a normal map."""
    return meta.get("compression") == "TC_Normalmap" or meta.get("pixel_format") == "PF_BC5"


def _power_of_two(n):
    return n > 0 and n & (n - 1) == 0


def is_dxt_dds(path):
    """Whether `path` is a DDS file Blender keeps compressed: a DXT1/3/5 header and power-of-two sides."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(128)
    except OSError:
        return False
    if len(head) < 128 or head[:4] != b"DDS " or head[84:88] not in DXT:
        return False
    height, width = int.from_bytes(head[12:16], "little"), int.from_bytes(head[16:20], "little")
    return _power_of_two(width) and _power_of_two(height)


def _dds_for(path, meta):
    """The compressed DDS beside a picture (its sidecar's `dds`, else the package's `.dds`), or None."""
    names = [meta["dds"]] if isinstance(meta.get("dds"), str) else []
    stem = Path(path).stem
    names.append((stem[:-len("_max2048")] if stem.endswith("_max2048") else stem) + ".dds")
    for name in names:
        candidate = Path(path).parent / name
        if candidate.is_file() and is_dxt_dds(candidate):
            return candidate
    return None


def capped_dds(path, limit):
    """A DXT DDS no larger than `limit` pixels: `path` itself when it fits, else a copy that starts at the first of its
    smaller levels that fits (the same compressed blocks, made once, kept in the user folder). None when the file has
    no such level."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(128)
    except OSError:
        return None
    height, width = int.from_bytes(head[12:16], "little"), int.from_bytes(head[16:20], "little")
    if max(width, height) <= limit:
        return path
    if int.from_bytes(head[112:116], "little") & 0x200200:    # a cube map or a volume: kept to the copy
        return None
    levels = max(1, int.from_bytes(head[28:32], "little"))
    block = 8 if head[84:88] == b"DXT1" else 16
    offset, level = 128, 0
    while max(width, height) > limit:
        if level + 1 >= levels:
            return None
        offset += max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block
        width, height, level = max(1, width // 2), max(1, height // 2), level + 1
    target = user_folder(PICTURE_FOLDER) / ("%s_%d_%08x.dds" % (Path(path).stem, limit, _stamp([Path(path)])))
    if target.is_file():
        return target
    data = Path(path).read_bytes()
    if len(data) <= offset:
        return None
    header = bytearray(data[:128])
    header[12:16] = height.to_bytes(4, "little")
    header[16:20] = width.to_bytes(4, "little")
    header[20:24] = (max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block).to_bytes(4, "little")
    header[28:32] = (levels - level).to_bytes(4, "little")
    target.write_bytes(bytes(header) + data[offset:])
    return target


def limited(path, limit, meta):
    """The file to load for a picture held to `limit` pixels (half for a normal map): its compressed DDS when there is
    one (from a smaller level when the DDS is larger), else a copy halved until it fits."""
    limit = limit // 2 if is_normal(meta) else limit
    dds = _dds_for(path, meta)
    if dds is not None:
        dds = capped_dds(dds, limit)
    return dds if dds is not None else capped(path, limit, meta)


def user_folder(name):
    package = __package__.rsplit(".", 1)[0]
    try:
        folder = Path(bpy.utils.extension_path_user(package, path=name, create=True))
    except (ValueError, KeyError, TypeError):
        folder = Path(bpy.utils.user_resource("DATAFILES", path="%s/%s" % (package, name), create=True))
    return folder


def _pixels(image):
    import numpy
    width, height = image.size
    pixels = numpy.empty(width * height * 4, dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(height, width, 4)


def shrink(pixels, limit):
    """`pixels` (rows, columns, 4) averaged down until neither side is larger than `limit`."""
    while max(pixels.shape[:2]) > limit and pixels.shape[0] % 2 == 0 and pixels.shape[1] % 2 == 0:
        pixels = (pixels[0::2, 0::2] + pixels[1::2, 0::2] + pixels[0::2, 1::2] + pixels[1::2, 1::2]) * 0.25
    return pixels


def _save(pixels, target):
    height, width = pixels.shape[:2]
    made = bpy.data.images.new(target.stem, width, height, alpha=True)
    made.colorspace_settings.name = "Non-Color"         # the values are copied as stored
    made.pixels.foreach_set(pixels.ravel())
    made.filepath_raw = str(target)
    made.file_format = "PNG"
    made.save()
    bpy.data.images.remove(made)


def _stamp(files):
    return zlib.crc32(repr([(str(f), f.stat().st_size, f.stat().st_mtime_ns) for f in files]).encode()) & 0xFFFFFFFF


def capped(path, limit, meta=None):
    """`path`, or a copy of it no larger than `limit` pixels (made once, kept in the user folder)."""
    meta = _sidecar(path) if meta is None else meta
    size = meta.get("size")
    if isinstance(size, list) and len(size) == 2 and max(size) <= limit:
        return path
    target = user_folder(PICTURE_FOLDER) / ("%s_%d_%08x.png" % (Path(path).stem, limit, _stamp([Path(path)])))
    if target.is_file():
        return target
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        if max(image.size) <= limit:
            return path
        small = shrink(_pixels(image), limit)
    finally:
        bpy.data.images.remove(image)
    if max(small.shape[:2]) > limit:
        return path                                     # odd sides: kept as exported
    _save(small, target)
    return target


def picture(manifest, export_root, package, default_srgb, limit=None):
    """The picture of a texture package from the export (its sidecar's colour space), or None. With `limit`: the
    compressed DDS when there is one, else a copy, either no larger than `limit` (half for a normal map)."""
    path = map_environment.texture_file(manifest, export_root, package)
    if path is None:
        return None
    meta = _sidecar(path)
    srgb = bool(meta["srgb"]) if "srgb" in meta else default_srgb
    if limit:
        path = limited(path, limit, meta)
    image = bpy.data.images.load(str(path), check_existing=True)
    space = "sRGB" if srgb else "Non-Color"
    if image.users and image.colorspace_settings.name != space:
        # In use with the other colour space: a datablock of its own, so the users of the first keep theirs.
        image = next((i for i in bpy.data.images if i is not image and i.filepath == image.filepath
                      and i.colorspace_settings.name == space), None) \
            or bpy.data.images.load(str(path), check_existing=False)
    return _settings(image, srgb)


def grid(count):
    """(columns, rows) of an atlas of `count` layers."""
    columns = max(1, math.ceil(math.sqrt(count)))
    return columns, max(1, math.ceil(count / columns))


def atlas(manifest, export_root, package, default_srgb, layer_limit=None):
    """(image, layer count) of a texture array: its layers in one picture, each no larger than `layer_limit`;
    (None, 0) when its layers are not all in the export or differ in size."""
    files = layer_files(manifest, export_root, package)
    if not files or not all(f.is_file() for f in files):
        return None, 0
    leaf = json_read.clean_texture_path(package).rsplit("/", 1)[-1]
    columns, rows_ = grid(len(files))
    size = "_%d" % layer_limit if layer_limit else ""
    target = user_folder(ATLAS_FOLDER) / ("%s%s_%08x.png" % (leaf, size, _stamp(files)))
    srgb = _sidecar_srgb(files[0])
    srgb = default_srgb if srgb is None else srgb
    if not target.is_file():
        import numpy
        layers = []
        for f in files:
            image = bpy.data.images.load(str(f), check_existing=False)
            pixels = _pixels(image)
            bpy.data.images.remove(image)
            layers.append(shrink(pixels, layer_limit) if layer_limit else pixels)
        height, width = layers[0].shape[:2]
        if any(layer.shape != layers[0].shape for layer in layers):
            return None, 0
        whole = numpy.zeros((height * rows_, width * columns, 4), dtype=numpy.float32)
        for n, layer in enumerate(layers):
            column, row = n % columns, n // columns
            top = (rows_ - 1 - row) * height                # Blender rows run bottom up; layer 0 is top left
            whole[top:top + height, column * width:(column + 1) * width] = layer
        _save(whole, target)
    return _settings(bpy.data.images.load(str(target), check_existing=True), srgb), len(files)


# ------------------------------------------------------------------- the fill

def values_of(package, export_root, row):
    """The instance's values: {scalars, colors, switches, textures}, the master's defaults under the chain."""
    path = map_materials.material_path(package, export_root)
    parsed, chain, _ok = json_read.read_chain(path, export_root)
    master = json_read.master_defaults(SimpleNamespace(parents=chain)) or {}
    return SimpleNamespace(
        scalars=dict(master.get("scalars", {}), **parsed["scalars"]),
        colors=dict(row.get("color_defaults") or {}, **dict(master.get("colors", {}), **parsed["colors"])),
        switches=dict(row.get("switch_defaults") or {}, **parsed["switches"]),
        textures=dict(master.get("textures", {}), **parsed["textures"]),
        own_scalars=frozenset(parsed["scalars"]),
        chain=[path] + list(chain))


def _interface_defaults(group):
    """{input name: its default} of a node group's interface (the first input of a name)."""
    found = {}
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT":
            found.setdefault(item.name, getattr(item, "default_value", None))
    return found


def _write(owner, attribute, value):
    """Set `owner.attribute` only when it differs: every write updates the whole node tree."""
    current = getattr(owner, attribute)
    try:
        same = tuple(current) == tuple(value)
    except TypeError:
        same = current == value
    if not same:
        setattr(owner, attribute, value)


def _value_for(socket, name, values, alpha_suffix=None):
    kind = socket.type
    if alpha_suffix and kind in ("VALUE", "INT") and name.endswith(alpha_suffix) and name not in values.scalars:
        colour = values.colors.get(name[:-len(alpha_suffix)])      # a colour parameter's alpha, on its own input
        if colour is not None and len(colour) > 3:
            return colour[3]
    if kind == "BOOLEAN":
        if name in values.switches:
            return bool(values.switches[name])
        return bool(values.scalars[name]) if name in values.scalars else None
    if kind in ("VALUE", "INT"):
        if name in values.scalars:
            return values.scalars[name]
        return float(values.switches[name]) if name in values.switches else None
    if kind == "RGBA" and name in values.colors:
        return tuple(values.colors[name])[:4]
    if kind == "VECTOR" and name in values.colors:
        return tuple(values.colors[name])[:3]
    return None


def _law(text, values):
    """The value of a row's `derived` law for this instance, or None when a name in it is missing (`map_laws`)."""
    return map_laws.law(text, values)


def _set_derived(socket, result):
    if socket.type == "BOOLEAN":                                              # a law gives a number: on when it is not 0
        result = bool(result)
    if isinstance(result, tuple):
        current = tuple(socket.default_value)
        result = (tuple(result) + current[len(result):])[:len(current)]
    _write(socket, "default_value", result)


def invert_renames(pairs):
    """{input: game parameter} from {game parameter: input or [inputs]}."""
    found = {}
    for source, target in (pairs or {}).items():
        for name in ([target] if isinstance(target, str) else target):
            found[name] = source
    return found


def link_outputs(material, block):
    """The row's `link_outputs` {source node: [target nodes]}: each output of the source node feeds the input of the
    same name on every listed node that has a free one. Run before the values are written, so linked inputs keep the
    scene-wide value instead of an instance's own."""
    tree = material.node_tree
    count = 0
    for source_name, targets in (block.get("link_outputs") or {}).items():
        source = tree.nodes.get(source_name)
        if source is None:
            continue
        for target_name in targets:
            target = tree.nodes.get(target_name)
            if target is None:
                continue
            for output in source.outputs:
                socket = target.inputs.get(output.name)
                if socket is not None and not socket.is_linked:
                    tree.links.new(output, socket)
                    count += 1
    return count


def fill_inputs(material, row, values, template_name=None):
    """Every free input of the row's nodes: its group's default, then the instance's value of that name."""
    block = row["map"]
    template_name = template_name or material.get(TEMPLATE_TAG)
    nodes = material.node_tree.nodes
    for item in (block.get("unlink_inputs") or {}).get(template_name, ()):       # inputs the master leaves unfed
        node = nodes.get(item["node"])
        socket = node.inputs.get(item["input"]) if node is not None else None
        for link in list(socket.links) if socket is not None else ():
            material.node_tree.links.remove(link)
    link_outputs(material, block)
    renames = invert_renames(block.get("renames"))
    for switch, pairs in (block.get("switch_renames") or {}).items():     # another source while a switch is on
        if values.switches.get(switch):
            renames.update(invert_renames(pairs))
    written = 0
    linked = {link.to_socket.as_pointer() for link in material.node_tree.links}
    for node_name in block.get("nodes") or ():
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "GROUP" or node.node_tree is None:
            continue
        defaults = _interface_defaults(node.node_tree) if row.get("reset_unset") else {}
        for socket in node.inputs:
            if socket.as_pointer() in linked or not hasattr(socket, "default_value"):
                continue
            final = defaults.get(socket.name)
            value = _value_for(socket, renames.get(socket.name, socket.name), values, block.get("alpha_suffix"))
            if value is not None:
                final = value
                written += 1
            if final is not None:
                _write(socket, "default_value", final)
    for parameter, names in (block.get("split") or {}).items():               # a vector parameter, one float input each
        components = values.colors.get(parameter)
        if components is None:
            continue
        for node_name in block.get("nodes") or ():
            node = nodes.get(node_name)
            for name, component in zip(names, components):
                socket = node.inputs.get(name) if node is not None else None
                if socket is not None and not socket.is_linked and socket.type in ("VALUE", "INT"):
                    _write(socket, "default_value", float(component))
                    written += 1
    for parameter, parts in (block.get("split_inputs") or {}).items():        # a vector parameter's components, per input
        components = values.colors.get(parameter)
        only = parts.get("node")
        for part, name in (parts.items() if components is not None else ()):
            if part == "node":
                continue
            picked = tuple(components["xyzw".index(c)] for c in part if "xyzw".index(c) < len(components))
            for node_name in (only,) if only else block.get("nodes") or ():
                node = nodes.get(node_name)
                socket = node.inputs.get(name) if node is not None else None
                if socket is None or socket.is_linked or not picked:
                    continue
                if socket.type == "VECTOR":
                    _set_derived(socket, picked)
                    written += 1
                elif socket.type == "RGBA" and len(picked) >= 3:
                    _write(socket, "default_value", (float(picked[0]), float(picked[1]), float(picked[2]), 1.0))
                    written += 1
                elif socket.type == "VALUE" and len(picked) == 1:
                    _write(socket, "default_value", float(picked[0]))
                    written += 1
    for parameter, targets in (block.get("fan_out") or {}).items():          # one parameter, inputs of several nodes
        for target in targets:
            node = nodes.get(target["node"])
            socket = node.inputs.get(target["input"]) if node is not None else None
            if socket is None or socket.is_linked or not hasattr(socket, "default_value"):
                continue
            value = _value_for(socket, parameter, values)
            if value is not None:
                _write(socket, "default_value", value)
                written += 1
    for node_name, laws in (block.get("derived") or {}).items():              # inputs computed from the values
        node = nodes.get(node_name)
        for name, text in laws.items():
            socket = node.inputs.get(name) if node is not None else None
            result = _law(text, values) if socket is not None and not socket.is_linked else None
            if result is not None:
                _set_derived(socket, result)
                written += 1
    for node_name, inputs in ((block.get("force_inputs") or {}).get(template_name) or {}).items():   # written last
        node = nodes.get(node_name)
        for name, value in inputs.items():
            socket = node.inputs.get(name) if node is not None else None
            if socket is not None and not socket.is_linked:
                _write(socket, "default_value", value)
                written += 1
    map_lut_atlas.clip_value(material, block, values)                         # the material's alpha clip value
    unmute_nodes(material, block, values)
    value_nodes = block.get("value_nodes") or ()
    for node_name, entry in (value_nodes.items() if isinstance(value_nodes, dict) else [(n, None) for n in value_nodes]):
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "VALUE":
            continue
        if isinstance(entry, dict) and entry.get("law"):                      # {"law": ...}: a formula of the values
            result = _law(entry["law"], values)
            if isinstance(result, float):
                node.outputs[0].default_value = result
                written += 1
            continue
        source = renames.get(node_name, node_name)
        value = values.scalars.get(source)
        if value is None and source in values.switches:
            value = float(values.switches[source])
        if value is not None:
            node.outputs[0].default_value = value
            written += 1
    for node_name in block.get("color_nodes") or ():                          # a colour node carrying a colour parameter
        node = nodes.get(node_name)
        color = values.colors.get(renames.get(node_name, node_name))
        if node is not None and node.type == "RGB" and color is not None:
            _write(node.outputs[0], "default_value", (color[0], color[1], color[2], 1.0))
            written += 1
    for node_name, inputs in (block.get("fixed_inputs") or {}).items():     # values the master fixes
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "GROUP":
            continue
        for name, value in inputs.items():
            socket = node.inputs.get(name)
            if socket is not None and not socket.is_linked:
                socket.default_value = value
                written += 1
    return written


def _unlink_image(material, node):
    """Unlink an image node's outputs, so the inputs it fed show their own values."""
    for output in node.outputs:
        for link in list(output.links):
            material.node_tree.links.remove(link)


def apply_off_when_empty(material, block):
    """Turn off each switch the row ties to a picture whose image node came out empty; with the rule's `unlink`, the
    empty node's outputs are unlinked too (an empty environment picture node makes the whole material draw nothing)."""
    for rule in block.get("off_when_empty") or ():
        image_node = material.node_tree.nodes.get(rule.get("image", ""))
        if image_node is None or image_node.image is not None:
            continue
        target = material.node_tree.nodes.get(rule.get("node", ""))
        socket = target.inputs.get(rule.get("input", "")) if target is not None else None
        if socket is not None and not socket.is_linked:
            socket.default_value = False
        if rule.get("unlink"):
            _unlink_image(material, image_node)


def fill_pictures(ctx, material, row, values, missing):
    """The row's pictures on its image nodes; the atlas grid on the array node when the array switch is on."""
    block = row["map"]
    array = block.get("array") or {}
    use_array = bool(array) and bool(values.switches.get(array.get("switch"), False))
    cap = block.get("texture_cap")                                            # one size, or {image node: size}
    limit = _limit(ctx) if isinstance(cap, dict) else min(_limit(ctx), int(cap or 1 << 30))
    count = 0
    sources = dict(row.get("images") or {})
    for switch, pairs in (block.get("switch_images") or {}).items():      # another picture while a switch is on
        if values.switches.get(switch):
            sources.update(pairs)
    for node_name, parameter in sources.items():
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        srgb = node_name in (block.get("srgb_images") or ())
        own = min(limit, int(cap[node_name])) if isinstance(cap, dict) and cap.get(node_name) else limit
        image = None
        texture = values.textures.get(parameter + array.get("suffix", "Array")) if use_array else values.textures.get(
            parameter)
        if texture and use_array:
            image, layers = atlas(ctx.manifest, ctx.export_root, texture, srgb, own // 2)
            count = max(count, layers)
        elif texture:
            image = picture(ctx.manifest, ctx.export_root, texture, srgb, own)
        if image is None and not texture:
            for other in (block.get("image_alternates") or {}).get(node_name, ()):   # the same picture, another name
                texture = values.textures.get(other)
                image = picture(ctx.manifest, ctx.export_root, texture, srgb, own) if texture else None
                if image is not None:
                    break
        if image is None and not texture and node_name in (block.get("optional_images") or ()):
            _unlink_image(material, node)                                  # a master without that picture: not a gap
        elif image is None:
            missing.append((node_name, json_read.clean_texture_path(texture) if texture else None))
            _unlink_image(material, node)
        else:
            _write(node, "image", image)
            _write(node, "interpolation", "Linear")
            _write(node, "extension", "REPEAT")
    full_size = block.get("full_size_images") or ()
    for node_name, package in (block.get("fixed_images") or {}).items():       # pictures the master fixes
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        # A stacked atlas (a 3D picture as slices) keeps its size: shrinking it shrinks every slice.
        image = picture(ctx.manifest, ctx.export_root, package, False, None if node_name in full_size else limit)
        if image is None:
            missing.append((node_name, package))
            _unlink_image(material, node)
        else:
            for attribute, value in (("image", image), ("interpolation", "Linear"), ("extension", "REPEAT")):
                _write(node, attribute, value)
    for node_name, package in (block.get("fixed_atlases") or {}).items():      # texture arrays the master fixes
        node = material.node_tree.nodes.get(node_name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        image, _layers = atlas(ctx.manifest, ctx.export_root, package, False)
        if image is None:
            missing.append((node_name, package))
            _unlink_image(material, node)
        else:
            for attribute, value in (("image", image), ("interpolation", "Linear"), ("extension", "REPEAT")):
                _write(node, attribute, value)
    for node_name, extension in (block.get("image_extension") or {}).items():  # the master's own sampler address
        node = material.node_tree.nodes.get(node_name)
        if node is not None and node.type == "TEX_IMAGE":
            _write(node, "extension", extension)
    switch = block.get("normal_only_switch")
    if switch:                                                                 # roughness 0 for normal-map-only materials
        texture = values.textures.get(sources.get(switch.get("image", "")) or "")
        path = map_environment.texture_file(ctx.manifest, ctx.export_root, texture) if texture else None
        map_normal_only.apply(material, switch, _sidecar(path) if path is not None else None, is_normal)
    for node_name, interpolation in (block.get("image_interpolation") or {}).items():  # the master's own filter
        node = material.node_tree.nodes.get(node_name)
        if node is not None and node.type == "TEX_IMAGE":
            _write(node, "interpolation", interpolation)
    if block.get("lut_atlas"):                                                 # a bush's colour table picture
        status, detail = map_lut_atlas.fill(material, block, values, ctx.export_root,
                                            lambda path, srgb: _settings(
                                                bpy.data.images.load(str(path), check_existing=True), srgb))
        if status != map_lut_atlas.OK:
            found = ctx.material_counts.setdefault("lut_atlas", {}) if hasattr(ctx, "material_counts") else {}
            found.setdefault(status, set()).add(detail or material.name)
    for node_name in block.get("unlink_nodes") or ():                          # pictures not built yet
        node = material.node_tree.nodes.get(node_name)
        if node is not None:
            _unlink_image(material, node)
    area_cube(ctx, material, block.get("area_cube"), values, missing)
    apply_off_when_empty(material, block)
    if array:
        node = material.node_tree.nodes.get(array.get("node", ""))
        if node is not None and node.type == "GROUP":
            columns, rows_ = grid(count) if use_array and count else (1, 1)
            for name, value in ((array.get("use_input"), use_array and count > 0), (array.get("columns"), columns),
                                (array.get("rows"), rows_), (array.get("count"), count or 1)):
                socket = node.inputs.get(name or "")
                if socket is not None and not socket.is_linked:
                    socket.default_value = value
    flat = block.get("flat_normal") or {}
    if flat and flat_normal_on(flat, values):
        node = material.node_tree.nodes.get(flat.get("image", ""))
        if node is not None:
            _unlink_image(material, node)
        target = material.node_tree.nodes.get(flat.get("node", ""))
        socket = target.inputs.get(flat.get("input", "")) if target is not None else None
        if socket is not None:
            socket.default_value = FLAT_NORMAL


def area_cube(ctx, material, rule, values, missing):
    """The instance's own area reflection cube on the row's environment node (see `map.area_cube`); the node keeps
    the weather's sky picture when the instance names none or the cube is not in the export. Returns whether it is set."""
    if not rule:
        return False
    node = material.node_tree.nodes.get(rule.get("node", ""))
    if node is None or node.type != "TEX_ENVIRONMENT":
        return False
    texture = values.textures.get(rule.get("parameter", ""))
    package = json_read.clean_texture_path(texture) if texture else ""
    if not package and rule.get("required"):
        missing.append((node.name, None))
    if not package or rule.get("folder", "/") not in "/" + package:
        return False
    image = picture(ctx.manifest, ctx.export_root, package, False)
    if image is None:
        missing.append((node.name, package))
        return False
    image.name = map_environment.AREA_CUBE_PREFIX + package.rsplit("/", 1)[-1]
    image.colorspace_settings.name = "Non-Color"
    if image.use_half_precision:
        image.use_half_precision = False
    _write(node, "image", image)
    _write(node, "interpolation", "Linear")
    return True


def flat_normal_on(flat, values):
    """True when a row's `flat_normal` block asks for the flat normal on this instance."""
    on = bool(values.switches.get(flat.get("switch")))
    if flat.get("invert"):
        on = not on
    also = flat.get("also_when") or ()
    return on or any(values.switches.get(name) for name in ([also] if isinstance(also, str) else also))


def _limit(ctx):
    found = getattr(ctx, "picture_size", None)
    return int(found) if found else picture_size(getattr(ctx, "scene", None))


PICTURE_MARK = "#"                      # after a package: the pictures a placement names, `Parameter=texture;...`


def override_pictures():
    """The picture parameters any row lets a placement's own override change (`map.override_pictures`)."""
    return {name for _master, (_n, row) in rows().items() for name in row["map"].get("override_pictures") or ()}


def picture_packages(entry, mesh_entry, materials):
    """`map_materials.slot_packages`, with `#Parameter=texture` after the package of a slot whose override names a
    picture for a parameter some row lets the placement change."""
    found = map_materials.slot_packages(entry, mesh_entry, materials)
    names = override_pictures()
    overrides = entry.get("override_materials") or []
    for index, package in enumerate(found):
        override = overrides[index] if index < len(overrides) else None
        named = {}
        for item in (override.get("texture") or ()) if isinstance(override, dict) and names else ():
            value = item.get("ParameterValue")
            if item["ParameterInfo"]["Name"] in names and isinstance(value, dict) and value.get("ObjectPath"):
                named[item["ParameterInfo"]["Name"]] = json_read.clean_texture_path(value["ObjectPath"])
        if package and named:
            found[index] = package + PICTURE_MARK + ";".join("%s=%s" % kv for kv in sorted(named.items()))
    return found


def material_for(ctx, package, row, templates_found, pictures=None, key=None):
    """The shared material of one instance, made and filled on first use; its pictures filled again when it was
    filled at another picture size. `pictures` {parameter: texture} replaces the instance's own pictures (the copy
    for a placement that names them), `key` is the tag it is found by."""
    if row["map"].get("media"):                                   # a video screen: built in code, no template
        return map_media.material_for(ctx, package, pictures, key)
    clean = key or json_read.clean_texture_path(package)
    leaf = map_materials.leaf_of(package) if map_materials.OBJECT_MARK in str(package) else clean.rsplit("/", 1)[-1]
    if pictures:
        leaf = map_materials.leaf_of(package) + "~" + "~".join(
            v.rsplit("/", 1)[-1] for _k, v in sorted(pictures.items()))
    for material in bpy.data.materials:
        if material.get(TAG) == clean or clean in material.get(ALSO, "").split("\n"):
            if material.get(SIZE_TAG) != _limit(ctx):
                missing = []
                fill_pictures(ctx, material, row, _with_pictures(values_of(package, ctx.export_root, row), pictures),
                              missing)
                material[SIZE_TAG] = _limit(ctx)
                count_missing(ctx, leaf, missing)
            return material
    values = _with_pictures(values_of(package, ctx.export_root, row), pictures)
    template_name = template_of(row, values)
    rule = row["map"].get("opaque_template") or {}
    if rule.get("template") and template_name == row.get("template") and is_opaque(ctx, rule, values):
        template_name = rule["template"]          # a fully opaque mask: the plain template, without the clip
    cut = row["map"].get("cut_template") or {}
    if cut.get("template") and template_name == row.get("template") and map_materials.blend_mode(
            package, ctx.export_root, ctx.material_cache) == cut.get("blend", "BLEND_Masked") and not is_opaque(
            ctx, cut, values):
        template_name = cut["template"]           # a masked material whose picture really cuts: the twin with the clip
    by_blend = row["map"].get("blend_templates") or {}
    if by_blend and template_name == row.get("template"):
        routed = by_blend.get(map_materials.blend_mode(package, ctx.export_root, ctx.material_cache))
        if routed:
            template_name = routed                # the game's blend mode picks the template (translucent panels)
    template = templates_found.get(template_name)
    if template is None:
        return None
    material = template.copy()
    template_shadow(material, row, template_name)
    material.name = leaf
    material[TAG] = clean
    material[TEMPLATE_TAG] = template_name
    fill_inputs(material, row, values, template_name)
    missing = []
    fill_pictures(ctx, material, row, values, missing)
    material[SIZE_TAG] = _limit(ctx)
    material.use_backface_culling = map_materials.is_two_sided(package, ctx.export_root, ctx.material_cache) is False
    if "backface_culling" in (row["map"].get("object") or {}):           # a row that decides it (both faces drawn)
        material.use_backface_culling = bool(row["map"]["object"]["backface_culling"])
    shadow_sides(material, row)
    count_missing(ctx, leaf, missing)
    return material


def _with_pictures(values, pictures):
    """The instance's values with the pictures a placement names over its own."""
    if pictures:
        values.textures = dict(values.textures, **pictures)
    return values


def shadow_sides(material, row=None):
    """A one-sided material skips its back faces when casting shadows too, as the game's shadow pass does (two-sided
    materials cast from both sides), so a pane or a panel facing into the room lets the sun through from outside."""
    material.use_backface_culling_shadow = material.use_backface_culling


def template_shadow(material, row, template_name):
    """The shadow settings a row gives materials made from `template_name`."""
    block = row["map"]
    if template_name in (block.get("solid_shadow_templates") or ()):
        material.use_transparent_shadow = False                  # far foliage: solid shadows render faster
    if template_name in (block.get("shadowless_templates") or ()):
        _cast_no_shadow(material)                                # far grass levels: no shadow at all
    if template_name in ((block.get("shadow") or {}).get("transparent_when_on") or ()):
        material.use_transparent_shadow = False                  # the grass shadow setting turns it on
        material[SHADOW_FOLLOWS] = True


def _cast_no_shadow(material):
    """Let shadow rays pass through the material: its surface becomes see-through for them only. An object setting
    would not do, since the instancer's point object decides what its instances cast."""
    tree = material.node_tree
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
    output = next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)
    socket = output.inputs["Surface"] if output is not None else None
    if socket is None or not socket.is_linked:
        return False
    source = socket.links[0].from_socket
    path = tree.nodes.new("ShaderNodeLightPath")
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    mix = tree.nodes.new("ShaderNodeMixShader")
    path.name, clear.name, mix.name = "No Shadow Ray", "No Shadow", "No Shadow Mix"
    x, y = output.location
    path.location, clear.location, mix.location = (x - 200, y + 300), (x - 200, y - 200), (x, y + 150)
    output.location = (x + 200, y)
    tree.links.new(path.outputs["Is Shadow Ray"], mix.inputs["Fac"])
    tree.links.new(source, mix.inputs[1])
    tree.links.new(clear.outputs["BSDF"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], socket)
    material.use_transparent_shadow = True          # shadow rays read the surface only with see-through shadows
    material[NO_SHADOW] = True
    return True


def count_missing(ctx, leaf, missing):
    """Count the pictures one material lacks: by package path (also listed for the export), or as unnamed."""
    for node_name, texture in missing:
        if texture is None:
            ctx.material_counts["unnamed_pictures"] += 1
        else:
            pictures = ctx.material_counts["missing_pictures"]
            pictures[texture] = pictures.get(texture, 0) + 1
            ctx.report.missing_file(texture, "%s (%s)" % (leaf, node_name))


def made(ctx, package, found, pictures=None, key=None):
    """`material_for`, for one slot of an import: when a material cannot be made, its half-made copy is removed, the
    reason is kept for the report, and the slot keeps the flat stand-in, so one material never stops a whole map."""
    try:
        return material_for(ctx, package, found[1], ctx.templates, pictures, key)
    except Exception as error:
        traceback.print_exc()
        clean = key or json_read.clean_texture_path(package)
        for material in [m for m in bpy.data.materials if m.get(TAG) == clean and SIZE_TAG not in m]:
            bpy.data.materials.remove(material)
        failed = ctx.material_counts.setdefault("failed", {})
        failed.setdefault((found[0], str(error) or type(error).__name__), []).append(package.rsplit("/", 1)[-1])
        return None


def count_unbuilt(ctx, package, found):
    """Count a material's switches that are on but not built in its recreation, by the row's reason for each."""
    reasons = found[1]["map"].get("unbuilt_switches") or {}
    if not reasons:
        return
    switches = values_of(package, ctx.export_root, found[1]).switches
    counts = ctx.material_counts["unbuilt"]
    for reason, names in reasons.items():
        for name in names:
            if switches.get(name):
                key = (found[0], reason, name)
                counts[key] = counts.get(key, 0) + 1
        if any(switches.get(name) for name in names):
            key = (found[0], reason, None)
            counts[key] = counts.get(key, 0) + 1


# ------------------------------------------------------------------- the import step

def _route(ctx, package):
    """The material for a slot's package, or None to keep the stand-in."""
    if not package:
        return None
    if PICTURE_MARK in package:
        return _route_pictures(ctx, package)
    if package not in ctx.routed and getattr(ctx, "share_levels", False):
        nearest = map_lod_materials.shared_package(
            ctx, package, lambda p: _row(ctx, p), lambda p, found: values_of(p, ctx.export_root, found[1]),
            lambda found, values: template_of(found[1], values))
        material = _route(ctx, nearest) if nearest is not None else None
        if material is not None:                # a lighter level drawn with its nearest level's material
            ctx.routed[package] = material
            if nearest in ctx.routed_rows:
                ctx.routed_rows[package] = ctx.routed_rows[nearest]
            ctx.material_counts["level_shared"] = ctx.material_counts.get("level_shared", 0) + 1
    if package not in ctx.routed:
        master = master_of(package, ctx.export_root, ctx.master_cache)
        found = ctx.row_table.get(master) if master else None
        reason = None
        if found and found[1]["map"].get("blocked_by"):
            reason = blocked_reason(found[1], values_of(package, ctx.export_root, found[1]),
                                    map_materials.blend_mode(package, ctx.export_root, ctx.material_cache))
        failures = len(ctx.material_counts.get("failed") or ())
        material = made(ctx, package, found) if found and reason is None else None
        if material is None and len(ctx.material_counts.get("failed") or ()) > failures:
            reason = "could not be made"
        if material is None:
            key = ("%s (%s)" % (found[0], reason or "no template in the world .blend")) if found else (
                master.rsplit("/", 1)[-1] if master else "not in the export")
            ctx.material_counts["undecoded"][key] = ctx.material_counts["undecoded"].get(key, 0) + 1
        else:
            ctx.material_counts["filled"][found[0]] = ctx.material_counts["filled"].get(found[0], 0) + 1
            if master in {json_read.clean_texture_path(m) for m in found[1]["map"].get("stand_in_masters") or ()}:
                near = ctx.material_counts.setdefault("near", {})        # a sibling master drawn with this row's look
                key = "%s for %s" % (found[0], master.rsplit("/", 1)[-1])
                near[key] = near.get(key, 0) + 1
            count_unbuilt(ctx, package, found)
        ctx.routed[package] = material
        if material is not None and found:
            ctx.routed_rows[package] = found[1]
    return ctx.routed[package]


def _route_pictures(ctx, package):
    """The material copy for an instance and the pictures a placement names (see `picture_packages`); the instance's
    own material when its row does not take those pictures. One copy per distinct set, counted."""
    if package not in ctx.routed:
        base, _mark, spec = package.partition(PICTURE_MARK)
        found = _row(ctx, base)
        pictures = dict(item.split("=", 1) for item in spec.split(";"))
        allowed = set(found[1]["map"].get("override_pictures") or ()) if found else set()
        pictures = {k: v for k, v in pictures.items() if k in allowed}
        material = made(ctx, base, found, pictures, package) if pictures else None
        if material is None:
            ctx.routed[package] = _route(ctx, base)
        else:
            ctx.routed[package] = material
            ctx.routed_rows[package] = found[1]
            ctx.material_counts["picture_copies"] = ctx.material_counts.get("picture_copies", 0) + 1
    return ctx.routed[package]


def _row(ctx, package):
    """The routing row (name, row) of an instance's master, or None."""
    master = master_of(package, ctx.export_root, ctx.master_cache)
    return ctx.row_table.get(master) if master else None


def _stand_in(ctx, package):
    """The flat stand-in for a slot: the one-sided copy for a one-sided material."""
    package = package.partition(PICTURE_MARK)[0] if package else package
    if package and map_materials.is_two_sided(package, ctx.export_root, ctx.material_cache) is False:
        return map_materials.one_sided_material(ctx.placeholder)
    return ctx.placeholder


def prepare(ctx):
    """The templates from the world .blend and the step's state on `ctx`."""
    map_media.attach(ctx.manifest)                          # each video screen's clip, before any routing
    table = rows()
    names = templates()
    found, missing = map_files.append(ctx.world_blend, groups=(), materials=names) if names else ({}, [])
    ctx.row_table, ctx.templates = table, found
    ctx.routed, ctx.master_cache, ctx.routed_rows = {}, {}, {}
    ctx.material_cache = getattr(ctx, "material_cache", None) or {}
    ctx.material_counts = {"filled": {}, "undecoded": {}, "missing_pictures": {}, "unnamed_pictures": 0,
                          "copies": 0, "placements": 0, "unbuilt": {}}
    ctx.material_meshes = {}
    _OPAQUE.clear()                                         # a picture re-exported since is read again
    return missing


def route_meshes(ctx):
    """`route_meshes_steps` run at once."""
    from ..core import steps
    return steps.run_through(route_meshes_steps(ctx))


def route_meshes_steps(ctx):
    """Give every imported mesh's slots the materials of their own instances (before any mesh copy is made). A job
    (`core/steps.py`): yields a progress line before each mesh."""
    meshes = ctx.manifest.block("meshes")
    with json_read.cache_scope():
        found = list(ctx.mesh_objects.items())
        for number, (index, obj) in enumerate(found):
            yield "making the scene materials (%d/%d)" % (number + 1, len(found)), None
            base = index if index >= 0 else None
            entry = meshes[base] if base is not None and base < len(meshes) else None
            if entry is None:
                continue
            listed = entry.get("slots") or []
            for level in [obj] + list(ctx.lod_objects.get(index, ())):
                slots = level.data.materials
                for n, own in enumerate(map_materials.slot_order(level.data, listed)):
                    material = _route(ctx, map_materials.slot_package(listed[own])) if own is not None else None
                    if material is not None and slots[n] is not material:
                        slots[n] = material
    return ctx.material_counts


def apply_object_flags(ctx):
    """The object settings a row asks for (`map.object`, e.g. no shadow) on every mesh object that wears one of its
    materials: the shared meshes, their levels of detail and the copies made for vertex colours or other materials."""
    by_tag = {json_read.clean_texture_path(package): row for package, row in ctx.routed_rows.items()}
    changed = 0
    objects = list(ctx.mesh_objects.values()) + [o for levels in ctx.lod_objects.values() for o in levels]
    for obj in objects:
        for slot in obj.material_slots:
            row = by_tag.get(slot.material.get(TAG, "")) if slot.material is not None else None
            flags = ((row or {}).get("map") or {}).get("object") or {}
            if "visible_shadow" in flags and obj.visible_shadow != bool(flags["visible_shadow"]):
                obj.visible_shadow = bool(flags["visible_shadow"])             # a master that casts no shadow
                changed += 1
            fallback = ((row or {}).get("map") or {}).get("uv_fallback") or {}
            if fallback and obj.type == "MESH":
                changed += uv_fallback(obj.data, fallback)
            white = ((row or {}).get("map") or {}).get("white_colour")
            if white and obj.type == "MESH":
                changed += white_colour(obj.data, white)
    return changed


def exact_colours(ctx):
    """The vertex colours a row asks to keep exact (`map.vertex_color` {"attribute": "COL0", "exact": true}): the mesh's
    own colours re-read from its file as byte / 255 on every shared mesh and level of detail that wears one of the
    row's materials. Copies made for placements with painted colours (negative index) keep their painted colours.
    Returns the number of meshes rewritten."""
    from ..effects.masters import batch_mp
    by_tag = {json_read.clean_texture_path(package): row for package, row in ctx.routed_rows.items()}
    done = 0
    for index, obj in ctx.mesh_objects.items():
        if index < 0:
            continue
        for level in [obj] + list(ctx.lod_objects.get(index, ())):
            path = level.data.get(map_materials.SOURCE_FILE) if level.type == "MESH" else None
            if not path:
                continue
            for slot in level.material_slots:
                row = by_tag.get(slot.material.get(TAG, "")) if slot.material is not None else None
                rule = ((row or {}).get("map") or {}).get("vertex_color") or {}
                if rule.get("exact") and rule.get("attribute") == batch_mp.VERTEX_COLOUR:
                    done += bool(batch_mp.col0_exact(ctx, level, path, level.name))
                    break
    return done


def white_colour(mesh, name):
    """Give a mesh without any colour attribute one called `name`, white on every corner, active and used for
    rendering (the game reads white where a mesh has no colours). Returns 1 when added."""
    attributes = mesh.color_attributes
    if len(attributes) or not len(mesh.loops):
        return 0
    layer = attributes.new(name=name, type="BYTE_COLOR", domain="CORNER")
    layer.data.foreach_set("color", [1.0] * (len(mesh.loops) * 4))
    attributes.active_color = layer
    attributes.render_color_index = len(attributes) - 1
    return 1


def uv_fallback(mesh, fallback):
    """Give `mesh` each UV map of `fallback` {name: source} it lacks, as a copy of the source map (the game reads
    the first map where a mesh has fewer). Returns the maps added."""
    added = 0
    for name, source in fallback.items():
        layers = mesh.uv_layers
        if layers.get(name) is not None or layers.get(source) is None:
            continue
        values = [0.0] * (len(mesh.loops) * 2)
        layers[source].data.foreach_get("uv", values)
        layer = layers.new(name=name, do_init=False)
        if layer is None:                                   # the mesh has no room for another map
            continue
        layer.data.foreach_set("uv", values)
        added += 1
    return added


def override_copies(ctx, lods=None):
    """The object copies for placements that give their mesh other materials: `ctx.material_meshes`
    {(mesh index, packages): copy index}; `lods` gets each copy's entry."""
    meshes, materials = ctx.manifest.block("meshes"), ctx.manifest.block("materials")
    made = {}
    with json_read.cache_scope():
        for key, entry in map_meshes.placements(ctx.manifest):
            index = int(entry["mesh"])
            if key == "components":
                index = (getattr(ctx, "colour_meshes", None) or {}).get(str(entry.get("id")), index)
            base = ctx.mesh_objects.get(index)
            if base is None or not entry.get("override_materials"):
                continue
            mesh_entry = meshes[int(entry["mesh"])]
            packages = tuple(picture_packages(entry, mesh_entry, materials))
            if list(packages) == [map_materials.slot_package(s) for s in mesh_entry.get("slots") or ()]:
                continue
            pair = (index, packages)
            if pair not in made:
                made[pair] = _override_copy(ctx, index, base, mesh_entry, packages, len(made))
            if made[pair] is not None:
                ctx.material_meshes[pair] = made[pair]
                ctx.material_counts["placements"] += 1
                if lods is not None and index in lods:
                    lods[made[pair]] = lods[index]
    return ctx.material_counts


def _override_copy(ctx, index, base, mesh_entry, packages, number):
    """An object copy of the mesh (each level) with the placement's materials on the object; its index, or None when
    none of the mesh's slots match the listed ones (nothing is made then). A slot not matched keeps the mesh's."""
    listed = mesh_entry.get("slots") or []
    sources = [base] + list(ctx.lod_objects.get(index, ()))
    orders = [map_materials.slot_order(source.data, listed) for source in sources]
    if all(own is None for own in orders[0]):
        return None
    levels = []
    name = base.name + COPY_SUFFIX % (zlib.crc32(repr(packages).encode("utf-8")) & 0xFFFFFF)
    for level, (source, order) in enumerate(zip(sources, orders)):
        level_name = name if level == 0 else map_lods.lod_name(name, level)
        obj = bpy.data.objects.get(level_name)
        if obj is None or obj.type != "MESH":
            obj = bpy.data.objects.new(level_name, source.data)
            ctx.material_counts["copies"] += 1
        for n, own in enumerate(order):
            slot = obj.material_slots[n]
            slot.link = "OBJECT"
            if own is None:
                slot.material = source.data.materials[n]
            else:
                slot.material = _route(ctx, packages[own]) or _stand_in(ctx, packages[own])
        if ctx.meshes_collection.objects.get(obj.name) is None:
            ctx.meshes_collection.objects.link(obj)
        levels.append(obj)
    own = -100000 - number
    ctx.mesh_objects[own] = levels[0]
    ctx.lod_objects[own] = levels[1:]
    return own


def _value(socket):
    value = socket.default_value
    if isinstance(value, float):
        return round(value, 6)
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(round(v, 6) for v in value)
    return value


def look_of(material):
    """A key equal for two materials exactly when they draw the same: the same nodes and links, pictures, values and
    sides, and the same shadows."""
    tree = material.node_tree
    parts = [material.use_backface_culling, material.use_backface_culling_shadow, material.use_transparent_shadow,
             material.surface_render_method,
             material.get(SIZE_TAG)]
    for node in sorted(tree.nodes, key=lambda n: n.name):
        parts.append((node.name, node.bl_idname, node.mute,
                      getattr(getattr(node, "node_tree", None), "name", None),
                      getattr(getattr(node, "image", None), "name", None)))
        parts.extend((node.name, s.identifier, _value(s)) for s in node.inputs
                     if not s.is_linked and hasattr(s, "default_value"))
    parts.extend(sorted((ln.from_node.name, ln.from_socket.identifier, ln.to_node.name, ln.to_socket.identifier)
                        for ln in tree.links))
    return repr(parts)


def merge_duplicates():
    """Fold scene materials that draw the same into one: the slots move to the kept material and it answers to the
    others' packages from then on. Returns the number of materials folded."""
    originals = [m for m in bpy.data.materials if m.get(TAG)]
    kept, moves = {}, {}
    for material in sorted(originals, key=lambda m: m.name):
        key = look_of(material)
        first = kept.setdefault(key, material)
        if first is material:
            continue
        names = [n for n in first.get(ALSO, "").split("\n") if n]
        for name in [material[TAG]] + [n for n in material.get(ALSO, "").split("\n") if n]:
            if name not in names and name != first[TAG]:
                names.append(name)
        first[ALSO] = "\n".join(names)
        moves[material] = first
    if not moves:
        return 0
    for obj in bpy.data.objects:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material in moves:
                slot.material = moves[slot.material]
    gone = list(moves)
    for material in gone:
        material.use_fake_user = False
    bpy.data.batch_remove(gone)
    return len(gone)


def drop_unused():
    """After a chunk is removed: the scene materials no object uses any more, and the pictures only they used.
    Returns the number of materials removed."""
    map_lean_cleanup.restore_scene()
    going = [m for m in bpy.data.materials if m.get(TAG) and m.users - (1 if m.use_fake_user else 0) == 0]
    images = {n.image for m in going for n in m.node_tree.nodes if getattr(n, "image", None) is not None}
    if going:
        bpy.data.batch_remove(going)
    unused = [i for i in images if i.users == 0]
    if unused:
        bpy.data.batch_remove(unused)
    return len(going)


def report(ctx):
    map_media.report(ctx)
    counts = ctx.material_counts
    if counts["filled"]:
        ctx.report.note("scene materials: %s" % ", ".join("%s %d" % (k, v) for k, v in sorted(counts["filled"].items())))
    if counts["undecoded"]:
        top = sorted(counts["undecoded"].items(), key=lambda kv: -kv[1])
        ctx.report.note("%d material(s) keep the flat stand-in, their master not recreated yet: %s"
                        % (sum(counts["undecoded"].values()), ", ".join("%s %d" % kv for kv in top[:12])
                           + (", ..." if len(top) > 12 else "")))
    for (name, why), leaves in sorted((counts.get("failed") or {}).items()):
        ctx.report.warn("map", "%s: %d material(s) could not be made and keep the flat stand-in (%s): %s"
                        % (name, len(leaves), why, ", ".join(leaves[:6]) + (", ..." if len(leaves) > 6 else "")))
    for name in sorted(counts["filled"]):
        found = effect_sources.master_map().get("masters", {}).get(name)
        keys = unread_keys(found) if isinstance(found, dict) else []
        if keys:
            ctx.report.warn("map", "%s: the row carries keys that nothing reads, so they have no effect: %s"
                            % (name, ", ".join(keys)))
    if counts.get("near"):
        ctx.report.note("%d material(s) use the closest recreated master, not their own (master, materials): %s"
                        % (sum(counts["near"].values()), ", ".join("%s %d" % kv for kv in sorted(counts["near"].items()))))
    for master in sorted({key[0] for key in counts["unbuilt"]}):
        for reason in sorted({key[1] for key in counts["unbuilt"] if key[0] == master}):
            found = sorted((key[2], n) for key, n in counts["unbuilt"].items()
                           if key[:2] == (master, reason) and key[2] is not None)
            ctx.report.note("%s: %d material(s) have switches on that are %s; they show without them (switch, "
                            "materials): %s" % (master, counts["unbuilt"].get((master, reason, None), 0), reason,
                                                ", ".join("%s %d" % kv for kv in found)))
    if counts["placements"]:
        ctx.report.note("%d placement(s) give their mesh other materials: %d mesh copies hold them"
                        % (counts["placements"], counts["copies"]))
    if counts["missing_pictures"]:
        pictures = sorted(counts["missing_pictures"].items())
        ctx.report.warn("map", "%d picture(s) are not in the export; the materials that use them show the group's own "
                               "value until they are exported (package, materials using it): %s"
                        % (len(pictures), "; ".join("%s %d" % kv for kv in pictures)))
    for line in map_lut_atlas.report_lines(counts.get("lut_atlas") or {}):
        ctx.report.warn("map", line)
    if counts["unnamed_pictures"]:
        ctx.report.note("%d picture slot(s) name no picture in their material or its master; they show the group's "
                        "own value" % counts["unnamed_pictures"])


def register():
    setattr(bpy.types.Scene, SIZE, bpy.props.EnumProperty(
        name="Picture Size", items=SIZES, default="1024",
        description="The largest picture the map's materials load; normal maps load at half. Pictures the game "
                    "keeps compressed load full size from their compressed file when the export has one. Applies to "
                    "the materials an import makes or fills again. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, SIZE):
        delattr(bpy.types.Scene, SIZE)
