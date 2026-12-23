"""Template images read from the export, not from the copies packed into the shader `.blend` and the compendium.

`data/shader_assets.json` lists every game
texture a template's image node holds, with the template material or node group and the node. `complete`:

* points every image whose file is a listed texture at the export's file and drops its packed copy, so templates and
  all their copies read the game's texture (dropping the packed data writes nothing);
* fills a listed node that holds no image with the texture from the export.

A texture the export does not have keeps whatever the template holds and is reported once per run: the export's
"Essentials > Shader assets" run brings them. Materials are copied from templates, so `complete` runs as soon as templates
are in the file; node groups are shared by everyone who uses them, so a later run reaches every user.
"""

import functools
import json
import os
from pathlib import Path

import bpy

from ..core import json_read, naming
from . import textures

TABLE = Path(__file__).resolve().parents[1] / "data" / "shader_assets.json"
EXPORT_MARKER = os.sep + "Client" + os.sep
NOTED = "ww_shader_assets_missing"        # on the report: the packages already reported missing
MANIFEST = "Client/Content/Aki/WW_ShaderAssets.json"   # written by the export's Essentials > Shader assets run
MANIFEST_NOTED = "ww_shader_assets_manifest"
ATLAS_EXTENSIONS = (".png", ".exr")
MESH_EXTENSION = ".uemodel"           # a listed mesh package: the export writes it as a UEFormat model


@functools.lru_cache(maxsize=1)
def _data():
    try:
        return json.loads(TABLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=1)
def table():
    """{package: {colorspace, alpha, users}} -- every listed template texture. The export's atlases are listed by
    their file, extension included, because they are files the export's run builds rather than game packages."""
    return {**(_data().get("packages") or {}), **(_data().get("atlases") or {})}


def replacements():
    """{image name without extension: package} -- template images that are not game files (a texture saved from
    the GPU, a hand-made one), and the game texture that stands for each."""
    return _data().get("replacements") or {}


@functools.lru_cache(maxsize=1)
def nodes():
    """{(owner, node name): package} -- the image nodes of the listed templates."""
    found = {}
    for package, entry in table().items():
        for user in entry.get("users") or ():
            source, _, place = user.partition(": ")
            if source not in ("shader", "compendium"):
                continue
            owner, _, node = place.rpartition(" / ")
            if owner and node:
                found[(owner, node)] = package
    return found


def package_of(image):
    """`Client/Content/...` without the extension for an image whose file sits in an export, else None."""
    if image.source != "FILE" or not image.filepath:
        return None
    normal = os.path.normpath(bpy.path.abspath(image.filepath, library=image.library))
    at = normal.find(EXPORT_MARKER)
    return os.path.splitext(normal[at + 1:])[0].replace(os.sep, "/") if at >= 0 else None


def export_file(ctx, package):
    """The export's file for a package (or for an atlas, named with its extension), or None."""
    root = getattr(ctx, "export_root", None)
    if root is None:
        return None
    if os.path.splitext(package)[1].lower() in ATLAS_EXTENSIONS:
        path = Path(root) / package
        return path if path.is_file() else None
    return json_read.resolve_texture(package, root)


def mesh_file(ctx, package):
    """The export's `.uemodel` for a listed mesh package (its row has no colour space), or None."""
    root = getattr(ctx, "export_root", None)
    if root is None:
        return None
    path = Path(root) / (package + MESH_EXTENSION)
    return path if path.is_file() else None


def load(ctx, package):
    """The export's image for a package, with the template's colour space and alpha; None when the export lacks it."""
    path = export_file(ctx, package)
    if path is None:
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    entry = table().get(package) or {}
    if entry.get("colorspace"):
        textures.set_colorspace(image, entry["colorspace"])
    if entry.get("alpha"):
        textures.set_alpha_mode(image, entry["alpha"])
    return image


def fill(ctx):
    """Every listed node of a template in the file that holds no image gets the export's texture. Returns the nodes
    filled and the packages the export lacks."""
    filled, missing = 0, set()
    owners = {naming.strip_suffix(m.name): m.node_tree for m in bpy.data.materials if m.node_tree is not None}
    owners.update({naming.strip_suffix(g.name): g for g in bpy.data.node_groups})
    for (owner, node_name), package in nodes().items():
        tree = owners.get(owner)
        node = tree.nodes.get(node_name) if tree is not None else None
        if node is None or getattr(node, "image", "absent") is not None:
            continue
        image = load(ctx, package)
        if image is None:
            missing.add(package)
            continue
        node.image = image
        filled += 1
    return filled, missing


def from_export(ctx):
    """Every image whose file is a listed texture reads the export's file; its packed copy is dropped. An image the
    export lacks stays as it is. Returns the images moved and the packages the export lacks."""
    moved, missing = 0, set()
    listed = table()
    # The images already reading an export file, by that file: a second image of the same file is folded onto it.
    reading = {os.path.normcase(bpy.path.abspath(i.filepath)): i for i in bpy.data.images
               if i.library is None and i.packed_file is None and i.source == "FILE" and i.filepath}
    for image in list(bpy.data.images):
        if image.library is not None:
            continue
        package = package_of(image) or replacements().get(os.path.splitext(naming.strip_suffix(image.name))[0])
        if package not in listed:
            continue
        path = export_file(ctx, package)
        if path is None:
            missing.add(package)
            continue
        if image.packed_file is None and os.path.normcase(bpy.path.abspath(image.filepath)) == \
                os.path.normcase(str(path)):
            continue
        same = reading.get(os.path.normcase(str(path)))
        if same is not None and same != image:
            image.user_remap(same)
            bpy.data.images.remove(image)
            moved += 1
            continue
        image.filepath = str(path)
        if image.packed_file is not None:
            image.unpack(method="REMOVE")
        image.reload()
        if os.path.splitext(naming.strip_suffix(image.name))[0] in replacements():
            image.name = path.name          # the game's name, not the template's
        reading[os.path.normcase(str(path))] = image
        moved += 1
    return moved, missing


def check_manifest(ctx):
    """Report once when the export has no Essentials > Shader assets run, or one made from an older list."""
    root, report = getattr(ctx, "export_root", None), getattr(ctx, "report", None)
    if root is None or report is None or getattr(report, MANIFEST_NOTED, False):
        return
    setattr(report, MANIFEST_NOTED, True)
    try:
        manifest = json.loads((Path(root) / MANIFEST).read_text(encoding="utf-8"))
    except OSError:
        report.warn("texture", "the export has no %s: run the FModel fork's Essentials > Shader assets, which brings the "
                               "atlases and the textures no character export has" % Path(MANIFEST).name)
        return
    except ValueError:
        report.warn("texture", "%s cannot be read" % Path(MANIFEST).name)
        return
    wanted = _data().get("version")
    made = manifest.get("list", "")
    if wanted is not None and "version %s" % wanted not in made:
        report.warn("texture", "the export's shader assets were made from an older list (%s); run Essentials > "
                               "Shader assets again" % (made or "unknown"))


def complete(ctx):
    """`from_export`, then `fill` (so a node it fills finds the template's image already pointing at the export's
    file, not a second copy); what the export lacks is reported once per run. Returns (filled, moved)."""
    check_manifest(ctx)
    moved, missing = from_export(ctx)
    filled, also = fill(ctx)
    missing |= also
    report = getattr(ctx, "report", None)
    if missing and report is not None:
        noted = getattr(report, NOTED, set())
        new = sorted(missing - noted)
        if new:
            report.warn("texture", "%d template texture(s) are not in the export, so the template's own image is used "
                                   "(the export's Essentials > Shader assets run brings them): %s"
                        % (len(new), ", ".join(p.rsplit("/", 1)[-1] for p in new)))
            setattr(report, NOTED, noted | set(new))
    return filled, moved
