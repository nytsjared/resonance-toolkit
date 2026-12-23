"""Expression presets: one of the game's expression clips, held on the face.

The game's expressions are clips that key shape-key curves only; none of them moves a face bone. Each ramps to a
pose and holds it, so a preset is every curve's last value.

**Which clips.** The shared faces in `Sequence/SequenceAnim/DefaultFace` (Angry, Happy, Sad ...; their key names are
the same on every character of a generation), then the character's own: the `Expression` folder of the character's
own folder, of its story-NPC copy (`Character/NPC/RoleNPC/<body>/<Char>`) and of its dialogue clips
(`Sequence/SequenceAnim/DialogAnim/<body>/<Char>`). The folder is the character's folder name, or the names
`data/expression_folders.json` gives for it, compared without case. A clip found twice is listed once.

**Where the values go.** With Setup Face Panel done, every panel driver has one more input, `preset`, that reads the
panel armature's `ww_face_preset` group: the key is what the slider gives plus that. A preset writes its values there
and puts the panel's sliders back at rest, so the clip comes out exact and the sliders still move the face on top.
Two keys that share one slider (Smile and Ennui on a mouth corner) can both be set that way, which a slider alone
cannot do. The game's expression clips key the combined brow and eye keys; where the panel drives only their halves,
the value goes on both halves, which never share a vertex, so together they are the combined key. A key no driver
drives (the bangs, a face without the panel) takes the value directly.

The keys stop at `slider_min`, which the panel keeps at 0 so a slider's other side cannot leak in, so a negative
value in a clip is lost; the report lists each one. A curve no part of the face has a key for is skipped and listed.
"""

from pathlib import Path

import bpy
from mathutils import Quaternion

from ..core import kinds
from . import face_curves, face_panel, face_split

CONTENT = "Client/Content/Aki"
SHARED = "Sequence/SequenceAnim/DefaultFace"
OWN = ("Character/Role", "Character/NPC/RoleNPC", "Sequence/SequenceAnim/DialogAnim")
FOLDER = "Expression"
SUFFIX = face_curves.SUFFIX
ALIASES = Path(__file__).resolve().parents[1] / "data" / "expression_folders.json"

NAME = "ww_face_preset_name"        # on the character's armature: the preset on the face
DIRECT = "ww_face_preset_direct"    # on a mesh: the keys a preset set directly, to clear them
SMALL = 1e-4


# ---------------------------------------------------------------------- the clips

def character_folder(armature):
    """`Zanni` for a model under `Character/Role/<body>/Zanni/...`, or None."""
    from ..importer import finish
    model = finish.model_of(armature)
    if model is None:
        return None, None
    parts = Path(model).parts
    for i in range(len(parts) - 3):
        if parts[i].lower() == "character" and parts[i + 1].lower() == "role":
            return model, parts[i + 3]
    return model, None


def folder_names(folder):
    aliases = (kinds.read_json(ALIASES) or {}).get("folders") or {}
    return [folder] + list(aliases.get(folder.lower()) or [])


def own_folders(base, names):
    """Every `<base>/<own>/<body>/<name>/Expression` folder, the names compared without case."""
    wanted = {n.lower() for n in names}
    found = []
    for own in OWN:
        top = base / own
        if not top.is_dir():
            continue
        for body in sorted(p for p in top.iterdir() if p.is_dir()):
            for child in sorted(p for p in body.iterdir() if p.is_dir()):
                if child.name.lower() in wanted and (child / FOLDER).is_dir():
                    found.append(child / FOLDER)
    return found


_listed = {}


def clips(armature):
    """[(path, label, where)]: the shared faces, then the character's own clips. Empty without an export."""
    from ..core import prefs
    model, folder = character_folder(armature)
    root = prefs.export_root(model) if model is not None else None
    if root is None:
        return []
    key = (str(root), folder)
    if key in _listed:
        return _listed[key]
    base = Path(root) / CONTENT
    found, seen = [], set()
    shared = base / SHARED
    for path in sorted(shared.glob("*" + SUFFIX)) if shared.is_dir() else []:
        found.append((path, path.stem, "shared"))
        seen.add(path.stem.lower())
    for expression in own_folders(base, folder_names(folder)) if folder else []:
        for path in sorted(expression.rglob("*" + SUFFIX)):
            if path.stem.lower() not in seen:
                seen.add(path.stem.lower())
                found.append((path, path.stem, expression.relative_to(base).as_posix()))
    _listed[key] = found
    return found


def values(path):
    """{curve: its last value} of an expression clip, or (None, problem)."""
    dto, problem = face_curves.read(path)
    if dto is None:
        return None, problem
    held = {}
    for curve in dto.curves:
        if curve.keys:
            held[curve.name] = float(max(curve.keys, key=lambda k: k.frame).value)
    return held, ""


# ---------------------------------------------------------------------- the face

def panel_of(meshes):
    """The armature the face panel's drivers read on these meshes, or None."""
    for mesh in meshes:
        data = mesh.data.shape_keys.animation_data
        for curve in (data.drivers if data is not None else []):
            for variable in curve.driver.variables:
                target = variable.targets[0].id
                if (variable.type == "TRANSFORMS" and isinstance(target, bpy.types.Object)
                        and target.type == "ARMATURE" and face_panel.MARKER in target.data.bones):
                    return target
    return None


def drivers_of(mesh):
    """{key: driver} of the panel drivers on a mesh."""
    data = mesh.data.shape_keys.animation_data
    found = {}
    for curve in (data.drivers if data is not None else []):
        if curve.data_path.startswith('key_blocks["') and curve.data_path.endswith('"].value'):
            found[curve.data_path[len('key_blocks["'):-len('"].value')]] = curve.driver
    return found


def targets(curve, blocks, driven):
    """The keys a curve goes on: its own when driven, else both driven halves, else its own key, else none."""
    if curve in driven:
        return [curve]
    left, right = face_split.halves(curve)
    if left in driven and right in driven:
        return [left, right]
    return [curve] if curve in blocks else []


def rest(target):
    """The panel's sliders back at rest."""
    for bone in face_panel.controls():
        pose = target.pose.bones.get(bone)
        if pose is None:
            continue
        pose.location = (0.0, 0.0, 0.0)
        pose.scale = (1.0, 1.0, 1.0)
        pose.rotation_quaternion = Quaternion()
        pose.rotation_euler = (0.0, 0.0, 0.0)
        pose.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)


def clear_direct(meshes):
    for mesh in meshes:
        blocks = mesh.data.shape_keys.key_blocks
        for name in mesh.get(DIRECT) or []:
            if name in blocks:
                blocks[name].value = 0.0
        if DIRECT in mesh:
            del mesh[DIRECT]


def refresh(target, meshes):
    if target is not None:
        target.update_tag()
    for mesh in meshes:
        mesh.data.shape_keys.update_tag()
        mesh.update_tag()
    bpy.context.view_layer.update()


def apply(armature, path, lines):
    """Hold an expression clip's last values on the character's face. Returns False when nothing was set."""
    held, problem = values(path)
    if held is None:
        lines.append(problem)
        return False
    meshes = face_curves.meshes(armature)
    if not meshes:
        lines.append("%s has no mesh with shape keys" % armature.name)
        return False
    target = panel_of(meshes)
    clear_direct(meshes)
    group = None
    if target is not None:
        face_panel.preset_group(target)
        group = target[face_panel.PRESET_GROUP]
        for name in list(group.keys()):
            group[name] = 0.0
        rest(target)
    by_panel, direct, lost, used = set(), set(), {}, set()
    for mesh in meshes:
        blocks = mesh.data.shape_keys.key_blocks
        # Only the panel's own keys take the preset input: another driver on the mesh has no preset value to read.
        driven = {key: driver for key, driver in drivers_of(mesh).items() if key in group} \
            if target is not None else {}
        for name, driver in driven.items():
            face_panel.preset_input(driver, target, name)
        set_here = []
        for curve, value in held.items():
            for name in targets(curve, blocks, driven):
                used.add(curve)
                block = blocks[name]
                if value < block.slider_min - SMALL or value > block.slider_max + SMALL:
                    lost[name] = value
                shows = abs(value) > SMALL
                if name in driven:
                    group[name] = value
                    if shows:
                        by_panel.add(name)
                else:
                    block.value = value
                    set_here.append(name)
                    if shows:
                        direct.add(name)
        if set_here:
            mesh[DIRECT] = set_here
    refresh(target, meshes)
    armature[NAME] = Path(path).stem
    skipped = sorted(c for c in held if c not in used and abs(held[c]) > SMALL)
    lines.append("%s: %d key(s) through the face panel, %d set directly%s" % (
        Path(path).stem, len(by_panel), len(direct),
        ", sliders put back at rest" if target is not None else " (no face panel)"))
    if lost:
        lines.append("outside the keys' range, so held at its end: %s" % ", ".join(
            "%s %.2f" % (n, v) for n, v in sorted(lost.items())))
    if skipped:
        lines.append("no key on this face for: %s" % ", ".join(skipped))
    return bool(used)


def clear(armature):
    """Take the preset off: its panel inputs to 0, the keys it set directly to 0."""
    meshes = face_curves.meshes(armature)
    target = panel_of(meshes)
    if target is not None and face_panel.PRESET_GROUP in target:
        group = target[face_panel.PRESET_GROUP]
        for name in list(group.keys()):
            group[name] = 0.0
    clear_direct(meshes)
    if NAME in armature:
        del armature[NAME]
    refresh(target, meshes)
