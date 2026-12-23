"""Wraps on a bike's parts: apply one, put the stock material back, copy a side to the other.

A wrap is values only. Every wrap material sits on `M_Motor_Com`, so applying one fills the part's own
`WW_Shader_Motor` copy from the wrap's material chain (`shading/motor.fill`); nothing is appended or linked. The wrap
on each part is kept on the bike's armature, so the panel shows it again after a reload.
"""

from types import SimpleNamespace

import bpy

from ..core import report as report_module
from . import vehicle_import as build, vehicle_table as catalog


def fill_context(scene, root, report):
    return SimpleNamespace(report=report, scene=scene, export_root=root)


def material_json(root, package, report):
    """The merged JSON of a material package, or None (reported)."""
    from ..effects import effect_sources
    info = effect_sources.material_info(root, package, report)
    if info.json is None or info.status in ("no JSON", "chain incomplete"):
        report.warn("json", "%s: %s, so it was not applied" % (package.rsplit("/", 1)[-1], info.status or "no JSON"))
        return None
    return info.json


def fill_part(armature, part, package, root, scene, report):
    """Fill one part's material from a material package. True when it was filled."""
    from ..shading import motor
    obj = build.part_objects(armature).get(part)
    if obj is None or not obj.material_slots or obj.material_slots[0].material is None:
        report.warn("material", "%s has no %s part object, so nothing was applied"
                                % (armature.name, catalog.PART_LABELS.get(part, part)))
        return False
    found = material_json(root, package, report)
    if found is None:
        return False
    if not motor.wants(found):
        report.warn("material", "%s is not on M_Motor_Com, so it was not applied" % package.rsplit("/", 1)[-1])
        return False
    material = obj.material_slots[0].material
    motor.fill(fill_context(scene, root, report), material, found, obj, root,
               where="%s/%s" % (obj.name, catalog.PART_LABELS.get(part, part)), scene=scene)
    return True


def apply_wrap(armature, wrap_id, root, scene=None, report=None):
    """Apply a wrap to its own part. Returns (ok, message)."""
    report = report or report_module.Report()
    scene = scene or bpy.context.scene
    row = catalog.wrap(root, wrap_id)
    if row is None:
        return False, "wrap %s is not in the export's vehicle table" % wrap_id
    part = row.get("part_name")
    if part not in catalog.PARTS:
        return False, "wrap %s names no part" % wrap_id
    if not fill_part(armature, part, row.get("wrap_material"), root, scene, report):
        return False, (report.warnings[-1][1] if report.warnings else "the wrap could not be applied")
    armature[build.WRAP + part] = int(wrap_id)
    label = catalog.wrap_labels(root).get(wrap_id, str(wrap_id))
    return True, 'Applied "%s" to %s' % (label, catalog.PART_LABELS[part])


def reset(armature, part, root, scene=None, report=None):
    """The frame's stock material back on one part. Returns (ok, message)."""
    report = report or report_module.Report()
    package = build.stock(armature).get(part)
    if not package:
        return False, "%s has no stock material for %s" % (armature.name, catalog.PART_LABELS.get(part, part))
    if not fill_part(armature, part, package, root, scene or bpy.context.scene, report):
        return False, (report.warnings[-1][1] if report.warnings else "the stock material could not be filled")
    armature[build.WRAP + part] = 0
    return True, "%s reset to the stock material" % catalog.PART_LABELS[part]


def other_side(root, wrap_id):
    """The wrap with the same name on the opposite side, or None (the body has no opposite)."""
    row = catalog.wrap(root, wrap_id)
    if row is None or row.get("part_name") not in ("AL", "AR"):
        return None
    opposite = "AR" if row["part_name"] == "AL" else "AL"
    return next((r for r in catalog.wraps(root, opposite) if r.get("name_en") == row.get("name_en")), None)


def copy_side(armature, part, root, scene=None, report=None):
    """The same design on the opposite side, when the game has one. Returns (ok, message)."""
    found = other_side(root, armature.get(build.WRAP + part, 0))
    if found is None:
        return False, "the other side has no wrap with this design"
    return apply_wrap(armature, found["id"], root, scene, report)


def copy_from(armature, source, root, scene=None, report=None):
    """Another bike's three wraps on this one. Returns (applied, skipped)."""
    applied, skipped = [], []
    parts = build.part_objects(armature)
    for part in catalog.PARTS:
        wrap_id = int(source.get(build.WRAP + part, 0) or 0)
        if part not in parts:
            skipped.append(part)
            continue
        ok, _message = (apply_wrap(armature, wrap_id, root, scene, report) if wrap_id
                        else reset(armature, part, root, scene, report))
        (applied if ok else skipped).append(part)
    return applied, skipped


def reapply(armature, root, scene=None, report=None):
    """Every recorded wrap again (after Rebuild)."""
    done = []
    for part in catalog.PARTS:
        wrap_id = int(armature.get(build.WRAP + part, 0) or 0)
        if wrap_id:
            ok, _message = apply_wrap(armature, wrap_id, root, scene, report)
            if ok:
                done.append(part)
    return done
