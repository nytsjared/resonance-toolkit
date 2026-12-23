"""UEFormat, the extension that reads `.uemodel` and `.ueanim` files: finding it, parsing a file with its own
deserializer, and importing a model.

UEFormat is an extension, so its module name carries the repository it was installed into; it is found by trying the
usual names and every repository Blender knows.

A model is imported through UEFormat's importer directly, with the options the scene's UEFormat settings give, which is
all its import operator does. The operator call costs more than the import itself in a full scene: Blender brings the
scene up to date before every operator. When the importer is not where this module expects it (a UEFormat version
that moved it), the operator is used instead and the report says so.
"""

import importlib
from pathlib import Path

import bpy

CANDIDATES = (
    "bl_ext.user_default.io_scene_ueformat",
    "bl_ext.blender_org.io_scene_ueformat",
    "io_scene_ueformat",
)


def package():
    """UEFormat's package, whatever repository it was installed into. None if absent."""
    names = list(CANDIDATES)
    for repo in getattr(bpy.context.preferences.extensions, "repos", []):
        names.append("bl_ext.%s.io_scene_ueformat" % repo.module)
    for name in dict.fromkeys(names):
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
    return None


def module(name):
    """A module inside UEFormat (`importer.import_context`), or None when UEFormat or the module is missing."""
    found = package()
    if found is None:
        return None
    try:
        return importlib.import_module(found.__name__ + "." + name)
    except ImportError:
        return None


def parse(path):
    """A `.uemodel` / `.ueanim` file parsed by UEFormat's deserializer (its `parse_header` and `parse_body`).
    Raises when UEFormat is missing or cannot read the file."""
    context, reader = module("importer.import_context"), module("importer.archive.reader")
    if context is None or reader is None:
        raise ImportError("UEFormat is not installed")
    header, body = context.parse_header(reader.FArchiveReader(Path(path).read_bytes()))
    return context.parse_body(header, body)


def level_maker(path, scene=None):
    """Read a `.uemodel` once and return `make(level)`, which builds that level of detail with the UEFormat settings
    of `scene` (as `import_model` does), for files whose levels are all wanted. None when this UEFormat does not
    expose the pieces; `import_model` with `lod` does the same, reading the file each time."""
    context, options = module("importer.import_context"), module("options")
    space, model = module("importer.create.space"), module("importer.create.model")
    reader = module("importer.archive.reader")
    model_options = getattr(options, "UEModelOptions", None)
    if None in (context, space, model, reader, model_options) or not hasattr(model_options, "from_settings"):
        return None
    chosen = model_options.from_settings((scene or bpy.context.scene).uf_settings)
    header, body = context.parse_header(reader.FArchiveReader(Path(path).read_bytes()))
    dto = context.parse_body(header, body)
    space.to_blender_space(dto, header.file_version, chosen.scale_factor)

    def make(level):
        chosen.target_lod = level
        return model.create_model(dto, chosen, header.object_name)
    return make


def direct_available():
    """Whether this UEFormat exposes its importer, so a model can be imported without the operator."""
    context, options = module("importer.import_context"), module("options")
    model_options = getattr(options, "UEModelOptions", None)
    return getattr(context, "UEFormatImport", None) is not None and hasattr(model_options, "from_settings")


def import_object(path, scene=None, lod=None):
    """Import a `.uemodel` through UEFormat's importer with the UEFormat settings of `scene` (else the current
    scene's) and return the object it made (None when it made none). Use only when `direct_available()`."""
    context, options = module("importer.import_context"), module("options")
    chosen = options.UEModelOptions.from_settings((scene or bpy.context.scene).uf_settings)
    if lod is not None:
        chosen.target_lod = lod
    return context.UEFormatImport(chosen).import_file(Path(path))


def import_model(path, report=None, scene=None, lod=None):
    """Import a `.uemodel` with the UEFormat settings of `scene` (the one its settings were written on), else of the
    current scene. The operator fallback always reads the current scene's. `lod`: the level of detail to read, in
    place of the settings' own. Returns how: "direct" or "operator"."""
    context, options = module("importer.import_context"), module("options")
    importer = getattr(context, "UEFormatImport", None)
    model_options = getattr(options, "UEModelOptions", None)
    settings = (scene or bpy.context.scene).uf_settings
    if importer is not None and model_options is not None and hasattr(model_options, "from_settings"):
        chosen = model_options.from_settings(settings)
        if lod is not None:
            chosen.target_lod = lod
        importer(chosen).import_file(Path(path))
        return "direct"
    if report is not None and not getattr(report, "ueformat_operator_noted", False):
        report.warn("setup", "UEFormat's importer is not where the addon expects it, so models are imported through "
                             "its operator (slower in a full scene)")
        report.ueformat_operator_noted = True
    current = bpy.context.scene.uf_settings
    kept = current.target_lod
    if lod is not None:
        current.target_lod = lod
    try:
        result = bpy.ops.uf.import_uemodel("EXEC_DEFAULT", directory=str(Path(path).parent),
                                           files=[{"name": Path(path).name}])
    finally:
        current.target_lod = kept
    if "FINISHED" not in result and report is not None:
        report.warn("setup", "the UEFormat import returned %s" % (result,))
    return "operator"
