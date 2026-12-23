"""The ground around a chunk out to the Far Distance, so its own landscape does not end abruptly.

**Terrain ring.** The landscape components of the chunk's terrain cells (heights only), within the Far Distance of its
near cells, each at the coarsest of `SEGMENT_CHOICES` quads a side whose surface stays within `TOLERANCE_CM` of the
full heightmap (else at full resolution), sampled from the same heightmap texels as the near landscape. Flat ground
gets few quads, ridges more, so meshes standing on the real ground do not float above a coarse one. Each component's
edges are skirted, which hides the small steps where neighbours of different resolutions meet.

**Region terrain.** One coarse height grid under the rest, from the region terrain files the export writes per world
(`WW_RegionTerrain_<world>_<m>m.json` and its 16-bit PNG): a pixel of value v is no landscape when v = 0, else
z = z_min + (v - 1) / 65534 * (z_max - z_min) cm; pixel (0, 0) is the min-X, min-Y corner, row 0 the smallest Y,
sampled at the pixel centre. Several region files can cover a place (a region world, the world it belongs to, a level
far under it). Each file follows the chunk's own landscape it agrees with: its heights are compared with the
landscape's, per set of data layers, and the file takes the layers its agreeing landscape has in common, so a level's
ground shows exactly when that level's landscape does. A file that disagrees everywhere is left out; one with no
landscape under it to judge by joins the main ground. Files of the same layers make one grid, the best agreeing file
winning where several have heights. Where the chunk's landscape or the terrain ring covers it, the grid is left out.
Farther away the grid is coarsened so it stays within `MAX_VERTICES`.

**Skirts.** The open edges of the terrain ring and the region terrain are skirted down, so a gap at the seams or the
outer edge is not seen from above.
"""

import json
import math
from pathlib import Path

import bpy

from . import map_chunks, map_landscape, map_space

TERRAIN_LABEL = "Terrain"
SEGMENTS = 16                   # quads a side of a terrain-ring component when no height error is measured
SEGMENT_CHOICES = (8, 16, 32)   # coarser grids tried for a terrain-ring component, coarsest first
TOLERANCE_CM = 50.0             # the most a terrain-ring surface may stray from the full heightmap
MAX_VERTICES = 250000           # the region grid is coarsened beyond this
SKIRT_CELLS = 2.0               # skirt depth, in grid cells of the surface it hangs from
AGREE_CM = 500.0                # a region file agrees with the chunk's landscape when its median gap is within this
SIDECAR_GLOB = "WW_RegionTerrain_*.json"
TERRAIN_TAG = "ww_map_terrain"  # on the terrain collection: the reach it was built with, in cm


# ------------------------------------------------------------------- shapes

def to_world(entry):
    """The component's local grid -> game world (cm) transform."""
    from mathutils import Matrix, Quaternion, Vector
    world = entry["world"]
    x, y, z, w = world["rotation"]
    return (Matrix.Translation(Vector(world["location"])) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()
            @ Matrix.Diagonal(Vector(tuple(world["scale"]) + (1.0,))))


def component_rect(entry):
    """A landscape component's area [x0, y0, x1, y1] in game cm."""
    from mathutils import Vector
    quads = float(entry["component_size_quads"])
    matrix = to_world(entry)
    corners = [matrix @ Vector((x, y, 0.0)) for x in (0.0, quads) for y in (0.0, quads)]
    return [min(c.x for c in corners), min(c.y for c in corners), max(c.x for c in corners), max(c.y for c in corners)]


def sample_indices(quads, segments=SEGMENTS):
    """The grid columns kept when a component of `quads` quads is drawn with `segments` quads: always both edges."""
    segments = max(1, min(int(segments), int(quads)))
    return sorted({int(round(k * quads / segments)) for k in range(segments + 1)})


def component_points(entry, images, indices=None):
    """[(x, y, z)] in game cm of the component's grid (every texel, or the columns and rows `indices`), row by row;
    None when its heightmap is missing."""
    from mathutils import Vector
    found = images.get(entry.get("heightmap_file") or "")
    if found is None:
        return None
    width, height, channels, _depth, rows = found
    bias = entry["heightmap_scale_bias"]
    ox, oy = int(round(bias["Z"] * width)), int(round(bias["W"] * height))
    quads = int(entry["component_size_quads"])
    indices = indices if indices is not None else list(range(quads + 1))
    matrix = to_world(entry)
    points = []
    for y in indices:
        row = rows[oy + y + map_landscape.subsection_offset(y, entry)]
        for x in indices:
            h = row[(ox + x + map_landscape.subsection_offset(x, entry)) * channels]
            p = matrix @ Vector((float(x), float(y), (h - map_landscape.HEIGHT_ZERO) / map_landscape.HEIGHT_STEP))
            points.append((p.x, p.y, p.z))
    return points


def grid_quads(columns, rows, base=0):
    """Quads of a `columns` x `rows` vertex grid laid out row by row, wound to face up after the Y flip."""
    quads = []
    for row in range(rows - 1):
        for col in range(columns - 1):
            a = base + row * columns + col
            quads.append((a, a + columns, a + columns + 1, a + 1))
    return quads


def add_skirts(vertices, faces, depth):
    """Hang a strip `depth` cm down from every open edge of the surface (`vertices` in game cm, changed in place).
    Returns the skirt faces."""
    if faces and len({len(f) for f in faces}) == 1:
        return _add_skirts_array(vertices, faces, depth)
    count = {}
    for face in faces:
        for i, u in enumerate(face):
            v = face[(i + 1) % len(face)]
            key = (min(u, v), max(u, v))
            count[key] = count.get(key, 0) + 1
    low, skirts = {}, []

    def lowered(i):
        if i not in low:
            x, y, z = vertices[i]
            low[i] = len(vertices)
            vertices.append((x, y, z - depth))
        return low[i]

    for face in faces:
        for i, u in enumerate(face):
            v = face[(i + 1) % len(face)]
            if count[(min(u, v), max(u, v))] == 1:
                skirts.append((v, u, lowered(u), lowered(v)))
    return skirts


def _add_skirts_array(vertices, faces, depth):
    """`add_skirts` for faces of one size, with arrays: an edge is open when no other face shares it."""
    import numpy
    face = numpy.asarray(faces, dtype=numpy.int64)
    start = face.reshape(-1)
    end = numpy.roll(face, -1, axis=1).reshape(-1)
    size = max(len(vertices), 1)
    key = numpy.minimum(start, end) * size + numpy.maximum(start, end)
    _unique, inverse, count = numpy.unique(key, return_inverse=True, return_counts=True)
    open_edge = count[inverse.reshape(-1)] == 1
    u, v = start[open_edge], end[open_edge]
    # lowered copies in the order the edges first name them, as the loop does
    order = numpy.stack([u, v], axis=1).reshape(-1)
    ends, first = numpy.unique(order, return_index=True)
    ends = ends[numpy.argsort(first)]
    lowered = numpy.full(size, -1, dtype=numpy.int64)
    lowered[ends] = len(vertices) + numpy.arange(len(ends))
    vertices.extend((vertices[i][0], vertices[i][1], vertices[i][2] - depth) for i in ends.tolist())
    return list(zip(v.tolist(), u.tolist(), lowered[u].tolist(), lowered[v].tolist()))


def inside_mask(xs, ys, rects, chunk=65536):
    """For points (`xs`, `ys` arrays), whether any of `rects` holds each one."""
    import numpy
    xs, ys = numpy.asarray(xs, dtype=float), numpy.asarray(ys, dtype=float)
    held = numpy.zeros(len(xs), dtype=bool)
    if not rects or not len(xs):
        return held
    box = numpy.asarray(rects, dtype=float)
    for at in range(0, len(xs), chunk):
        x, y = xs[at:at + chunk, None], ys[at:at + chunk, None]
        held[at:at + chunk] = ((box[:, 0] <= x) & (x <= box[:, 2]) & (box[:, 1] <= y) & (y <= box[:, 3])).any(axis=1)
    return held


def inside(x, y, rects):
    return any(a <= x <= c and b <= y <= d for a, b, c, d in rects)


def area_around(own, reach):
    """The box [x0, y0, x1, y1] around the areas `own` grown by `reach` cm, or None."""
    if not own:
        return None
    return [min(r[0] for r in own) - reach, min(r[1] for r in own) - reach,
            max(r[2] for r in own) + reach, max(r[3] for r in own) + reach]


# ------------------------------------------------------------------- region terrain files

class Region:
    """One region terrain file: its heights on a grid of `m_per_px` metre pixels."""

    def __init__(self, sidecar, export_root):
        data = json.loads(Path(sidecar).read_text(encoding="utf-8"))
        self.name = Path(sidecar).stem
        self.size = [int(v) for v in data["size"]]
        self.cell = float(data["m_per_px"]) * 100.0
        self.rect = [float(v) for v in data["world_rect"]]
        self.z_min, self.z_max = float(data["z_min"]), float(data["z_max"])
        self.png = Path(export_root) / data["file"]
        self.rows = None

    def overlaps(self, box):
        return not (box[2] < self.rect[0] or box[0] > self.rect[2] or box[3] < self.rect[1] or box[1] > self.rect[3])

    def load(self):
        """The pixel values, row 0 first (the smallest Y). Read through Blender's image loader, which keeps a 16-bit
        PNG as floats exact enough to give the 16-bit values back."""
        if self.rows is None:
            import numpy
            image = bpy.data.images.load(str(self.png), check_existing=False)
            try:
                image.colorspace_settings.name = "Non-Color"
                width, height = image.size
                pixels = numpy.empty(width * height * 4, dtype=numpy.float32)
                image.pixels.foreach_get(pixels)
            finally:
                bpy.data.images.remove(image)
            values = numpy.rint(pixels[0::4] * 65535.0).astype(numpy.int32).reshape(height, width)
            self.rows = values[::-1]        # Blender's rows start at the bottom; the file's row 0 is at the top
        return self.rows

    def value(self, px, py):
        if not (0 <= px < self.size[0] and 0 <= py < self.size[1]):
            return 0
        return int(self.load()[py, px])

    def height_of(self, v):
        return self.z_min + (v - 1) / 65534.0 * (self.z_max - self.z_min)

    def height(self, x, y):
        """The height (cm) of the pixel holding game point (x, y), or None where there is no landscape."""
        px = int(math.floor((x - self.rect[0]) / self.cell))
        py = int(math.floor((y - self.rect[1]) / self.cell))
        v = self.value(px, py)
        return self.height_of(v) if v else None


def sidecars(manifest, export_root):
    """The region terrain files that may cover the chunk: those the manifest lists, then every one in the export's
    map folders."""
    found, seen = [], set()
    for entry in manifest.block("region_terrain"):
        if isinstance(entry, dict) and entry.get("file"):
            path = Path(export_root) / Path(entry["file"]).with_suffix(".json")
            if path.is_file():
                found.append(path)
    roots = {Path(manifest.path).parent}
    world = manifest.data.get("world")
    if isinstance(world, str):
        roots.add(Path(export_root) / Path(world).parent)
    for root in sorted(roots):
        if root.is_dir():
            found.extend(sorted(root.rglob(SIDECAR_GLOB)))
    unique = []
    for path in found:
        key = str(path.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def agreement(region, samples):
    """{data layers: median height gap (cm)} between the region file and the chunk's own landscape at `samples`
    [(x, y, z, layers)], for each set of layers the file has heights under."""
    gaps = {}
    for x, y, z, layers in samples:
        h = region.height(x, y)
        if h is not None:
            gaps.setdefault(layers, []).append(abs(h - z))
    return {layers: sorted(values)[len(values) // 2] for layers, values in gaps.items()}


def choose_regions(manifest, export_root, box, samples, report=None):
    """{data layers: [region files, best first]}: each file under the layers its agreeing landscape has in common;
    files with nothing to judge by join the layers with the most landscape. Files that disagree are left out."""
    grouped, unjudged = {}, []
    for path in sidecars(manifest, export_root):
        try:
            region = Region(path, export_root)
        except (OSError, ValueError, KeyError) as error:
            if report is not None:
                report.warn("map", "the region terrain %s could not be read: %s" % (Path(path).name, error))
            continue
        if not region.overlaps(box) or not region.png.is_file():
            continue
        gaps = agreement(region, samples)
        if not gaps:
            unjudged.append(region)
            continue
        agreeing = {layers: gap for layers, gap in gaps.items() if gap <= AGREE_CM}
        if not agreeing:
            if report is not None:
                report.note("region terrain %s left out: %.0f m from the chunk's own landscape"
                            % (region.name, min(gaps.values()) / 100))
            continue
        common = set.intersection(*(set(layers) for layers in agreeing))
        grouped.setdefault(tuple(sorted(common)), []).append((min(agreeing.values()), region))
    found = {key: [r for _g, r in sorted(items, key=lambda t: t[0])] for key, items in grouped.items()}
    if unjudged:
        weight = {}
        for _x, _y, _z, layers in samples:
            for key in found:
                if set(key) <= set(layers):
                    weight[key] = weight.get(key, 0) + 1
        main = max(found, key=lambda k: weight.get(k, 0)) if found else ()
        found.setdefault(main, []).extend(unjudged)
    return found


# ------------------------------------------------------------------- building

def landscape_samples(entries, images, per_side=5):
    """A few (x, y, z, data layers) game points on each of the landscape components `entries`."""
    samples = []
    for entry in entries:
        quads = int(entry["component_size_quads"])
        layers = tuple(sorted(entry.get("data_layers") or ()))
        points = component_points(entry, images, sample_indices(quads, per_side - 1))
        if points:
            samples.extend((x, y, z, layers) for x, y, z in points)
    return samples


def ring_entries(manifest, own, reach, known=frozenset()):
    from . import map_far
    found = []
    for entry in manifest.block("landscape"):
        if entry.get("ring") != "terrain" or not isinstance(entry.get("world"), dict):
            continue
        if str(entry.get("id")) in known:
            continue
        rect = component_rect(entry)
        if any(map_far.gap(rect, r) <= reach for r in own):
            found.append(entry)
    return found


def local_heights(entry, images):
    """The component's full grid of local heights as a numpy array [row][column], or None without a heightmap."""
    import numpy
    found = images.get(entry.get("heightmap_file") or "")
    if found is None:
        return None
    width, height, channels, _depth, rows = found
    bias = entry["heightmap_scale_bias"]
    ox, oy = int(round(bias["Z"] * width)), int(round(bias["W"] * height))
    quads = int(entry["component_size_quads"])
    columns = [(ox + x + map_landscape.subsection_offset(x, entry)) * channels for x in range(quads + 1)]
    grid = numpy.array([[rows[oy + y + map_landscape.subsection_offset(y, entry)][c] for c in columns]
                        for y in range(quads + 1)], dtype=numpy.float64)
    return (grid - map_landscape.HEIGHT_ZERO) / map_landscape.HEIGHT_STEP


def grid_error(heights, indices):
    """The largest gap (local units) between the full grid `heights` and the surface through the rows and columns
    `indices` (each quad split as the mesh's triangles are not known, so bilinear)."""
    import numpy
    full = numpy.arange(heights.shape[0], dtype=numpy.float64)
    kept = numpy.array(indices, dtype=numpy.float64)
    coarse = heights[numpy.ix_(indices, indices)]
    across = numpy.array([numpy.interp(full, kept, row) for row in coarse])          # kept rows, every column
    surface = numpy.array([numpy.interp(full, kept, column) for column in across.T]).T   # every row
    return float(numpy.abs(surface - heights).max())


def choose_indices(entry, images, tolerance=TOLERANCE_CM):
    """The coarsest grid of `SEGMENT_CHOICES` that stays within `tolerance` cm of the full heightmap (else every
    texel), or None without a heightmap."""
    heights = local_heights(entry, images)
    if heights is None:
        return None
    quads = int(entry["component_size_quads"])
    scale = abs(float(entry["world"]["scale"][2])) or 1.0
    for segments in SEGMENT_CHOICES:
        if segments >= quads:
            break
        indices = sample_indices(quads, segments)
        if grid_error(heights, indices) * scale <= tolerance:
            return indices
    return list(range(quads + 1))


def ring_surface(entries, images, segments=None):
    """(vertices in game cm, quads) of the terrain-ring components, each at the resolution `choose_indices` gives
    (or at `segments` quads a side), and the number left out for a missing heightmap."""
    vertices, faces, missing = [], [], 0
    for entry in entries:
        if segments is None:
            indices = choose_indices(entry, images)
        else:
            indices = sample_indices(int(entry["component_size_quads"]), segments)
        points = component_points(entry, images, indices) if indices is not None else None
        if points is None:
            missing += 1
            continue
        faces.extend(grid_quads(len(indices), len(indices), len(vertices)))
        vertices.extend(points)
    return vertices, faces, missing


def region_surface(regions, box, covered, max_vertices=MAX_VERTICES):
    """(vertices in game cm, quads, cell size in cm) of the region terrain over `box`, sampled at pixel centres of the
    finest file (coarsened to stay within `max_vertices`), leaving out quads whose centre `covered` rects hold."""
    if not regions:
        return [], [], 0.0
    cell = min(r.cell for r in regions)
    origin_x = regions[0].rect[0]
    origin_y = regions[0].rect[1]
    i0 = int(math.floor((box[0] - origin_x) / cell))
    j0 = int(math.floor((box[1] - origin_y) / cell))
    i1 = int(math.ceil((box[2] - origin_x) / cell))
    j1 = int(math.ceil((box[3] - origin_y) / cell))
    step = max(1, int(math.ceil(math.sqrt((i1 - i0 + 1) * (j1 - j0 + 1) / float(max_vertices)))))
    columns = list(range(i0, i1 + 1, step))
    rows = list(range(j0, j1 + 1, step))
    index, vertices = {}, []
    for j in rows:
        y = origin_y + (j + 0.5) * cell
        for i in columns:
            x = origin_x + (i + 0.5) * cell
            z = None
            for region in regions:
                z = region.height(x, y)
                if z is not None:
                    break
            if z is not None:
                index[(i, j)] = len(vertices)
                vertices.append((x, y, z))
    faces, centres_x, centres_y = [], [], []
    for a_j, b_j in zip(rows, rows[1:]):
        for a_i, b_i in zip(columns, columns[1:]):
            corners = [index.get(k) for k in ((a_i, a_j), (a_i, b_j), (b_i, b_j), (b_i, a_j))]
            if None in corners:
                continue
            centres_x.append(origin_x + ((a_i + b_i) * 0.5 + 0.5) * cell)
            centres_y.append(origin_y + ((a_j + b_j) * 0.5 + 0.5) * cell)
            faces.append(tuple(corners))
    held = inside_mask(centres_x, centres_y, covered)
    faces = [f for f, h in zip(faces, held.tolist()) if not h]
    used = sorted({i for f in faces for i in f})
    remap = {old: new for new, old in enumerate(used)}
    return [vertices[i] for i in used], [tuple(remap[i] for i in f) for f in faces], cell * step


def _object(name, vertices, faces, collection, material):
    mesh = bpy.data.meshes.new(name)
    if faces and len({len(f) for f in faces}) == 1:
        import numpy
        points = (numpy.asarray(vertices, dtype=numpy.float64) - numpy.asarray(map_space.origin())) * map_space.SCALE
        points[:, 1] *= -1.0
        corners = numpy.asarray(faces, dtype=numpy.int32)
        sides = corners.shape[1]
        mesh.vertices.add(len(points))
        mesh.vertices.foreach_set("co", points.astype(numpy.float32).reshape(-1))
        mesh.loops.add(corners.size)
        mesh.loops.foreach_set("vertex_index", corners.reshape(-1))
        mesh.polygons.add(len(corners))
        mesh.polygons.foreach_set("loop_start", numpy.arange(0, corners.size, sides, dtype=numpy.int32))
        mesh.update(calc_edges=True)
    else:
        mesh.from_pydata([map_space.position(v) for v in vertices], [], faces)
    mesh.materials.append(material)
    mesh.validate()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def clear(collection):
    for child in list(collection.children):
        clear(child)
        bpy.data.collections.remove(child)
    map_chunks.remove_objects(collection.objects)


def _layer_collection(ctx, parent, key):
    if not key:
        return parent
    label = "%s Region Terrain %s" % (ctx.place, " + ".join(key))
    child = next((c for c in parent.children if list(c.get("ww_map_layers", ())) == list(key)), None)
    if child is None:
        child = bpy.data.collections.new(label)
        parent.children.link(child)
        child["ww_map_layers"] = list(key)
    return child


def build(ctx, collection, own, reach):
    """The terrain ring and the region terrain of the chunk in `collection`, out to `reach` cm around its near areas
    `own`. Returns {"ring", "ring_missing", "region_quads", "regions"}."""
    images = map_landscape.Images(ctx.export_root)
    counts = {"ring": 0, "ring_missing": 0, "region_quads": 0, "regions": []}
    collection[TERRAIN_TAG] = reach
    near = map_landscape.near_components(ctx.manifest)
    ring = ring_entries(ctx.manifest, own, reach, ctx.known_ids)
    covered = [component_rect(e) for e in near + ring]
    if ring:
        vertices, faces, missing = ring_surface(ring, images)
        counts["ring_missing"] = missing
        if faces:
            cell = max(component_rect(ring[0])[2] - component_rect(ring[0])[0], 1.0) / SEGMENT_CHOICES[0]
            faces = faces + add_skirts(vertices, faces, SKIRT_CELLS * cell)
            _object("%s Terrain Ring" % ctx.place, vertices, faces, collection, ctx.placeholder)
            counts["ring"] = len(ring) - missing
    box = area_around(own, reach)
    if box is not None:
        samples = landscape_samples(near or ring, images)
        grouped = choose_regions(ctx.manifest, ctx.export_root, box, samples, ctx.report)
        for key, regions in sorted(grouped.items()):
            vertices, faces, cell = region_surface(regions, box, covered)
            if not faces:
                continue
            counts["regions"].extend(r.name for r in regions)
            counts["region_quads"] += len(faces)
            faces = faces + add_skirts(vertices, faces, SKIRT_CELLS * cell)
            name = "%s Region Terrain" % ctx.place + ("" if not key else " " + " + ".join(key))
            _object(name, vertices, faces, _layer_collection(ctx, collection, key), ctx.placeholder)
    return counts
