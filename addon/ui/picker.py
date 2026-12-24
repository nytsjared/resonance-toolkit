"""Find Model: a dialog listing every importable thing of the export by its game name, to fill the parts list.

The rows come from `importer/catalog.py`, built once per session and kept in memory. The dialog only fills the parts
list; Run Setup imports. Opened from three places, and its confirm button reads as the button that opened it:

* **Find Model** (above the list) replaces the whole list with the pick: "Add Model";
* the **Add Part** row adds the pick after the others: "Add Part" ("Add Model" while the list is empty);
* a **part row's own button** replaces that row, a multi-file pick adding its other files after it: "Replace Part".

From a part row, or the Add Part row, the first Folder entry is "Parts of <model>": the base's split parts, those
already in the list marked, those the parts checks would refuse greyed with the reason (picking one is refused).

The rows live in a collection on the window manager (never saved), filled when the dialog opens or by Refresh, never
while drawing. The list filters on a lower-case search text kept per row, so typing filters at once.
"""

from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from ..core import kinds, naming, prefs
from . import parts_list

ROWS, INDEX, SEARCH, GROUP, FOLDER, SUB = "ww_find_rows", "ww_find_index", "ww_find_search", "ww_find_group", \
    "ww_find_folder", "ww_find_sub"
FIND, ADD, REPLACE = "FIND", "ADD", "REPLACE"
CONFIRM = {FIND: "Add Model", ADD: "Add Part", REPLACE: "Replace Part"}
PARTS = "__PARTS__"
LINE_LENGTH = 56
PREVIEW_SCALE = 6
LIST_ROWS = 12
GROUP_ICONS = {"All": "ASSET_MANAGER", "Characters": "USER", "Monsters": "GHOST_ENABLED", "NPCs": "COMMUNITY",
               "Weapons & Props": "MOD_ARRAY", "Miscellaneous": "OBJECT_DATA"}
NO_ROOT = "Choose the export folder first (Get Started, or the Preferences)"
NO_NAMES = "No game names: run Essentials > Model names in the Studio"
READING = "Reading the export for Find Model… (the first time takes a few seconds)"
MISSING = "not exported: export it in the Studio"
NOT_EXPORTED = "%s is not in the export yet: export it in the Studio, then Refresh"
SWAPS = "replaces %s, which is the whole default outfit"

# The game's icons, loaded as their rows are first drawn (Blender draws only the rows in view), kept for the session.
_previews = {"collection": None}


def preview(path):
    """The icon id of an icon file, loading it the first time; 0 when there is none."""
    collection = _previews["collection"]
    if not path or collection is None:
        return 0
    found = collection.get(path)
    if found is None:
        try:
            found = collection.load(path, path, "IMAGE")
        except (KeyError, RuntimeError):
            return 0
    return found.icon_id


# What the open dialog was built from, and the enum items Blender needs kept alive while it shows them.
_state = {"catalog": None, "files": {}, "rows": [], "parts_label": "", "groups": [], "folders": {}, "subs": {},
          "filtered": {}, "looks": {}}


class WW_ModelRow(bpy.types.PropertyGroup):
    key: StringProperty()
    text: StringProperty()
    group: StringProperty()
    folder: StringProperty()
    line: StringProperty()
    blocked: StringProperty()
    left_line: StringProperty()     # what a monster row leaves to Import Blueprint Meshes, or ""
    grey: BoolProperty()
    icon: StringProperty()          # the game's icon for the row, a `.png` of the export, or ""


def export_root(context):
    addon_prefs = prefs.get(context)
    override = addon_prefs.export_root_override if addon_prefs is not None else None
    return parts_list.export_root(context.scene, override)


# ---------------------------------------------------------------------- the rows

def shorten(text, length=LINE_LENGTH):
    return text if len(text) <= length else text[:length - 1] + "…"


def row_line(row):
    """The active row's line: "<internal> · <folder label>", then what tells it apart."""
    extra = "%d files" % len(row.files) if len(row.files) > 1 else ""
    if row.labels:
        extra = ", ".join(label for label in row.labels)
    where = row.folder or row.group
    if getattr(row, "sub", "") and row.folder == "Character Props":
        where = "%s' Props" % row.sub if row.sub.endswith("s") else "%s's Props" % row.sub
    parts = [row.internal, where] + ([extra] if extra else [])
    return " · ".join(parts)


def left_note(row):
    """(the active row's second line, the pick's note): what a monster row leaves to Import Blueprint Meshes, and
    why in the part check's own words; ("", "") for a row that leaves nothing."""
    left = getattr(row, "left", None) or {}
    if not left:
        return "", ""
    line = "Left to Blueprint Meshes: %s" % ", ".join(naming.strip_suffix(Path(p).stem) for p in left)
    return line, "; ".join(left[path] for path in left)


def split_parts(context, caller, index, catalog):
    """[(path, blocked reason, in use, swaps the model)] of the base's split parts, for "Parts of <model>". From Add
    Part with a plain Role model as the base, a part takes the model's place: the plain model is the whole default
    outfit and never goes with a part of its own."""
    from ..importer import part_list
    current = [Path(p) for p in parts_list.paths_of(context.scene)]
    if not current:
        return []
    base = current[0]
    found = catalog.parts_of(base)
    if not found:
        return []
    root = export_root(context)
    from ..importer.catalog import SPLIT_PART
    plain_role = kinds.kind_of(base) == kinds.ROLE and not SPLIT_PART.search(naming.strip_suffix(base.stem))
    result = []
    swap = caller == ADD and plain_role
    for path in found:
        in_use = path in current
        trial = list(current)
        if swap:
            trial[0] = path
        elif caller == REPLACE and 0 <= index < len(trial):
            trial[index] = path
        else:
            trial.append(path)
        reason = ""
        if not in_use:
            first, joined = part_list.plan(trial)
            _decided, problems = part_list.check(first, joined, root)
            reason = problems[0] if problems else ""
        result.append((path, reason, in_use, swap))
    return result


def fill(context, caller=FIND, index=-1):
    """Fill the window manager's rows from the export's catalog (and the base's split parts)."""
    from ..importer import catalog as catalog_module
    wm = context.window_manager
    root = export_root(context)
    catalog = catalog_module.load(root)
    rows = getattr(wm, ROWS)
    # What the last open showed, put back below: closing the dialog does not lose the search or the place.
    kept = remembered(wm)
    rows.clear()
    _state.update(catalog=catalog, files={}, rows=[], filtered={}, looks={}, left={})
    parts = split_parts(context, caller, index, catalog) if caller in (ADD, REPLACE) else []
    model = ""
    if parts:
        model = catalog.character_name(parts_list.first_path(context.scene)) \
            or parts_list.row_name(context.scene, 0)
    _state["parts_label"] = "Parts of %s" % model if parts else ""
    _state["swaps"] = set()
    for path, reason, in_use, swap in parts:
        name = naming.strip_suffix(path.stem)
        item = rows.add()
        item.key = "%s|%s" % (PARTS, path.as_posix().lower())
        item.text = name + ("  (in use)" if in_use else "")
        item.group, item.folder = PARTS, PARTS
        item.line = shorten(reason or (SWAPS % model if swap else name))
        if swap:
            _state["swaps"].add(item.key)
        item.blocked, item.grey = reason, bool(reason)
        _state["files"][item.key] = ([path], [""])
        _state["rows"].append((PARTS, PARTS, "", name.lower()))
    for row in catalog.rows:
        item = rows.add()
        item.key, item.text, item.group, item.folder = row.key, row.text, row.group, row.folder
        item.icon = getattr(row, "icon", "") or ""
        item.line, item.grey = shorten(row_line(row)), row.grey
        if getattr(row, "missing", False):
            # Listed from the fork's catalog, not in the export yet: picking it is refused with what to do.
            item.blocked = NOT_EXPORTED % row.name
            item.line = shorten("%s · %s" % (row.internal, MISSING))
        labels = row.labels or [row.name] + [""] * (len(row.files) - 1)
        _state["files"][row.key] = (row.files, labels)
        _state["looks"][row.key] = getattr(row, "look", "") or ""
        item.left_line, _state["left"][row.key] = left_note(row)
        item.left_line = shorten(item.left_line)
        _state["rows"].append((row.group, row.folder, row.sub, row.search))
    _state["groups"] = [(g, g, "", GROUP_ICONS.get(g, "NONE"), n) for n, g in enumerate(catalog.groups())]
    _state["folders"], _state["subs"] = {}, {}
    restore(wm, kept, parts)
    return catalog


def remembered(wm):
    """The dialog's category, subcategory, type, search and active row, to put back on the next open."""
    rows = getattr(wm, ROWS)
    index = getattr(wm, INDEX)
    key = rows[index].key if 0 <= index < len(rows) else ""
    try:
        return {GROUP: getattr(wm, GROUP), FOLDER: getattr(wm, FOLDER), SUB: getattr(wm, SUB),
                SEARCH: getattr(wm, SEARCH), "key": key}
    except (AttributeError, TypeError):
        return {}


def restore(wm, kept, parts):
    """Put the last open's choices back where they still exist; a part row's open starts on "Parts of"."""
    from ..importer import catalog as catalog_module
    for name, fallback in ((GROUP, catalog_module.ALL), (FOLDER, catalog_module.FOLDER_ALL),
                           (SUB, catalog_module.FOLDER_ALL)):
        value = kept.get(name, fallback)
        if name == FOLDER and (parts or value == PARTS):
            value = PARTS if parts else fallback
        try:
            setattr(wm, name, value)
        except TypeError:           # gone from the list (another export, a Refresh)
            setattr(wm, name, fallback)
    setattr(wm, SEARCH, kept.get(SEARCH, ""))
    rows = getattr(wm, ROWS)
    key = kept.get("key")
    index = next((n for n, item in enumerate(rows) if item.key == key), 0) if key else 0
    setattr(wm, INDEX, index)


def shown(wm):
    """The indices of the rows the current search, group and folder show (cached per choice)."""
    from ..importer import catalog as catalog_module
    search, group, folder = getattr(wm, SEARCH).lower(), getattr(wm, GROUP), getattr(wm, FOLDER)
    sub = getattr(wm, SUB)
    key = (search, group, folder, sub)
    found = _state["filtered"].get(key)
    if found is not None:
        return found
    words = search.split()
    wanted = None if folder == catalog_module.FOLDER_ALL else tuple(folder.split("|", 1))
    owner = None if sub == catalog_module.FOLDER_ALL else sub.rsplit("|", 1)[-1]
    found = set()
    for number, (row_group, row_folder, row_sub, text) in enumerate(_state["rows"]):
        if folder == PARTS:
            if row_group != PARTS:
                continue
        elif row_group == PARTS:
            continue
        elif group != catalog_module.ALL and row_group != group:
            continue
        elif wanted is not None and (row_group, row_folder) != wanted:
            continue
        elif owner is not None and row_sub != owner:
            continue
        if all(w in text for w in words):
            found.add(number)
    if len(_state["filtered"]) > 64:
        _state["filtered"].clear()
    _state["filtered"][key] = found
    return found


# ---------------------------------------------------------------------- the enums

def group_items(_self, _context):
    return _state["groups"] or [("All", "All", "", "ASSET_MANAGER", 0)]


def folder_items(self, _context):
    from ..importer import catalog as catalog_module
    group = getattr(self, GROUP, catalog_module.ALL)
    cached = _state["folders"].get(group)
    if cached is None:
        catalog = _state["catalog"]
        entries = catalog.folders(group) if catalog is not None else [(catalog_module.FOLDER_ALL,
                                                                        catalog_module.FOLDER_ALL)]
        cached = [(key, label, "") for key, label in entries]
        if _state["parts_label"]:
            cached.insert(0, (PARTS, _state["parts_label"], "The model's own split parts"))
        cached = [(key, label, tip, number) for number, (key, label, tip) in enumerate(cached)]
        _state["folders"][group] = cached
    return cached


def sub_items(self, _context):
    from ..importer import catalog as catalog_module
    folder = getattr(self, FOLDER, catalog_module.FOLDER_ALL)
    cached = _state["subs"].get(folder)
    if cached is None:
        catalog = _state["catalog"]
        entries = catalog.subfolders(folder) if catalog is not None else [(catalog_module.FOLDER_ALL,
                                                                           catalog_module.FOLDER_ALL)]
        cached = [(key, label, "", number) for number, (key, label) in enumerate(entries)]
        _state["subs"][folder] = cached
    return cached


def group_changed(self, _context):
    from ..importer import catalog as catalog_module
    setattr(self, FOLDER, catalog_module.FOLDER_ALL)


def folder_changed(self, _context):
    from ..importer import catalog as catalog_module
    setattr(self, SUB, catalog_module.FOLDER_ALL)


# ---------------------------------------------------------------------- the list

class WW_UL_models(bpy.types.UIList):
    """The export's models by game name; greyed rows have no name, or would be refused."""

    def draw_item(self, _context, layout, _data, item, _icon, _active_data, _active_propname, _index=0, _flt_flag=0):
        row = layout.row()
        row.active = not item.grey
        icon_id = preview(item.icon)
        if icon_id:
            row.label(text=item.text, icon_value=icon_id)
        else:
            row.label(text=item.text, icon=GROUP_ICONS.get(item.group, "FILE_3D"))

    def draw_filter(self, _context, _layout):
        pass            # the dialog draws its own search, group and folder

    def filter_items(self, _context, data, propname):
        rows = getattr(data, propname)
        visible = shown(data)
        flags = [self.bitflag_filter_item if n in visible else 0 for n in range(len(rows))]
        return flags, []


# ---------------------------------------------------------------------- the operators

class WW_OT_find_model(bpy.types.Operator):
    """Find a model of the export by its game name"""

    bl_idname = "ww.find_model"
    bl_label = "Find Model"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    caller: EnumProperty(items=[(FIND, "Find Model", ""), (ADD, "Add Part", ""), (REPLACE, "Replace Part", "")],
                         default=FIND, options={"SKIP_SAVE", "HIDDEN"})
    index: IntProperty(default=-1, options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        if export_root(context) is None:
            cls.poll_message_set(NO_ROOT)
            return False
        return True

    @classmethod
    def description(cls, context, properties):
        if properties.caller == REPLACE:
            found = parts_list.paths_of(context.scene)
            which = "Model" if properties.index == 0 else "Part %d" % (properties.index + 1)
            path = found[properties.index] if 0 <= properties.index < len(found) else ""
            return "%s: %s.\nClick to change it: find a model of the export by its game name" % (which, path)
        if properties.caller == ADD:
            return "Add a part: find a model of the export by its game name"
        return "Find a model of the export by its game name. It replaces the whole list"

    def confirm_text(self, context):
        if self.caller == ADD and not parts_list.paths_of(context.scene):
            return CONFIRM[FIND]
        return CONFIRM[self.caller]

    def invoke(self, context, _event):
        from ..importer import catalog as catalog_module
        if not catalog_module.is_built(export_root(context)):
            # Reading the export takes a few seconds the first time. Blender cannot redraw while Python works, so
            # the message and the wait cursor go up first and the reading starts on the next timer tick.
            context.workspace.status_text_set(READING)
            context.window.cursor_modal_set("WAIT")
            self._timer = context.window_manager.event_timer_add(0.05, window=context.window)
            context.window_manager.modal_handler_add(self)
            return {"RUNNING_MODAL"}
        fill(context, self.caller, self.index)
        return context.window_manager.invoke_props_dialog(self, width=360, title="Find Model",
                                                          confirm_text=self.confirm_text(context))

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"RUNNING_MODAL"}
        from ..importer import catalog as catalog_module
        context.window_manager.event_timer_remove(self._timer)
        try:
            catalog_module.load(export_root(context))
        finally:
            context.workspace.status_text_set(None)
            context.window.cursor_modal_restore()
        # The list is in memory now: open the dialog as a fresh call (this one ends without an undo step).
        bpy.ops.ww.find_model("INVOKE_DEFAULT", caller=self.caller, index=self.index)
        return {"CANCELLED"}

    def draw(self, context):
        from ..importer import catalog as catalog_module
        wm = context.window_manager
        layout = self.layout
        row = layout.row(align=True)
        row.prop(wm, SEARCH, text="", icon="VIEWZOOM")
        row.operator("ww.find_model_refresh", text="", icon="FILE_REFRESH")
        split = layout.split(factor=0.25)
        split.label(text="Category")
        split.prop(wm, GROUP, text="")
        split = layout.split(factor=0.25)
        split.label(text="Subcategory")
        column = split.column()
        # At All there is nothing to choose (except a part row's "Parts of"); greyed rather than hidden, so the
        # layout does not jump.
        column.enabled = getattr(wm, GROUP) != catalog_module.ALL or bool(_state["parts_label"])
        column.prop(wm, FOLDER, text="")
        split = layout.split(factor=0.25)
        split.label(text="Type")
        column = split.column()
        column.enabled = len(sub_items(wm, context)) > 1         # only where the rows have types
        column.prop(wm, SUB, text="")
        layout.template_list("WW_UL_models", "", wm, ROWS, wm, INDEX, rows=LIST_ROWS)
        rows = getattr(wm, ROWS)
        index = getattr(wm, INDEX)
        if 0 <= index < len(rows) and index in shown(wm):
            line = layout.row()
            line.active = False
            line.label(text=rows[index].line)
            if rows[index].left_line:
                line = layout.row()
                line.active = False
                line.label(text=rows[index].left_line, icon="INFO")
            icon_id = preview(rows[index].icon)
            if icon_id:
                layout.template_icon(icon_value=icon_id, scale=PREVIEW_SCALE)
        catalog = _state["catalog"]
        if catalog is not None and not catalog.names and not catalog.monster_names:
            layout.label(text=NO_NAMES, icon="INFO")

    def execute(self, context):
        wm = context.window_manager
        rows = getattr(wm, ROWS)
        index = getattr(wm, INDEX)
        if not (0 <= index < len(rows)) or index not in shown(wm):
            self.report({"WARNING"}, "Choose a model in the list")
            return {"CANCELLED"}
        item = rows[index]
        if item.blocked:
            self.report({"WARNING"}, item.blocked)
            return {"CANCELLED"}
        files, labels = _state["files"].get(item.key, ([], []))
        if not files:
            return {"CANCELLED"}
        picked = [(str(f), label) for f, label in zip(files, labels)]
        if item.key in _state.get("swaps", ()):
            # A split part picked from Add Part takes the plain model's place.
            apply_pick(context.scene, REPLACE, 0, picked)
        else:
            apply_pick(context.scene, self.caller, self.index, picked, _state["looks"].get(item.key, ""))
        left = _state.get("left", {}).get(item.key, "")
        if left:
            self.report({"INFO"}, "Left to Import Blueprint Meshes: %s" % left)
        return {"FINISHED"}


def apply_pick(scene, caller, index, picked, look=""):
    """Put a pick [(path, label)] in the list: replace the list, add after it, or replace row `index` and add the
    pick's other files after it. A look's DataAsset goes on its first file's row."""
    found = getattr(scene, parts_list.LIST)
    if caller == FIND:
        parts_list.set_parts(scene, [(path, label, look if n == 0 else "") for n, (path, label) in enumerate(picked)])
        return
    if caller == REPLACE and 0 <= index < len(found):
        first, rest = picked[0], picked[1:]
        found[index].path, found[index].label = first
        found[index].look = look
        for offset, (path, label) in enumerate(rest, start=1):
            item = found.add()
            item.path, item.label = path, label
            found.move(len(found) - 1, index + offset)
        return
    for number, (path, label) in enumerate(picked):
        item = found.add()
        item.path, item.label = path, label
        item.look = look if number == 0 else ""


class WW_OT_find_model_refresh(bpy.types.Operator):
    """Read the export again, e.g. after exporting more models"""

    bl_idname = "ww.find_model_refresh"
    bl_label = "Refresh"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        from ..importer import catalog as catalog_module
        catalog_module.forget()
        fill(context)
        from . import ops_library
        ops_library.check_quietly(context)
        return {"FINISHED"}


# The operators and the list are registered with the others (`ops.CLASSES`).
CLASSES = (WW_ModelRow,)


def register():
    import bpy.utils.previews
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _previews["collection"] = bpy.utils.previews.new()
    wm = bpy.types.WindowManager
    setattr(wm, ROWS, CollectionProperty(type=WW_ModelRow))
    setattr(wm, INDEX, IntProperty(name="Model", default=0))
    setattr(wm, SEARCH, StringProperty(name="Search", description="Search by name, file name or folder",
                                       options={"TEXTEDIT_UPDATE", "SKIP_SAVE"}))
    setattr(wm, GROUP, EnumProperty(name="Category", items=group_items, update=group_changed))
    setattr(wm, FOLDER, EnumProperty(name="Subcategory", items=folder_items, update=folder_changed))
    setattr(wm, SUB, EnumProperty(name="Type", items=sub_items))


def unregister():
    import bpy.utils.previews
    if _previews["collection"] is not None:
        bpy.utils.previews.remove(_previews["collection"])
        _previews["collection"] = None
    wm = bpy.types.WindowManager
    for name in (SUB, FOLDER, GROUP, SEARCH, INDEX, ROWS):
        if hasattr(wm, name):
            delattr(wm, name)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _state.update(catalog=None, files={}, rows=[], parts_label="", groups=[], folders={}, subs={}, filtered={})
