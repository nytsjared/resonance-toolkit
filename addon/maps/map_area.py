"""The render area: a map import limited to a box the user places, plus what is seen from far away.

With Render Area on, a chunk comes in two parts.

* The overview holds what is kept for the whole chunk: the landscape, the water, the landmarks (placements of the
  game's very-far grid, and single meshes whose bounds reach at least the Landmark Radius) and the scene setup (sky,
  time of day, fog, sun).
* The area holds everything else whose reach meets the box "Render Area" widened by the Margin: meshes, foliage,
  moving objects and effect places inside it, and the lamps inside it or within their own draw distance of it.

Placements are chosen from the manifest before any mesh, material or picture is loaded, so memory follows the area.
Each part is the manifest seen through a filter (`split`): every import step reads the same blocks as before, only
shorter. Fill Area builds the area again for a moved or resized box: the old area is removed, the meshes, materials
and pictures nothing uses any more are purged, and the new area is collected. The overview is never touched.
"""

import copy
import math
import sys
import time
from pathlib import Path

import bpy

from ..core import json_read
from . import (map_chunks, map_files, map_lights, map_lods, map_manifest, map_materials, map_meshes, map_scene_materials,
               map_space)

USE = "ww_map_area"
SIZE = "ww_map_area_size"               # no longer a setting: the box's own scale is the size (Width / Depth)
CENTRE_X = "ww_map_area_centre_x"
CENTRE_Y = "ww_map_area_centre_y"
WIDTH = "ww_map_area_width"
DEPTH = "ww_map_area_depth"
PATH_PROP = "ww_map_manifest"           # the scene's chosen manifest, set by the Map panel
MARGIN = "ww_map_area_margin"
LANDMARK = "ww_map_area_landmark"
LEVELS = "ww_map_area_share_levels"
BOX_TAG = "ww_map_area_box"             # on the box object
OVERVIEW_TAG = "ww_map_area_overview"   # on a chunk imported with Render Area on: only its overview is its own
AREA_TAG = "ww_map_area_part"           # on a chunk: the name of its area collection
AREA_MESHES_TAG = map_chunks.AREA_MESHES_TAG
RECT_TAG = "ww_map_area_rect"           # on an area collection: the box it was collected for, game cm
COUNTS_TAG = "ww_map_area_counts"       # on an area collection: [placements, meshes, materials, lamps]
INDEX_KEY = "area_index"                # on an instance list cut by the area: each kept instance's number in the list
BOX_NAME = "Render Area"
LABEL = "Area"
LANDMARK_GRID = "WP_Grid_CustomSuperFar"
WATER_WORDS = ("water", "ocean", "waterfall", "river")
WATER_TEMPLATES = ("WW_SceneWater", "WW_SceneOcean")
BOX_HEIGHT = 50.0                       # the box's half height in metres (only drawn; the area is tested in X and Y)
NEW_BOX_SIZE = 200.0                    # metres, the box made when the switch is turned on
CM = 100.0
_headers = {}                           # {manifest path: (modified time, header)}


# ------------------------------------------------------------------- settings and the box

def active(scene):
    return bool(getattr(scene, USE, False))


def settings(scene):
    """(margin, landmark radius) in game cm."""
    return (float(getattr(scene, MARGIN, 20.0)) * CM, float(getattr(scene, LANDMARK, 25.0)) * CM)


def box_object(scene):
    """The scene's area box, or None."""
    for obj in scene.objects:
        if obj.get(BOX_TAG):
            return obj
    return None


def rect(scene, box=None, origin=None):
    """The box's extent in the game's X and Y, cm: (x min, y min, x max, y max); None without a box. A turned box
    counts by the square around it. `origin` (game cm) defaults to the scene's."""
    box = box or box_object(scene)
    if box is None:
        return None
    from mathutils import Vector
    size = box.empty_display_size if box.type == "EMPTY" else 1.0
    origin = origin if origin is not None else scene.get(map_space.ORIGIN_TAG)
    # The box's own transform when it has no parent: its world matrix is only brought up to date at the next scene
    # update, so a box just placed or moved would read as it was.
    matrix = box.matrix_basis if box.parent is None else box.matrix_world
    xs, ys = [], []
    for corner in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        world = matrix @ Vector((corner[0] * size, corner[1] * size, 0.0))
        game = map_space.game_position(world, origin)
        xs.append(game[0])
        ys.append(game[1])
    return (min(xs), min(ys), max(xs), max(ys))


def make_box(scene, centre_cm, size_m):
    """Place the box "Render Area" at the game place `centre_cm` (x, y, z), `size_m` metres square. Returns it."""
    box = box_object(scene)
    if box is None:
        box = bpy.data.objects.new(BOX_NAME, None)
        box.empty_display_type = "CUBE"
        box.empty_display_size = 1.0
        box[BOX_TAG] = True
        box.hide_render = True
        scene.collection.objects.link(box)
    box.location = map_space.position(centre_cm)
    box.rotation_euler = (0.0, 0.0, 0.0)
    box.scale = (size_m * 0.5, size_m * 0.5, BOX_HEIGHT)
    return box


def chunk_centre(manifest):
    """The middle of the chunk's cell box (game cm) at the scene origin's height; None without a cell box."""
    box = manifest.data.get("box")
    if not box or len(box) != 4:
        return None
    return ((box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5, map_space.origin()[2])


# ------------------------------------------------------------------- the box before and after an import

def chosen_header(scene):
    """The header of the scene's chosen manifest (read once per file change), or None."""
    path = getattr(scene, PATH_PROP, "") or ""
    if not path:
        return None
    path = bpy.path.abspath(path)
    try:
        modified = Path(path).stat().st_mtime
    except OSError:
        return None
    found = _headers.get(path)
    if found is None or found[0] != modified:
        try:
            header = map_manifest.read_header(path)
        except (OSError, ValueError, map_manifest.ManifestError):
            header = None
        found = _headers[path] = (modified, header)
    return found[1]


def planned_origin(scene, header=None):
    """The game place (cm) at Blender's origin: the scene's own once a chunk is in, else the one the chosen section's
    import will set (the middle of its box, whole metres, at height 0); None for an interior not imported yet."""
    if map_space.ORIGIN_TAG in scene and map_chunks.chunks(scene):
        return tuple(float(c) for c in scene[map_space.ORIGIN_TAG])
    header = header if header is not None else chosen_header(scene)
    box = (header or {}).get("box")
    if not box or len(box) != 4:
        return None
    return (round((box[0] + box[2]) * 0.5 / CM) * CM, round((box[1] + box[3]) * 0.5 / CM) * CM, 0.0)


def section_centre(scene, header=None):
    """The chosen section's middle in Blender metres (x, y), measured from the planned origin; (0, 0) when unknown."""
    header = header if header is not None else chosen_header(scene)
    box = (header or {}).get("box")
    origin = planned_origin(scene, header)
    if not box or len(box) != 4 or origin is None:
        return (0.0, 0.0)
    x, y = (box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5
    return ((x - origin[0]) / CM, -(y - origin[1]) / CM)


def ensure_box(scene):
    """The box, made at the chosen section's middle, NEW_BOX_SIZE metres square, when the scene has none."""
    box = box_object(scene)
    if box is not None:
        return box
    box = bpy.data.objects.new(BOX_NAME, None)
    box.empty_display_type = "CUBE"
    box.empty_display_size = 1.0
    box[BOX_TAG] = True
    box.hide_render = True
    scene.collection.objects.link(box)
    x, y = section_centre(scene)
    box.location = (x, y, 0.0)
    box.scale = (NEW_BOX_SIZE * 0.5, NEW_BOX_SIZE * 0.5, BOX_HEIGHT)
    return box


def move_box(scene, x, y):
    """Put the box's middle at Blender (x, y) metres, keeping its height. Returns the box."""
    box = ensure_box(scene)
    box.location = (x, y, box.location[2])
    return box


def _use_changed(self, context):
    if getattr(self, USE, False):
        ensure_box(self)


def _half(box, axis):
    size = box.empty_display_size if box.type == "EMPTY" else 1.0
    return abs(box.scale[axis]) * size


def _getter(axis, kind, default):
    def get(scene):
        box = box_object(scene)
        if box is None:
            return default
        return float(box.location[axis]) if kind == "centre" else 2.0 * _half(box, axis)
    return get


def _setter(axis, kind):
    def set_(scene, value):
        box = ensure_box(scene)
        if kind == "centre":
            location = list(box.location)
            location[axis] = value
            box.location = location
        else:
            size = box.empty_display_size if box.type == "EMPTY" else 1.0
            scale = list(box.scale)
            scale[axis] = max(value, 0.01) * 0.5 / (size or 1.0)
            box.scale = scale
    return set_


# ------------------------------------------------------------------- choosing the placements

def _meets(r, x0, y0, x1, y1):
    return x1 >= r[0] and x0 <= r[2] and y1 >= r[1] and y0 <= r[3]


def _gap(r, x, y):
    """The distance in X and Y from the point to the rectangle (0 inside)."""
    dx = max(r[0] - x, 0.0, x - r[2])
    dy = max(r[1] - y, 0.0, y - r[3])
    return math.hypot(dx, dy)


class _Reach:
    """Each mesh's reach from its pivot in X and Y, game cm: the distance to the centre of its game box
    (`ExtendedBounds`) plus the box's radius. Read once per mesh, only when a placement needs it."""

    def __init__(self, meshes, export_root):
        self.meshes, self.export_root, self.found = meshes, export_root, {}

    def __call__(self, index):
        if index not in self.found:
            self.found[index] = self._read(index)
        return self.found[index]

    def _read(self, index):
        if not 0 <= index < len(self.meshes):
            return 0.0
        package = self.meshes[index].get("package")
        if not package:
            return 0.0
        path = Path(self.export_root) / (json_read.clean_texture_path(package) + ".json")
        mesh = map_lods.static_mesh(json_read.load(path)) if path.is_file() else None
        if mesh is None:
            return 0.0
        bounds = (mesh.get("Properties") or {}).get("ExtendedBounds") or (mesh.get("RenderData") or {}).get(
            "Bounds") or {}
        origin = bounds.get("Origin") or {}
        return math.hypot(float(origin.get("X") or 0.0), float(origin.get("Y") or 0.0)) + float(
            bounds.get("SphereRadius") or 0.0)


def _largest_scale(item):
    scale = item.get("scale") or (1.0, 1.0, 1.0)
    return max(abs(float(s)) for s in scale) if scale else 1.0


class _Kinds:
    """Which placements the overview keeps: landmarks, landscape and water."""

    def __init__(self, manifest, export_root, landmark_cm):
        self.meshes, self.materials = manifest.block("meshes"), manifest.block("materials")
        self.export_root, self.landmark = export_root, landmark_cm
        self.rows = map_scene_materials.rows()
        self.master_cache, self.slot_cache = {}, {}

    def landmark_of(self, key, entry):
        if str(entry.get("cell") or "").startswith(LANDMARK_GRID):
            return True
        if key == "fastgeo":
            radius = (entry.get("world_bounds") or {}).get("SphereRadius")
            return radius is not None and float(radius) >= self.landmark
        return False

    def kept_material(self, entry):
        """True when a slot's master is a landscape or water master."""
        index = int(entry["mesh"])
        overrides = entry.get("override_materials") or ()
        key = (index, tuple(o if isinstance(o, (int, type(None))) else repr(o) for o in overrides))
        if key not in self.slot_cache:
            found = False
            if 0 <= index < len(self.meshes):
                for package in map_materials.slot_packages(entry, self.meshes[index], self.materials):
                    if package and self._kept_package(package):
                        found = True
                        break
            self.slot_cache[key] = found
        return self.slot_cache[key]

    def _kept_package(self, package):
        master = map_scene_materials.master_of(package, self.export_root, self.master_cache)
        if not master:
            return False
        name = master.rsplit("/", 1)[-1].lower()
        if "landscape" in name or any(word in name for word in WATER_WORDS):
            return True
        row = self.rows.get(json_read.clean_texture_path(master))
        return bool(row and row[1].get("template") in WATER_TEMPLATES)

    def kept(self, key, entry):
        return self.landmark_of(key, entry) or self.kept_material(entry)


class Views:
    """The two parts of one manifest: `overview` and `area` (None without a box), each a Manifest, and `counts`."""

    def __init__(self, overview, area, counts):
        self.overview, self.area, self.counts = overview, area, counts


def _view(manifest, blocks):
    view = copy.copy(manifest)
    view.data = dict(manifest.data)
    view.data.update(blocks)
    return view


def _cut(entry, keep):
    """An instance list holding only the instances numbered `keep`, each remembering its number in the whole list."""
    cut = dict(entry)
    numbers = entry.get(INDEX_KEY) or range(len(entry.get("transforms") or ()))
    cut["transforms"] = [entry["transforms"][n] for n in keep]
    cut[INDEX_KEY] = [numbers[n] for n in keep]
    cut["instance_count"] = len(keep)
    for name in ("instance_value", "instances_in_box"):
        values = entry.get(name)
        if isinstance(values, list) and len(values) == len(entry["transforms"]):
            cut[name] = [values[n] for n in keep]
    floats = int(entry.get("num_custom_data_floats") or 0)
    values = entry.get("custom_data")
    if floats and isinstance(values, list) and len(values) == floats * len(entry["transforms"]):
        cut["custom_data"] = [v for n in keep for v in values[n * floats:(n + 1) * floats]]
    return cut


def _point(entry):
    world = entry.get("world") if isinstance(entry.get("world"), dict) else None
    location = world.get("location") if world else None
    return (float(location[0]), float(location[1])) if location else None


def split(manifest, area_rect, export_root, margin_cm=2000.0, landmark_cm=2500.0):
    """The overview and the area of `manifest` (see the module's text). `area_rect` (game cm, from `rect`) is widened
    by `margin_cm` for meshes, effects and lamps; None gives the overview alone. Entries no import step places now
    (hidden, far ring, sky, cloud layer, no mesh) stay with the overview, as without an area."""
    kinds = _Kinds(manifest, export_root, landmark_cm)
    reach = _Reach(manifest.block("meshes"), export_root)
    wide = None if area_rect is None else (area_rect[0] - margin_cm, area_rect[1] - margin_cm,
                                           area_rect[2] + margin_cm, area_rect[3] + margin_cm)
    placed = {id(e) for _k, e in map_meshes.placements(manifest)}
    over, area = {}, {}
    kept_ids, inside_ids = set(), set()
    counts = {"overview": 0, "area": 0, "outside": 0}

    def inside(key, entry, item):
        if wide is None:
            return False
        if key == "fastgeo":
            bounds = entry.get("world_bounds") or {}
            origin, extent = bounds.get("Origin"), bounds.get("BoxExtent")
            if origin and extent:
                x, y = float(origin.get("X", 0.0)), float(origin.get("Y", 0.0))
                ex, ey = float(extent.get("X", 0.0)), float(extent.get("Y", 0.0))
                return _meets(wide, x - ex, y - ey, x + ex, y + ey)
        location = item.get("location") if isinstance(item, dict) else None
        if not location:
            return False
        x, y = float(location[0]), float(location[1])
        gap = _gap(wide, x, y)
        return gap <= 0.0 or reach(int(entry["mesh"])) * _largest_scale(item) >= gap

    for key in ("components", "fastgeo", "instances"):
        kept, near = [], []
        for entry in manifest.block(key):
            if id(entry) not in placed:
                kept.append(entry)
                continue
            entry_id = str(entry.get("id"))
            items = (entry.get("transforms") or ()) if key == "instances" else (entry.get("world"),)
            if kinds.kept(key, entry):
                kept.append(entry)
                kept_ids.add(entry_id)
                counts["overview"] += len(items)
                continue
            if key == "instances":
                keep = [n for n, item in enumerate(items) if inside(key, entry, item)]
                if keep:
                    near.append(entry if len(keep) == len(items) else _cut(entry, keep))
                    inside_ids.add(entry_id)
                counts["area"] += len(keep)
                counts["outside"] += len(items) - len(keep)
            elif inside(key, entry, entry.get("world")):
                near.append(entry)
                inside_ids.add(entry_id)
                counts["area"] += 1
            else:
                counts["outside"] += 1
        over[key], area[key] = kept, near

    lights = []
    for entry in manifest.block("lights"):
        point = _point(entry)
        if wide is None or point is None:
            continue
        gap = _gap(wide, *point)
        distance = map_lights.draw_distance(entry, 1.0)
        if distance is None:
            distance = float(entry.get("attenuation_radius") or 0.0)
        if gap <= 0.0 or gap <= distance:
            lights.append(entry)
    over["lights"], area["lights"] = [], lights
    light_ids = {str(e.get("id")) for e in lights}
    counts["lamps"] = len(lights)

    for key in ("effects", "decals"):
        over[key] = []
        area[key] = [e for e in manifest.block(key) if wide is not None and _point(e) is not None
                     and _gap(wide, *_point(e)) <= 0.0]

    over["animated"], area["animated"] = [], []
    for entry in manifest.block("animated"):
        if not isinstance(entry, dict):
            continue
        refs = {str(r) for r in (entry.get("components") or ())} | {str(entry.get("component")),
                                                                     str(entry.get("light"))}
        if refs & kept_ids:
            over["animated"].append(entry)
        elif entry.get("kind") in ("floating", "flicker", "posed_skeletal"):
            point = _point(entry)
            near = bool(refs & inside_ids or refs & light_ids) or (
                entry.get("kind") == "posed_skeletal" and wide is not None and point is not None
                and _gap(wide, *point) <= 0.0)
            if near:
                area["animated"].append(entry)
        else:
            over["animated"].append(entry)
    area["landscape"] = []
    return Views(_view(manifest, over), None if area_rect is None else _view(manifest, area), counts)


# ------------------------------------------------------------------- the area's collections

def area_collection(chunk):
    return bpy.data.collections.get(chunk.get(AREA_TAG, ""))


def has_overview(chunk):
    return bool(chunk.get(OVERVIEW_TAG))


def memory():
    """This Blender's working set in GB, or None where it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wt.HANDLE
        status = ctypes.WinDLL("psapi")
        status.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
        if not status.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None
        return counters.WorkingSetSize / 2 ** 30
    except (OSError, AttributeError, ValueError):
        return None


def unused_now():
    """The meshes, materials and pictures nothing uses (without a fake user) right now, by identity."""
    return {d.as_pointer() for kind in (bpy.data.meshes, bpy.data.materials, bpy.data.images) for d in kind
            if d.users == 0 and not d.use_fake_user}


def purge(spare=()):
    """Remove the meshes, materials and pictures nothing uses (without a fake user), until none is left; those in
    `spare` (`unused_now` before the old area was dropped: the user's own unused data) stay. Returns the number
    removed."""
    removed = 0
    while True:
        unused = [d for kind in (bpy.data.meshes, bpy.data.materials, bpy.data.images) for d in kind
                  if d.users == 0 and not d.use_fake_user and d.as_pointer() not in spare]
        if not unused:
            return removed
        bpy.data.batch_remove(unused)
        removed += len(unused)


def drop(scene, chunk):
    """Remove the chunk's area: its collections, point objects, lamps, effect places and the area's id list, and the
    area's meshes no other collection holds. Returns the number of objects removed."""
    removed = 0
    collection = area_collection(chunk)
    if collection is not None:
        map_chunks.remove_look_meshes(collection.all_objects)
        removed += _remove_tree(collection)
    meshes_collection = bpy.data.collections.get(chunk.get(AREA_MESHES_TAG, ""))
    if meshes_collection is not None:
        others = set()
        for other in map_chunks.chunks(scene):
            for tag in map_chunks.MESH_TAGS:
                held = bpy.data.collections.get(other.get(tag, ""))
                if held is not None and held is not meshes_collection:
                    others.update(o.name for o in held.objects)
        going = []
        for obj in list(meshes_collection.objects):
            if obj.name in others or len(obj.users_collection) > 1:
                meshes_collection.objects.unlink(obj)
                continue
            going.append(obj)
        removed += map_chunks.remove_objects(going)
        from . import map_shadow_proxy
        map_shadow_proxy.drop_for(meshes_collection.name)     # its shadow proxies go with it
        bpy.data.collections.remove(meshes_collection)
    text = bpy.data.texts.get(map_chunks.AREA_IDS_PREFIX + chunk.name)
    if text is not None:
        bpy.data.texts.remove(text)
    for tag in (AREA_TAG, AREA_MESHES_TAG):
        if tag in chunk:
            del chunk[tag]
    return removed


def _remove_tree(collection):
    removed = 0
    for child in list(collection.children):
        removed += _remove_tree(child)
    removed += map_chunks.remove_objects(collection.objects, (bpy.types.Mesh, bpy.types.Light))
    bpy.data.collections.remove(collection)
    return removed


# ------------------------------------------------------------------- Fill Area

def fill(scene, chunk, world_blend=None, context=None, export_root=None, on_step=None, manifest=None, views=None):
    """`fill_steps` run at once."""
    from ..core import steps
    return steps.run_through(fill_steps(scene, chunk, world_blend, context, export_root, on_step, manifest, views))


def fill_steps(scene, chunk, world_blend=None, context=None, export_root=None, on_step=None, manifest=None,
               views=None):
    """Import (or build again) the area of the chunk collection `chunk` for the scene's box. Returns (placements
    made, message); (None, reason) when it cannot. A job (`core/steps.py`). Building it again first removes the old
    area: a cancel after that leaves the chunk without an area."""
    from . import map_grass, map_import, map_report
    if chunk is None or map_chunks.ROOT_TAG not in chunk:
        return None, "not a map chunk"
    if not has_overview(chunk):
        return None, "%s was imported whole; import it again with Render Area on to use an area" % chunk.name
    box_rect = rect(scene)
    if box_rect is None:
        return None, "there is no %s box in the scene" % BOX_NAME
    start = time.perf_counter()
    map_import.use_origin(scene)
    world = world_blend or map_files.world_blend(context)
    reason = map_files.precheck(world)
    if reason:
        return None, reason
    path = Path(chunk[map_chunks.ROOT_TAG])
    try:
        manifest = manifest or map_manifest.load(path)
    except map_manifest.ManifestError as error:
        return None, str(error)
    export_root = Path(export_root) if export_root is not None else map_import.export_root_of(path)
    if export_root is None:
        return None, "the manifest is not inside an export folder (no Client folder above it)"
    map_import.keep_for_cancel(scene, world)

    before = memory()
    refill = area_collection(chunk) is not None
    dropped = purged = 0
    if refill:
        from ..core import steps
        steps.cancel_note("The old area was removed at the start and cannot be brought back: run Fill Area again to "
                          "get an area.")
        if on_step is not None:
            on_step("removing the old area", 0.01)
        yield "removing the old area", 0.01
        spare = unused_now()
        dropped = drop(scene, chunk)
        purged = purge(spare)
    after_drop = memory()

    margin, landmark = settings(scene)
    if views is None or views.area is None:
        with json_read.cache_scope():
            views = split(manifest, box_rect, export_root, margin, landmark)
    ctx = map_import.MapContext(views.area, scene, Path(world), export_root)
    ctx.on_step = on_step
    ctx.share_levels = shares_levels(scene)
    yield ctx.mark("choosing the area", 0.02)
    found, missing = map_files.append(world)
    if missing:
        return None, "the world .blend lacks %s; install the map groups into it" % ", ".join(missing)
    ctx.instancer = found[map_files.INSTANCER]
    ctx.placeholder = found[map_files.PLACEHOLDER]
    ctx.known_ids = frozenset(map_chunks.known_ids(scene))
    ctx.collection = bpy.data.collections.new("%s %s" % (chunk.name, LABEL))
    chunk.children.link(ctx.collection)
    chunk[AREA_TAG] = ctx.collection.name
    ctx.collection[RECT_TAG] = list(box_rect)
    ctx.meshes_collection = bpy.data.collections.new("%s %s Meshes" % (chunk.name, LABEL))
    ctx.meshes_collection[map_chunks.ROOT_TAG] = chunk[map_chunks.ROOT_TAG]
    chunk[AREA_MESHES_TAG] = ctx.meshes_collection.name

    parts = yield from map_import.place_steps(ctx, context=context, whole=False)
    map_chunks.save_area_ids(chunk, ctx.placed_ids)
    from . import map_occluder
    map_occluder.apply_modes(scene, chunk)       # the view layers' modes, and the layer states, on the new collections
    map_grass.apply(scene)
    folded = map_scene_materials.merge_duplicates()
    materials = {m for obj in ctx.meshes_collection.all_objects if obj.type == "MESH" for m in obj.data.materials
                 if m is not None}
    lamps = sum(parts["lights"].values())
    ctx.collection[COUNTS_TAG] = [parts["placed"], len(ctx.mesh_objects), len(materials), lamps]
    after = memory()
    seconds = time.perf_counter() - start

    def gb(value):
        return "%.2f GB" % value if value is not None else "not measured"
    lines = ["", "[render area]",
             "  box %.0f x %.0f m, margin %.0f m: %d placement(s) of %d mesh(es) (%d imported), %d material(s), %d "
             "lamp(s), %.1f s" % ((box_rect[2] - box_rect[0]) / CM, (box_rect[3] - box_rect[1]) / CM, margin / CM,
                                  parts["placed"], len(ctx.mesh_objects), parts["imported"], len(materials), lamps,
                                  seconds),
             "  left outside the area: %d placement(s); kept for the whole chunk: %d" % (views.counts["outside"],
                                                                                         views.counts["overview"])]
    if refill:
        lines.append("  the old area: %d object(s) removed, %d unused mesh(es), material(s) and picture(s) purged; "
                     "memory %s before, %s after the purge, %s now" % (dropped, purged, gb(before), gb(after_drop),
                                                                       gb(after)))
    if folded:
        lines.append("  %d scene material(s) draw the same as another and use it" % folded)
    lines.extend("  %s" % line for line in ctx.report.as_text().splitlines() if line.strip())
    text = bpy.data.texts.get(map_report.TEXT_PREFIX + ctx.place) or bpy.data.texts.new(
        map_report.TEXT_PREFIX + ctx.place)
    text.write("\n".join(lines) + "\n")
    message = "%s area: %d placements of %d meshes, %d lamps" % (chunk.name, parts["placed"], len(ctx.mesh_objects),
                                                                 lamps)
    if refill and before is not None and after_drop is not None:
        message += "; the old area's purge freed %.2f GB" % max(0.0, before - after_drop)
    from . import map_shot
    if scene.get(map_shot.COUNTS):
        message += "; prepare the shot again"
    return parts["placed"], message


# ------------------------------------------------------------------- settings

def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Import Only an Area", default=False, update=_use_changed,
        description="Imports ground, water and large landmarks for the whole section, and everything else only "
                    "inside the box. Turning it on puts the box in the middle of the section. Off imports the whole "
                    "section. Blender-side control"))
    for name, axis, label, text in (
            (CENTRE_X, 0, "Centre X", "Where the middle of the box is, in metres east of the middle of the first "
                                      "imported section, which sits at Blender's origin. Blender-side control"),
            (CENTRE_Y, 1, "Centre Y", "Where the middle of the box is, in metres north of the middle of the first "
                                      "imported section, which sits at Blender's origin. Blender-side control")):
        setattr(bpy.types.Scene, name, bpy.props.FloatProperty(
            name=label, subtype="DISTANCE", unit="LENGTH", get=_getter(axis, "centre", 0.0),
            set=_setter(axis, "centre"), options=set(), description=text))
    for name, axis, label, text in (
            (WIDTH, 0, "Width", "How far the box reaches from west to east. Blender-side control"),
            (DEPTH, 1, "Depth", "How far the box reaches from south to north. Blender-side control")):
        setattr(bpy.types.Scene, name, bpy.props.FloatProperty(
            name=label, min=1.0, soft_min=10.0, soft_max=2000.0, subtype="DISTANCE", unit="LENGTH",
            get=_getter(axis, "size", NEW_BOX_SIZE), set=_setter(axis, "size"), options=set(), description=text))
    setattr(bpy.types.Scene, MARGIN, bpy.props.FloatProperty(
        name="Edge Band", default=20.0, min=0.0, soft_max=200.0, subtype="DISTANCE", unit="LENGTH",
        description="Extra strip around the box, for objects and shadows just outside the frame. Blender-side "
                    "control"))
    setattr(bpy.types.Scene, LANDMARK, bpy.props.FloatProperty(
        name="Keep Landmarks Larger Than", default=25.0, min=0.0, soft_max=200.0, subtype="DISTANCE", unit="LENGTH",
        description="Objects larger than this are kept outside the box too, so the horizon is not empty. Applies at "
                    "the next import. Blender-side control"))
    setattr(bpy.types.Scene, LEVELS, bpy.props.BoolProperty(
        name="Share Detail Levels", default=True,
        description="Draw a mesh's lighter levels of detail with its nearest level's material when the game's two "
                    "materials differ only in their level switches: fewer materials to compile and load. Far grass "
                    "keeps its own far material. Applies at the next import. Blender-side control"))


def shares_levels(scene):
    return active(scene) and bool(getattr(scene, LEVELS, True))


def unregister():
    for name in (LEVELS, LANDMARK, MARGIN, DEPTH, WIDTH, CENTRE_Y, CENTRE_X, USE):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
