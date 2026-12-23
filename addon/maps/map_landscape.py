"""The landscape: each component's surface built from its heightmap, with the holes cut out.

A landscape component is a square grid of `component_size_quads` quads. Its heights sit in a 16-bit greyscale PNG that
several components share: the component's texels start at `heightmap_scale_bias.ZW` times the texture size, and each
subsection stores its own edge row, so vertex (x, y) reads texel (x + sx, y + sy) with sx = min(x // subsection quads,
subsections - 1). A height h is a local z of (h - 32768) / 128; the component's `world` transform turns the local grid
(x, y, z) into world space. Holes are the landscape's visibility layer: one channel of a weightmap, laid out like the
heightmap. A quad whose visibility, averaged over its corners, is above two thirds is left out, which is what the
game's masked landscape material does to it.

The PNGs are read here byte for byte, so no colour handling touches the heights.
"""

import struct
import zlib

import bpy

from . import map_space

HOLE_LAYER = "/Engine/EditorLandscapeResources/DataLayer"
HOLE_THRESHOLD = 2.0 / 3.0
HEIGHT_ZERO, HEIGHT_STEP = 32768.0, 128.0
LABEL = "Landscape"


# ------------------------------------------------------------------- PNG

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(path):
    """(width, height, channels, bit depth, rows) for a non-interlaced PNG; rows are lists of samples."""
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG: %s" % path)
    pos, idat, header = 8, [], None
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
        pos += 12 + length
    width, height, depth, colour, _compression, _filter, interlace = header
    if interlace:
        raise ValueError("interlaced PNGs are not read: %s" % path)
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
    sample = 2 if depth == 16 else 1
    bpp = channels * sample
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat))
    rows, previous = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                corner = previous[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, previous[i], corner)) & 0xFF
        previous = line
        if depth == 16:
            rows.append(list(struct.unpack(">%dH" % (width * channels), bytes(line))))
        else:
            rows.append(list(line))
    return width, height, channels, depth, rows


class Images:
    """Each PNG read once per import."""

    def __init__(self, export_root):
        self.root = export_root
        self.cache = {}

    def get(self, relative):
        if relative not in self.cache:
            path = self.root / relative
            self.cache[relative] = read_png(path) if path.is_file() else None
        return self.cache[relative]


# ------------------------------------------------------------------- one component

def subsection_offset(i, entry):
    return min(i // int(entry["subsection_size_quads"]), int(entry["num_subsections"]) - 1)


def local_grid(entry, images):
    """[(x, y, z)] in the component's local grid units, row by row, or None when its heightmap is missing."""
    found = images.get(entry.get("heightmap_file") or "")
    if found is None:
        return None
    width, height, channels, _depth, rows = found
    bias = entry["heightmap_scale_bias"]
    ox, oy = int(round(bias["Z"] * width)), int(round(bias["W"] * height))
    quads = int(entry["component_size_quads"])
    points = []
    for y in range(quads + 1):
        row = rows[oy + y + subsection_offset(y, entry)]
        for x in range(quads + 1):
            h = row[(ox + x + subsection_offset(x, entry)) * channels]
            points.append((float(x), float(y), (h - HEIGHT_ZERO) / HEIGHT_STEP))
    return points


def visibility(entry, images):
    """Per vertex visibility (0..1) in the same order as `local_grid`, or None when the component has no hole layer."""
    allocation = next((a for a in entry.get("weightmap_layer_allocations") or ()
                       if str(a.get("layer_info", "")).endswith(HOLE_LAYER)), None)
    files = entry.get("weightmap_files") or []
    if allocation is None or allocation.get("texture_index") is None or allocation["texture_index"] >= len(files):
        return None
    found = images.get(files[allocation["texture_index"]])
    if found is None:
        return None
    width, height, channels, depth, rows = found
    bias = entry.get("weightmap_scale_bias") or {"Z": 0.0, "W": 0.0}
    ox, oy = int(bias["Z"] * width), int(bias["W"] * height)
    channel = int(allocation.get("channel", 0))
    top = 65535.0 if depth == 16 else 255.0
    quads = int(entry["component_size_quads"])
    values = []
    for y in range(quads + 1):
        row = rows[oy + y + subsection_offset(y, entry)]
        for x in range(quads + 1):
            values.append(row[(ox + x + subsection_offset(x, entry)) * channels + channel] / top)
    return values


def is_masked(entry):
    """Whether the component's material masks holes (a visibility layer was compiled into its material)."""
    slots = entry.get("material_slots") or []
    lod0 = (entry.get("lod_to_material") or [0])[0]
    slot = slots[lod0] if 0 <= lod0 < len(slots) else None
    if isinstance(slot, dict):
        return bool(slot.get("visibility_mask"))
    return any(str(a.get("layer_info", "")).endswith(HOLE_LAYER) for a in entry.get("weightmap_layer_allocations") or ())


def component_surface(entry, images, scale_factor=map_space.SCALE):
    """(world vertices in Blender metres, quads as vertex index tuples, holes cut) for one component, or None."""
    from mathutils import Matrix, Quaternion, Vector
    grid = local_grid(entry, images)
    if grid is None:
        return None
    world = entry["world"]
    x, y, z, w = world["rotation"]
    to_world = (Matrix.Translation(Vector(world["location"])) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()
                @ Matrix.Diagonal(Vector(tuple(world["scale"]) + (1.0,))))
    vertices = []
    for point in grid:
        p = to_world @ Vector(point)
        vertices.append(map_space.position((p.x, p.y, p.z), scale_factor))
    side = int(entry["component_size_quads"]) + 1
    shown = visibility(entry, images) if is_masked(entry) else None
    quads, cut = [], 0
    for row in range(side - 1):
        for col in range(side - 1):
            a, b = row * side + col, row * side + col + 1
            c, d = (row + 1) * side + col + 1, (row + 1) * side + col
            if shown is not None and (shown[a] + shown[b] + shown[c] + shown[d]) * 0.25 > HOLE_THRESHOLD:
                cut += 1
                continue
            # The Y flip mirrors the grid, so the winding is reversed to keep the faces pointing up.
            quads.append((a, d, c, b))
    return vertices, quads, cut


# ------------------------------------------------------------------- the chunk

def near_components(manifest):
    """The landscape components this step builds: the near ring (the terrain ring comes with the far rings)."""
    return [e for e in manifest.block("landscape") if e.get("ring") != "terrain" and isinstance(e.get("world"), dict)]


def build(ctx):
    """One landscape object per layer set (and per ground material) of the chunk's near components. Components whose
    root material chains to the decoded ground master get its material; the rest keep the stand-in.
    Returns {"components", "holes", "missing", ...}."""
    from . import map_landscape_atlas, map_landscape_materials as ground
    images = Images(ctx.export_root)
    counts = {"components": 0, "holes": 0, "missing": 0, "known": 0, "masked": 0}
    groups = {}
    labels = ground.grid_labels(ctx)
    for entry in near_components(ctx.manifest):
        entry_id = str(entry.get("id"))
        if entry_id in ctx.known_ids:
            counts["known"] += 1
            continue
        surface = component_surface(entry, images)
        if surface is None:
            counts["missing"] += 1
            continue
        root = map_landscape_atlas.root_of(entry)
        # A root without its template in the world .blend joins the stand-in's object, as an undecoded one does.
        grid = labels.get(entry_id, "")
        root = root if ground.is_decoded(ctx, root) and ground.material_for(ctx, root, grid) is not None else None
        groups.setdefault((tuple(sorted(entry.get("data_layers") or ())), root, grid if root else ""), []).append(
            surface)
        counts["components"] += 1
        counts["holes"] += surface[2]
        counts["masked"] += is_masked(entry)
        ctx.placed_ids.append(entry_id)
    for (key, root, grid), surfaces in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1] or "",
                                                                             item[0][2])):
        vertices, faces = [], []
        for verts, quads, _cut in surfaces:
            base = len(vertices)
            vertices.extend(verts)
            faces.extend(tuple(base + i for i in quad) for quad in quads)
        label = LABEL if not key else "%s %s" % (LABEL, " + ".join(key))
        material = ground.material_for(ctx, root, grid) if root else None
        if material is not None:
            label = "%s %s" % (label, material.name)
        mesh = bpy.data.meshes.new("%s %s" % (ctx.place, label))
        mesh.from_pydata(vertices, [], faces)
        mesh.shade_smooth()
        mesh.materials.append(material or ctx.placeholder)
        mesh.validate()
        obj = bpy.data.objects.new(mesh.name, mesh)
        collection = bpy.data.collections.new("%s %s" % (ctx.place, label))
        ctx.collection.children.link(collection)
        collection["ww_map_layers"] = list(key)
        collection.objects.link(obj)
    if counts["missing"]:
        ctx.report.warn("map", "%d landscape component(s) have no heightmap in the export and are left out"
                        % counts["missing"])
    if counts["known"]:
        ctx.report.note("%d landscape component(s) are already in the scene from another chunk" % counts["known"])
    unsupported = getattr(ctx, "landscape_unsupported", None) or {}
    counts["unsupported"] = sum(unsupported.values())
    if unsupported:
        ctx.report.warn("map", "%d landscape component(s) use a ground material whose switch set is not supported "
                               "yet (%s); they keep the flat stand-in"
                        % (counts["unsupported"], ", ".join(sorted(unsupported))))
    lacking = sorted(getattr(ctx, "landscape_templates_missing", None) or ())
    if lacking:
        ctx.report.warn("setup", "the world .blend lacks the ground template(s) %s; those landscape components keep "
                                 "the flat stand-in" % ", ".join(lacking))
    if counts["holes"]:
        ctx.report.note("%d landscape quad(s) cut out as holes in %d masked component(s)"
                        % (counts["holes"], counts["masked"]))
    counts.update(ground.refresh(ctx, images))
    if counts["grid"] and counts["materials"]:
        ctx.report.note("%d landscape ground material(s) read the vertex-grid pictures built over %d component(s) in "
                        "%d grid(s)" % (counts["materials"], counts["grid"], counts["grids"]))
    if counts["left_out"]:
        ctx.report.warn("map", "%d landscape component(s) have no heightmap and are left out of the ground "
                               "pictures" % counts["left_out"])
    terrain = sum(1 for e in ctx.manifest.block("landscape") if e.get("ring") == "terrain")
    if terrain:
        ctx.report.note("%d terrain-ring landscape component(s) are left for the far-ring import" % terrain)
    return counts
