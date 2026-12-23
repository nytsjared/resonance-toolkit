"""Load the textures the routing plan needs, once each, and set their image settings."""

import os
from pathlib import Path

import bpy

from . import colorspace, routing
from ..core import json_read

SRGB = colorspace.SRGB
NON_COLOR = colorspace.NON_COLOR
ALPHA_MODE = "CHANNEL_PACKED"


def key(path):
    """A dict key for a file path that survives Windows' case-insensitivity."""
    return os.path.normcase(os.path.abspath(str(path)))


# ------------------------------------------------------------------------ colour space

def own_colorspace(image_path):
    """The colour space the texture's own JSON gives, or None when there is no JSON beside the image.

    `SRGB` (absent means true, as the engine omits defaults), unless the compression setting or pixel format forces
    linear. The object read is the one whose `Type` is `Texture2D`, **not** the first in the list: plenty of these
    files hold an `OodleTextureStorageProviderFactory` first, with no `Properties`, and reading it would turn every
    normal map and mask into sRGB.
    """
    json_path = Path(image_path).with_suffix(".json")
    if not json_path.is_file():
        return None
    entry = colorspace.texture_entry(json_read.load(json_path))
    if entry is None:
        return None
    return colorspace.effective_colorspace(entry)


def fallback_colorspace(stem):
    """The name rule used when the texture has no JSON."""
    return colorspace.name_rule(stem)


# Which step of the colour-space lookup answered.
OWN_JSON, NAME_RULE = 1, 2


def lookup(image_path):
    """The texture's colour space as (colour space, step): its own JSON, else the name rule."""
    image_path = Path(image_path)
    space = own_colorspace(image_path)
    if space is not None:
        return space, OWN_JSON
    return fallback_colorspace(image_path.stem), NAME_RULE


def _warn_once(report, category, message):
    if (category, message) not in report.warnings:
        report.warn(category, message)


def colorspace_for(image_path, report=None):
    """The texture's own JSON, else the name rule, which is reported once per texture."""
    space, step = lookup(image_path)
    if report is not None and step == NAME_RULE:
        _warn_once(report, "texture", "%s: colour space %s is the name rule's guess -- it has no texture JSON beside "
                                      "it (FModel's Write Missing Texture JSONs writes them for an older export)"
                   % (Path(image_path).name, space))
    return space


# -------------------------------------------------------------------------- volume textures

VOLUME_TYPE = "VolumeTexture"
ATLAS_SUFFIX = "_atlas.png"         # Essentials > Shader assets writes a volume texture's slices beside its JSON as this


def volume_atlas(written, export_root):
    """(atlas path, colour space) for a texture whose export JSON is a `VolumeTexture`, else None. The atlas is
    `<tex>_atlas.png` beside `<tex>.json` (it may be missing: the caller reports it); its colour space is the JSON's
    `SRGB` (absent means true, as the engine omits defaults), the file holding the bytes as stored."""
    if not written or export_root is None:
        return None
    base = Path(export_root) / json_read.clean_texture_path(written)
    json_path = base.parent / (base.name + ".json")
    data = json_read.load(json_path) if json_path.is_file() else None
    entry = next((e for e in data if isinstance(e, dict) and e.get("Type") == VOLUME_TYPE), None) \
        if isinstance(data, list) else None
    if entry is None:
        return None
    srgb = (entry.get("Properties") or {}).get("SRGB", True)
    return base.parent / (base.name + ATLAS_SUFFIX), SRGB if srgb else NON_COLOR


# -------------------------------------------------------------------------- the images

# An unset texture slot takes the master's default, as in the game.
# `T_DefaultColorWhite_D` is plain white; where no export holds the file, a 1x1 white image of
# that name stands in for it, never an empty node or a template's leftover.
WHITE_DEFAULT = "T_DefaultColorWhite_D"


def is_white_default(written):
    return bool(written) and json_read.clean_texture_path(written).rsplit("/", 1)[-1] \
        == WHITE_DEFAULT


def white_default():
    """The generated stand-in for `T_DefaultColorWhite_D`, made once per file."""
    image = bpy.data.images.get(WHITE_DEFAULT)
    if image is None:
        image = bpy.data.images.new(WHITE_DEFAULT, 1, 1, alpha=True)
        image.generated_color = (1.0, 1.0, 1.0, 1.0)
        set_colorspace(image, SRGB)
        set_alpha_mode(image, ALPHA_MODE)
    return image


def load_image(image_path, report=None):
    """One image per file. An image already pointing at the file is reused."""
    try:
        return bpy.data.images.load(str(image_path), check_existing=True)
    except RuntimeError as error:
        if report is not None:
            report.warn("texture", "%s could not be loaded: %s" % (image_path.name, error))
        return None


def set_colorspace(image, name):
    """Set an image's colour space when it differs. Each write updates every material that uses the image, which
    costs more the fuller the file is, and an image shared by many materials would be set once per material."""
    if image.colorspace_settings.name != name:
        image.colorspace_settings.name = name


def set_alpha_mode(image, mode):
    """Set an image's alpha mode when it differs (see `set_colorspace`)."""
    if image.alpha_mode != mode:
        image.alpha_mode = mode


def apply_settings(image, image_path, report=None, existing=False, matcap=False):
    """Alpha mode and colour space. `matcap`: the file goes into a `MatCapTex` node, which is
    sRGB whatever its JSON or the table says, and whoever loaded it -- a template's own matcap
    image included, which the shader .blend keeps Non-Color.

    Apart from that matcap colour space, applied to newly loaded images only. An image that was
    already in the file keeps what it has: the template's placeholders point at real files,
    they are set deliberately, and they win over the colour-space rule. Where they differ from
    what the rule would give -- `T_R2T1ShouanrenMd10011_Skin.png` arrives Non-Color where the
    rule makes it sRGB -- the difference is recorded and left alone.
    """
    if matcap:
        set_colorspace(image, SRGB)
        if not existing:
            set_alpha_mode(image, ALPHA_MODE)
        return image

    if existing:
        wanted = colorspace_for(image_path)
        differences = []
        if image.colorspace_settings.name != wanted:
            differences.append("colour space %s, the rule gives %s"
                               % (image.colorspace_settings.name, wanted))
        if image.alpha_mode != ALPHA_MODE:
            differences.append("alpha %s, the rule gives %s"
                               % (image.alpha_mode, ALPHA_MODE))
        if differences and report is not None:
            report.note("%s came with the template and keeps its own settings: %s"
                        % (image.name, "; ".join(differences)))
        return image

    set_colorspace(image, colorspace_for(image_path, report))
    set_alpha_mode(image, ALPHA_MODE)
    return image


def matcap_files(ctx):
    """The file keys the plan puts in any `MatCapTex` node: the game's matcaps (old shading,
    the glass lens, monsters) and the matcap atlases Essentials > Shader assets builds (new shading).
    All sRGB.
    """
    plan = routing.plan_for(ctx)
    return {key(nodes[routing.MATCAP_NODE]) for nodes in plan.local.values()
            if routing.MATCAP_NODE in nodes}


def ramp_files(ctx):
    """The ramps the plan puts in a new-template (`V2`) material's
    `Ramp` node are sRGB, whatever the table says. The template's own placeholder is not touched."""
    plan = routing.plan_for(ctx)
    return {key(nodes[RAMP_NODE]) for name, nodes in plan.local.items()
            if RAMP_NODE in nodes and plan.templates.get(name) == routing.NEW_CHARACTER}


RAMP_NODE = "Ramp"


def cube_files(ctx):
    """The cube atlases Essentials > Shader assets builds, as the plan puts them in a monster's
    `PBRCubeMap`: Non-Color float data, set by rule, never guessed from the name."""
    plan = routing.plan_for(ctx)
    return {key(nodes[routing.CUBE_NODE]) for name, nodes in plan.local.items()
            if routing.CUBE_NODE in nodes and plan.templates.get(name) == routing.MONSTER}


def wanted_files(ctx):
    """Every file the routing plan actually puts in a node, as {key: Path}.

    A texture that loses a slot conflict is not here: it never reaches a node, so loading
    it would leave an image nothing references.
    """
    return {key(path): path for path in routing.plan_for(ctx).files()}


def run(ctx):
    """Load every planned texture and set its image settings. Stores {file key: image} on the context."""
    ctx.images = {}
    # Images already in the file, by the file they point at. The template's
    # placeholders are real files, and several are ones a character also references.
    already = {key(bpy.path.abspath(image.filepath))
               for image in bpy.data.images if image.filepath}

    matcaps = matcap_files(ctx)
    ramps = ramp_files(ctx)
    cubes = cube_files(ctx)
    for file_key, path in wanted_files(ctx).items():
        image = load_image(path, ctx.report)
        if image is None:
            continue
        if file_key in cubes:
            set_colorspace(image, NON_COLOR)
            ctx.images[file_key] = image
            continue
        apply_settings(image, path, ctx.report, existing=file_key in already,
                       matcap=file_key in matcaps)
        if file_key in ramps and file_key not in already:
            set_colorspace(image, SRGB)
        ctx.images[file_key] = image
    return ctx.images
