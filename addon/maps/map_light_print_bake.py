"""Light prints laid on the ground: the maths, with no Blender types, so it can be tested on its own.

A light print is a box the game projects a light picture through, onto whatever ground lies inside it: window light
on a floor, a lamp's pool of light on paving. The box has its own space, from -1 to 1 on each side; X runs along the
projection and the picture spans the Y-Z face.

Here each print becomes a small grid on that Y-Z face. Every grid point casts a ray along X to find the ground, and the
point is moved onto it (a little in front, so it does not flicker against the ground). Each point carries what the
shader would compute there and does not change with the time of day: the print's colour times the ground's colour,
and the fade toward the box ends; the day and night brightness ride along so the material can blend between them.

Everything is in the game's units and axes (cm; X forward, Y right, Z up). The caller converts the rays and hits.
"""

import math

EDGE_SCALE = 4.0            # the fade toward the box ends: sat(EDGE_SCALE * (1 - |x|)) ** EDGE_POWER
EDGE_POWER = 1.0
OFFSET_CM = 2.0             # a laid point sits this far in front of the ground, back along the ray
CELL_CM = 40.0              # the grid's target cell size
MIN_CELLS = 6
MAX_CELLS = 16
WALL_LIMIT = 0.3            # a box whose X axis is flatter than this (|z| below it) lights a wall
REACH = 1.5                 # a ray runs past the far box end to this box X
GREY = (0.3, 0.3, 0.3)      # the ground colour when the ground has no colour picture
NUDGE_CM = 0.01             # a ray that met a back face goes on from just past it
MAX_CONTINUE = 8            # at most this many back faces are passed

PRINT_CLASS = "BP_KuroLightDecal_Child_C"
SIMPLE_MASTER = "MI_KuroLightDecal_Simple"
DEFAULT_SIZE = (128.0, 256.0, 256.0)
DEFAULTS = {"Color": (1.0, 1.0, 1.0), "Alpha": 1.0, "DayBrightness": 0.2, "NightBrightness": 1.0}

SIMPLE, OTHER = "simple", "other"
WITHOUT_GROUND, MISSING_PICTURE, KNOWN = "without ground", "missing picture", "already in the scene"


# ------------------------------------------------------------------------------------------------ vectors

def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scaled(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _length(a):
    return math.sqrt(_dot(a, a))


def _sat(v):
    return min(max(v, 0.0), 1.0)


# ------------------------------------------------------------------------------------------------ the box

def quat_to_matrix(q):
    """A game quaternion (x, y, z, w) -> its 3 x 3 rotation matrix, as rows."""
    x, y, z, w = (float(c) for c in q)
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def decal_size(entry):
    """The box's half size before scaling (X, Y, Z), cm."""
    size = entry.get("decal_size")
    if isinstance(size, dict):
        return tuple(float(size.get(k, d)) for k, d in zip("XYZ", DEFAULT_SIZE))
    if isinstance(size, (list, tuple)) and len(size) == 3:
        return tuple(float(c) for c in size)
    return DEFAULT_SIZE


def _frame(entry):
    world = entry["world"]
    location = tuple(float(c) for c in world["location"])
    scale = tuple(float(c) for c in world.get("scale") or (1.0, 1.0, 1.0))
    size = decal_size(entry)
    return location, quat_to_matrix(world["rotation"]), tuple(s * d for s, d in zip(scale, size)), scale


def to_box(p, entry):
    """A game place -> the print's box space: R^T (p - location) / (scale * size). The signed scale is kept, so a
    mirrored box stays mirrored."""
    location, rot, half, _scale = _frame(entry)
    d = _sub(p, location)
    return tuple((rot[0][i] * d[0] + rot[1][i] * d[1] + rot[2][i] * d[2]) / half[i] for i in range(3))


def _inverse_transpose(m):
    """The inverse of m^T (equal to m for a pure rotation; exact also when the quaternion is not of length 1)."""
    (a, b, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    cof = ((e * i - f * h, -(d * i - f * g), d * h - e * g),
           (-(b * i - c * h), a * i - c * g, -(a * h - b * g)),
           (b * f - c * e, -(a * f - c * d), a * e - b * d))
    return tuple(tuple(cof[r][k] / det for k in range(3)) for r in range(3))


def from_box(os_pos, entry):
    """A box-space place -> the game place, the exact inverse of `to_box`: location + (R^T)^-1 (os * scale * size)."""
    location, rot, half, _scale = _frame(entry)
    inv = _inverse_transpose(rot)
    v = tuple(os_pos[i] * half[i] for i in range(3))
    return tuple(location[r] + _dot(inv[r], v) for r in range(3))


def box_axis(entry):
    """The world direction in which box X grows: R (sign(scale x), 0, 0)."""
    _location, rot, _half, scale = _frame(entry)
    sign = -1.0 if scale[0] < 0 else 1.0
    return (rot[0][0] * sign, rot[1][0] * sign, rot[2][0] * sign)


def box_corners(entry):
    """The box's eight corners, game places."""
    return [from_box((x, y, z), entry) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]


# ------------------------------------------------------------------------------------------------ the print's values

def _stem(path):
    return str(path or "").rsplit("/", 1)[-1].split(".", 1)[0]


def print_kind(entry):
    """SIMPLE for a light print this builds, OTHER for another light print, None for anything else."""
    if entry.get("actor_class") != PRINT_CLASS:
        return None
    material = entry.get("material") or {}
    return SIMPLE if _stem(material.get("parent_path")) == SIMPLE_MASTER else OTHER


def own_values(entry):
    """The values the print's own material sets: {name: float or (r, g, b)}."""
    material = entry.get("material") or {}
    found = {}
    for item in material.get("scalar") or ():
        name = (item.get("ParameterInfo") or {}).get("Name")
        if name and isinstance(item.get("ParameterValue"), (int, float)):
            found[name] = float(item["ParameterValue"])
    for item in material.get("vector") or ():
        name = (item.get("ParameterInfo") or {}).get("Name")
        value = item.get("ParameterValue")
        if name and isinstance(value, dict) and all(k in value for k in "RGB"):
            found[name] = (float(value["R"]), float(value["G"]), float(value["B"]))
    return found


def parent_values(scalars, colors):
    """The parent material's values in the form `print_values` takes, from its scalar and colour tables."""
    found = {}
    for name in ("Alpha", "DayBrightness", "NightBrightness"):
        if isinstance(scalars.get(name), (int, float)):
            found[name] = float(scalars[name])
    colour = colors.get("Color")
    if isinstance(colour, dict) and all(k in colour for k in "RGB"):
        found["Color"] = (float(colour["R"]), float(colour["G"]), float(colour["B"]))
    elif isinstance(colour, (list, tuple)) and len(colour) >= 3:
        found["Color"] = tuple(float(c) for c in colour[:3])
    return found


def print_values(entry, parents=None):
    """{Color, Alpha, Day, Night}: the print's own value, else its parent's, else the default; then held to the
    range the shader allows (colour and brightness not below 0, alpha 0 to 1)."""
    own = own_values(entry)
    parents = parents or {}

    def pick(name):
        return own.get(name, parents.get(name, DEFAULTS[name]))
    colour = pick("Color")
    return {"Color": tuple(max(float(c), 0.0) for c in colour[:3]),
            "Alpha": _sat(float(pick("Alpha"))),
            "Day": max(float(pick("DayBrightness")), 0.0),
            "Night": max(float(pick("NightBrightness")), 0.0)}


def clean_package(path):
    """A texture object path -> its package: the trailing `.<object name>` dropped."""
    path = str(path or "")
    head, _dot_, tail = path.rpartition(".")
    return head if head and "/" not in tail else path


def light_texture(entry):
    """The package of the print's light picture, or None."""
    for item in (entry.get("material") or {}).get("texture") or ():
        if (item.get("ParameterInfo") or {}).get("Name") != "LightTex":
            continue
        value = item.get("ParameterValue")
        if isinstance(value, dict) and value.get("ObjectPath"):
            return clean_package(value["ObjectPath"])
    return None


def texture_stem(package):
    return str(package or "").rsplit("/", 1)[-1]


# ------------------------------------------------------------------------------------------------ grid and rays

def _cells(side_cm):
    return min(max(int(math.ceil(side_cm / CELL_CM)), MIN_CELLS), MAX_CELLS)


def grid(entry):
    """(ny, nz, [(y, z)]): the grid on the box's Y-Z face, point j * (nz + 1) + k at y = -1 + 2j/ny, z = -1 + 2k/nz."""
    _location, _rot, half, _scale = _frame(entry)
    ny, nz = _cells(2.0 * abs(half[1])), _cells(2.0 * abs(half[2]))
    points = [(-1.0 + 2.0 * j / ny, -1.0 + 2.0 * k / nz) for j in range(ny + 1) for k in range(nz + 1)]
    return ny, nz, points


def is_wall(entry):
    return abs(box_axis(entry)[2]) < WALL_LIMIT


def _ray(entry, x_from, x_to, y, z):
    start, end = from_box((x_from, y, z), entry), from_box((x_to, y, z), entry)
    span = _sub(end, start)
    length = _length(span)
    return start, _scaled(span, 1.0 / length) if length else (0.0, 0.0, -1.0), length


def rays(entry, y, z):
    """[(origin, direction, length cm)] for one grid point. A floor or ceiling print: one ray from the higher box end
    down through the box to box X = -REACH times that end. A wall print: two rays from the box centre, toward +X
    first, then -X, each to |X| = REACH."""
    if is_wall(entry):
        return [_ray(entry, 0.0, REACH, y, z), _ray(entry, 0.0, -REACH, y, z)]
    x0 = 1.0 if box_axis(entry)[2] > 0 else -1.0
    return [_ray(entry, x0, -REACH * x0, y, z)]


def edge_fade(x):
    """The fade toward the box ends along X."""
    fade = _sat(EDGE_SCALE * (1.0 - abs(x)))
    return 0.0 if fade <= 0.0 else fade ** EDGE_POWER


def box_uv(y, z):
    """The picture coordinate of a box point, Blender's picture space (V up)."""
    return (z * 0.5 + 0.5, 0.5 - y * 0.5)


def accept_hit(normal, direction, mirrored):
    """Whether a ray meets the front of a surface. `normal` follows the triangle's corner order; a mirrored
    placement turns that order around, so its normal is turned back first."""
    n = _scaled(normal, -1.0) if mirrored else normal
    return _dot(n, direction) < 0.0


def cast_through(ray_cast, origin, direction, length, nudge):
    """The first front-facing hit along a ray, passing at most MAX_CONTINUE back faces. `ray_cast(origin, direction,
    length)` gives (point, normal, key, mirrored, distance) or None; returns (point, key) or None. `nudge` is
    NUDGE_CM in the caller's units."""
    left = length
    for _ in range(MAX_CONTINUE + 1):
        if left <= 0.0:
            return None
        found = ray_cast(origin, direction, left)
        if found is None:
            return None
        point, normal, key, mirrored, distance = found
        if accept_hit(normal, direction, mirrored):
            return point, key
        origin = _add(point, _scaled(direction, nudge))
        left -= distance + nudge
    return None


# ------------------------------------------------------------------------------------------------ one print

def bake_print(entry, parents, cast, ground_colour):
    """Lay one print on the ground.

    `cast(origin, direction, length)` gives the first front-facing hit (point, ground key) or None;
    `ground_colour(ground key)` gives the ground's linear colour, or None when it has no colour picture (GREY is
    used and counted).

    Returns {"vertices", "faces", "uv", "colour", "brightness", "grey"} or {"skip": reason}. Vertices are game places;
    faces are quads of vertex indices; colour is (r, g, b, fade * alpha) and brightness (day, night, 0), per vertex.
    """
    values = print_values(entry, parents)
    ny, nz, points = grid(entry)
    hits = []
    grey = False
    for y, z in points:
        best = None
        for origin, direction, length in rays(entry, y, z):
            found = cast(origin, direction, length)
            if found is None:
                continue
            point, key = found
            x = to_box(point, entry)[0]
            if best is None or abs(x) < abs(best[1]):
                best = (point, x, key, direction)
        if best is None:
            hits.append(None)
            continue
        point, x, key, direction = best
        ground = ground_colour(key)
        if ground is None:
            ground, grey = GREY, True
        hits.append((_add(point, _scaled(direction, -OFFSET_CM)), x, ground, (y, z), direction))

    def at(j, k):
        return j * (nz + 1) + k
    kept = []
    for j in range(ny):
        for k in range(nz):
            quad = (at(j, k), at(j + 1, k), at(j + 1, k + 1), at(j, k + 1))
            corners = [hits[i] for i in quad]
            if any(c is None for c in corners) or all(abs(c[1]) >= 1.0 for c in corners):
                continue
            p0, p1, p3 = corners[0][0], corners[1][0], corners[3][0]
            if _dot(_cross(_sub(p1, p0), _sub(p3, p0)), corners[0][4]) > 0.0:
                quad = (quad[0], quad[3], quad[2], quad[1])         # face the ray's start, where the light comes from
            kept.append(quad)
    if not kept:
        return {"skip": WITHOUT_GROUND}
    used = sorted({i for quad in kept for i in quad})
    index = {old: new for new, old in enumerate(used)}
    colour, alpha = values["Color"], values["Alpha"]
    result = {"vertices": [], "uv": [], "colour": [], "brightness": [], "grey": grey,
              "faces": [tuple(index[i] for i in quad) for quad in kept]}
    for i in used:
        position, x, ground, (y, z), _direction = hits[i]
        result["vertices"].append(position)
        result["uv"].append(box_uv(y, z))
        result["colour"].append((colour[0] * ground[0], colour[1] * ground[1], colour[2] * ground[2],
                                 edge_fade(x) * alpha))
        result["brightness"].append((values["Day"], values["Night"], 0.0))
    return result


# ------------------------------------------------------------------------------------------------ groups and counts

def collect(entries, known_ids):
    """[(entry, kind, KNOWN or None)]: the light prints among `entries`, those whose id is in `known_ids` marked as
    already in the scene. Other entries are left out."""
    found = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = print_kind(entry)
        if kind is not None:
            found.append((entry, kind, KNOWN if str(entry.get("id")) in known_ids else None))
    return found


def group_key(entry, layer_key):
    """(light picture package, layer set): the prints that share one mesh."""
    return (light_texture(entry), tuple(layer_key))


def merge(baked):
    """[(group key, bake result)] -> {group key: one result with every print's vertices and faces}."""
    groups = {}
    for key, result in baked:
        if "skip" in result:
            continue
        merged = groups.setdefault(key, {"vertices": [], "faces": [], "uv": [], "colour": [], "brightness": []})
        offset = len(merged["vertices"])
        for name in ("vertices", "uv", "colour", "brightness"):
            merged[name].extend(result[name])
        merged["faces"].extend(tuple(i + offset for i in quad) for quad in result["faces"])
    return groups


def counts(results):
    """[(print kind or None, group key or None, outcome)] -> the counts of the report line. `outcome` is a bake result
    or one of the skip reasons KNOWN, MISSING_PICTURE, WITHOUT_GROUND."""
    found = {"laid": 0, "meshes": 0, "without ground": 0, "missing picture": 0, "known": 0, "other": 0, "grey": 0}
    groups = set()
    for kind, key, outcome in results:
        reason = outcome if isinstance(outcome, str) else outcome.get("skip")
        if reason == KNOWN:
            found["known"] += 1
        elif kind == OTHER:
            found["other"] += 1
        elif kind != SIMPLE:
            continue
        elif reason == MISSING_PICTURE:
            found["missing picture"] += 1
        elif reason == WITHOUT_GROUND:
            found["without ground"] += 1
        else:
            found["laid"] += 1
            groups.add(key)
            if outcome.get("grey"):
                found["grey"] += 1
    found["meshes"] = len(groups)
    return found


def report_line(found):
    return ("%d laid on the ground in %d mesh(es); %d without ground; %d missing their light picture; %d already in "
            "the scene; %d of other kinds not made yet; %d on grey ground"
            % (found["laid"], found["meshes"], found["without ground"], found["missing picture"], found["known"],
               found["other"], found["grey"]))


def colour_stem(name):
    """The picture name with its file ending, size mark and trailing number taken off."""
    stem = str(name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    for ending in (".png", ".dds", ".tga", ".exr", ".jpg"):
        if stem.lower().endswith(ending):
            stem = stem[:-len(ending)]
    stem = stem.replace("_max2048", "")
    head, _sep, tail = stem.rpartition("_")
    if head and tail.isdigit():
        stem = head
    return stem


def is_colour_picture(name):
    """Whether a picture name is a ground's colour picture (its stem ends in _D)."""
    return colour_stem(name).endswith("_D")


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
