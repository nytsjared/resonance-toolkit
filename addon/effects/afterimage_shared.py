"""What both afterimage families share: the type table, the settings, the compendium append, the spawn schedule, the
owner tags and taking an earlier afterimage away.

An afterimage is a set of posed copies of a character, frozen at its spawn frames and joined into one object that a
geometry-node modifier fades over each copy's age. Two families exist, one module each: `afterimage_ol` (an inverted
hull drawn through the outline modifier, one shared material) and `afterimage_new` (a rim-lit copy whose colour and
alpha come from a DataAsset's curves baked into a table object). `afterimage` runs them and holds the operators.

The types and their per-model tables are `data/afterimage_types.json`; what a family needs per master (groups,
materials, schedule defaults, the material-instance presets) is the `afterimage` field of the master's row in
`data/master_map.json`. Nothing here saves the file.
"""

import functools
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import bpy

from ..core import package

DATA = Path(__file__).resolve().parents[1] / "data"
TYPES_FILE = DATA / "afterimage_types.json"

# On every object, collection and material an afterimage makes: the armature it was made for and the type id.
OWNER = "ww_afterimage_owner"
TYPE = "ww_afterimage_type"
CATEGORY = "effect"
OUTLINES = "GN_Outlines"
SOCKET_INPUT = ("SOCKET", "INPUT")


class AfterimageError(Exception):
    """A precondition the placement cannot go on without; the message says what to change."""


# ---------------------------------------------------------------------- data

@functools.lru_cache(maxsize=1)
def _types_at(path, stamp):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle).get("types") or {}


def types():
    """{type id: entry} from `data/afterimage_types.json`, in file order."""
    try:
        stamp = TYPES_FILE.stat().st_mtime
    except OSError:
        return {}
    return _types_at(str(TYPES_FILE), stamp)


def type_entry(type_id):
    """The type's entry merged with its master row's `afterimage` field (the row's keys under `row`)."""
    from . import effect_sources
    entry = types().get(type_id)
    if entry is None:
        raise AfterimageError("unknown afterimage type %r (known: %s)" % (type_id, ", ".join(types())))
    row = ((effect_sources.master_map().get("masters") or {}).get(entry["master"]) or {}).get("afterimage")
    if not row:
        raise AfterimageError("the master row %s in master_map.json has no afterimage field" % entry["master"])
    return dict(entry, row=row, id=type_id)


def default_preset(entry):
    """The preset a type starts on: its own `default_preset`, else its master row's."""
    return entry.get("default_preset") or entry["row"].get("default_preset")


def branch_gaps(switches, row):
    """The static switches of a material instance that the family's ghost material does not have yet: each switch the
    row's `covered_switches` names with another value (or not "either"), or does not name at all, and each of the
    row's `refused_combinations` whose switches are all on. [] = the material can draw it."""
    covered = row.get("covered_switches")
    if covered is None:
        return []
    switches = switches or {}
    gaps = ["%s %s" % (name, "on" if value else "off") for name, value in sorted(switches.items())
            if covered.get(name, not value) not in (bool(value), "either")]
    for names in row.get("refused_combinations") or []:
        if all(switches.get(name) for name in names):
            gaps.append(" with ".join("%s on" % name for name in names))
    return gaps


def family(entry):
    """A type entry's family: its own `family`, else its master row's."""
    return entry.get("family") or entry["row"]["family"]


def presets(type_id):
    """The type's presets: its own (DataAssets to choose from) when it lists them, else its master row's
    material-instance presets {name: {node: {input: [value, label]}}}."""
    try:
        entry = type_entry(type_id)
    except AfterimageError:
        return {}
    return entry.get("presets") or entry["row"].get("presets") or {}


# ---------------------------------------------------------------------- settings

@dataclass
class Settings:
    """One placement. A value left at None takes the type's default."""

    type_id: str
    preset: str = None                  # a key of the type's presets
    character: str = None               # the ghost object's name prefix
    armature_name: str = None           # None: found from the scene
    ghost_name: str = None              # None: character + the family's suffix
    # The schedule; the first that is set wins: spawn_frames, spawn_preset (+ start_frame = the frame the move starts),
    # start + end (+ every_n_frames), last_spawn_frame (+ copy_count, copy_spacing_s).
    spawn_frames: list = None
    spawn_preset: str = None            # a move of `afterimage_moves` (read from content_root), e.g. "AM_Skill01"
    start_frame: int = None
    end_frame: int = None
    every_n_frames: int = None
    last_spawn_frame: int = None
    copy_count: int = None
    copy_spacing_s: float = None
    lifetime_s: float = None            # how many seconds the curve table covers; None: the DataAsset's StartTime
    data_asset: str = None
    include_weapon: bool = True
    weapon_objects: list = None         # None: found by name; []: no weapon
    weapon_hints: tuple = None
    hair_asset: str = None
    body_asset: str = None
    extra_toon_objects: list = field(default_factory=list)
    toon_collection: str = None
    anchor_tolerance_m: float = None
    exclude_objects: list = field(default_factory=list)
    maintex_by_slot: dict = field(default_factory=dict)  # slot material name -> texture path, over the slot's own
    use_vertex_fog: bool = False
    separate_copies: bool = None        # one object per copy; None: the look decides (rim ghost family)
    # The table modifier's age thresholds (seconds of curve time): copies younger than texture_min_age_s get no MainTex
    # term; below fade_in_end_s the alpha curve's fade-in is held at 1 and no copy younger than one frame is drawn.
    # None: the type's default (the fade-in end derived from the DataAsset table); 0: off.
    texture_min_age_s: float = None
    fade_in_end_s: float = None
    # The live body in front of the ghost: the table modifier pushes ghost vertices whose camera ray hits the
    # character behind it, by live_push_margin_m. None: the type's default (on for the Sandevistan); False: off.
    live_in_front: bool = None
    live_push_margin_m: float = None
    # The hull type's per-vertex toon-depth cull of the ghost material: cut a jagged outline along triangle edges,
    # so the live-body push replaces it. None: the type's default (off for the Carlotta hull); True: the first install's.
    use_toon_depth_cull: bool = None
    compendium: str = None             # the effect compendium .blend the groups come from
    content_root: str = None            # the export's `Client/Content/Aki` folder


def configure(settings):
    """The effective configuration: every setting, a None one replaced by the type's default."""
    entry = type_entry(settings.type_id)
    schedule = entry["row"].get("schedule") or {}

    def pick(value, default):
        return default if value is None else value

    return {
        "TYPE": entry,
        "CHARACTER": pick(settings.character, entry.get("character")),
        "GHOST_NAME": settings.ghost_name,
        "ARMATURE_NAME": settings.armature_name,
        "SPAWN_FRAMES": settings.spawn_frames,
        "SPAWN_PRESET": settings.spawn_preset,
        "SPAWN_START_FRAME": settings.start_frame,
        "SPAWN_END_FRAME": settings.end_frame,
        "SPAWN_EVERY_N_FRAMES": settings.every_n_frames,
        "LAST_SPAWN_FRAME": settings.last_spawn_frame,
        "LIFETIME_S": settings.lifetime_s,
        "DA_NAME": settings.data_asset,
        "WEAPON_OBJECTS": settings.weapon_objects,
        "TOON_COLLECTION": settings.toon_collection,
        "COMPENDIUM": str(settings.compendium) if settings.compendium else "",
        "TEXTURE_ROOT": str(settings.content_root) if settings.content_root else "",
        "COPY_COUNT": pick(settings.copy_count, schedule.get("copy_count")),
        "COPY_SPACING_S": pick(settings.copy_spacing_s, schedule.get("copy_spacing_s")),
        "MI_PRESET": pick(settings.preset, default_preset(entry)),
        "WEAPON_HINTS": tuple(pick(settings.weapon_hints, entry.get("weapon_hints") or ())),
        "HAIR_ASSET": pick(settings.hair_asset, entry.get("hair_asset")),
        "BODY_ASSET": pick(settings.body_asset, entry.get("body_asset")),
        "EXTRA_TOON_OBJECTS": list(settings.extra_toon_objects or []),
        "ANCHOR_TOL_M": pick(settings.anchor_tolerance_m, entry.get("anchor_tolerance_m", 0.02)),
        "INCLUDE_WEAPON": bool(settings.include_weapon),
        "EXCLUDE_OBJECTS": list(settings.exclude_objects or []),
        "MAINTEX_BY_SLOT": dict(settings.maintex_by_slot or {}),
        "USE_VERTEX_FOG": bool(settings.use_vertex_fog),
        "SEPARATE_COPIES": settings.separate_copies,
        "TEXTURE_MIN_AGE_S": pick(settings.texture_min_age_s, entry["row"].get("texture_min_age_s", 0.0)),
        "FADE_IN_END_S": settings.fade_in_end_s,
        "FADE_DERIVE": bool(entry["row"].get("fade_in_derive", False)),
        "LIVE_IN_FRONT": bool(pick(settings.live_in_front,
                                   entry["row"].get("live_in_front", entry["row"].get("family") == "GhostOL"))),
        "LIVE_PUSH_MARGIN_M": float(pick(settings.live_push_margin_m, entry["row"].get("live_push_margin_m", 2.0))),
        "USE_TOON_DEPTH_CULL": bool(pick(settings.use_toon_depth_cull,
                                         entry["row"].get("toon_cull", entry["row"].get("family") != "GhostOL"))),
    }


def ghost_name(cfg):
    return cfg["GHOST_NAME"] or ((cfg["CHARACTER"] or "Ghost") + cfg["TYPE"]["row"]["object_suffix"])


# ---------------------------------------------------------------------- the compendium

def ensure_items(cfg, items, materials, report):
    """The family's groups and materials, appended from the compendium when the file lacks them.

    A name already in the file is used as it is, so a file the reference placer worked on keeps its own copies. The
    append brings dependencies along; one that already exists here arrives as NAME.001 and is folded onto the
    existing one."""
    row = cfg["TYPE"]["row"]
    if row.get("needs_outlines") and OUTLINES not in bpy.data.node_groups:
        raise AfterimageError("%s is not in this file: import the character with Run Setup first (the shader .blend "
                              "brings it)" % OUTLINES)
    missing = [n for n in items if (bpy.data.materials if n in materials else bpy.data.node_groups).get(n) is None]
    if not missing:
        report.note("afterimage: groups and materials all present, nothing appended")
        return
    if not cfg["COMPENDIUM"] or not os.path.isfile(cfg["COMPENDIUM"]):
        raise AfterimageError("%s are not in this file and the effect compendium was not found (%s): choose it under "
                              "Paths" % (", ".join(missing), cfg["COMPENDIUM"] or "not set"))
    before_g, before_m = set(g.name for g in bpy.data.node_groups), set(m.name for m in bpy.data.materials)
    with bpy.data.libraries.load(cfg["COMPENDIUM"], link=False) as (src, dst):
        for n in missing:
            if n in materials:
                if n not in src.materials:
                    raise AfterimageError("%s is not in the compendium: %s" % (n, package.OLDER_COMPENDIUM))
                dst.materials.append(n)
            else:
                if n not in src.node_groups:
                    raise AfterimageError("%s is not in the compendium: %s" % (n, package.OLDER_COMPENDIUM))
                dst.node_groups.append(n)
    fixed = []
    for coll, before in ((bpy.data.node_groups, before_g), (bpy.data.materials, before_m)):
        for it in list(coll):
            if it.name in before:
                continue
            mt = re.match(r"^(.*)\.\d{3}$", it.name)
            if mt and mt.group(1) in before and mt.group(1) not in missing:
                it.user_remap(coll[mt.group(1)])
                coll.remove(it)
                fixed.append(mt.group(1))
    report.note("afterimage: appended from the compendium: %s%s" % (
        ", ".join(missing), ("; duplicates of existing dependencies folded: " + ", ".join(sorted(set(fixed))))
        if fixed else ""))
    for n in missing:
        if (bpy.data.materials if n in materials else bpy.data.node_groups).get(n) is None:
            raise AfterimageError("the append did not bring " + n)


# ---------------------------------------------------------------------- the schedule

def type_moves(cfg):
    """{move name: move} of the type's montage folders in the export (`afterimage_moves.scan`)."""
    from . import afterimage_moves
    root = cfg["TEXTURE_ROOT"]
    if not root or not os.path.isdir(root):
        raise AfterimageError("the export's Client/Content/Aki folder was not found (%s): the moves are read from it"
                              % (root or "not set"))
    return afterimage_moves.scan(root, cfg["TYPE"].get("montage_dirs") or [])


def type_data_asset(cfg):
    """The DataAsset a move must spawn to be placed with this type."""
    entry = cfg["TYPE"]
    if family(entry) == "AbsorbedClone":
        return None                     # the clones come from the move's effect notifies
    if family(entry) == "GhostAbsorbed":
        from . import afterimage_absorbed
        return afterimage_absorbed.da_name(cfg)
    if entry["row"]["family"] not in ("GhostNew", "GhostHolo"):
        return entry.get("notify_data_asset")
    if cfg["DA_NAME"]:
        return cfg["DA_NAME"]
    if entry.get("data_assets") and cfg.get("MI_PRESET") in (entry.get("presets") or {}):
        return cfg["MI_PRESET"]         # a type choosing among its DataAssets: the chosen one
    return entry.get("notify_data_asset")


def preset_frames(scene, cfg):
    """The spawn frames of the move `cfg["SPAWN_PRESET"]`, its frame 0 at the start frame (None: the scene's start)."""
    from . import afterimage_moves
    name = cfg["SPAWN_PRESET"]
    moves = type_moves(cfg)
    move = moves.get(name)
    if move is None:
        raise AfterimageError("the move %s has no afterimage notify in the export (looked in %s)"
                              % (name, ", ".join(cfg["TYPE"].get("montage_dirs") or [])))
    want = type_data_asset(cfg)
    if afterimage_moves.data_assets(move) != [want]:
        raise AfterimageError("the move %s spawns %s, not this type's %s" % (
            name, ", ".join(afterimage_moves.data_assets(move)), want))
    anchor = cfg["SPAWN_START_FRAME"] if cfg["SPAWN_START_FRAME"] is not None else scene.frame_start
    return afterimage_moves.spawn_frames(anchor, move["notifies"], scene.render.fps / scene.render.fps_base)


def curve_time_scale(scene, cfg):
    """The Carlotta modifier's Curve Time Scale: 1.0, or with a move 1 / its GhostLifeTime (JSON probable: the game
    script's GhostLifeTime is the copy's life; it fits the game's Carlotta frames, 0.5826 x 0.2 ~ 0.1 s spacing). Curve time =
    age / GhostLifeTime and `GN_GhostOL` deletes a copy once its Opacity is 0 (curve time 1.0 on), so a copy lives
    GhostLifeTime seconds. The Sandevistan ignores GhostLifeTime (its 1.0 s DataAsset life matches the game)."""
    from . import afterimage_moves
    if not cfg.get("SPAWN_PRESET") or cfg["SPAWN_FRAMES"] is not None:
        return 1.0
    move = type_moves(cfg)[cfg["SPAWN_PRESET"]]
    life = afterimage_moves.lifetime(move["notifies"], scene.render.fps / scene.render.fps_base)[0]
    if life <= 0.0:
        raise AfterimageError("the move %s has GhostLifeTime %g, not a lifetime" % (cfg["SPAWN_PRESET"], life))
    return 1.0 / life


def spawn_frames(scene, cfg):
    """The spawn frames in spawn order: the explicit list; else the move's; else start to end every N frames; else
    the last spawn frame with the copy count and spacing."""
    fps = scene.render.fps / scene.render.fps_base
    if cfg["SPAWN_FRAMES"] is not None:
        return [int(f) for f in cfg["SPAWN_FRAMES"]]
    if cfg.get("SPAWN_PRESET"):
        return preset_frames(scene, cfg)
    if cfg["SPAWN_START_FRAME"] is not None and cfg["SPAWN_END_FRAME"] is not None:
        n = cfg["SPAWN_EVERY_N_FRAMES"]
        if n is None:
            iv = cfg["TYPE"]["row"]["schedule"].get("spawn_interval_s")
            if iv is None:
                raise AfterimageError("set Every N Frames: this afterimage type has no spawn interval of its own")
            n = max(1, int(round(iv * fps)))
        if int(n) < 1:
            raise AfterimageError("Every N Frames must be 1 or more")
        if int(cfg["SPAWN_END_FRAME"]) < int(cfg["SPAWN_START_FRAME"]):
            raise AfterimageError("the End frame is before the Start frame")
        return list(range(int(cfg["SPAWN_START_FRAME"]), int(cfg["SPAWN_END_FRAME"]) + 1, int(n)))
    if cfg["LAST_SPAWN_FRAME"] is not None:
        if cfg["COPY_COUNT"] is None or cfg["COPY_SPACING_S"] is None:
            raise AfterimageError("this afterimage type needs a Start frame as well as the End frame")
        return [int(round(cfg["LAST_SPAWN_FRAME"] - (cfg["COPY_COUNT"] - 1 - i) * cfg["COPY_SPACING_S"] * fps))
                for i in range(cfg["COPY_COUNT"])]
    raise AfterimageError("set the Start and End frames")


RANGE, LAST = "RANGE", "LAST"
CUSTOM = "CUSTOM"


def panel_schedule(type_id, scene, start, end, every_n, mode=RANGE, move=CUSTOM):
    """The panel's schedule as settings: {settings field: value}.

    A move (anything but `CUSTOM`): its notifies' schedule, Start = the frame the move starts; End, Every N and the
    Schedule menu are not used.

    Frame Range (`RANGE`): a copy every N frames from Start to End, any frames, 0 and negative included; N 0 takes the
    type's spawn interval, or, for a type that spawns a fixed number of copies, its copy spacing. Copies Ending At
    (`LAST`): End is the last spawn frame, with the type's copy count and spacing (the reference placer's own
    schedule)."""
    entry = type_entry(type_id)
    schedule = entry["row"].get("schedule") or {}
    fps = scene.render.fps / scene.render.fps_base
    if move and move != CUSTOM:
        return {"spawn_preset": move, "start_frame": start}
    if mode == LAST:
        if schedule.get("copy_count") is None:
            raise AfterimageError("this afterimage type has no copy count of its own: use Frame Range")
        return {"last_spawn_frame": end}
    if end < start:
        raise AfterimageError("the End frame is before the Start frame")
    n = every_n if every_n > 0 else None
    if n is None and schedule.get("spawn_interval_s") is None and schedule.get("copy_spacing_s") is not None:
        n = max(1, int(round(schedule["copy_spacing_s"] * fps)))
    return {"start_frame": start, "end_frame": end, "every_n_frames": n}


# ---------------------------------------------------------------------- shared helpers

def mod_set_name(md, name, value):
    """Set a modifier input by its interface name; returns the identifier the name has in this file."""
    for it in md.node_group.interface.items_tree:
        if it.item_type == "SOCKET" and it.in_out == "INPUT" and it.name == name:
            getattr(md.properties.inputs, it.identifier).value = value
            return it.identifier
    raise AfterimageError("%s has no input %r" % (md.node_group.name, name))


def join(scene, meshes, temp_name):
    """One object holding `meshes` in order, joined the way Blender's Join does (every attribute and UV map kept).

    Blender has no data path that joins meshes and keeps their attributes as Join does, so its operator is used, on
    temporary objects in a temporary collection. Returns the joined object, unlinked from every collection."""
    tmp_col = bpy.data.collections.new("__%s_tmp__" % temp_name)
    scene.collection.children.link(tmp_col)
    tmp_objs = []
    for k, me in enumerate(meshes):
        o = bpy.data.objects.new("__%s_snap_%d" % (temp_name, k), me)
        tmp_col.objects.link(o)
        tmp_objs.append(o)
    tmp_names = [o.name for o in tmp_objs]
    for o in tmp_objs:
        o.select_set(False)
    bpy.context.view_layer.objects.active = tmp_objs[0]
    with bpy.context.temp_override(active_object=tmp_objs[0], selected_editable_objects=tmp_objs,
                                   selected_objects=tmp_objs, object=tmp_objs[0]):
        bpy.ops.object.join()
    ghost = tmp_objs[0]
    return ghost, tmp_names, tmp_col


def finish_join(ghost, tmp_names, tmp_col, meshes):
    """The temporary objects, the meshes the join emptied and the temporary collection, removed."""
    for nme in tmp_names[1:]:
        o = bpy.data.objects.get(nme)
        if o is not None:
            bpy.data.objects.remove(o)
    for me in meshes:
        if me is not ghost.data and me.name in bpy.data.meshes and me.users == 0:
            bpy.data.meshes.remove(me)
    tmp_col.objects.unlink(ghost)
    bpy.data.collections.remove(tmp_col)


def tag(block, armature, type_id):
    """Mark a datablock as this armature's afterimage of this type, for Remove Afterimage and Remove Character."""
    block[OWNER] = armature.name
    block[TYPE] = type_id


def owned_by(block, armature, type_id=None):
    return block.get(OWNER) == armature.name and (type_id is None or block.get(TYPE) == type_id)


def remove_tagged(armature, type_id=None):
    """Every object, collection and material tagged as `armature`'s afterimage (of `type_id`, or of any type), and the
    meshes only those objects used. Returns the number of datablocks removed."""
    removed = 0
    for ob in [o for o in bpy.data.objects if owned_by(o, armature, type_id)]:
        me = ob.data if ob.type == "MESH" else None
        bpy.data.objects.remove(ob)
        removed += 1
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)
            removed += 1
    for action in [a for a in bpy.data.actions if owned_by(a, armature, type_id)]:
        bpy.data.actions.remove(action)         # a clone armature's own action
        removed += 1
    for col in [c for c in bpy.data.collections if owned_by(c, armature, type_id)]:
        bpy.data.collections.remove(col)
        removed += 1
    for mat in [m for m in bpy.data.materials if owned_by(m, armature, type_id)]:
        if mat.users == 0:
            bpy.data.materials.remove(mat)
            removed += 1
    return removed


def tagged_objects(armature):
    """The objects tagged as `armature`'s afterimages, of any type."""
    return [o for o in bpy.data.objects if owned_by(o, armature)]
