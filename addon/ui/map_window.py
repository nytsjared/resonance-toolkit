"""The map window: a second Blender window looking straight down on the chosen map section, with the game's map
picture under the box "Render Area", and the small picture of the same in the Map panel.

* Open Map Window opens a new window (`wm.window_new`) with a top orthographic 3D view in local view holding only the
  box, so characters, cameras and imported map pieces stay out of the way there and the main view is untouched. The
  user's selection and active object are put back right after. Show Scene Objects leaves or re-enters local view in
  that window.
* Two draw handlers draw only in that window: in the view (ocean colour, map pictures, outlines of the section, of
  the other exported sections, of the box and its edge band) and on top (labels, title, the level badge, legend).
* The pictures come from the user's export, read in timer steps (one or two per step, so Blender stays live), scaled
  to 512 px and kept in memory for the session; the temporary images are removed at once, so nothing is added to the
  file. The GPU textures are made in the draw handler from the kept pixels.
* The same pixels make the panel's small picture, written to the add-on's cache folder and shown through
  `bpy.utils.previews`; it is drawn again once the box stops moving.
* The display levels (caves) are read from their own pictures: a level is listed only when its picture has drawn
  pixels inside the box plus the edge band.
* Handlers, the timer, the textures and the small picture go on add-on disable and before another file is loaded.
"""

import struct
import time
import traceback
import zlib
from pathlib import Path

import bpy
import bpy.utils.previews

from ..maps import map_area, map_chunks, map_sections, map_tiles

PICTURE = 512                       # pixels a map picture is kept at
THUMB = 220                         # pixels of the panel's small picture
TICK = 0.25                         # seconds between timer steps
LOAD_BUDGET = 0.12                  # seconds of picture loading per step
STILL = 0.5                         # seconds the box must stay put before the small picture is drawn again
OCEAN = (6 / 255, 38 / 255, 53 / 255, 1.0)
BLUE = (0.26, 0.6, 1.0, 1.0)
YELLOW = (0xD8 / 255, 0xB4 / 255, 0x4A / 255, 0.8)
WHITE = (1.0, 1.0, 1.0, 1.0)
DARK = (0.0, 0.0, 0.0, 0.8)
BAND = (1.0, 1.0, 1.0, 0.7)
BACKING = (0.0, 0.0, 0.0, 0.6)
LEVEL_UNDER = 0.35                  # the surface picture's opacity while a level is shown
OVERLAY = 0.45                      # the picture's opacity over an imported map with scene objects shown
LEGEND = ("Move the box (G) or scale it (S).  Blue: your map section.  Yellow dashes: exported before.  "
          "Short dashes: edge band.")
LEVEL = "ww_map_level"

_pixels = {}                        # {picture path: uint8 array (rows from the top, columns, RGBA)}
_textures = {}                      # {picture path: GPUTexture}
_state = {"window": None, "area": None, "handles": [], "running": False, "queue": [], "section": None,
          "rect": None, "moved": 0.0, "thumb_rect": None, "thumb_name": "", "thumb_key": None, "levels": None,
          "levels_key": None, "loading": (0, 0), "previews": None, "built": 0}
_level_items = [("0", "Surface", "Ground level", "", 0)]
STEP_HOOKS = []                     # more work for each timer step: hook(scene, current) -> True to redraw


# ------------------------------------------------------------------- what the chosen section needs

class Current:
    """The chosen section, its map's tiles file and the place Blender's origin stands for."""

    def __init__(self, section, tiles_data, origin, export_root):
        self.section, self.tiles, self.origin, self.export_root = section, tiles_data, origin, export_root

    @property
    def drawable(self):
        return self.section is not None and self.section.box is not None and self.tiles is not None \
            and self.origin is not None and self.export_root is not None

    def blender(self, x, y):
        """A game place (cm) to Blender metres."""
        return ((x - self.origin[0]) / 100.0, -(y - self.origin[1]) / 100.0)

    def picture_path(self, tile):
        return str(Path(self.export_root) / tile["image_file"])


def current(scene, context=None):
    from . import ops_map
    from ..core import prefs
    section = ops_map.section_of(scene, context)
    root = prefs.current_export_root(context)
    tiles_data = map_sections.tiles(root, section.map_id) if section is not None and section.map_id is not None \
        else None
    origin = map_area.planned_origin(scene) if section is not None else None
    return Current(section, tiles_data, origin, root)


def no_picture_reason(cur):
    """Why the chosen section has no map picture, or '' when it has one."""
    if cur.section is None:
        return "Choose a map section first."
    if cur.tiles is None or cur.section.box is None:
        return "This map section has no map picture in the export."
    if cur.section.map_list_older and not map_tiles.base_tiles(cur.tiles, map_tiles.around(cur.section.box)):
        return "The export's map pictures are older than this map section and do not cover it."
    return ""


def box_rect(scene, cur):
    """The box in game cm, measured from the planned origin, or None."""
    return map_area.rect(scene, origin=cur.origin) if cur.origin is not None else None


def band_rect(scene, cur):
    found = box_rect(scene, cur)
    if found is None:
        return None
    margin, _landmark = map_area.settings(scene)
    return map_tiles.widen(found, margin)


# ------------------------------------------------------------------- pictures

def load_picture(path):
    """The picture at `path`, PICTURE px square, as uint8 rows from the top; the temporary image is removed."""
    import numpy
    image = bpy.data.images.load(path, check_existing=False)
    try:
        image.scale(PICTURE, PICTURE)
        pixels = numpy.empty(PICTURE * PICTURE * 4, numpy.float32)
        image.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(image)
    return (pixels.reshape(PICTURE, PICTURE, 4)[::-1] * 255.0 + 0.5).astype(numpy.uint8)


def alpha_of(cur):
    def get(tile):
        found = _pixels.get(cur.picture_path(tile))
        return None if found is None else found[..., 3] / 255.0
    return get


def wanted(scene, cur):
    """The pictures to load for the chosen section: the surface around it, then the levels near the box."""
    if not cur.drawable:
        return []
    paths = [cur.picture_path(t) for t in map_tiles.base_tiles(cur.tiles, map_tiles.around(cur.section.box))]
    band = band_rect(scene, cur)
    if band is not None:
        paths += [cur.picture_path(t) for t in map_tiles.needed(cur.tiles, band)]
    shown = shown_level(scene, cur)
    if shown is not None:
        paths += [cur.picture_path(t) for t in shown["tiles"] if map_tiles.meets(t["world_rect"],
                                                                                   map_tiles.around(cur.section.box))]
    seen = []
    for path in paths:
        if path not in seen:
            seen.append(path)
    return seen


def load_some(paths, budget=LOAD_BUDGET):
    """Load pictures of `paths` not loaded yet until `budget` seconds have passed. Returns how many are loaded."""
    start = time.perf_counter()
    for path in paths:
        if path in _pixels:
            continue
        if time.perf_counter() - start > budget:
            break
        try:
            _pixels[path] = load_picture(path)
        except (RuntimeError, OSError) as error:           # a missing or unreadable picture: drawn as ocean
            print("Map picture not read: %s (%s)" % (Path(path).name, error))
            import numpy
            _pixels[path] = numpy.zeros((PICTURE, PICTURE, 4), numpy.uint8)
    return sum(1 for p in paths if p in _pixels)


def texture(path):
    """The GPU texture of a loaded picture, made on first use (needs a drawing context)."""
    found = _textures.get(path)
    if found is None and path in _pixels:
        import gpu
        data = _pixels[path][::-1].astype("float32").ravel() / 255.0
        found = _textures[path] = gpu.types.GPUTexture(
            (PICTURE, PICTURE), format="RGBA16F", data=gpu.types.Buffer("FLOAT", data.size, data))
    return found


def free_pictures():
    _pixels.clear()
    _textures.clear()


# ------------------------------------------------------------------- levels

def levels(scene, cur):
    """The Levels for the box plus edge band (map_tiles.Levels), worked out again when the box or the loaded pictures
    change; None without a picture."""
    band = band_rect(scene, cur)
    if not cur.drawable or band is None:
        return None
    key = (cur.section.key, tuple(round(v) for v in band), len(_pixels))
    if _state["levels_key"] != key:
        _state["levels"] = map_tiles.levels(cur.tiles, band, alpha_of(cur))
        _state["levels_key"] = key
        _level_items[:] = [(i, name, "Ground level" if floor == 0 else
                            ("Underground, level %d" % -floor if floor < 0 else "Above ground, level %d" % floor),
                            "", int(i) if i.isdigit() else 0) for i, name, floor in _state["levels"].entries] or [
            ("0", "Surface", "Ground level", "", 0)]
    return _state["levels"]


def level_items(self, context):
    return _level_items


def chosen_level(scene):
    """(identifier, name, floor) of the scene's Map Level; the surface when no level is listed."""
    found = _state["levels"]
    try:
        identifier = getattr(scene, LEVEL)
    except (TypeError, ValueError):
        identifier = map_tiles.SURFACE
    if found is None or not found.entries or found.name_of(identifier) is None:
        return (map_tiles.SURFACE, map_tiles.SURFACE_NAME, 0)
    return (identifier, found.name_of(identifier), found.floor_of(identifier))


def shown_level(scene, cur):
    identifier, _name, floor = chosen_level(scene)
    return map_tiles.level_by_id(cur.tiles, identifier) if floor != 0 and cur.tiles is not None else None


# ------------------------------------------------------------------- the panel's small picture

def _png(path, rgba):
    """Write uint8 RGBA rows (from the top) as a PNG file."""
    height, width = rgba.shape[:2]
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(height))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def thumbnail_pixels(scene, cur, size=THUMB):
    """The small picture: the section with a quarter of its width around it, map pictures on the ocean colour, the
    section's outline in blue and the box's in white. uint8 rows from the top; None while a picture is loading."""
    import numpy
    box = cur.section.box
    pad = 0.25 * max(box[2] - box[0], box[3] - box[1])
    view = (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
    xs = view[0] + (numpy.arange(size) + 0.5) / size * (view[2] - view[0])
    ys = view[1] + (numpy.arange(size) + 0.5) / size * (view[3] - view[1])
    gx, gy = numpy.meshgrid(xs, ys)
    canvas = numpy.empty((size, size, 3), numpy.float32)
    canvas[...] = OCEAN[:3]
    for tile in map_tiles.base_tiles(cur.tiles, view):
        pixels = _pixels.get(cur.picture_path(tile))
        if pixels is None:
            return None
        r = tile["world_rect"]
        inside = (gx >= r[0]) & (gx < r[2]) & (gy >= r[1]) & (gy < r[3])
        if not inside.any():
            continue
        u = numpy.clip(((gx[inside] - r[0]) / (r[2] - r[0]) * PICTURE).astype(int), 0, PICTURE - 1)
        v = numpy.clip(((gy[inside] - r[1]) / (r[3] - r[1]) * PICTURE).astype(int), 0, PICTURE - 1)
        picked = pixels[v, u].astype(numpy.float32) / 255.0
        alpha = picked[:, 3:4]
        canvas[inside] = picked[:, :3] * alpha + canvas[inside] * (1.0 - alpha)

    def outline(rect, colour, width=2):
        c0, c1 = [int(round((v - view[0]) / (view[2] - view[0]) * size)) for v in (rect[0], rect[2])]
        r0, r1 = [int(round((v - view[1]) / (view[3] - view[1]) * size)) for v in (rect[1], rect[3])]
        c0, c1, r0, r1 = [max(0, min(size, v)) for v in (c0, c1, r0, r1)]
        if c1 - c0 < 1 or r1 - r0 < 1:
            return
        canvas[r0:min(r0 + width, r1), c0:c1] = colour
        canvas[max(r1 - width, r0):r1, c0:c1] = colour
        canvas[r0:r1, c0:min(c0 + width, c1)] = colour
        canvas[r0:r1, max(c1 - width, c0):c1] = colour
    outline(box, BLUE[:3])
    found = box_rect(scene, cur)
    if found is not None:
        outline(found, WHITE[:3])
    out = numpy.empty((size, size, 4), numpy.uint8)
    out[..., :3] = (numpy.clip(canvas, 0.0, 1.0) * 255.0 + 0.5).astype(numpy.uint8)
    out[..., 3] = 255
    return out


def loading():
    """(pictures loaded, pictures wanted) for the chosen section."""
    return _state["loading"]


def thumbnail_icon():
    """The icon id of the panel's small picture, or 0 while there is none."""
    previews = _state["previews"]
    name = _state["thumb_name"]
    return previews[name].icon_id if previews is not None and name in previews else 0


def build_thumbnail(scene, cur):
    """Draw the small picture again and load it as a preview. Returns True when it was made."""
    from . import ops_map
    pixels = thumbnail_pixels(scene, cur)
    previews = _state["previews"]
    if pixels is None or previews is None:
        return False
    path = ops_map.cache_folder() / "map_section_picture.png"
    _png(path, pixels)
    _state["built"] += 1
    name = "section_%d" % _state["built"]
    old = _state["thumb_name"]
    previews.load(name, str(path), "IMAGE", force_reload=True)
    if old and old in previews:
        del previews[old]
    _state["thumb_name"] = name
    return True


# ------------------------------------------------------------------- the window

def window_alive():
    pointer = _state["window"]
    if pointer is None:
        return None
    wm = bpy.context.window_manager
    for window in wm.windows if wm is not None else ():
        if window.as_pointer() == pointer:
            for area in window.screen.areas:
                if area.as_pointer() == _state["area"]:
                    return window, area
    return None


def _view3d(window):
    return next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)


def _window_region(area):
    return next((r for r in area.regions if r.type == "WINDOW"), None)


def _selection(context):
    return [o for o in context.view_layer.objects if o.select_get()], context.view_layer.objects.active


def _restore(context, selection):
    chosen, active = selection
    for obj in context.view_layer.objects:
        obj.select_set(obj in chosen)
    context.view_layer.objects.active = active


def _only_box(context, box):
    for obj in context.view_layer.objects:
        obj.select_set(obj == box)
    context.view_layer.objects.active = box


def open_window(context):
    """Open the map window (or bring the open one into view). Returns '' or the reason it cannot."""
    scene = context.scene
    cur = current(scene, context)
    reason = no_picture_reason(cur)
    if reason:
        return reason
    if window_alive() is not None:
        frame(context, cur)
        return ""
    box = map_area.ensure_box(scene)
    wm = context.window_manager
    before = {w.as_pointer() for w in wm.windows}
    source = context.window
    area = context.area if context.area is not None and context.area.type == "VIEW_3D" else _view3d(source)
    with context.temp_override(window=source, area=area):
        bpy.ops.wm.window_new()
    new = [w for w in wm.windows if w.as_pointer() not in before]
    if not new:
        return "Blender did not open a new window."
    window = new[0]
    area = _view3d(window) or window.screen.areas[0]
    area.type = "VIEW_3D"
    space = area.spaces.active
    space.show_region_ui = False
    space.show_region_toolbar = False
    space.show_region_header = True
    space.clip_end = max(space.clip_end, 100000.0)
    space.shading.type = "SOLID"
    overlay = space.overlay
    overlay.show_text = False
    overlay.show_floor = False
    overlay.show_axis_x = False
    overlay.show_axis_y = False
    overlay.show_stats = False
    region3d = space.region_3d
    region3d.view_perspective = "ORTHO"
    region3d.view_rotation = (1.0, 0.0, 0.0, 0.0)
    _state["window"], _state["area"] = window.as_pointer(), area.as_pointer()
    selection = _selection(context)
    try:
        _only_box(context, box)
        region = _window_region(area)
        if space.local_view is None:
            with context.temp_override(window=window, screen=window.screen, area=area, region=region):
                bpy.ops.view3d.localview(frame_selected=False)
    finally:
        _restore(context, selection)
    frame(context, cur)
    add_handlers()
    ensure_running()
    return ""


def frame(context, cur, centre=None):
    """Look at the section (or at `centre`, game cm) from above in the map window."""
    found = window_alive()
    if found is None or not cur.drawable:
        return
    _window, area = found
    region3d = area.spaces.active.region_3d
    box = cur.section.box
    if centre is None:
        centre = map_sections.centre_of(box)
    x, y = cur.blender(*centre)
    region3d.view_location = (x, y, 0.0)
    region3d.view_distance = 1.4 * max(box[2] - box[0], box[3] - box[1]) / 100.0
    area.tag_redraw()


def toggle_scene_objects(context):
    """Leave local view in the map window, or go back to it with only the box. Returns '' or the reason."""
    found = window_alive()
    if found is None:
        return "Open the map window first."
    window, area = found
    space = area.spaces.active
    selection = _selection(context)
    try:
        if space.local_view is None:
            _only_box(context, map_area.ensure_box(context.scene))
        with context.temp_override(window=window, screen=window.screen, area=area, region=_window_region(area)):
            bpy.ops.view3d.localview(frame_selected=False)
    finally:
        _restore(context, selection)
    area.tag_redraw()
    return ""


def scene_objects_shown():
    found = window_alive()
    return found is not None and found[1].spaces.active.local_view is None


def close_state():
    """Forget the map window (it was closed)."""
    _state["window"] = _state["area"] = None
    remove_handlers()
    _textures.clear()


# ------------------------------------------------------------------- drawing

def _in_map_window():
    area = bpy.context.area
    return area is not None and _state["area"] is not None and area.as_pointer() == _state["area"]


def _metres_per_pixel(region, region3d):
    from bpy_extras import view3d_utils
    a = view3d_utils.location_3d_to_region_2d(region, region3d, (0.0, 0.0, 0.0))
    b = view3d_utils.location_3d_to_region_2d(region, region3d, (100.0, 0.0, 0.0))
    return 100.0 / max(1e-3, abs(b.x - a.x)) if a is not None and b is not None else 1.0


def rect_points(cur, rect, z, on=0.0, off=0.0):
    """Line-pair points of a game rectangle's outline in Blender metres; dashed when `on` (metres) is given."""
    (x0, y1), (x1, y0) = cur.blender(rect[0], rect[1]), cur.blender(rect[2], rect[3])
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    points = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:]):
        length = abs(bx - ax) + abs(by - ay)
        if not on or length <= 0.0:
            points += [(ax, ay, z), (bx, by, z)]
            continue
        t = 0.0
        while t < length:
            t1 = min(length, t + on)
            points += [(ax + (bx - ax) * t / length, ay + (by - ay) * t / length, z),
                       (ax + (bx - ax) * t1 / length, ay + (by - ay) * t1 / length, z)]
            t += on + off
    return points


def quad(cur, rect, z):
    """Corners and texture places of a picture covering the game rectangle `rect`."""
    (x0, y1), (x1, y0) = cur.blender(rect[0], rect[1]), cur.blender(rect[2], rect[3])
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], [(0, 0), (1, 0), (1, 1), (0, 1)]


def other_sections(cur):
    """The other exported sections of the same map that lie near the chosen one."""
    from . import ops_map
    near = map_tiles.around(cur.section.box)
    return [s for s in ops_map.sections() if s.key != cur.section.key and s.map_id == cur.section.map_id
            and s.box is not None and map_tiles.meets(near, s.box)]


def draw_view():
    if not _in_map_window():
        return
    try:
        _draw_view(bpy.context)
    except Exception:
        traceback.print_exc()


def _draw_view(context):
    import gpu
    from gpu_extras.batch import batch_for_shader
    scene = context.scene
    cur = current(scene, context)
    if not cur.drawable:
        return
    region, region3d = context.region, context.region_data
    metres = _metres_per_pixel(region, region3d)
    overlay = bool(map_chunks.chunks(scene)) and scene_objects_shown()
    flat = gpu.shader.from_builtin("UNIFORM_COLOR")
    image = gpu.shader.from_builtin("IMAGE_COLOR")
    line = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_mask_set(False)
    gpu.state.depth_test_set("NONE" if overlay else "LESS_EQUAL")
    if not overlay:
        far = 1.0e6
        flat.uniform_float("color", OCEAN)
        batch_for_shader(flat, "TRI_FAN", {"pos": [(-far, -far, -0.2), (far, -far, -0.2), (far, far, -0.2),
                                                   (-far, far, -0.2)]}).draw(flat)
    level = shown_level(scene, cur)
    surface = OVERLAY if overlay else (LEVEL_UNDER if level is not None else 1.0)
    around = map_tiles.around(cur.section.box)
    for tile in map_tiles.base_tiles(cur.tiles, around):
        found = texture(cur.picture_path(tile))
        if found is None:
            continue
        positions, places = quad(cur, tile["world_rect"], -0.05)
        image.uniform_sampler("image", found)
        image.uniform_float("color", (1.0, 1.0, 1.0, surface))
        batch_for_shader(image, "TRI_FAN", {"pos": positions, "texCoord": places}).draw(image)
    if level is not None:
        for tile in level["tiles"]:
            found = texture(cur.picture_path(tile)) if map_tiles.meets(around, tile["world_rect"]) else None
            if found is None:
                continue
            positions, places = quad(cur, tile["world_rect"], -0.04)
            image.uniform_sampler("image", found)
            image.uniform_float("color", (1.0, 1.0, 1.0, 0.95))
            batch_for_shader(image, "TRI_FAN", {"pos": positions, "texCoord": places}).draw(image)

    def lines(points, colour, width):
        line.uniform_float("viewportSize", (region.width, region.height))
        line.uniform_float("lineWidth", width)
        line.uniform_float("color", colour)
        batch_for_shader(line, "LINES", {"pos": points}).draw(line)
    gpu.state.depth_test_set("NONE")
    for other in other_sections(cur):
        lines(rect_points(cur, other.box, 0.02, 6 * metres, 3 * metres), YELLOW, 1.5)
    lines(rect_points(cur, cur.section.box, 0.03), BLUE, 2.0)
    found = box_rect(scene, cur)
    if found is not None:
        lines(rect_points(cur, found, 0.05), DARK, 4.0)
        lines(rect_points(cur, found, 0.06), WHITE, 2.0)
        band = band_rect(scene, cur)
        if band is not None and band != found:
            lines(rect_points(cur, band, 0.04, 2 * metres, 2 * metres), BAND, 1.0)
    gpu.state.depth_mask_set(True)
    gpu.state.blend_set("NONE")


def _label(text, x, y, dim=False, accent=""):
    """A text on a dark backing at (x, y) pixels; returns its width and height."""
    import blf
    import gpu
    from gpu_extras.batch import batch_for_shader
    width, height = blf.dimensions(0, text + accent)
    gpu.state.blend_set("ALPHA")
    flat = gpu.shader.from_builtin("UNIFORM_COLOR")
    flat.uniform_float("color", BACKING)
    batch_for_shader(flat, "TRI_FAN", {"pos": [(x - 6, y - 5), (x + width + 6, y - 5), (x + width + 6, y + height + 6),
                                               (x - 6, y + height + 6)]}).draw(flat)
    blf.color(0, 1.0, 1.0, 1.0, 0.75 if dim else 1.0)
    blf.position(0, x, y, 0)
    blf.draw(0, text)
    if accent:
        blf.color(0, 0.45, 0.7, 1.0, 1.0)
        blf.position(0, x + blf.dimensions(0, text)[0], y, 0)
        blf.draw(0, accent)
    gpu.state.blend_set("NONE")
    return width, height


def draw_pixel():
    if not _in_map_window():
        return
    try:
        _draw_pixel(bpy.context)
    except Exception:
        traceback.print_exc()


def place_labels(entries, size_of, fits):
    """Which labels to draw and where. `entries` are (key, text, top-left, top-right, chosen) in pixels, chosen
    first; `size_of(text)` gives (width, height). The chosen section's label goes inside its top-left corner and is
    always drawn; another goes centred at the top inside its outline, only when it fits there and does not overlap a
    label already placed. Returns [(key, text, x, y)]."""
    placed, boxes = [], []
    for key, text, left, right, chosen in entries:
        width, height = size_of(text)
        if chosen:
            x, y = left[0] + 10, left[1] - height - 12
        else:
            if width + 20 > right[0] - left[0]:
                continue
            x, y = (left[0] + right[0] - width) / 2.0, left[1] - height - 12
        rect = (x - 6, y - 5, x + width + 6, y + height + 6)
        if not chosen and any(rect[0] < b[2] and b[0] < rect[2] and rect[1] < b[3] and b[1] < rect[3] for b in boxes):
            continue
        if not chosen and not fits(rect):
            continue
        placed.append((key, text, x, y))
        boxes.append(rect)
    return placed


def _draw_pixel(context):
    import blf
    from bpy_extras import view3d_utils
    scene = context.scene
    cur = current(scene, context)
    if not cur.drawable:
        return
    region, region3d = context.region, context.region_data
    blf.size(0, int(11 * context.preferences.view.ui_scale))

    def at(x, y):
        return view3d_utils.location_3d_to_region_2d(region, region3d, (*cur.blender(x, y), 0.0))
    entries = []
    for section in [cur.section] + sorted(other_sections(cur), key=lambda s: -(s.box[2] - s.box[0])):
        left, right = at(section.box[0], section.box[1]), at(section.box[2], section.box[1])
        if left is None or right is None:
            continue
        entries.append((section.key, "%s · %s" % (section.name, map_sections.short_size(section.size)),
                        (left.x, left.y), (right.x, right.y), section is cur.section))

    def fits(rect):
        return rect[0] >= 0 and rect[2] <= region.width and rect[1] >= 0 and rect[3] <= region.height - 80
    for key, text, x, y in place_labels(entries, lambda t: blf.dimensions(0, t), fits):
        _label(text, x, y, dim=key != cur.section.key)
    _identifier, level_name, floor = chosen_level(scene)
    found = _state["levels"]
    ground = found.name_of(map_tiles.SURFACE) if found is not None and found.entries else map_tiles.SURFACE_NAME
    _label("Map  ·  %s  ·  %s · %s  ·  %s" % (cur.section.region, cur.section.name,
                                              map_sections.size_text(cur.section.size),
                                              level_name if floor != 0 else ground), 14, region.height - 40)
    if floor != 0:
        text = "Showing: %s  ·  " % level_name
        width, _height = blf.dimensions(0, text + "back to surface")
        _label(text, region.width - width - 24, region.height - 40, accent="back to surface")
    loaded, total = _state["loading"]
    if loaded < total:
        _label("Loading map picture (%d of %d)..." % (loaded, total), 14, region.height - 70, dim=True)
    _label(LEGEND, 14, 16, dim=True)


def add_handlers():
    if bpy.app.background or _state["handles"]:
        return
    _state["handles"] = [bpy.types.SpaceView3D.draw_handler_add(draw_view, (), "WINDOW", "POST_VIEW"),
                         bpy.types.SpaceView3D.draw_handler_add(draw_pixel, (), "WINDOW", "POST_PIXEL")]


def remove_handlers():
    for handle in _state["handles"]:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
        except (ValueError, RuntimeError):
            pass
    _state["handles"] = []


# ------------------------------------------------------------------- the timer

def ensure_running():
    if not _state["running"]:
        _state["running"] = True
        bpy.app.timers.register(_tick, first_interval=0.05)


def _redraw():
    wm = bpy.context.window_manager
    for window in wm.windows if wm is not None else ():
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _tick():
    try:
        return step(bpy.context.scene)
    except Exception:
        traceback.print_exc()
        return 1.0


def step(scene, budget=LOAD_BUDGET, now=None):
    """One timer step: load pictures, work out the levels, draw the small picture again once the box is still.
    Returns the seconds to the next step, or None to stop (switch off and no map window)."""
    now = time.perf_counter() if now is None else now
    if _state["window"] is not None and window_alive() is None:
        close_state()
    if scene is None or (not map_area.active(scene) and _state["window"] is None):
        _state["running"] = False
        return None
    cur = current(scene)
    changed = False
    if cur.drawable:
        paths = wanted(scene, cur)
        before = len(_pixels)
        loaded = load_some(paths, budget)
        changed = len(_pixels) != before or _state["loading"] != (loaded, len(paths))
        _state["loading"] = (loaded, len(paths))
        levels(scene, cur)
        found = box_rect(scene, cur)
        key = (cur.section.key, tuple(round(v) for v in found) if found else None)
        if key != _state["rect"]:
            _state["rect"], _state["moved"] = key, now
        if key != _state["thumb_key"] and now - _state["moved"] >= STILL:
            if build_thumbnail(scene, cur):
                _state["thumb_key"] = key
                changed = True
    for hook in STEP_HOOKS:
        changed = hook(scene, cur) or changed
    if changed:
        _redraw()
    return TICK


# ------------------------------------------------------------------- life

@bpy.app.handlers.persistent
def _before_load(_dummy=None):
    stop()


def stop():
    """Remove the handlers and the timer, free the pictures and the small picture; nothing of it stays."""
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _state["running"] = False
    close_state()
    free_pictures()
    previews = _state["previews"]
    if previews is not None:
        previews.clear()
    _state.update(thumb_name="", thumb_key=None, rect=None, levels=None, levels_key=None, loading=(0, 0))
    _level_items[:] = [("0", "Surface", "Ground level", "", 0)]


def register():
    _state["previews"] = bpy.utils.previews.new()
    setattr(bpy.types.Scene, LEVEL, bpy.props.EnumProperty(
        name="Map Level", items=level_items,
        description="Shows this level's map picture and imports its rooms. Blender-side control"))
    if _before_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_before_load)


def unregister():
    stop()
    if _before_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_before_load)
    if hasattr(bpy.types.Scene, LEVEL):
        delattr(bpy.types.Scene, LEVEL)
    previews = _state["previews"]
    if previews is not None:
        bpy.utils.previews.remove(previews)
        _state["previews"] = None
