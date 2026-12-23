"""Check Export: before Run Setup, what the export lacks for a model, and the FModel action that brings each thing.

The checks reuse the import's own lookups, run on a report of their own: the model's JSON and its materials (each
material's JSON and the parents it follows, the textures it names), the shader-assets manifest and the name table.
So the check finds exactly what Run Setup would warn about for those, before anything is imported.

Two groups. **For the import**: a missing item makes the setup look wrong or warn. **For optional features**, on a
playable character only: the weapon table and its weapon and Terminal models, the chain physics blueprint and its
curves, the shared expression clips, the character's animation and ribbon clips, the effect extractor's files.

The result is written as a text (`WW_Export_Check`) the panel's report button opens, with counts the panel's line is
drawn from.
"""

from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import json_read, kinds, paths, prefs, report as report_module

IMPORT, OPTIONAL = "import", "optional"
TEXT_NAME = "WW_Export_Check"
MISSING_IMPORT = "ww_missing_import"      # on the text: how many items each group lacks
MISSING_OPTIONAL = "ww_missing_optional"
MODEL = "ww_checked_model"                # and the model it checked

PROPERTIES = "Export Properties (.json) on the model's Model folder"
TEXTURES = "Export Textures on the folders the materials name (the whole Character/Role folder: characters borrow)"
SHADER_ASSETS = "the FModel fork's Essentials > Shader assets"
MODEL_NAMES = "the FModel fork's Essentials > Model names"
EXTRACTOR = "the FModel fork's effect extractor on the character's blueprint"


class Item:
    __slots__ = ("group", "what", "fix")

    def __init__(self, group, what, fix):
        self.group, self.what, self.fix = group, what, fix


def fix_for(category, message):
    """The FModel action for a warning the import's lookups gave."""
    if "Shader Assets" in message:
        return SHADER_ASSETS
    if category == "texture":
        return TEXTURES
    return PROPERTIES


# ---------------------------------------------------------------------- the import

NO_FILE = ": no file for "                      # how the import words a texture it cannot find
MAIN_SLOT = "MI_"
COMPANIONS = ("_OL", "_HET", "_HETA", "_FS")    # outline, see-through and face-shadow instances of a material


def mesh_materials(found):
    """The materials Run Setup reads for a model: the ones on its `MI_` slots. A model whose slots are not named
    so (an NPC, a weapon) takes every material of its own except the companions (`_OL`, `_HET`, `_HETA`, `_FS`),
    which are read with their main material, not as materials of their own."""
    mains = {material for slot, material in found.slot_pairs if slot.startswith(MAIN_SLOT)}
    return mains or {name for name in found.folders if not name.endswith(COMPANIONS)}


def import_items(models, root):
    items = []
    report = report_module.Report()
    first = models[0]
    from ..shading import shader_assets
    shader_assets.check_manifest(SimpleNamespace(export_root=root, report=report))
    if kinds.names_missing(first):
        items.append(Item(IMPORT, "%s (English names for models and collections)" % kinds.names_missing(first),
                          MODEL_NAMES))
    for model in models:
        if json_read.model_json_for(model) is None:
            items.append(Item(IMPORT, "%s.json, the model's own JSON (where its materials live)" % model.stem,
                              PROPERTIES))
            continue
        found = json_read.model_materials(model, root)
        if not found.folders:
            items.append(Item(IMPORT, "%s.json names no material of its own" % model.stem, PROPERTIES))
        with json_read.cache_scope():
            for name in sorted(mesh_materials(found)):
                json_read.read_material(name, model.parent, root, report, model=found)
    textures = {}
    for category, message in report.warnings:
        if category == "texture" and NO_FILE in message:
            path = message.split(NO_FILE, 1)[1].strip()
            folder, _sep, name = path.rpartition("/")
            textures.setdefault(folder, set()).add(name)
            continue
        items.append(Item(IMPORT, message, fix_for(category, message)))
    for folder in sorted(textures):
        names = sorted(textures[folder])
        items.append(Item(IMPORT, "textures not on disk in %s (%d): %s" % (folder, len(names), ", ".join(names)),
                          TEXTURES))
    return items


# ---------------------------------------------------------------------- optional features

def weapon_items(model, root):
    from ..rig import weapons
    data = weapons.load(model)
    if data is None:
        return [Item(OPTIONAL, "%s (weapons and Terminal: Attach Weapon, Attach Terminal)" % Path(weapons.FILE).name,
                     MODEL_NAMES)]
    characters = data.get("characters") or {}
    entry = next((characters[k] for k in (model.parent.parent.name.lower(), model.stem.lower()) if k in characters),
                 None)
    if entry is None:
        return []
    items = []
    wanted = []
    record = weapons.weapon_record(data, str(entry.get("default_weapon"))) if entry.get("default_weapon") else None
    for piece in (record or {}).get("pieces") or []:
        wanted.append(("the default weapon %s" % record.get("name"), piece.get("mesh")))
    wanted.append(("the Terminal", (entry.get("hulu") or {}).get("mesh")))
    for label, mesh in wanted:
        if mesh and not (Path(root) / (mesh + weapons.MODEL_SUFFIX)).is_file():
            items.append(Item(OPTIONAL, "%s's model %s" % (label, mesh.rsplit("/", 1)[-1]),
                              "export its folder (%s)" % mesh.rsplit("/", 1)[0]))
    return items


def physics_items(model, root):
    from ..animation import kawaii
    path = kawaii.blueprint_path(model)
    if not path.is_file():
        return [Item(OPTIONAL, "the chain physics blueprint ABP_%s_PC.json (Bake Physics)" % model.stem,
                     "Export Properties (.json) on the model's folder")]
    _groups, _path, missing = kawaii.groups(model, root)
    return [Item(OPTIONAL, "the physics curve %s" % Path(m).stem,
                 "Export Properties (.json) on %s" % Path(m).parent.relative_to(root).as_posix())
            for m in sorted(missing)]


def expression_items(model, root):
    from ..face import face_presets
    shared = Path(root) / face_presets.CONTENT / face_presets.SHARED
    clips = list(shared.glob("*" + face_presets.SUFFIX)) if shared.is_dir() else []
    if not clips:
        return [Item(OPTIONAL, "the shared expression clips (Expression)",
                     "export %s/%s" % (face_presets.CONTENT, face_presets.SHARED))]
    return []


def animation_items(model):
    from ..animation import anim_import
    folder = model.parent.parent
    common = folder.parent / "CommonAnim"
    items = []
    if not (common.is_dir() and any(common.rglob("*.ueanim"))):
        items.append(Item(OPTIONAL, "the character's game animations (Import Animation)",
                          "export %s" % common.name + " beside the model folders"))
    ribbon = [d for d in folder.iterdir() if d.is_dir() and d.name.lower().startswith(anim_import.RIBBON_DIR)] \
        if folder.is_dir() else []
    if not ribbon:
        items.append(Item(OPTIONAL, "the ribbon clips (hair and skirt motion with an animation)",
                          "export the RibbonAnim folders in %s" % folder.name))
    return items


def effect_items(model, root):
    from ..animation import notifies
    from ..effects import effect_sources
    ctx = SimpleNamespace(export_root=root, model_path=model, report=report_module.Report())
    folder = effect_sources.model_folder(ctx)
    path, _data = effect_sources.per_character(ctx, root, folder) if folder else (None, None)
    items = []
    from ..core import export_layout
    if export_layout.old_layout(root):
        items.append(Item(IMPORT, "the effect files in the current layout: this export keeps them in the old layout",
                          "Resonance Toolkit: Studio: export the character again"))
    if path is None:
        items.append(Item(OPTIONAL, "the character's effect attachments (Import Blueprint Meshes)", EXTRACTOR))
    if not export_layout.any_notifies(root, Path(model).parent.parent.parent):
        items.append(Item(OPTIONAL, "%s beside the clips (effects and weapon moves keyed with an animation)"
                          % notifies.FOLDER_FILE, EXTRACTOR))
    return items


# ---------------------------------------------------------------------- the check

def run(model_paths):
    """[Item] for the models (the first is the one Run Setup imports, the rest its other parts), and the export root,
    or a problem text."""
    models = [paths.to_path(p) for p in model_paths if p]
    if not models or not models[0].is_file():
        return [], None, "choose a model file first"
    root = prefs.export_root(models[0])
    if root is None:
        return [], None, "%s is not inside an FModel export (no Client/Content/Aki above it)" % models[0].name
    items = import_items([m for m in models if m.is_file()], root)
    if kinds.kind_of(models[0]) == kinds.ROLE:
        model = models[0]
        for check in (lambda: weapon_items(model, root), lambda: physics_items(model, root),
                      lambda: expression_items(model, root), lambda: animation_items(model),
                      lambda: effect_items(model, root)):
            items += check()
    return items, root, ""


def write(items, models, root):
    """The result as the `WW_Export_Check` text, with its counts. Returns the text."""
    text = bpy.data.texts.get(TEXT_NAME) or bpy.data.texts.new(TEXT_NAME)
    text.clear()
    needed = [i for i in items if i.group == IMPORT]
    optional = [i for i in items if i.group == OPTIONAL]
    lines = ["Check Export -- %s" % ", ".join(Path(m).name for m in models), "", "Export root  %s" % root, ""]
    for title, group in (("For the import", needed), ("For optional features", optional)):
        lines.append("%s: %s" % (title, "%d missing" % len(group) if group else "nothing missing"))
        fixes = []
        for item in group:
            if item.fix not in fixes:
                fixes.append(item.fix)
        for fix in fixes:
            lines.append("  Fix: %s" % fix)
            lines.extend("    - %s" % item.what for item in group if item.fix == fix)
        lines.append("")
    text.write("\n".join(lines))
    text.use_fake_user = True
    text[MISSING_IMPORT], text[MISSING_OPTIONAL] = len(needed), len(optional)
    text[MODEL] = str(paths.to_path(models[0]))     # the same form the panel compares against
    return text


def result_lines(text):
    """[(line, icon)] for the panel under Check Export: the import line first, always (`Nothing missing` or `1
    missing`), then `2 optional` when optional features lack something. [] when the text has no counts."""
    if text is None or MISSING_IMPORT not in text:
        return []
    needed, optional = int(text[MISSING_IMPORT]), int(text[MISSING_OPTIONAL])
    lines = [("%d missing" % needed, "ERROR") if needed else ("Nothing missing", "CHECKMARK")]
    if optional:
        lines.append(("%d optional" % optional, "INFO"))
    return lines


def summary_line(text):
    """`Export: 2 missing, 3 optional` (for the import, for optional features) for the panel, short enough for the
    sidebar's default width, or None."""
    if text is None or MISSING_IMPORT not in text:
        return None
    needed, optional = int(text[MISSING_IMPORT]), int(text[MISSING_OPTIONAL])
    if not needed and not optional:
        return "Export: nothing missing"
    return "Export: %d missing, %d optional" % (needed, optional)
