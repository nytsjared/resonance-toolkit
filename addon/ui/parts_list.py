"""The Import panel's list of parts: what Run Setup imports, whatever the model is.

The scene holds one list of `.uemodel` files (`Scene.ww_parts`). The first is the model; the others are parts that join
it (`importer/part_list.py` decides how). Only filled rows are stored; the panel draws an "Add Part" row after them.
Rows change only through operators: adding or removing items of a collection from a property's own update callback
can leave the item being updated dangling.

An older file stored its models in fields that depended on an Import type (Model + Part 2; NPC Part 1-3; Monster Part
1-5). The first time such a file is open, the fields of the type that was chosen are read into the list, in order,
and the old values are removed. The other types' fields are not read: they can hold leftovers.
"""

import re
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from bpy.props import CollectionProperty, IntProperty, StringProperty

from ..core import naming, paths

LIST = "ww_parts"
# A model's own name: everything up to its model number (`R2T1DaniyaMd10011`, `ML1HaiYaoMd00601`).
MODEL_STEM = re.compile(r"^(.*?Md?\d{5})", re.IGNORECASE)
# The fields of older files, by the Import type they belonged to (0 Model, 1 NPC, 2 Monster; absent = Model).
OLD_MODE = "ww_import_mode"
OLD_FIELDS = {0: ("ww_model_path", "ww_model_path_2"),
              1: ("ww_npc_part_1", "ww_npc_part_2", "ww_npc_part_3"),
              2: tuple("ww_monster_part_%d" % n for n in range(1, 6))}
OLD_NAMES = {"DEFAULT": 0, "NPC": 1, "MONSTER": 2}


class WW_PartItem(bpy.types.PropertyGroup):
    path: StringProperty(name="Path", description="The part's .uemodel")
    label: StringProperty(name="Name", description="The name the panel shows for this part (from the picker)")
    look: StringProperty(name="Look", description="The NPC look this part was picked as (its setup DataAsset), so "
                                                  "the import starts it in the look's own materials")


def items(scene):
    return getattr(scene, LIST, None) or []


def paths_of(scene):
    """The filled rows' paths, in order."""
    return [item.path for item in items(scene) if item.path]


def first_path(scene):
    found = paths_of(scene)
    return paths.to_path(found[0]) if found else None


def export_root(scene, override=None):
    """The export root: the override, else the one found above the first part."""
    return paths.resolve_export_root(first_path(scene), override)


def row_name(scene, index):
    """The name a row shows: the picker's, else the file name without the model's own name (`_Up2` -> "Up2",
    `ML1HaiYaoMd00601Ring` -> "Ring"; a file named after the model alone reads "Main"), else the file name."""
    found = items(scene)
    item = found[index]
    if item.label:
        return item.label
    stem = naming.strip_suffix(Path(item.path).stem)
    if index and found[0].path:
        model = MODEL_STEM.match(naming.strip_suffix(Path(found[0].path).stem))
        if model and stem.lower().startswith(model.group(1).lower()):
            return stem[len(model.group(1)):].strip("_") or "Main"
    return stem


def set_parts(scene, rows):
    """Replace the list with `rows` [(path, label)] or [(path, label, look)]."""
    found = getattr(scene, LIST)
    found.clear()
    for row in rows:
        item = found.add()
        item.path, item.label = str(row[0]), row[1] or ""
        item.look = row[2] if len(row) > 2 and row[2] else ""


def rows_of(scene):
    """[(path, label, look)] of the list, to carry it to another scene."""
    return [(item.path, item.label, item.look) for item in items(scene)]


def look_of(scene):
    """The NPC look the list was picked as (its first row's), or ""."""
    found = items(scene)
    return found[0].look if found else ""


def copy(source, target):
    """`source`'s list onto `target` (Run Setup carries it to the scene it makes)."""
    set_parts(target, rows_of(source))


# ---------------------------------------------------------------------- operators

class WW_OT_part_add(bpy.types.Operator):
    """Add a part to the list"""

    bl_idname = "ww.part_add"
    bl_label = "Add Part"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    path: StringProperty(options={"SKIP_SAVE"})
    label: StringProperty(options={"SKIP_SAVE"})
    index: IntProperty(default=-1, options={"SKIP_SAVE"}, description="The row to replace; -1 adds one")

    def execute(self, context):
        if not self.path:
            return {"CANCELLED"}
        found = getattr(context.scene, LIST)
        if 0 <= self.index < len(found):
            item = found[self.index]
        else:
            item = found.add()
        item.path, item.label = self.path, self.label
        item.look = ""          # a browsed file is not a look's
        return {"FINISHED"}


class WW_OT_part_remove(bpy.types.Operator):
    """Remove this part from the list"""

    bl_idname = "ww.part_remove"
    bl_label = "Remove Part"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    index: IntProperty(default=0, options={"SKIP_SAVE"})

    def execute(self, context):
        found = getattr(context.scene, LIST)
        if 0 <= self.index < len(found):
            found.remove(self.index)
        return {"FINISHED"}


# ---------------------------------------------------------------------- older files

def migrate(scene):
    """Read an older file's model fields into the list, once. Returns the paths read."""
    keys = [name for fields in OLD_FIELDS.values() for name in fields] + [OLD_MODE]
    if not any(key in scene for key in keys):
        return []
    mode = scene.get(OLD_MODE, 0)
    mode = OLD_NAMES.get(mode, 0) if isinstance(mode, str) else int(mode)
    read = [scene.get(name, "") for name in OLD_FIELDS.get(mode, OLD_FIELDS[0])]
    read = [value for value in read if isinstance(value, str) and value]
    if read and not paths_of(scene):
        set_parts(scene, [(value, "") for value in read])
    for key in keys:
        if key in scene:
            del scene[key]
    return read


def migrate_all():
    done = 0
    for scene in bpy.data.scenes:
        if migrate(scene):
            done += 1
    return done


@persistent
def on_load(_dummy):
    migrate_all()


def _first_pass():
    try:
        migrate_all()
    except (AttributeError, RuntimeError):
        pass
    return None


# The operators are registered with the others (`ops.CLASSES`).
CLASSES = (WW_PartItem,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    setattr(bpy.types.Scene, LIST, CollectionProperty(type=WW_PartItem, name="Parts",
                                                      description="The model and its parts, for Run Setup"))
    if on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load)
    # In register() itself bpy.data is restricted: the file already open is read from a timer.
    bpy.app.timers.register(_first_pass, first_interval=0)


def unregister():
    if on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load)
    delattr(bpy.types.Scene, LIST)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
