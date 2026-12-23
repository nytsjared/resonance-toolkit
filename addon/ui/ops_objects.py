"""The Map panel's object import: the mesh catalog's rows as a filtered grid with pictures, Import for the picked rows,
Remove for an import, Scatter for a foliage object's copies, and Mark as Asset for the objects the user keeps."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ..core import prefs
from ..maps import map_objects, map_objects_import, map_objects_scatter
from .ops_setup import AfterDialog

GROUP, SUBTYPE, REGION, SEARCH, PAGE = ("ww_objects_group", "ww_objects_subtype", "ww_objects_region",
                                        "ww_objects_search", "ww_objects_page")
PAGE_SIZE = 24
ALL = map_objects.ALL

_state = {"picked": [], "rows": {}, "items": {}, "previews": None, "root": None, "source": None, "shown": None,
          "choices": {}}
PREVIEW_LIMIT = 96                  # pictures kept loaded; past this the oldest page goes   # picked: catalog keys, in order


def export_root(context=None):
    return prefs.current_export_root(context)


def rows(context=None):
    """(the catalog's rows, the reason there are none)."""
    root = export_root(context)
    found, problem = map_objects.read(root) if root is not None else ([], "choose the export folder in the Preferences")
    if _state["source"] is not found:               # the same list comes back until the catalog file changes
        _state.update(source=found, rows={r.key: r for r in found}, shown=None, choices={})
    return found, problem


def _wm(context=None):
    return (context or bpy.context).window_manager


def visible_rows(context=None):
    found, problem = rows(context)
    wm = _wm(context)
    key = (getattr(wm, GROUP), getattr(wm, SUBTYPE), getattr(wm, REGION), getattr(wm, SEARCH))
    if _state["shown"] is None or _state["shown"][0] != key:
        _state["shown"] = (key, map_objects.filtered(found, *key))
    return _state["shown"][1], problem, len(found)


def _choices(found, group, subtype):
    key = (group, subtype)
    if key not in _state["choices"]:
        _state["choices"][key] = map_objects.choices(found, group, subtype)
    return _state["choices"][key]


def preview_icon(row, root):
    """The icon id of a row's picture, loaded the first time its tile is drawn; 0 when it has none."""
    collection = _state["previews"]
    path = map_objects.thumbnail_path(row, root)
    if collection is None or path is None:
        return 0
    found = collection.get(row.key)
    if found is None:
        while len(collection) >= PREVIEW_LIMIT:     # the oldest picture goes, not every one mid-draw
            del collection[next(iter(collection))]
        try:
            found = collection.load(row.key, str(path), "IMAGE")
        except (KeyError, RuntimeError):
            return 0
    return found.icon_id


# ---------------------------------------------------------------------- the filter lists

def _items(kind, names):
    items = [(ALL, ALL, "")] + [(n, n, "") for n in names]
    _state["items"][kind] = items                     # Blender needs the list kept alive
    return items


def group_items(self, context):
    found, _problem = rows(context)
    return _items(GROUP, _choices(found, ALL, ALL)[0])


def subtype_items(self, context):
    found, _problem = rows(context)
    return _items(SUBTYPE, _choices(found, getattr(self, GROUP, ALL), ALL)[1])


def region_items(self, context):
    found, _problem = rows(context)
    return _items(REGION, _choices(found, getattr(self, GROUP, ALL), getattr(self, SUBTYPE, ALL))[2])


def _filter_changed(self, context):
    setattr(self, PAGE, 0)


def _group_changed(self, context):
    setattr(self, SUBTYPE, ALL)
    setattr(self, REGION, ALL)
    setattr(self, PAGE, 0)


def _subtype_changed(self, context):
    setattr(self, REGION, ALL)
    setattr(self, PAGE, 0)


# ---------------------------------------------------------------------- operators

class WW_OT_objects_refresh(bpy.types.Operator):
    bl_idname = "ww.objects_refresh"
    bl_label = "Refresh"
    bl_description = "Read the mesh catalog of the export again"

    def execute(self, context):
        map_objects.forget()
        found, problem = rows(context)
        self.report({"INFO"} if found else {"WARNING"}, "%d mesh(es) in the catalog" % len(found) if found else problem)
        return {"FINISHED"}


class WW_OT_objects_page(bpy.types.Operator):
    bl_idname = "ww.objects_page"
    bl_label = "Page"
    bl_description = "Show the previous or next page of meshes"
    delta: IntProperty(options={"SKIP_SAVE", "HIDDEN"})

    def execute(self, context):
        wm = context.window_manager
        shown, _problem, _total = visible_rows(context)
        last = max(0, -(-len(shown) // PAGE_SIZE) - 1)
        setattr(wm, PAGE, max(0, min(last, getattr(wm, PAGE) + self.delta)))
        return {"FINISHED"}


class WW_OT_objects_pick(bpy.types.Operator):
    bl_idname = "ww.objects_pick"
    bl_label = "Pick"
    bl_description = "Pick or unpick this mesh for Import Picked (Shift adds to the pick; a plain click picks only this one)"
    key: StringProperty(options={"SKIP_SAVE", "HIDDEN"})

    def invoke(self, context, event):
        picked = _state["picked"]
        if self.key in picked:
            picked.remove(self.key)
        elif event.shift:
            picked.append(self.key)
        else:
            picked[:] = [self.key]
        return {"FINISHED"}


class WW_OT_objects_clear(bpy.types.Operator):
    bl_idname = "ww.objects_clear"
    bl_label = "Clear Pick"
    bl_description = "Unpick every mesh"

    def execute(self, context):
        _state["picked"].clear()
        return {"FINISHED"}


class WW_OT_objects_import(AfterDialog, bpy.types.Operator):
    bl_idname = "ww.objects_import"
    bl_label = "Import Picked"
    bl_description = ("Import the picked meshes at the 3D cursor, side by side: plain meshes as objects, foliage as one "
                      "point object per mesh set (copies cost one mesh; use Scatter for more)")
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once
    key: StringProperty(options={"SKIP_SAVE", "HIDDEN"})

    def progress_name(self, context):
        return "the objects"

    def steps(self, context):
        keys = [self.key] if self.key else list(_state["picked"])
        found, problem = rows(context)
        chosen = [_state["rows"][k] for k in keys if k in _state["rows"]]
        if not chosen:
            self.report({"WARNING"}, "Pick a mesh first" if found else problem)
            return {"CANCELLED"}
        batch, message = yield from map_objects_import.import_steps(chosen, context.scene, context,
                                                                    export_root(context))
        if batch is None:
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        self.report({"INFO"}, message)
        return {"FINISHED"}


class WW_OT_objects_remove(bpy.types.Operator):
    bl_idname = "ww.objects_remove"
    bl_label = "Remove Import"
    bl_description = "Remove this import: its objects and shadow proxies, and the meshes and materials nothing else uses"
    bl_options = {"REGISTER", "UNDO"}
    batch: StringProperty(options={"SKIP_SAVE", "HIDDEN"})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        collection = bpy.data.collections.get(self.batch)
        if collection is None or not collection.get(map_objects_import.BATCH_TAG):
            self.report({"WARNING"}, "No object import named %s" % self.batch)
            return {"CANCELLED"}
        objects, meshes = map_objects_import.remove_batch(context.scene, collection)
        self.report({"INFO"}, "Removed %d object(s) and %d mesh(es) nothing else uses" % (objects, meshes))
        return {"FINISHED"}


def active_foliage(context):
    obj = context.active_object
    return obj if map_objects_scatter.is_scatterable(obj) else None


class _FoliageOperator:
    @classmethod
    def poll(cls, context):
        return active_foliage(context) is not None


class WW_OT_objects_scatter(_FoliageOperator, bpy.types.Operator):
    bl_idname = "ww.objects_scatter"
    bl_label = "Scatter"
    bl_description = ("Add copies to the active foliage object: inside a circle round the 3D cursor, or over the "
                      "surface of the other selected meshes. Copies are points of the one object, so they cost no "
                      "extra mesh or material")
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Where", items=(("CURSOR", "Circle at Cursor", "A circle round the 3D cursor, dropped onto what lies below"),
                                            ("SURFACE", "Selected Surface", "Over the surface of the other selected meshes")),
                       default="CURSOR")
    radius: FloatProperty(name="Radius", default=5.0, min=0.0, soft_max=100.0, unit="LENGTH")
    count: IntProperty(name="Count", default=20, min=1, max=map_objects_scatter.MAX_POINTS)
    seed: IntProperty(name="Seed", default=1, min=0)
    scale_min: FloatProperty(name="Smallest", default=0.8, min=0.01, soft_max=3.0)
    scale_max: FloatProperty(name="Largest", default=1.2, min=0.01, soft_max=3.0)
    spin: BoolProperty(name="Random Rotation", default=True, description="Turn each copy by a random angle")
    align: BoolProperty(name="Align to Ground", default=False, description="Stand each copy along the ground's slope")
    replace: BoolProperty(name="Replace Earlier Copies", default=False,
                          description="Keep one copy and scatter the rest again")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        obj = active_foliage(context)
        surfaces = [o for o in context.selected_objects if o is not obj and o.type == "MESH"
                    and o.get(map_objects_scatter.OBJECT_TAG) is None]
        if self.mode == "SURFACE" and not surfaces:
            self.report({"WARNING"}, "Select the mesh to scatter over together with the foliage object")
            return {"CANCELLED"}
        if self.replace:
            map_objects_scatter.reset_to_one(obj)
        added = map_objects_scatter.scatter(
            context.scene, context.evaluated_depsgraph_get(), obj, self.mode, context.scene.cursor.location.copy(),
            self.radius, self.count, self.seed, (self.scale_min, self.scale_max), self.spin, self.align, surfaces)
        self.report({"INFO"}, "Added %d cop%s; %d in all" % (added, "y" if added == 1 else "ies", len(obj.data.vertices)))
        return {"FINISHED"}


class WW_OT_objects_add_copy(_FoliageOperator, bpy.types.Operator):
    bl_idname = "ww.objects_add_copy"
    bl_label = "Add at Cursor"
    bl_description = "Add one copy to the active foliage object at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = active_foliage(context)
        added = map_objects_scatter.scatter(context.scene, context.evaluated_depsgraph_get(), obj, "CURSOR",
                                            context.scene.cursor.location.copy(), 0.0, 1, len(obj.data.vertices),
                                            (0.9, 1.1), True, False)
        self.report({"INFO"}, "Added %d cop%s" % (added, "y" if added == 1 else "ies"))
        return {"FINISHED"}


class WW_OT_objects_reset(_FoliageOperator, bpy.types.Operator):
    bl_idname = "ww.objects_reset"
    bl_label = "Reset to One Copy"
    bl_description = "Keep one copy of the active foliage object, at the 3D cursor, and take the rest away"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        removed = map_objects_scatter.reset_to_one(active_foliage(context), context.scene.cursor.location)
        self.report({"INFO"}, "Took away %d cop%s" % (removed, "y" if removed == 1 else "ies"))
        return {"FINISHED"}


class WW_OT_objects_mark_asset(bpy.types.Operator):
    bl_idname = "ww.objects_mark_asset"
    bl_label = "Mark as Asset"
    bl_description = ("Mark the selected imported objects as assets, with their catalog picture and tags, so they "
                      "show in Blender's asset browser once the file is in an asset library")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(o.get(map_objects_scatter.OBJECT_TAG) is not None for o in context.selected_objects)

    def execute(self, context):
        from ..library import asset_library
        root = export_root(context)
        done = 0
        for obj in context.selected_objects:
            info = obj.get(map_objects_import.INFO_TAG)
            if obj.get(map_objects_scatter.OBJECT_TAG) is None or info is None:
                continue
            info = info.to_dict() if hasattr(info, "to_dict") else dict(info)
            if obj.asset_data is None:
                obj.asset_mark()
            for tag in (info.get("group"), info.get("subtype"), info.get("region")):
                if tag:
                    obj.asset_data.tags.new(str(tag), skip_if_exists=True)
            obj.asset_data.description = info.get("name", "")
            path = map_objects.thumbnail_path(map_objects.Row(info.get("name", ""), {"thumbnail": info.get("thumbnail")}),
                                              root)
            tile = asset_library.picture_tile(path) if path is not None else None
            if tile is not None:
                preview = obj.preview_ensure()
                preview.image_size = (asset_library.PREVIEW_SIZE, asset_library.PREVIEW_SIZE)
                preview.image_pixels_float.foreach_set(tile.ravel())
            done += 1
        self.report({"INFO"}, "Marked %d object(s) as assets" % done)
        return {"FINISHED"} if done else {"CANCELLED"}


CLASSES = (WW_OT_objects_refresh, WW_OT_objects_page, WW_OT_objects_pick, WW_OT_objects_clear, WW_OT_objects_import,
           WW_OT_objects_remove, WW_OT_objects_scatter, WW_OT_objects_add_copy, WW_OT_objects_reset,
           WW_OT_objects_mark_asset)


def register():
    import bpy.utils.previews
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _state["previews"] = bpy.utils.previews.new()
    wm = bpy.types.WindowManager
    setattr(wm, GROUP, EnumProperty(name="Group", items=group_items, update=_group_changed))
    setattr(wm, SUBTYPE, EnumProperty(name="Type", items=subtype_items, update=_subtype_changed))
    setattr(wm, REGION, EnumProperty(name="Region", items=region_items, update=_filter_changed))
    setattr(wm, SEARCH, StringProperty(name="Search", description="Search by name, package, group, type or region",
                                       options={"TEXTEDIT_UPDATE", "SKIP_SAVE"}, update=_filter_changed))
    setattr(wm, PAGE, IntProperty(name="Page", default=0, min=0, options={"SKIP_SAVE"}))


def unregister():
    import bpy.utils.previews
    if _state["previews"] is not None:
        bpy.utils.previews.remove(_state["previews"])
        _state["previews"] = None
    wm = bpy.types.WindowManager
    for name in (PAGE, SEARCH, REGION, SUBTYPE, GROUP):
        if hasattr(wm, name):
            delattr(wm, name)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
