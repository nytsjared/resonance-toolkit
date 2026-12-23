"""A text widget per label bone.

The controls that sit in rows rather than where they act (`face_build.LABELLED`) each get a
label bone above them, and this gives it its text: a font curve converted to a mesh with
`bpy.data.meshes.new_from_object` and used as the label bone's custom shape. If that fails
the label bone keeps no text and the report lists it.

The text goes on its own bone, not the control's. A bone carries one custom shape, and the
control's shape (`face_widgets`) is what shows whether it is one-sided, two-sided or a pad;
hanging the text on it would trade that for the name, and the user needs both.

The label says the control's base name (`face_names`), so `P_M_Stretch_L` and
`P_M_Stretch_R` both read `Stretch`.

Widgets go in `WGT_<Char>` beside Rigify's own.
"""

import bpy

WIDGET_PREFIX = "WGT_"
LABEL_PREFIX = "WGT_Face_"
# Font size as a fraction of the travel.
TEXT_SIZE = 0.9
FONT = None


def collection(character):
    """`WGT_<Char>`, made if it is not there, linked so the widgets evaluate."""
    name = WIDGET_PREFIX + character
    found = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if found.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(found)
    return found


def text_mesh(text, size):
    """A font curve converted to a mesh, or None if Blender would not make one.

    The temporary object has to be linked before `new_from_object`: the evaluated
    copy is what carries the tessellated text, and an unlinked object has none.
    """
    curve = bpy.data.curves.new(LABEL_PREFIX + text, type="FONT")
    curve.body = text
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.size = size
    if FONT is not None:
        curve.font = FONT

    temporary = bpy.data.objects.new(LABEL_PREFIX + text, curve)
    bpy.context.scene.collection.objects.link(temporary)
    mesh = None
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        made = bpy.data.meshes.new_from_object(temporary.evaluated_get(depsgraph))
        if made is not None and len(made.vertices):
            made.name = LABEL_PREFIX + text
            mesh = made
        elif made is not None:
            bpy.data.meshes.remove(made)
    except RuntimeError:
        mesh = None
    finally:
        bpy.data.objects.remove(temporary, do_unlink=True)
        bpy.data.curves.remove(curve)
    return mesh


def widget(text, size, target, character=""):
    """The object a label bone uses as its custom shape; each character has its own, sized for its own head."""
    name = LABEL_PREFIX + (character + "_" if character else "") + text
    existing = bpy.data.objects.get(name)
    if existing is not None:
        return existing
    mesh = text_mesh(text, size)
    if mesh is None:
        return None
    mesh.name = name
    made = bpy.data.objects.new(name, mesh)
    target.objects.link(made)
    made.hide_viewport = True
    made.hide_render = True
    return made


def apply(rig, character, labels, size, report=None):
    """Give each label bone its text widget. Returns (done, names that fell back)."""
    target = collection(character)
    done, fell_back = 0, []
    for bone_name, text in sorted(labels.items()):
        pose = rig.pose.bones.get(bone_name)
        if pose is None:
            continue
        shape = widget(text, size, target, character)
        if shape is None:
            fell_back.append(text)
            continue
        pose.custom_shape = shape
        pose.use_custom_shape_bone_size = False
        done += 1

    if report is not None:
        report.note("%d slider label(s) as text widgets in %s"
                    % (done, target.name))
        if fell_back:
            report.warn("rig", "%d label(s) could not be made into a text widget "
                               "and are left as plain bones: %s"
                        % (len(fell_back), ", ".join(sorted(fell_back)[:6])))
    return done, fell_back
