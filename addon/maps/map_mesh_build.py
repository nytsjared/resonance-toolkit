"""Mesh building for map imports: a `.uemodel` level of detail made into a Blender mesh straight from its arrays.

UEFormat reads the file (its own deserializer and space conversion); only the last step, making the mesh, is done
here. UEFormat's `create_model` makes the same mesh through Python lists and a loop over every face; this module
hands the arrays to Blender whole, in the same order and with the same calls where the result depends on them:

* positions and triangles as `from_pydata` sets them, faces flat, then the edges worked out;
* smooth faces and the file's normals as custom normals (when the file has normals);
* each vertex colour as a byte colour on the face corners, under the file's name;
* each UV set as `UV0`, `UV1`, ...;
* one material slot per section, in the file's order, with each section's faces on its slot; a material of that
  name is reused, else made, as UEFormat does.

A file this module does not build the same way (skinned or with a skeleton, morph targets or collision wanted, odd
array shapes, sections outside the faces, no faces) goes to UEFormat's own `create_model`, as does any mesh whose
build fails, so the result is always UEFormat's.
"""

from pathlib import Path

import bpy
import numpy

from ..importer import ueformat


def _parts():
    """(import_context, options, space, model, reader) modules of UEFormat, or None when one is missing."""
    names = ("importer.import_context", "options", "importer.create.space", "importer.create.model",
             "importer.archive.reader")
    found = tuple(ueformat.module(name) for name in names)
    if None in found or not hasattr(getattr(found[1], "UEModelOptions", None), "from_settings"):
        return None
    return found


def _chosen_lod(dto, options):
    return min(options.target_lod, len(dto.lods) - 1) if dto.lods else 0


def supported(dto, options):
    """Whether `build` makes this file's chosen level exactly as `create_model` would."""
    if not dto.lods or dto.skeleton is not None:
        return False
    if options.import_collision and dto.collisions:
        return False
    lod = dto.lods[_chosen_lod(dto, options)]
    if lod.weights or (options.import_morph_targets and lod.morphs):
        return False
    vertices, indices = numpy.asarray(lod.vertices), numpy.asarray(lod.indices)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices):
        return False
    if indices.ndim != 2 or indices.shape[1] != 3 or not len(indices):
        return False
    count, faces = len(vertices), len(indices)
    if indices.min() < 0 or indices.max() >= count:
        return False
    normals = numpy.asarray(lod.normals)
    if len(normals) and normals.shape != (count, 3):
        return False
    if any(numpy.asarray(uvs).shape != (count, 2) for uvs in lod.uvs):
        return False
    if any(numpy.asarray(color.data).shape != (count, 4) for color in lod.colors):
        return False
    for material in lod.materials:
        first = material.first_index // 3
        if first < 0 or material.num_faces < 0 or first + material.num_faces > faces:
            return False
    return True


def build(dto, options, name):
    """The chosen level of detail of `dto` (already in Blender's space) as a new mesh object named like UEFormat's.
    Only for files `supported` accepts."""
    lod = dto.lods[_chosen_lod(dto, options)]
    lod_name = "%s_%s" % (name, lod.name)
    vertices = numpy.asarray(lod.vertices)
    triangles = numpy.asarray(lod.indices)
    faces = len(triangles)
    corners = numpy.ascontiguousarray(triangles.reshape(-1), dtype=numpy.int32)

    mesh = bpy.data.meshes.new(lod_name)
    try:
        mesh.vertices.add(len(vertices))
        mesh.loops.add(faces * 3)
        mesh.polygons.add(faces)
        mesh.vertices.foreach_set("co", numpy.ascontiguousarray(vertices.reshape(-1), dtype=numpy.float32))
        mesh.polygons.foreach_set("loop_start", numpy.arange(0, faces * 3, 3, dtype=numpy.int32))
        mesh.polygons.foreach_set("vertices", corners)
        mesh.shade_flat()
        mesh.update(calc_edges=True, calc_edges_loose=False)

        mesh_object = bpy.data.objects.new(lod_name, mesh)
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    try:
        if options.link:
            bpy.context.collection.objects.link(mesh_object)
        if len(lod.normals) > 0:
            mesh.polygons.foreach_set("use_smooth", numpy.ones(faces, dtype=bool))
            mesh.normals_split_custom_set_from_vertices(lod.normals)
        for color in lod.colors:
            layer = mesh.color_attributes.new(domain="CORNER", type="BYTE_COLOR", name=color.name)
            layer.data.foreach_set("color", numpy.ascontiguousarray(color.data[corners].reshape(-1)))
        for number, uvs in enumerate(lod.uvs):
            layer = mesh.uv_layers.new(name="UV" + str(number))
            layer.data.foreach_set("uv", numpy.ascontiguousarray(uvs[corners].reshape(-1), dtype=numpy.float32))
        if lod.materials:
            slots = numpy.zeros(faces, dtype=numpy.int32)
            assigned = False
            for number, material in enumerate(lod.materials):
                found = bpy.data.materials.get(material.material_name)
                if found is None:
                    found = bpy.data.materials.new(name=material.material_name)
                mesh.materials.append(found)
                first = material.first_index // 3
                if material.num_faces:
                    slots[first:first + material.num_faces] = number
                    assigned = True
            if assigned:
                mesh.polygons.foreach_set("material_index", slots)
    except Exception:
        bpy.data.objects.remove(mesh_object)
        bpy.data.meshes.remove(mesh)
        raise
    return mesh_object


def fallback(dto, options, name):
    """UEFormat's own build of the file."""
    return ueformat.module("importer.create.model").create_model(dto, options, name)


FAILURES = {"count": 0, "first": None}      # fast builds that fell back to UEFormat this session; the first one's error


def create(dto, options, name):
    """The file's mesh object: built here when `supported`, else (or when the build fails) by UEFormat. The first
    failure of a session is printed once, so a systematic one does not go unseen."""
    if supported(dto, options):
        try:
            return build(dto, options, name)
        except Exception as failure:
            FAILURES["count"] += 1
            if FAILURES["first"] is None:
                FAILURES["first"] = "%s: %s: %s" % (name, type(failure).__name__, failure)
                print("Map meshes: the fast mesh build failed (%s); this file and any later failing one use the slower "
                      "UEFormat import." % FAILURES["first"])
    return fallback(dto, options, name)


def _read(path, scene, parts):
    context, options, space, _model, reader = parts
    chosen = options.UEModelOptions.from_settings((scene or bpy.context.scene).uf_settings)
    chosen.link = False
    header, body = context.parse_header(reader.FArchiveReader(Path(path).read_bytes()))
    dto = context.parse_body(header, body)
    space.to_blender_space(dto, header.file_version, chosen.scale_factor)
    return dto, chosen, header.object_name


def level_maker(path, scene=None):
    """Read a `.uemodel` once and return `make(level)`, which makes that level of detail with the UEFormat settings
    of `scene`, linked to no collection. None when this UEFormat does not expose the pieces (each level is then imported
    on its own)."""
    parts = _parts()
    if parts is None:
        return None
    dto, chosen, name = _read(path, scene, parts)

    def make(level):
        chosen.target_lod = level
        return create(dto, chosen, name)
    return make


def import_object(path, scene=None, lod=None):
    """Import a `.uemodel` with the UEFormat settings of `scene` and return the object made (None when none). The object
    is linked to no collection: the caller takes its mesh, so nothing shows in the viewport or the outliner. Falls
    back to UEFormat's own importer when this UEFormat does not expose the pieces."""
    parts = _parts()
    if parts is None:
        return ueformat.import_object(path, scene=scene, lod=lod)
    context, options, space, _model, reader = parts
    chosen = options.UEModelOptions.from_settings((scene or bpy.context.scene).uf_settings)
    chosen.link = False
    if lod is not None:
        chosen.target_lod = lod
    header, body = context.parse_header(reader.FArchiveReader(Path(path).read_bytes()))
    dto = context.parse_body(header, body)
    if not isinstance(dto, getattr(ueformat.module("importer.dto.model"), "ModelDto", ())):
        return ueformat.import_object(path, scene=scene, lod=lod)
    space.to_blender_space(dto, header.file_version, chosen.scale_factor)
    return create(dto, chosen, header.object_name)
