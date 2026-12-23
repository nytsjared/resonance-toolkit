"""Character Shading Tools > Mipmap Level: one character's textures at a smaller mip.

The export can write a texture's mips beside it: `T_..._D_MIP0.png` (the full size, the same
image as `T_..._D.png`) down to `T_..._D_MIP11.png`. Level N points each of the character's
images at its `_MIP<N>` file; a texture that stops before N takes its last one (Lupa's `_HM`
has only MIP0, her `_D` goes to MIP11). Off (0) points it back at the original file.

Only the selected character: the images its own materials reach, and any other image loaded
from its model folder (a state's textures that Switch State is not showing). An image another
character also uses (a second copy of the character, a shared texture file) is left alone, and
goes back to its original file only once every character using it is Off. The level is kept
on the armature. An image with no mips beside it is left alone; a character with none at all
gets "No mipmaps detected in the folder".

The image datablock stays: its name, colour space and every node using it are untouched, only
its file changes. The original path is kept on the image (`ww_mip_base`).
"""

import re
from pathlib import Path

import bpy

LEVEL_PROPERTY = "ww_mip_level"
BASE_PROPERTY = "ww_mip_base"
MAX_LEVEL = 11
OFF = 0
NO_MIPS = "No mipmaps detected in the folder"
MIP_FILE = re.compile(r"^(?P<stem>.+)_MIP(?P<level>\d+)$", re.IGNORECASE)


def label(level):
    return "Off" if level == OFF else str(level)


def level_of(armature):
    return int(armature.get(LEVEL_PROPERTY, OFF)) if armature is not None else OFF


def base_path(image):
    """The original file an image was loaded from, before any mip was chosen."""
    if BASE_PROPERTY in image:
        return Path(image[BASE_PROPERTY])
    if not image.filepath or image.packed_file is not None:
        return None
    return Path(bpy.path.abspath(image.filepath, library=image.library))


def mips_of(base):
    """{level: path} of the `_MIP<n>` files beside `base`."""
    found = {}
    if base is None or not base.parent.is_dir():
        return found
    prefix = (base.stem + "_MIP").lower()
    for candidate in base.parent.glob(base.stem + "_MIP*" + base.suffix):
        match = MIP_FILE.match(candidate.stem)
        if match and candidate.stem.lower().startswith(prefix):
            found[int(match.group("level"))] = candidate
    return found


def images_of_character(armature):
    """The character's images: what its meshes' materials reach, and anything loaded from
    its model folder."""
    from ..states import state_switch
    from . import texture_limit
    materials = []
    for obj in bpy.data.objects:
        if obj.type == "MESH" and (obj.parent == armature or any(
                m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)):
            materials += [slot.material for slot in obj.material_slots]
    found = set(texture_limit.images_in_use(materials))
    model = state_switch.model_path_of(armature)
    if model is not None:
        folder = model.parent.resolve()
        for image in bpy.data.images:
            path = base_path(image)
            try:
                if path is not None and path.parent.resolve() == folder:
                    found.add(image)
            except OSError:
                continue
    return sorted(found, key=lambda image: image.name)


def shared_images(armature):
    """{image: [other character armatures]} of the images other characters reach too."""
    from ..importer import finish
    found = {}
    for other in bpy.data.objects:
        if other.type != "ARMATURE" or other == armature or finish.MODEL_PROPERTY not in other:
            continue
        for image in images_of_character(other):
            found.setdefault(image, []).append(other)
    return found


def apply(armature, level):
    """Point the character's images at mip `level` (0: the originals). Returns
    (images changed, images with mips). Records the level on the armature."""
    changed, with_mips = 0, 0
    shared = shared_images(armature)
    for image in images_of_character(armature):
        base = base_path(image)
        mips = mips_of(base)
        if not mips:
            continue
        with_mips += 1
        others = shared.get(image)
        if others and (level != OFF or any(level_of(o) != OFF for o in others)):
            continue                    # another character uses it too: its level is not this character's to set
        if level == OFF:
            wanted = base
        else:
            wanted = mips[max(n for n in mips if n <= level)] if any(n <= level for n in mips) \
                else mips[min(mips)]
        if BASE_PROPERTY not in image:
            image[BASE_PROPERTY] = str(base)
        current = Path(bpy.path.abspath(image.filepath, library=image.library))
        if current == wanted:
            continue
        image.filepath = str(wanted)
        image.reload()
        changed += 1
        if level == OFF:
            del image[BASE_PROPERTY]
    armature[LEVEL_PROPERTY] = level
    return changed, with_mips
