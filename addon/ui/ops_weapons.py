"""The weapon operators: attach a character's weapon or Hulu (selected, or imported for it), and detach them."""

import bpy
from bpy.props import EnumProperty

from ..core import package, pipeline, prefs, report
from ..rig import weapons
from . import selection


NO_CHARACTER = "Select the character (and the weapon or Terminal model, when it is already imported)"


def chosen(context):
    """(character armature or None, [weapon roots], [Hulu roots]) from the selection."""
    objects = list(getattr(context, "selected_objects", None) or []) + [getattr(context, "active_object", None)]
    # The file's one playable character stands in only when nothing selected belongs to a model: a selected monster
    # must not send the weapon to someone else.
    from ..states import state_list
    owned = any(o is not None and state_list.character_of(o) is not None for o in objects)
    return weapons.sort_selection(objects, None if owned else selection.chosen_character())


def missing_file(character):
    """The reason when the character's export has no weapon file, else None."""
    data, _entry = weapons.entry_of(character)
    return weapons.MISSING if data is None else None


def no_file_anywhere():
    """True when no imported model's export has the weapon file (so nothing could be offered)."""
    from ..importer import finish
    models = [o for o in bpy.data.objects if finish.MODEL_PROPERTY in o]
    return bool(models) and all(weapons.load(weapons.model_of(o)) is None for o in models)


def import_model(context, path, run_report):
    """Run Setup on one model, Import Blueprint Meshes off. Returns its root object (the armature), or None."""
    addon_prefs = prefs.get(context)
    if addon_prefs is None:
        run_report.warn("setup", package.PRODUCT + " is not registered as an add-on")
        return None
    scene = context.scene
    ctx = pipeline.new_context(
        model_path=str(path), shader_blend=prefs.blend_choice(package.SHADER, context),
        export_root_override=addon_prefs.export_root_override,
        compendium_blend=prefs.blend_choice(package.COMPENDIUM, context))
    ctx.import_related = False
    ctx.place_cues = False
    ctx.import_kpose = False
    ctx.animate_materials = bool(getattr(scene, "ww_animate_materials", False))
    ctx.material_age = getattr(scene, "ww_material_age", "SPAWN")
    ctx.decal_age = float(getattr(scene, "ww_decal_age", 0.4663))
    try:
        pipeline.run(ctx, verbose=False)
    except (pipeline.PreCheckFailed, pipeline.SetupError) as failure:
        run_report.warn("setup", "%s: %s" % (path.name, failure))
        return None
    if ctx.armature is None:
        run_report.warn("setup", "%s came in without an armature, so it is not attached" % path.name)
    return ctx.armature


def reselect(context, armature):
    """The character active again after the imports, which leave their own armature selected."""
    view_layer = context.view_layer
    target = armature
    from ..rig import rig_generate, skeleton
    rig = rig_generate.existing(skeleton.character_of(armature))
    if rig is not None and rig.name in view_layer.objects:
        target = rig            # the imported armature is hidden under a generated rig
    for obj in view_layer.objects:
        obj.select_set(False)
    if target.name in view_layer.objects and target.visible_get():
        target.select_set(True)
    view_layer.objects.active = target if target.name in view_layer.objects else view_layer.objects.active


# The enum's items must outlive the call that builds them.
_ITEMS = []


def weapon_items(self, context):
    character, _weapons, _hulus = chosen(context)
    data, entry = weapons.entry_of(character) if character is not None else (None, None)
    items = []
    if entry is not None:
        for key, name, trial, default in weapons.weapon_list(data, entry):
            label = name + (" (default)" if default else "")
            items.append((key, label, "%s%s, id %s" % ("Trial weapon: " if trial else "", name, key)))
    _ITEMS[:] = items or [("NONE", "No weapons", "No weapon list for the selection")]
    return _ITEMS


class WW_OT_attach_weapon(bpy.types.Operator):
    """Attach a weapon to the selected character, drawn, on its battle sockets at the character's weapon scale: the selected weapon model, or the weapon picked from the list (imported for it)"""

    bl_idname = "ww.attach_weapon"
    bl_label = "Attach Weapon"
    bl_options = {"REGISTER", "UNDO"}

    weapon: EnumProperty(name="Weapon", items=weapon_items,
                         description="A weapon of the character's type, imported and attached when no weapon model "
                                     "is selected")

    @classmethod
    def poll(cls, context):
        character, roots, _hulus = chosen(context)
        if character is None:
            cls.poll_message_set(weapons.MISSING if no_file_anywhere() else NO_CHARACTER)
            return False
        missing = missing_file(character)
        if missing:
            cls.poll_message_set(missing)
            return False
        data, entry = weapons.entry_of(character)
        name = weapons.character_name(character)
        for root in roots:
            reason = weapons.refusal(data, entry, root, name)
            if reason:
                cls.poll_message_set(reason)
                return False
        return True

    def invoke(self, context, event):
        _character, roots, _hulus = chosen(context)
        if roots:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        character, roots, _hulus = chosen(context)
        if character is None:
            self.report({"ERROR"}, NO_CHARACTER)
            return {"CANCELLED"}
        data, entry = weapons.entry_of(character)
        name = weapons.character_name(character)
        run_report = report.Report()
        lines, chosen_pieces = [], None
        if roots:
            for root in roots:
                reason = weapons.refusal(data, entry, root, name)
                if reason:
                    self.report({"ERROR"}, reason)
                    return {"CANCELLED"}
        else:
            # Read once: the list is built from the selection, which each import changes.
            picked = str(self.weapon)
            record = weapons.weapon_record(data, picked)
            if record is None or picked not in {k for k, *_r in weapons.weapon_list(data, entry)}:
                self.report({"ERROR"}, "pick a weapon of %s's type" % name)
                return {"CANCELLED"}
            chosen_pieces = []
            for index, piece in enumerate(record.get("pieces") or []):
                path = weapons.model_file(character, piece.get("mesh"))
                if path is None or not path.is_file():
                    lines.append("%s is not in the export" % (piece.get("mesh") or "").rsplit("/", 1)[-1])
                    continue
                root = import_model(context, path, run_report)
                if root is not None:
                    roots.append(root)
                    chosen_pieces.append((picked, index))
            if not roots:
                self.report({"ERROR"}, "; ".join(lines + [m for _c, m in run_report.warnings]) or "nothing imported")
                return {"CANCELLED"}
        done = weapons.attach_weapon(character, roots, name, lines, chosen_pieces)
        reselect(context, character)
        return self.finish(lines + [m for _c, m in run_report.warnings], done)

    def finish(self, lines, done):
        for line in lines:
            print("WW Weapons: " + line)
        self.report({"INFO"} if done else {"WARNING"}, "; ".join(lines) or "nothing attached")
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_attach_hulu(bpy.types.Operator):
    """Attach a Terminal to the selected character on its Terminal socket: the selected Terminal model, or the character's faction model (imported for it). Attached even where the game hides it"""

    bl_idname = "ww.attach_hulu"
    bl_label = "Attach Terminal"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        character, _roots, _hulus = chosen(context)
        if character is None:
            cls.poll_message_set(weapons.MISSING if no_file_anywhere() else NO_CHARACTER)
            return False
        missing = missing_file(character)
        if missing:
            cls.poll_message_set(missing)
            return False
        return True

    def execute(self, context):
        character, _roots, hulus = chosen(context)
        if character is None:
            self.report({"ERROR"}, NO_CHARACTER)
            return {"CANCELLED"}
        _data, entry = weapons.entry_of(character)
        name = weapons.character_name(character)
        run_report = report.Report()
        lines = []
        root = hulus[0] if hulus else None
        if root is None:
            path = weapons.model_file(character, (entry.get("hulu") or {}).get("mesh"))
            if path is None or not path.is_file():
                self.report({"ERROR"}, "%s's Terminal model is not in the export" % name)
                return {"CANCELLED"}
            root = import_model(context, path, run_report)
            if root is None:
                self.report({"ERROR"}, "; ".join(m for _c, m in run_report.warnings) or "nothing imported")
                return {"CANCELLED"}
        done = weapons.attach_hulu(character, root, name, lines)
        reselect(context, character)
        lines += [m for _c, m in run_report.warnings]
        for line in lines:
            print("WW Weapons: " + line)
        self.report({"INFO"} if done else {"WARNING"}, "; ".join(lines))
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_detach_weapon(bpy.types.Operator):
    """Detach the selected weapon pieces or Terminal (or, with only the character selected, everything attached to it), leaving them where they are"""

    bl_idname = "ww.detach_weapon"
    bl_label = "Detach Weapon"
    bl_options = {"REGISTER", "UNDO"}

    @staticmethod
    def targets(context):
        character, roots, hulus = chosen(context)
        picked = [r for r in roots + hulus if r.get(weapons.WEAPON) is not None and r.parent is not None]
        if picked:
            return picked
        return weapons.attached(character) if character is not None else []

    @classmethod
    def poll(cls, context):
        if not cls.targets(context):
            cls.poll_message_set("Select an attached weapon or Terminal, or its character")
            return False
        return True

    def execute(self, context):
        found = self.targets(context)
        for root in found:
            weapons.detach(root)
        self.report({"INFO"}, "detached %s" % ", ".join(r.name for r in found))
        return {"FINISHED"}


CLASSES = (WW_OT_attach_weapon, WW_OT_attach_hulu, WW_OT_detach_weapon)
