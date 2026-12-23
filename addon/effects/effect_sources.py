"""What a character's effects are made of, read from the export: package paths, the master map, material
instances and their masters, mesh slots, effect DataAssets, and the cue and attachment inputs of a run."""

import functools
import re
from pathlib import Path
from types import SimpleNamespace


from . import effect_fog, effect_light
from ..shading import heart, routing
from ..core import export_layout, json_read, naming, paths
from . import ue_space


# The extractor writes one pair per blueprint: `<BP>.ww_attachments.json` / `<BP>.ww_cues.json` beside the blueprint,
# listed in `Client/Content/Aki/WW_Blueprints.json` (`core/export_layout.py`). The older layout's files in the export's
# top folder are not read.
MAP_FILE = Path(__file__).resolve().parents[1] / "data" / "master_map.json"
CATEGORY = "effect"
BODY_COMPONENTS = ("Mesh", "CharacterMesh0")
WEAPON_PREFIX = "WeaponCase"
EFFECT_FOLDER = "/Effect/"
PACKAGE_ROOT = "Client/Content/Aki/"
GAME_ROOT = "/Game/Aki/"
OBJECT_PATH = re.compile(r"'([^']+)'")

GROUP_TYPE = "EffectModelGroup_C"
SKELETAL = "EffectModelSkeletalMesh_C"
STATIC = "EffectModelStaticMesh_C"
NIAGARA = "EffectModelNiagara_C"
DECAL = "EffectModelDecal_C"            # built by decal.py
MESH_RENDERER = "NiagaraMeshRendererProperties"
OTHER_RENDERERS = {"NiagaraSpriteRendererProperties": "sprite",
                   "NiagaraRibbonRendererProperties": "ribbon"}
TRANSFORM_KEYS = ("Location", "Rotation", "Scale")
CURVE = "curve"

# The slot prefix of a model's own shaded sections (`OL_`, `HET_`, `FS_` ride on them).
MAIN_SLOT = "MI_"
OUTLINE_SUFFIX = "_OL"
DECODED, PROVISIONAL, ADDON = "decoded", "provisional", "addon"
FILLED = (DECODED, PROVISIONAL)
# A master skipped on purpose: a utility pass (stencil or space write, face-shadow mesh) that draws nothing visible on
# its own. Its slots are made invisible, a sprite / ribbon on it is not placed, and the report says "skipped", not
# "not built".
SKIP = "skip"


def skipped(info):
    """The reason an MI is skipped on purpose, or None."""
    if getattr(info, "status", None) == SKIP:
        return "master %s skipped on purpose (a utility pass that draws nothing visible)" % info.master
    return None


def filled(status):
    """A row the placer fills: one of the FILLED statuses; a fully built row may name its permutations
    after the status word, in brackets, as the master map writes them."""
    return status in FILLED or str(status or "").startswith(DECODED + " ")
MATERIAL_TYPE = "Material"
BLEND_ADDITIVE, BLEND_OPAQUE = "BLEND_Additive", "BLEND_Opaque"
BLUEPRINT_PROPERTY = "ww_blueprint"     # on the imported armature, once the placer has run
# On the imported armature: the cues file the State list reads, the root it resolves from,
# and the collection its buffs' effects go in.
CUES_FILE_PROPERTY, PLACER_ROOT_PROPERTY, CUE_HOME_PROPERTY = "ww_cues_file", "ww_placer_root", "ww_cue_home"
REPLACE_FILE_PROPERTY = "ww_replace_file"   # on the armature of a skin that swaps effects: its swap file


def cues_file(armature):
    """The cues file the import recorded on the armature, as a Path, or None. A scene saved with the old layout
    stored the root `cues_<BP>.json`; when that is gone, the same blueprint's file in the new place
    (`export_layout.relocate_cues`). The stored path is not rewritten (this runs in draw callbacks too)."""
    stored = armature.get(CUES_FILE_PROPERTY) if armature is not None else None
    if not stored:
        return None
    from ..core import prefs
    root = placer_root(armature)
    found = export_layout.relocate_cues(root, stored)
    if found is None:
        moved = prefs.relocated(stored)
        found = moved if moved is not None and moved.is_file() else None
    return found


def placer_root(armature):
    """The folder holding `Client` that the import read the character's effects from, as a Path; the export folder
    chosen in the Preferences when the stored one is gone; None when neither is there."""
    from ..core import prefs
    stored = paths.to_path(armature.get(PLACER_ROOT_PROPERTY)) if armature is not None else None
    if stored is not None and stored.is_dir():
        return stored
    return prefs.current_export_root() or stored


# ---------------------------------------------------------------------- export files

def root_of(ctx):
    """The folder holding `Client`: the export root, or a test's `placer_root`."""
    return getattr(ctx, "placer_root", None) or ctx.export_root


def norm(ref):
    """`Class'path.N'`, `/Game/Aki/x.x`, `Client/Content/Aki/x.N` -> `Client/Content/Aki/x`."""
    text = ref.get("ObjectPath") or ref.get("AssetPathName") if isinstance(ref, dict) else ref
    if not text:
        return None
    text = OBJECT_PATH.findall(text)[-1] if "'" in text else text
    text = re.sub(r"\.[^./]+$", "", text)
    if text.startswith(GAME_ROOT):
        text = PACKAGE_ROOT + text[len(GAME_ROOT):]
    return text


def leaf(package):
    return package.rsplit("/", 1)[-1] if package else ""


def package_file(root, package, extension):
    return Path(root) / (package + extension) if root and package else None


def load_package(root, package):
    """A package's JSON as a list of exports, or None when it is not on disk."""
    path = package_file(root, package, ".json")
    data = json_read.load(path) if path is not None and path.is_file() else None
    if data is None:
        return None
    return data if isinstance(data, list) else [data]


@functools.lru_cache(maxsize=1)
def _map_at(path):
    data = json_read.load(path) or {}
    if not isinstance(data.get("masters"), dict):
        return data
    return {**data, "masters": routing.resolve_rows(data["masters"])}     # a copy: the loaded JSON stays as read


def master_map():
    """`data/master_map.json`: {defaults, masters}."""
    return _map_at(str(MAP_FILE))


def renames():
    """{game parameter: group input} for the parameters `NG_ES_Master` names differently (the map's defaults)."""
    return (master_map().get("defaults") or {}).get("renames") or {}


def default_values():
    """{group input: value} every effect copy gets after its reset. The scene light is not one of them: it is the
    scene's (`scene_colors`, linked at the reset), never a per-copy value."""
    return (master_map().get("defaults") or {}).get("values") or {}


def group_names():
    defaults = master_map().get("defaults") or {}
    return (defaults.get("group"),) + tuple(defaults.get("group_aliases") or ())


# ---------------------------------------------------------------------- materials

def master_of(path, chain):
    """(master name, its export) at the top of a chain whose last JSON is a `Material`."""
    top = chain[-1] if chain else path
    data = json_read.load(top)
    entry = next((e for e in data or [] if isinstance(e, dict)
                  and e.get("Type") == MATERIAL_TYPE), None) if isinstance(data, list) else None
    return (naming.strip_suffix(Path(top).stem), entry) if entry is not None else (None, None)


def material_info(root, package, report=None):
    """One material instance: its merged JSON, master and map row."""
    name = naming.strip_suffix(leaf(package))
    info = SimpleNamespace(name=name, package=package, json=None, master=None, status=None,
                           template=None, blend=None)
    path = package_file(root, package, ".json")
    if path is None or not path.is_file():
        info.status = "no JSON"
        return info
    parsed, chain, _ok = json_read.read_chain(path, root, report)
    master, entry = master_of(path, chain)
    material_json = json_read.MaterialJson(name)
    material_json.path, material_json.parents, material_json.raw = path, chain, parsed.get("raw")
    for section in json_read.SECTIONS:
        setattr(material_json, section, parsed.get(section, {}))
    material_json.resolved = {}
    for key, written in material_json.textures.items():
        if not json_read.is_ignored(written):
            found = json_read.resolve_texture(written, root)
            if found is not None:
                material_json.resolved[key] = found
    info.json = material_json
    if master is None:
        info.status = "chain incomplete"
        return info
    info.master = master
    # `Additive` from the BlendMode the chain overrides, else the master's own; UE
    # leaves a default unwritten, and a master's default is Opaque.
    info.blend = (material_json.overrides.get("BlendMode")
                  or (entry.get("Properties") or {}).get("BlendMode") or BLEND_OPAQUE)
    row = (master_map().get("masters") or {}).get(master)
    if row is None:
        info.status = "unmapped"
    elif row.get("status") == SKIP:
        info.status = SKIP
    elif filled(row.get("status")) and not row.get("template"):
        info.status = "%s (no template yet)" % row["status"]
    else:
        info.status, info.template = row.get("status"), row.get("template")
    from .masters import cloud_card
    cloud_card.route(info, chain[-1] if chain else path, report)    # M_CloudCard: the prop's graphs only
    return info


def mesh_slots(root, mesh_package):
    """[(slot name, material instance package)] from the mesh JSON's top-level slots."""
    for entry in load_package(root, mesh_package) or []:
        if not isinstance(entry, dict):
            continue
        slots = json_read.material_slots(entry)
        if slots:
            found = []
            for slot in slots:
                reference = next((slot.get(k) for k in json_read.MATERIAL_KEYS if slot.get(k)),
                                 None)
                found.append((slot.get(json_read.SLOT_NAME), norm(reference)))
            return found
    return []


def overridden(root, mesh_package, slots, blueprint):
    """The mesh's slots with the placing blueprint component's material overrides in place (`bp_overrides`)."""
    from ..importer import bp_overrides
    path = package_file(root, mesh_package, ".uemodel")
    if path is None or not slots:
        return slots
    found, _missing = bp_overrides.by_index(path, root, blueprint)
    return [(name, found.get(i, mi)) for i, (name, mi) in enumerate(slots)]


def already_imported(ctx, slots):
    """True when every main section of the mesh is worn by what the addon imported (Lupa's
    `Tail1`: `MI_Tail`, inside `R2T1LupaMd10011.uemodel`)."""
    mains = [mi for slot, mi in slots if mi and (slot or "").startswith(MAIN_SLOT)]
    if not mains:
        mains = [mi for _slot, mi in slots if mi and not leaf(mi).endswith(OUTLINE_SUFFIX)]
    worn = {naming.strip_suffix(name) for name in ctx.json}
    return bool(mains) and all(naming.strip_suffix(leaf(mi)) in worn for mi in mains)


# ---------------------------------------------------------------------- cue groups

def transform_of(properties, key):
    """A DataAsset's `Location` / `Rotation` / `Scale`: a vector, CURVE when animated, None."""
    if key not in properties:
        return None
    value = properties[key]
    found = ue_space.vector3(value)
    return found if found is not None else CURVE


def niagara(root, package):
    """The renderers of a Niagara system: its mesh renderers [{mesh, materials, facing,
    export, sort, pivot, bindings}] and its sprites and ribbons (`sprites.renderers`, with a `kind`).
    `export` is the renderer's index in the system JSON, which the transforms file keys on
    (renderer names repeat inside one system)."""
    from . import niagara_values
    renderers = []
    for index, export in enumerate(load_package(root, package) or []):
        if not isinstance(export, dict):
            continue
        kind, properties = export.get("Type"), export.get("Properties") or {}
        if kind == MESH_RENDERER:
            overrides = None
            if properties.get("bOverrideMaterials"):
                overrides = [norm(item.get("ExplicitMat") or item)
                             for item in properties.get("OverrideMaterials") or []
                             if isinstance(item, dict)]
            facing = str(properties.get("FacingMode") or "Default").split("::")[-1]
            renderers.append({"mesh": norm(properties.get("ParticleMesh")),
                              "materials": overrides, "facing": facing, "export": index,
                              "sort": properties.get("SortOrderHint", 0),
                              "pivot": ue_space.vector3(properties.get("PivotOffset")),
                              "pivot_space": str(properties.get("PivotOffsetSpace") or "Mesh").split("::")[-1],
                              "bindings": niagara_values.material_bindings(properties)})
        elif kind in OTHER_RENDERERS:
            from . import sprites
            renderers.extend(sprites.renderers([(index, sprites.KINDS[kind], properties)]))
    return renderers


def asset(root, reference):
    """One DataAsset -> {name, kind, location, rotation, scale, items, particles, system, notes,
    decals}, plus `fog` for a post-process DataAsset. An item is a mesh renderer of `niagara`;
    a mesh DataAsset's has no renderer (export None); `particles` are the system's sprites and ribbons."""
    package = norm(reference)
    data = load_package(root, package)
    entry = {"name": leaf(package), "kind": None, "items": [], "particles": [], "system": None,
             "notes": [], "decals": []}
    if not data:
        entry["notes"].append("%s is not in the export" % leaf(package))
        return entry
    export = data[0]
    properties = export.get("Properties") or {}
    entry["kind"] = export.get("Type")
    for key in TRANSFORM_KEYS:
        entry[key.lower()] = transform_of(properties, key)
        if entry[key.lower()] == CURVE:
            entry["notes"].append("%s: animated (curve) %s, not read" % (entry["name"],
                                                                          key.lower()))
    if entry["kind"] == SKELETAL and properties.get("SkeletalMeshRef"):
        item = mesh_item(norm(properties["SkeletalMeshRef"]))
        # The mesh's own clip (Lupa's wolf head: `Burst01_Langtou01_Montage`).
        item["animation"] = norm(properties.get("AnimationRef")) if properties.get("AnimationRef") \
            else None
        entry["items"].append(item)
    elif entry["kind"] == STATIC and (properties.get("StaticMeshRef") or properties.get("MeshRef")):
        entry["items"].append(mesh_item(norm(properties.get("StaticMeshRef")
                                             or properties["MeshRef"])))
    elif entry["kind"] == NIAGARA and properties.get("NiagaraRef"):
        entry["system"] = norm(properties["NiagaraRef"])
        from . import user_params
        # The DataAsset's FloatParameters, set as the system's User.* each tick in game.
        entry["user"], entry["user_other"] = user_params.read(properties)
        renderers = niagara(root, entry["system"])
        entry["items"].extend(r for r in renderers if r["mesh"])
        entry["particles"] = [r for r in renderers if r.get("kind")]
    elif entry["kind"] == effect_fog.POSTPROCESS:
        # A post-process DataAsset: its effect fog fills the scene's `Effect Fog`; the rest is not built.
        entry["fog"] = effect_fog.read(properties, package)
        if entry["fog"] is None:
            entry["notes"].append("%s: post-process DataAsset without an effect fog, not built" % entry["name"])
    elif entry["kind"] == effect_light.KIND:
        # A point light: built by `effect_light` for the clips whose effects it lights.
        entry["light"] = effect_light.read(properties, package)
    elif entry["kind"] == DECAL:
        # A decal: its box is the DataAsset's transform, its plane built by decal.py.
        from .masters import decal
        found = decal.read(properties, package)
        entry["decals"].append(found)
        for key in TRANSFORM_KEYS:
            entry[key.lower()] = None
        entry["notes"] = [n for n in entry["notes"] if " animated (curve) " not in n]
    entry["life"] = own_lifetime(properties)
    return entry


def own_lifetime(properties):
    """A DataAsset's own lifetime, StartTime + LoopTime + EndTime (`EffectLifeTime.SetTime`), or None: it loops
    (StartTime < 0 or LoopTime > 0), or has no StartTime."""
    start, loop, end = (properties.get(k) for k in ("StartTime", "LoopTime", "EndTime"))
    if not isinstance(start, (int, float)):
        return None
    loop = float(loop) if isinstance(loop, (int, float)) else 0.0
    end = float(end) if isinstance(end, (int, float)) else 0.0
    if start < 0 or loop > 0:
        return None
    total = float(start) + loop + end
    return total if total > 0 else None


def mesh_item(mesh):
    return {"mesh": mesh, "materials": None, "facing": None, "export": None, "sort": 0}


def resolve_group(root, reference):
    """An EffectGroup (or a DataAsset a cue names directly) -> [DataAsset entries], or None.
    Each entry carries the group's own `Location` / `Rotation` / `Scale` (`group`), the
    transform between the cue's and the DataAsset's."""
    package = norm(reference)
    data = load_package(root, package)
    if not data:
        return None
    if data[0].get("Type") != GROUP_TYPE:
        return [dict(asset(root, package), delay=0.0, source=package)]
    properties = data[0].get("Properties") or {}
    group, notes = {}, []
    for key in TRANSFORM_KEYS:
        value = transform_of(properties, key)
        if value == CURVE:
            notes.append("%s: animated (curve) group %s, not read" % (leaf(package), key.lower()))
            value = None
        group[key.lower()] = value
    entries = []
    for item in properties.get("EffectData") or []:
        found = OBJECT_PATH.findall(str(item.get("Key", "")))
        if found:
            # The group's `Value`: the DataAsset starts that many seconds after the group.
            delay = item.get("Value")
            entries.append(dict(asset(root, found[-1]), group=group, source=package,
                                delay=float(delay) if isinstance(delay, (int, float)) else 0.0))
    if entries and notes:
        entries[0]["notes"].extend(notes)
    return entries


# ---------------------------------------------------------------------- skin effect swaps

REPLACE_SUFFIX = ".ww_replace_effects.json"


def replace_file(model):
    """The swap file of a skin model (`<skin folder>/<skin folder name>.ww_replace_effects.json`, beside the skin's
    `Model` folder), or None when the model has none."""
    if not model:
        return None
    folder = Path(str(model)).parent.parent
    path = folder / (folder.name + REPLACE_SUFFIX)
    return path if path.is_file() else None


@functools.lru_cache(maxsize=8)
def _replace_rows(path, stamp):
    data = json_read.load(Path(path))
    rows = {}
    for row in (data or {}).get("rows") or [] if isinstance(data, dict) else []:
        old, new = norm((row or {}).get("old") or ""), norm((row or {}).get("new") or "")
        if old and new and old.lower() != new.lower():
            rows.setdefault(old.lower(), (str(row.get("row") or ""), old, new))
    return rows


def replace_map(source):
    """{old package (lower case): (row name, old package, new package)} a skin plays in place of the character's
    own effects. `source` is a model path or a swap file; empty when there is none. Read once, a swap is not
    followed on to a further swap."""
    path = Path(str(source)) if source and str(source).endswith(REPLACE_SUFFIX) else replace_file(source)
    if path is None or not path.is_file():
        return {}
    return _replace_rows(str(path), path.stat().st_mtime_ns)


def replace_source(ctx):
    """The model path or recorded swap file `ctx` swaps by, or None."""
    model = getattr(ctx, "model_path", None)
    if model:
        return replace_file(model)
    armature = getattr(ctx, "armature", None)
    recorded = armature.get(REPLACE_FILE_PROPERTY) if armature is not None else None
    return Path(str(recorded)) if recorded else None


def swap(ctx, root, package):
    """`package` as the skin plays it: the new package when a swap row names it and the export has it, else
    `package` itself (a missing new package is warned about once per package)."""
    package = package or ""
    row = replace_map(replace_source(ctx)).get(package.lower())
    if row is None:
        return package
    if load_package(root, row[2]) is None:
        warned = getattr(ctx, "swap_warned", None)
        if warned is None:
            warned = ctx.swap_warned = set()
        if row[2] not in warned:
            warned.add(row[2])
            ctx.report.warn(CATEGORY, "skin swap: %s is not in the export, so %s plays as the character's own"
                            % (leaf(row[2]), leaf(package)))
        return package
    return row[2]


def unapplied_swaps(ctx):
    """The swap rows no placer consumes yet (the battle-damage texture sets): [(row name, old, new)]."""
    return [r for r in replace_map(replace_source(ctx)).values()
            if "/Effect/EffectGroup/" not in r[1] and "/Effect/MaterialController/" not in r[1]]


# ---------------------------------------------------------------------- stage 5

def model_folder(ctx):
    """The imported model's folder as a package path, lower case, or None."""
    if ctx.export_root is None or ctx.model_path is None:
        return None
    try:
        relative = Path(ctx.model_path).parent.relative_to(ctx.export_root)
    except ValueError:
        return None
    return relative.as_posix().lower()


def body_folder(attachments):
    """The folder of an attachments file's `characterMesh`, lower case, or ''."""
    body = norm(((attachments or {}).get("characterMesh") or {}).get("mesh") or "")
    return body.rsplit("/", 1)[0].lower() if body else ""


def blueprint_of(data):
    return norm((data or {}).get("blueprint") or "") or ""


def per_character(ctx, root, folder):
    """(path, parsed) of the blueprint attachments file whose body is this model's, or (None, None): the index's
    `<BP>.ww_attachments.json` (its `body_folder` picks without reading the file; `export_layout.blueprints`).
    Several: the one whose blueprint sits in the model's character folder, then the blueprint
    `bp_overrides` picks for the model (Kernel Puppet: Joy's `BP_MO1JiBinMd00001`, not its
    `_McGo` copy beside it), then the newest, the others noted."""
    found = []
    for entry in export_layout.blueprints(root):
        if entry.attachments is None or (entry.body_folder and entry.body_folder != folder):
            continue
        data = json_read.load(entry.attachments)
        if isinstance(data, dict) and body_folder(data) == folder:
            found.append((entry.attachments, data))
    if len(found) > 1:
        character = folder.rsplit("/", 2)[0] if folder.count("/") >= 2 else ""
        own = [f for f in found if blueprint_of(f[1]).rsplit("/", 1)[0].lower() == character]
        found = own or found
    if len(found) > 1 and getattr(ctx, "model_path", None) is not None:
        from ..importer import bp_overrides
        picked = bp_overrides.choose(ctx.model_path, root)[0]
        chosen = [f for f in found if picked and blueprint_of(f[1]).lower() == picked.lower()]
        if chosen:
            ctx.report.note("effect: %d attachments files match this model; %s, of the blueprint that draws it, is "
                            "used" % (len(found), chosen[0][0].name))
            found = chosen
    if len(found) > 1:
        found.sort(key=lambda f: f[0].stat().st_mtime, reverse=True)
        ctx.report.note("effect: %d attachments files match this model; %s (the newest) is used, "
                        "not %s" % (len(found), found[0][0].name,
                                    ", ".join(f[0].name for f in found[1:])))
    return found[0] if found else (None, None)


def read_inputs(ctx):
    """(attachments, cues) for this character, each a parsed file or None, with notes.
    The blueprint's attachments file and the cues file that goes with it (`per_character`,
    `export_layout.cues_beside`). An export in the older layout gets a warning to export again."""
    root = root_of(ctx)
    if root is None:
        return None, None
    folder = model_folder(ctx)
    path, attachments = per_character(ctx, root, folder) if folder else (None, None)
    if attachments is not None:
        cues_path = export_layout.cues_beside(root, path)
        cues = json_read.load(cues_path) if cues_path is not None else None
        ctx.report.note("effect: %s%s" % (path.name, (", %s" % cues_path.name) if cues else
                                           ", no cues file for it"))
        ctx.cues_path = cues_path if cues is not None else None
        return attachments, cues
    if export_layout.old_layout(root):
        ctx.report.warn(CATEGORY, export_layout.OLD_LAYOUT_HINT)
    else:
        ctx.report.note("effect: no attachments file for this model in the export, so nothing is placed (run the "
                        "FModel fork's effect extractor on its blueprint)")
    return None, None


def place_sprites(ctx):
    """Whether sprites and ribbons are placed: always, for cues and notifies alike, unless a script's context
    turns them off."""
    return bool(getattr(ctx, "place_sprites", True))


def step_materials(ctx, root, entry):
    """The material instances a DataAsset entry would draw with: its meshes' slots or override
    materials, and its sprites' / ribbons' with the sprite option on."""
    found = []
    for item in entry["items"]:
        found.extend(item["materials"] or [mi for _s, mi in mesh_slots(root, item["mesh"])])
    if place_sprites(ctx):
        found.extend(item["material"] for item in entry.get("particles") or []
                     if item.get("material"))
    found.extend(d["mi"] for d in entry.get("decals") or ())
    return [mi for mi in found if mi]


def cue_entry(ctx, root, cue, remember):
    """One cue of the cues file, its group resolved (`entries`) or why not (`skip`); `remember` takes each
    material instance its meshes, sprites and decals draw with."""
    group = norm(cue.get("group") or "")
    swapped = swap(ctx, root, group) if group else group
    entry = dict(cue, group=swapped, entries=None, skip=None)
    if swapped != group:
        entry["swapped_from"] = group
        group = swapped
    if not group or EFFECT_FOLDER not in group:
        entry["skip"] = "not an effect asset (an icon, UI or empty group)"
    elif str(cue.get("component") or "").startswith(WEAPON_PREFIX):
        entry["skip"] = "component %s is the equipped weapon, which is not placed" % cue["component"]
    else:
        entry["entries"] = resolve_group(root, group)
        if entry["entries"] is None:
            entry["skip"] = "%s is not in the export" % leaf(group)
        else:
            for asset_entry in entry["entries"]:
                for mi in step_materials(ctx, root, asset_entry):
                    remember(mi)
            entry["clip_effects"] = clip_effects(ctx, root, entry, remember)
    return entry


NOTIFY_CARRIER = "ww_clip_armature"     # a clip effect's carrier: the skeletal mesh that plays the clip


def clip_effects(ctx, root, entry, remember):
    """The effect notifies of the clips a cue's skeletal meshes play (their `AnimationRef`),
    as cues of their own on that mesh's armature: Changli's mask plays `Yanzhao_Loop`, whose notify hangs
    `DA_Fx_Group_Yanzhao_Flame` on the mask's `Root` for the whole clip. Static: placed with the cue and shown with it
    (no visibility keys). A material-controller notify is noted, not applied."""
    from ..animation import notifies
    found = []
    seen = {}       # group -> notifies so far: a second notify hanging the same group gets its own collection
    for asset_entry in entry["entries"] or []:
        for item in asset_entry["items"]:
            if not item.get("animation"):
                continue
            data, _note = notifies.read(root, item["animation"])
            animation = notifies.animation_of(data, item["animation"]) if data else None
            for notify in (animation or {}).get("notifies") or []:
                if notify.get("kind") == notifies.MATERIAL_CONTROLLER:
                    entry.setdefault("clip_notes", []).append("%s's controller %s not applied" % (
                        leaf(item["animation"]), leaf(notify.get("materialController") or "")))
                if notify.get("kind") != notifies.EFFECT or notify.get("enabled") is False:
                    continue
                effect = notify.get("effect") or {}
                group = swap(ctx, root, norm(effect.get("group") or "") or "")
                sub = {"id": entry["id"], "group": group, "component": NOTIFY_CARRIER, "bone": effect.get("socket"),
                       "local": ue_space.ue_local(effect.get("location"), effect.get("rotation"), effect.get("scale")),
                       "entries": resolve_group(root, group) if group else None, "skip": None, "mesh": item["mesh"]}
                count = seen[group.lower()] = seen.get(group.lower(), 0) + 1
                if count > 1:
                    sub["part"] = "_%d" % count
                if sub["entries"] is None:
                    sub["skip"] = "%s is not in the export" % (leaf(group) or "no group")
                else:
                    for asset in sub["entries"]:
                        for mi in step_materials(ctx, root, asset):
                            remember(mi)
                found.append(sub)
    return found


def for_variant(ctx, root, attachments):
    """The attachments a variant pick draws (`importer.variants`): the variant blueprint's own attachments file when
    the export has one; else the default blueprint's, each attachment whose component the variant blueprint lists
    taking that component's mesh (its overrides follow from the variant blueprint), the others kept as the default
    draws them. Without a variant pick, the attachments as read."""
    from ..importer import bp_overrides, variants
    variant = variants.variant_of(ctx)
    if not variant:
        return attachments
    name = leaf(variant)
    own_path = export_layout.attachments_of(root, variant)
    own = json_read.load(own_path) if own_path is not None else None
    if isinstance(own, dict) and (blueprint_of(own) or "").lower() == variant.lower():
        ctx.report.note("variant: %s's own attachments file is used" % name)
        return own
    parts = {k.lower(): v for k, v in bp_overrides.components(root, variant).items()}
    base = leaf(blueprint_of(attachments))
    items, swapped, kept = [], [], []
    for item in attachments.get("attachments") or []:
        found = parts.get(str(item.get("component") or "").lower())
        if found is None:
            items.append(dict(item, blueprint=attachments.get("blueprint")))
            kept.append(str(item.get("component")))
            continue
        other = not bp_overrides.same(norm(item.get("mesh") or ""), found[0])
        # A mesh the variant draws in place of the default's is a model of its own, never a part inside the body's
        # import, even when it wears the body's instances (Kernel Puppet's weapons).
        items.append(dict(item, mesh=found[0], variant_mesh=other))
        if other:
            swapped.append("%s -> %s" % (item.get("component"), leaf(found[0])))
    placed = {str(i.get("component") or "").lower() for i in items} | \
        {c.lower() for c in BODY_COMPONENTS}
    extra = sorted(c for c in parts if c not in placed)
    ctx.report.note("variant: %s has no attachments file of its own; %s's attachments with its components' meshes "
                    "and overrides%s%s" % (name, base, (": " + ", ".join(swapped)) if swapped else "",
                                           ("; kept as %s draws them: %s" % (base, ", ".join(kept))) if kept
                                           else ""))
    if extra:
        ctx.report.warn(CATEGORY, "variant: %s lists component(s) %s that %s's attachments file does not place; "
                                  "without their place on the body they are not placed"
                        % (name, ", ".join(extra), base))
    return dict(attachments, blueprint=variant, attachments=items)


def prepare(ctx):
    """Stage 5 -- the plan, and the templates its materials need. Returns the plan or None."""
    ctx.placer = None
    # "Import Blueprint Meshes" places the blueprint's attachments.
    # The files are read either way: the cues' buffs are the State list's (their materials built
    # here, their effects placed on first pick).
    attached = bool(getattr(ctx, "import_related", True))
    at_import = attached and bool(getattr(ctx, "place_cues", True))
    if not attached:
        ctx.report.note("effect: \"Import Blueprint Meshes\" is off, so the blueprint's "
                        "attachments are not placed")
    attachments, cues = read_inputs(ctx)
    if attachments is None:
        return None
    root = root_of(ctx)
    attachments = for_variant(ctx, root, attachments)
    plan = SimpleNamespace(blueprint=leaf(norm(attachments.get("blueprint") or "")),
                           attachments=[], cues=[], kpose=[], buff_states=[], materials={},
                           templates={})

    def remember(package):
        if package and package not in plan.materials:
            plan.materials[package] = material_info(root, package, ctx.report)

    for item in attachments.get("attachments") or []:
        # A variant's attachment kept from the default blueprint names that blueprint itself.
        blueprint = norm(item.get("blueprint") or attachments.get("blueprint") or "")
        mesh = norm(item.get("mesh") or "")
        slots = overridden(root, mesh, mesh_slots(root, mesh), (blueprint, item.get("component")))
        entry = dict(item, mesh=mesh, slots=slots, blueprint=blueprint,
                     duplicate=not item.get("variant_mesh") and already_imported(ctx, slots))
        if not attached and not entry["duplicate"]:
            continue                # one the import already has still carries its cues
        plan.attachments.append(entry)
        if not entry["duplicate"]:
            for _slot, mi in slots:
                remember(mi)

    for cue in ((cues or {}).get("cues") or []) if at_import else []:
        plan.cues.append(cue_entry(ctx, root, cue, remember))
    skin_swap = replace_source(ctx)
    if skin_swap is not None and replace_map(skin_swap):
        ctx.report.note("effect: the skin swaps %d of the character's effects for its own" % len(replace_map(skin_swap)))
        for _row, old, _new in unapplied_swaps(ctx):
            ctx.report.note("effect: skin swap of %s not applied (nothing placed reads it yet)" % leaf(old))
        if getattr(ctx, "armature", None) is not None:
            ctx.armature[REPLACE_FILE_PROPERTY] = str(skin_swap)
    if cues and not at_import:
        ctx.report.note("effect: the cues' effects are placed by the State list, on first pick")
    plan.buff_states = buff_states(cues)                # material buffs, switched later
    ctx.buff_states = plan.buff_states                  # the body's own parts too (stage 6)
    armature = getattr(ctx, "armature", None)
    if armature is not None and cues is not None:
        # Where the State list finds this character's buffs again.
        armature[CUES_FILE_PROPERTY] = str(ctx.cues_path)
        armature[PLACER_ROOT_PROPERTY] = str(root)

    # The display-pose (Kpose) actor's permanent effects, with the option.
    rows = (attachments.get("kposeEffects") or []) if attached else []
    if rows and not getattr(ctx, "import_kpose", False):
        ctx.report.note("effect: %d display-pose (Kpose) effect(s) in the attachments file; \"Import "
                        "display-pose (Kpose) effects\" is off" % len(rows))
    lasting = []
    for row in rows if getattr(ctx, "import_kpose", False) else ():
        group = norm(row.get("group") or "")
        entry = {"id": "Kpose", "group": group, "component": BODY_COMPONENTS[0],
                 "bone": row.get("socket"), "attach": row.get("attach", True),
                 "local": ue_space.quat_local(row.get("location"), row.get("rotation"), row.get("scale")),
                 "tag": row.get("skeletalTag"), "entries": None, "skip": None}
        lasting.append(entry)
    if attached and not getattr(ctx, "related", False):
        from . import effects_at_import
        lasting += effects_at_import.entries(ctx, root)     # worn all the time, but started by clips in the game
    for entry in lasting:
        group = entry["group"]
        entry["entries"] = resolve_group(root, group) if group else None
        if entry["entries"] is None:
            entry["skip"] = "%s is not in the export" % (leaf(group) or "no group")
        else:
            for asset_entry in entry["entries"]:
                for mi in step_materials(ctx, root, asset_entry):
                    remember(mi)
        plan.kpose.append(entry)

    for name in sorted({i.template for i in plan.materials.values() if i.template}):
        plan.templates[name] = heart.append_material(
            ctx, name, CATEGORY, "the placed meshes that need it keep their imported materials")
    ctx.placer = plan
    if getattr(ctx, "armature", None) is not None and plan.blueprint:
        # The animation effects' collection is `<BP>_Anim`.
        ctx.armature[BLUEPRINT_PROPERTY] = plan.blueprint
    return plan


# ---------------------------------------------------------------------- buff states

def buff_states(cues):
    """The cues file's buffs that play material controllers: [{buff, name, controllers}]
    (Lupa: 12071200102 -> DA_Fx_Lupa_Flag_Diss + DA_Fx_Lupa_Flag1_Diss)."""
    by_id = {}
    for cue in (cues or {}).get("cues") or []:
        try:
            by_id[int(cue.get("id"))] = cue
        except (TypeError, ValueError):
            continue
    found = []
    for state in (cues or {}).get("states") or []:
        if "material" not in (state.get("places") or []):
            continue
        controllers = []
        for cue_id in state.get("cues") or []:
            cue = by_id.get(int(cue_id)) if isinstance(cue_id, (int, float)) else None
            if cue is not None and (cue.get("contents") or {}).get("places") == "material":
                controllers.append(norm(cue.get("group") or ""))
        if controllers:
            found.append({"buff": int(state["buff"]), "name": state.get("name") or "",
                          "controllers": [c for c in controllers if c]})
    return found
