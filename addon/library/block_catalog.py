"""The block catalog: what a character can show -- its effects, states and expressions -- and the effect tools'
types, as tiles in asset shelves. A click adds the entry to the selected character (`ui/ops_catalog.py`).

**Where it lives.** In the model library's folder (`asset_library.folder`), under the same root catalog, with a
state file of its own (`STATE_FILE`). One `.blend` per owner, built on demand when its shelf is opened and rebuilt
when the owner's export files change (`stamp_of`):

- `catalog_<owner>.blend` for a character: catalogs `Wuthering Waves/Catalog/Characters/<name>/Effects/<family>`,
  `.../States/<heading>`, `.../Expressions/<folder>`, `.../Tools/Trail`;
- `catalog_other.blend` for what no one owner has (the afterimage types and the dissolve looks):
  `Wuthering Waves/Catalog/Other/Tools/<tool>`.

**Keys** are `<owner>|<entry kind>|<entry key>`, the owner `<owner kind>:<owner key>` (`character:<model package>`,
`other:shared`), so props, monsters and environment pieces can become owners of their own later (`OWNER_GROUPS`).
The entry key is what the entry's own operator takes: an effect block's system key, a State list key, an expression
clip's path, a tool's type.

**Effects** are the character's systems (`effect_blocks.sources`: its clips' notifies, their bullets, its buff cues
and its display pose). Each is filed under the family of the master it draws with (the master row's `family`, else
one guessed from the master's name, `guess_family`). A system whose master is not recreated yet is listed greyed, its
name marked, under "Not recreated yet": a click explains and offers Add Anyway (the flat placeholder). The scene's
Hide Placeholders switch takes them off the shelf too.

**Pictures**: a plain tile in the family's colour with the master's short name; greyed for a system not recreated
yet. Look renders can replace them per master later (the row's `picture`: `look`).
"""

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

from . import asset_library

STATE_FILE = "catalog_state.json"
FILE_PREFIX = "catalog_"
TOP = asset_library.ROOT_CATALOG + "/Catalog"
# Owner kinds and the group each is filed under; only characters and "other" have entries today.
OWNER_GROUPS = {"character": "Characters", "weapon": "Weapons", "monster": "Monsters", "prop": "Props",
                "environment": "Environment", "other": "Other"}
OTHER_OWNER = "other:shared"
# A change here rebuilds every owner's file at its next opening.
LAYOUT = 2

EFFECTS, STATES, EXPRESSIONS, TOOLS = "effects", "states", "expressions", "tools"
KIND_LABELS = {EFFECTS: "Effects", STATES: "States", EXPRESSIONS: "Expressions", TOOLS: "Tools"}
# Entry kinds in a key.
EFFECT, PLACEHOLDER, STATE, STATE_BLOCK, EXPRESSION, TOOL = (
    "effect", "placeholder", "state", "state_block", "expression", "tool")

# The effect families, in the master rows' words, with the catalog's name and the tile's colour.
FAMILIES = (
    ("additive / glow", "Additive and glow", (0.62, 0.47, 0.12, 1.0)),
    ("blended sprite", "Sprites", (0.22, 0.44, 0.56, 1.0)),
    ("masked mesh", "Meshes", (0.30, 0.36, 0.52, 1.0)),
    ("ribbon / trail", "Ribbons and trails", (0.46, 0.30, 0.56, 1.0)),
    ("distortion / refraction", "Distortion and refraction", (0.20, 0.47, 0.44, 1.0)),
    ("decal", "Decals", (0.50, 0.36, 0.22, 1.0)),
    ("fog / volume", "Fog and volume", (0.40, 0.42, 0.47, 1.0)),
    ("lit (PBR) mesh", "Lit meshes", (0.30, 0.46, 0.24, 1.0)),
    ("character overlay", "Character overlays", (0.56, 0.24, 0.36, 1.0)),
    ("post-process", "Screen", (0.38, 0.24, 0.24, 1.0)),
    ("utility", "Utility", (0.24, 0.24, 0.24, 1.0)),
)
FAMILY_LABELS = {name: label for name, label, _c in FAMILIES}
FAMILY_COLOURS = {name: colour for name, _l, colour in FAMILIES}
DEFAULT_FAMILY = "masked mesh"
NOT_RECREATED = "Not recreated yet"
# Marks a not-recreated system's name; past the letters, so such tiles sort after the others.
PLACEHOLDER_MARK = "◇ "
GREY = (0.17, 0.17, 0.17, 1.0)
GREY_TEXT = (0.55, 0.55, 0.55, 1.0)
STATE_COLOURS = {"Looks": (0.55, 0.42, 0.20, 1.0), "Controllers": (0.45, 0.30, 0.52, 1.0),
                 "Buffs": (0.25, 0.42, 0.55, 1.0), "Parts": (0.33, 0.38, 0.33, 1.0),
                 "Mode": (0.48, 0.22, 0.22, 1.0), "Overlay": (0.25, 0.45, 0.42, 1.0),
                 "Timed": (0.35, 0.35, 0.42, 1.0)}
EXPRESSION_COLOUR = (0.52, 0.40, 0.30, 1.0)
TOOL_COLOURS = {"Afterimage": (0.32, 0.30, 0.55, 1.0), "Trail": (0.46, 0.30, 0.56, 1.0),
                "Dissolve": (0.56, 0.30, 0.16, 1.0)}
TIMED = "Timed"
# The tiles' text: a font size the longest word is shrunk to fit, the lines at most this long.
FONT_SIZE, FONT_MIN, LINE_CHARS, LINES, MARGIN = 22, 15, 11, 4, 8
# Name parts a tile leaves out: they repeat on every tile of a view.
TILE_PREFIXES = ("expression_", "da_fx_group_", "da_fx_ctdecal_", "da_fx_", "m_")


# ---------------------------------------------------------------------- families

# Name rules for a master without a row (or a row without a family): the first that matches wins.
FAMILY_RULES = (
    (("stencil", "spacewrite", "empty", "faceshadow"), "utility"),
    (("screencapture",), "post-process"),
    (("distortion", "refraction", "dispersion"), "distortion / refraction"),
    (("decal",), "decal"),
    (("fog", "cloud", "volume", "vlome", "smoke"), "fog / volume"),
    (("pbr", "foliage", "leaves", "weapon_sp", "motor"), "lit (PBR) mesh"),
    (("ghost", "hologram", "absorbed", "_ol", "outline", "m_char", "charmonster", "toonmask", "oilpaint"),
     "character overlay"),
    (("glow", "ray_", "flash", "skyeffect", "light"), "additive / glow"),
    (("ribbon", "trail", "tiaodai", "splineoffset"), "ribbon / trail"),
)


def guess_family(master):
    """A family from a master's name alone (`FAMILY_RULES`; a name ending `_R` is a ribbon, `_S` a sprite), else
    `DEFAULT_FAMILY`."""
    name = str(master or "").lower()
    for needles, family in FAMILY_RULES:
        if any(n in name for n in needles):
            return family
    if name.endswith("_r"):
        return "ribbon / trail"
    if name.endswith("_s") or "subuv1" in name:
        return "blended sprite"
    return DEFAULT_FAMILY


def row_of(master):
    from ..effects import effect_sources
    rows = effect_sources.master_map().get("masters") or {}
    row = rows.get(master) or {}
    if "family" not in row and row.get("same_as"):
        row = dict(rows.get(row["same_as"]) or {}, **row)
    return row


def family_of(master):
    """(family, guessed): the master row's `family`, else one from its name."""
    family = row_of(master).get("family")
    if family in FAMILY_LABELS:
        return family, False
    return guess_family(master), True


def short_name(master):
    """A master's name as a tile prints it: `M_AdvancedEffect_MP` -> "AdvancedEffect MP"."""
    name = str(master or "?")
    if name[:2].lower() == "m_":
        name = name[2:]
    return name.replace("_", " ").strip() or "?"


# ---------------------------------------------------------------------- tiles

_tiles = {}


def tile_words(text):
    """A name as a tile's words: its repeated prefix off, underscores and joined words (`CloseEyes`) apart, and a
    word longer than a line cut into pieces."""
    import re
    name = str(text)
    for prefix in TILE_PREFIXES:
        if name.lower().startswith(prefix) and len(name) > len(prefix):
            name = name[len(prefix):]
            break
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.replace("_", " "))
    words = []
    for word in name.split():
        words += [word[i:i + LINE_CHARS] for i in range(0, len(word), LINE_CHARS)]
    return words


def wrap(text, width=LINE_CHARS, lines=LINES):
    """A name into at most `lines` lines of about `width` characters (`tile_words`); what does not fit ends in
    "...". """
    found = []
    for word in tile_words(text):
        if found and len(found[-1]) + 1 + len(word) <= width:
            found[-1] += " " + word
        else:
            found.append(word)
    if len(found) > lines:
        found = found[:lines - 1] + [found[lines - 1][:width - 1] + "..."]
    return found or ["?"]


def text_mask(lines):
    """The lines drawn white on transparent, centred, as an alpha array (row 0 the bottom); None when Blender cannot
    draw text here."""
    import blf
    import imbuf
    size = asset_library.PREVIEW_SIZE
    font = 0
    try:
        buffer = imbuf.new((size, size))
        points = FONT_SIZE
        blf.size(font, points)
        while points > FONT_MIN and max(blf.dimensions(font, line)[0] for line in lines) > size - 2 * MARGIN:
            points -= 1
            blf.size(font, points)
        height = points * 1.25
        top = size / 2 + height * len(lines) / 2 - points
        with blf.bind_imbuf(font, buffer):
            blf.size(font, points)
            blf.color(font, 1.0, 1.0, 1.0, 1.0)
            for number, line in enumerate(lines):
                width = blf.dimensions(font, line)[0]
                blf.position(font, max(MARGIN, (size - width) / 2), top - number * height, 0)
                blf.draw_buffer(font, line)
        handle, path = tempfile.mkstemp(suffix=".png")
        os.close(handle)
        try:
            buffer.filepath = path
            imbuf.write(buffer)
            image = bpy.data.images.load(path, check_existing=False)
            try:
                pixels = np.empty(size * size * 4, np.float32)
                image.pixels.foreach_get(pixels)
            finally:
                bpy.data.images.remove(image)
        finally:
            os.unlink(path)
    except (RuntimeError, AttributeError, TypeError, ValueError, OSError):
        return None
    return pixels.reshape(size, size, 4)[:, :, 3]


def text_tile(text, background, colour=(1.0, 1.0, 1.0, 1.0)):
    """A plain tile in `background` with `text` written on it (wrapped), cached per session."""
    key = (text, tuple(background), tuple(colour))
    if key not in _tiles:
        tile = asset_library.plain_tile(background)
        mask = text_mask(wrap(text))
        if mask is not None:
            alpha = mask[:, :, None]
            tile[:, :, :3] = tile[:, :, :3] * (1.0 - alpha) + np.array(colour[:3], np.float32) * alpha
        _tiles[key] = tile
    return _tiles[key]


# ---------------------------------------------------------------------- owners

def character_name(armature):
    from ..core import multi, naming
    return multi.character_of(armature) or naming.strip_suffix(armature.name)


def owner_of(armature):
    """`character:<model package>` of an imported character (its model's package path below the export, lower
    case), or None."""
    from ..core import paths
    from ..states import state_switch
    model = state_switch.model_path_of(armature) if armature is not None else None
    root = paths.find_export_root(model) if model is not None else None
    if root is None:
        return None
    try:
        relative = Path(model).resolve().relative_to(Path(root).resolve())
    except (OSError, ValueError):
        relative = Path(Path(model).name)
    return "character:" + relative.with_suffix("").as_posix().lower()


def file_stem(owner):
    """The owner's library file, without `.blend`: `catalog_character_r2t1lupamd10011`."""
    kind, _sep, key = owner.partition(":")
    leaf = key.rstrip("/").rsplit("/", 1)[-1] or "shared"
    return FILE_PREFIX + "".join(c if c.isalnum() else "_" for c in "%s_%s" % (kind, leaf)).lower()


def owner_top(owner, name):
    kind = owner.partition(":")[0]
    return "%s/%s/%s" % (TOP, OWNER_GROUPS.get(kind, "Other"), asset_library.clean(name))


def key_of(owner, kind, entry_key):
    return "%s|%s|%s" % (owner, kind, entry_key)


def split_key(key):
    """(owner, entry kind, entry key) of a catalog key."""
    owner, kind, entry_key = (str(key).split("|", 2) + ["", ""])[:3]
    return owner, kind, entry_key


# ---------------------------------------------------------------------- what an owner holds

class Quiet:
    """A report that keeps nothing: the catalog reads materials without writing the import's report."""

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


def system_masters(root, asset, infos):
    """The material infos (`effect_sources.material_info`) a system draws with, sprites and ribbons included."""
    from ..effects import effect_sources
    found = []
    for mi in effect_sources.step_materials(SimpleNamespace(place_sprites=True), root, asset):
        if mi not in infos:
            infos[mi] = effect_sources.material_info(root, mi, Quiet())
        found.append(infos[mi])
    return found


def left_out(asset):
    """Why a system gets no tile, or None: it is not in the export, or draws nothing the add-on builds (no mesh,
    sprite, ribbon, decal, light or effect fog: a screen effect, an empty system)."""
    if asset.get("kind") is None:
        return "not in the export"
    if not (asset.get("items") or asset.get("particles") or asset.get("decals") or asset.get("light")
            or asset.get("fog")):
        return "draws nothing the add-on builds"
    return None


def judge(infos, asset=None):
    """(master, family, missing reason or None) of a system from its materials: the master most of its visible
    materials use; missing when one of them is not recreated (it would be the placeholder) or cannot be read. A
    system with no material is a light or an effect fog."""
    if not infos and asset is not None and asset.get("light"):
        return "Point light", "additive / glow", None
    if not infos and asset is not None and asset.get("fog"):
        return "Effect fog", "fog / volume", None
    from ..effects import effect_sources, placeholder
    visible = [i for i in infos if i.status != effect_sources.SKIP]
    masters = [i.master for i in visible if i.master]
    master = max(set(masters), key=masters.count) if masters else (infos[0].master if infos else None)
    missing = None
    for info in visible:
        if placeholder.unbuilt(info):
            missing = "its shader %s is not recreated yet" % info.master
            master = info.master
            break
        if info.status in ("no JSON", "chain incomplete"):
            missing = "material %s is %s in the export" % (info.name, "missing" if info.status == "no JSON"
                                                           else "incomplete")
            break
    family = family_of(master)[0] if master else "utility"
    if visible == [] and infos:
        family = "utility"
    return master, family, missing


def effect_items(armature, owner, top, on_step=None):
    """The character's systems as tiles (see the module's docstring)."""
    from ..animation import effect_blocks
    from ..effects import effect_sources
    root, _under = effect_blocks.export_of(armature)
    systems = effect_blocks.sources(armature)
    infos, items = {}, []
    for number, system in enumerate(systems):
        if on_step is not None and number % 20 == 0:
            on_step("effect %d/%d" % (number + 1, len(systems)), 0.8 * number / max(1, len(systems)))
        reason = left_out(system["asset"])
        if reason:
            items.append({"left_out": reason})
            continue
        master, family, missing = judge(system_masters(root, system["asset"], infos), system["asset"])
        where = effect_blocks.where_of(system)
        group = effect_sources.leaf(system["group"])
        if missing:
            items.append({
                "name": PLACEHOLDER_MARK + system["name"], "key": key_of(owner, PLACEHOLDER, system["key"]),
                "catalog": "%s/Effects/%s" % (top, NOT_RECREATED),
                "description": "Not recreated yet: %s, so Add Anyway places it as a flat placeholder. %s, %s"
                               % (missing, group, where),
                "tags": ["effect", NOT_RECREATED, master or "", system["source"]], "reason": missing,
                "tile": text_tile(short_name(master) if master else "?", GREY, GREY_TEXT)})
            continue
        items.append({
            "name": system["name"], "key": key_of(owner, EFFECT, system["key"]),
            "catalog": "%s/Effects/%s" % (top, FAMILY_LABELS[family]),
            "description": "Effect: %s, %s. %s, %s" % (FAMILY_LABELS[family].lower(), short_name(master), group, where),
            "tags": ["effect", FAMILY_LABELS[family], master or "", system["source"]],
            "tile": text_tile(short_name(master), FAMILY_COLOURS[family])})
    return items


def state_items(armature, owner, top):
    """The State list's entries (a click switches to one) and the controllers a timed state block can animate."""
    from ..animation import state_blocks
    from ..states import state_list
    items = []
    for key, label, description, heading in state_list.entries(armature):
        if heading is None:
            continue                    # Default: the State list's own button
        heading = str(heading)
        items.append({"name": label, "key": key_of(owner, STATE, key), "catalog": "%s/States/%s" % (top, heading),
                      "description": "%s. A click shows it, as the State list does" % description,
                      "tags": ["state", heading],
                      "tile": text_tile(label, STATE_COLOURS.get(heading, GREY))})
    for package, label in state_blocks.candidates(armature):
        short = label.replace("DA_Fx_", "")
        items.append({"name": short, "key": key_of(owner, STATE_BLOCK, package),
                      "catalog": "%s/States/%s" % (top, TIMED),
                      "description": "Controller %s as a timed block: its Start, Loop and End as NLA strips from the "
                                     "frame you choose" % label,
                      "tags": ["state", TIMED],
                      "tile": text_tile(short, STATE_COLOURS[TIMED])})
    return items


def expression_items(armature, owner, top):
    from ..face import face_presets
    items = []
    for path, label, where in face_presets.clips(armature):
        folder = "Shared" if where == "shared" else "Own"
        items.append({"name": label, "key": key_of(owner, EXPRESSION, str(path)),
                      "catalog": "%s/Expressions/%s" % (top, folder),
                      "description": "Expression %s (%s). A click holds it on the face" % (label, where),
                      "tags": ["expression", folder], "tile": text_tile(label, EXPRESSION_COLOUR)})
    return items


def trail_items(armature, owner, top):
    """The character's trail types: a click makes one the Trail section's type."""
    from ..effects import curvetrail
    items = []
    for name in curvetrail.data_assets(armature):
        short = name.replace("DA_Fx_CTDecal_", "")
        items.append({"name": short, "key": key_of(owner, TOOL, "trail|" + name),
                      "catalog": "%s/Tools/Trail" % top,
                      "description": "Trail type %s. A click chooses it in Effect Tools > Trail" % name,
                      "tags": ["tool", "Trail"], "tile": text_tile(short, TOOL_COLOURS["Trail"])})
    return items


def other_items(export_root):
    """What no one character owns: the afterimage types and the export's dissolve looks."""
    from ..effects import afterimage_shared
    from ..shading import dissolve_data
    top = owner_top(OTHER_OWNER, "Tools")
    items = []
    for type_id, entry in afterimage_shared.types().items():
        name = entry.get("name", type_id)
        items.append({"name": name, "key": key_of(OTHER_OWNER, TOOL, "afterimage|" + type_id),
                      "catalog": "%s/Afterimage" % top,
                      "description": "Afterimage type %s (master %s). A click chooses it in Effect Tools > "
                                     "Afterimage" % (name, entry.get("master")),
                      "tags": ["tool", "Afterimage"], "tile": text_tile(name, TOOL_COLOURS["Afterimage"])})
    labels = dict((t[0], t[1]) for t in dissolve_data.TYPES)
    for kind, looks in dissolve_data.library(str(export_root) if export_root else "").items():
        for look_id, label, path, _values in looks:
            items.append({"name": label, "key": key_of(OTHER_OWNER, TOOL, "dissolve|%s|%s" % (kind, look_id)),
                          "catalog": "%s/Dissolve/%s" % (top, asset_library.clean(labels.get(kind, kind))),
                          "description": "%s dissolve look %s (%s). A click chooses it in Effect Tools > Dissolve"
                                         % (labels.get(kind, kind), label, path),
                          "tags": ["tool", "Dissolve"], "tile": text_tile(label, TOOL_COLOURS["Dissolve"])})
    return items


def character_items(armature, on_step=None):
    """(owner, top, items) of an imported character."""
    owner = owner_of(armature)
    top = owner_top(owner, character_name(armature))
    items = effect_items(armature, owner, top, on_step)          # with a `left_out` stand-in per system left out
    if on_step is not None:
        on_step("states and expressions", 0.85)
    items += state_items(armature, owner, top)
    items += expression_items(armature, owner, top)
    items += trail_items(armature, owner, top)
    return owner, top, items


# ---------------------------------------------------------------------- freshness

def file_time(path):
    try:
        return os.stat(path).st_mtime if path else 0
    except OSError:
        return 0


def stamp_of(armature):
    """What a character's catalog is read from, as a short hash: its clips' notifies files, its cues and
    attachments files, its face folder, the master map, the add-on's version and this layout. Cheap enough to check
    each time its shelf opens."""
    from ..animation import effect_blocks, notifies
    from ..effects import effect_sources
    from ..face import face_presets
    root, under = effect_blocks.export_of(armature)
    parts = [LAYOUT, asset_library.addon_version(), str(root), character_name(armature),
             file_time(effect_sources.MAP_FILE)]
    if root is not None:
        parts.append(repr(notifies.stamp(root, under)))
        parts.append(file_time(effect_sources.cues_file(armature)))
        parts.append(armature.get(effect_sources.BLUEPRINT_PROPERTY) or "")
        parts.append(len(face_presets.clips(armature)))
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:16]


def other_stamp(export_root):
    from ..effects import afterimage_shared
    return hashlib.sha1(repr([LAYOUT, asset_library.addon_version(), str(export_root),
                              file_time(afterimage_shared.TYPES_FILE)]).encode("utf-8")).hexdigest()[:16]


def load_state():
    return asset_library.load_state(STATE_FILE)


def built(owner):
    """The owner's entry in the catalog's state file, or None."""
    return load_state()["kinds"].get(owner)


def fresh(owner, stamp):
    entry = built(owner)
    return bool(entry) and entry.get("digest") == stamp and (asset_library.folder(create=False)
                                                             / (file_stem(owner) + ".blend")).is_file()


# ---------------------------------------------------------------------- building

def build(owner, top, items, stamp, name=""):
    """Write one owner's file, its catalogs and its state entry (tile counts per catalog, for the shelves'
    filters; the owner's name; why each placeholder tile is one). Returns the file."""
    left = {}
    for item in items:
        if item.get("left_out"):
            left[item["left_out"]] = left.get(item["left_out"], 0) + 1
    items = [i for i in items if not i.get("left_out")]
    counts = {}
    for item in items:
        counts[item["catalog"]] = counts.get(item["catalog"], 0) + 1
    reasons = {split_key(i["key"])[2]: i["reason"] for i in items if i.get("reason")}
    started = time.perf_counter()
    made = asset_library.Build(owner, file_stem(owner), top, items, stamp, state_file=STATE_FILE,
                               extra={"catalogs": counts, "layout": LAYOUT, "name": name, "reasons": reasons,
                                      "placeholders": len(reasons), "left_out": left})
    target = made.finish()
    data = load_state()
    data["kinds"][owner]["seconds"] = round(time.perf_counter() - started, 2)
    asset_library.save_state(data, STATE_FILE)
    return target


def build_character(armature, on_step=None):
    """Build (or rebuild) a character's catalog. Returns (owner, counts {kind: tiles})."""
    stamp = stamp_of(armature)
    owner, top, items = character_items(armature, on_step)
    if on_step is not None:
        on_step("writing the tiles", 0.9)
    build(owner, top, items, stamp, character_name(armature))
    return owner, counts_of(owner)


def build_other(export_root):
    build(OTHER_OWNER, owner_top(OTHER_OWNER, "Tools"), other_items(export_root), other_stamp(export_root),
          "Other")
    return counts_of(OTHER_OWNER)


def ensure_character(armature, on_step=None):
    """The character's catalog, built when missing or stale. Returns (owner, rebuilt)."""
    owner = owner_of(armature)
    if owner is None:
        return None, False
    if fresh(owner, stamp_of(armature)):
        return owner, False
    build_character(armature, on_step)
    return owner, True


def ensure_other(export_root):
    if fresh(OTHER_OWNER, other_stamp(export_root)):
        return False
    build_other(export_root)
    return True


# ---------------------------------------------------------------------- the shelves' filters

def counts_of(owner):
    """{entry kind: tiles} of a built owner."""
    found = {}
    for path, tiles in ((built(owner) or {}).get("catalogs") or {}).items():
        kind = kind_of_path(path)
        if kind:
            found[kind] = found.get(kind, 0) + tiles
    return found


def kind_of_path(path):
    """The shelf a catalog path belongs to (`effects`, `states`, `expressions`, `tools`), or None."""
    parts = str(path).split("/")
    labels = {label: kind for kind, label in KIND_LABELS.items()}
    for part in parts[3:]:
        if part in labels:
            return labels[part]
    return None


def view_ids(owners, kind, hide_placeholders=False):
    """The catalog ids one shelf shows: the owners' catalogs of that kind, without "Not recreated yet" when hidden.
    The ids are uuid5s of this library's own catalog paths, as the model shelf's are."""
    data = load_state()["kinds"]
    found = set()
    for owner in owners:
        for path in ((data.get(owner) or {}).get("catalogs") or {}):
            if kind_of_path(path) != kind:
                continue
            if hide_placeholders and path.endswith("/" + NOT_RECREATED):
                continue
            found.add(asset_library.catalog_id(path))
    return found


def entry_of(file_name, asset_name):
    """The catalog key of a tile, from the state file's name table, or ""."""
    return asset_library.key_of(file_name, asset_name, STATE_FILE)


def reasons():
    """{effect key: why its tile is a placeholder} over every built owner."""
    found = {}
    for entry in load_state()["kinds"].values():
        found.update(entry.get("reasons") or {})
    return found


def placeholders_hidden(scene):
    from ..effects import placeholder
    return bool(getattr(scene, placeholder.HIDE_PROPERTY, False)) if scene is not None else False


def describe(owner):
    """"Lupa: 212 effects (14 not recreated yet), 31 states, 40 expressions" for the panel."""
    entry = built(owner) or {}
    counts = counts_of(owner)
    parts = []
    if counts.get(EFFECTS):
        parts.append("%d effects%s" % (counts[EFFECTS], " (%d not recreated yet)" % entry["placeholders"]
                                       if entry.get("placeholders") else ""))
    for kind in (STATES, EXPRESSIONS, TOOLS):
        if counts.get(kind):
            parts.append("%d %s" % (counts[kind], KIND_LABELS[kind].lower()))
    left = sum((entry.get("left_out") or {}).values())
    if left:
        parts.append("%d left out (nothing to draw)" % left)
    return ", ".join(parts)


def dump(owner):
    """The owner's state entry as text (tests and reports)."""
    return json.dumps(built(owner) or {}, indent=1, sort_keys=True)
