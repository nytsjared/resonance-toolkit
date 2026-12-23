"""`M_SubUV_MP` (Changli's liberation feathers `MI_Sub_Yumao_140001_MP`).

Values go on `NG_ES_Master` through the map row (its `defaults` and `force`); the flipbook's cell comes per particle
from the mesh attribute `ww_DynParam2` = (Time, Rows, Columns, Param4), POINT FLOAT_COLOR, read by
`NG_ES_ParticleInputs`.

* `dp2_links` -- `DP2 SubImageSize` / `DP2 SubImageIndex` -> `SubImageSize` / `SubImageIndex` (25 links on the copy).
* `dp2_attribute` -- the renderer's `materialInputs.dynamic2`: unbound -> no attribute (the identity); a constant -> it;
  `Time` runtime with a constant `atAge` (spawn random) -> 1 + 3U drawn per placement (the Feather emitter's law,
  `1 + 3 rand(UniqueID, InstanceSeed)`; assumed for any other emitter, reported), never the folded mean; `Time` over
  age -> the value at the panel's age, reported (a static attribute cannot animate). Rows / Columns of 0 are written and
  reported. Written straight onto the placed mesh, every point -- no Nodes modifier. The placer places one object per particle
  of a particle list, each on its own copy of the mesh, so each feather draws its own cell.
* `refuse` -- a compendium without these inputs (an older one) leaves these renderers unplaced, reported (not an
  abort: only the import's pre-checks abort).
* Statics other than the rebuilt `UseSecondTex` alone are an "unverified permutation", built and reported.
"""

import random

from ...core import package
from .. import row_engine

RULE_ATTRIBUTE, RULE_LINKS = "dp2_attribute", "dp2_links"
ATTRIBUTE = "ww_DynParam2"
IDENTITY = (0.0, 1.0, 1.0, 0.0)
MASTER_SOCKETS = ("UseSubUVNoWrap", "UseSubUVGlobalUV", "SubUV_UV", "SubUV_UV A")
INPUT_SOCKETS = ("DP2 SubImageSize", "DP2 SubImageIndex")
LINKS = (("DP2 SubImageSize", "SubImageSize"), ("DP2 SubImageIndex", "SubImageIndex"))
PARTICLE_GROUP = "NG_ES_ParticleInputs"
DECODED_STATICS = {"UseSecondTex": True}
DECODED_EMITTER = ("NS_Fx_Changli_Burst02", "Feather")
TIME_LOW, TIME_SPAN = 1.0, 3.0
INSTALL = package.OLDER_COMPENDIUM


def handles(master):
    return row_engine.has_rule(master, RULE_ATTRIBUTE) or row_engine.has_rule(master, RULE_LINKS)


def missing_sockets(ctx):
    """The patch's sockets the template lacks ([] when patched)."""
    from .. import effect_materials
    from ...shading import values
    template = None
    for info in ctx.placer.materials.values():
        if handles(getattr(info, "master", None)):
            template = ctx.placer.templates.get(info.template)
            break
    if template is None:
        return []
    group = effect_materials.group_node(template)
    inputs = values.group_node(template, PARTICLE_GROUP)
    missing = [s for s in MASTER_SOCKETS if group is None or s not in group.inputs]
    missing += [s for s in INPUT_SOCKETS if inputs is None or s not in inputs.outputs]
    return missing


def refuse(ctx, plan, mis):
    """A renderer drawing an `M_SubUV_MP` MI with an unpatched compendium: not placed, reported once."""
    if not any(handles(getattr(ctx.placer.materials.get(mi), "master", None)) for mi in mis):
        return False
    missing = missing_sockets(ctx)
    if not missing:
        return False
    plan.update(placed=False, reason="the compendium has no %s (%s)" % (", ".join(missing), INSTALL))
    if not getattr(ctx, "subuv_reported", False):
        row_engine.code(ctx, "warn", "subuv_compendium_unpatched", "M_SubUV_MP: the compendium's NG_ES_Master / "
                        "NG_ES_ParticleInputs have no %s -- %s; its renderers are not placed"
                        % (", ".join(missing), INSTALL))
        ctx.subuv_reported = True
    return True


def after_copy(ctx, material, info, where):
    """`dp2_links`, and the permutation report, on a new copy."""
    from .. import effect_materials
    from ...shading import values
    if not handles(info.master):
        return False
    statics = {k: bool(v) for k, v in (getattr(info.json, "switches", {}) or {}).items()
               if v and not k.endswith("InMobile")}
    if statics != DECODED_STATICS:
        row_engine.code(ctx, "warn", "subuv_permutation", "%s: statics %s -- unverified permutation (only %s is "
                        "supported); built from the values that map" % (where, sorted(statics), sorted(DECODED_STATICS)))
    if not row_engine.has_rule(info.master, RULE_LINKS):
        return False
    group = effect_materials.group_node(material)
    source = values.group_node(material, PARTICLE_GROUP)
    if group is None or source is None:
        row_engine.code(ctx, "warn", "subuv_links", "%s: no %s / NG_ES_Master node to link" % (where, PARTICLE_GROUP))
        return False
    for output, socket in LINKS:
        out, into = source.outputs.get(output), group.inputs.get(socket)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "subuv_links", "%s: %s.%s -> %s is missing (%s)"
                            % (where, PARTICLE_GROUP, output, socket, INSTALL))
            continue
        material.node_tree.links.new(out, into)
    return True


def unbound(entry):
    """Whether a material input entry feeds nothing: missing, no source, a default / unwritten source, or unbound in
    the JSON."""
    from .. import niagara_values
    return (not entry or entry.get("source") is None or entry.get("source") in niagara_values.UNBOUND
            or entry.get("bindingInJson") is False)


def dp2_value(ctx, plan, where):
    """(Time, Rows, Columns, Param4) for one placed renderer, or None (unbound: the identity). Reports as it goes."""
    record = (plan or {}).get("record") or {}
    entry = (record.get("materialInputs") or {}).get("dynamic2")
    if unbound(entry):
        return None
    value = list(entry.get("value") or [None] * 4)
    ages = (entry.get("atAge") or {}).get("values") or []
    spawn = (entry.get("atAge") or {}).get("spawn") or [None] * 4
    found = []
    for c in range(4):
        if c < len(value) and value[c] is not None:
            found.append(float(value[c]))
            continue
        column = [row[c] for row in ages if isinstance(row, list) and c < len(row) and row[c] is not None]
        constant = column and max(column) - min(column) <= 1e-6
        if c == 0 and (constant or not column):
            rng = getattr(ctx, "subuv_random", None) or random.Random()
            found.append(TIME_LOW + TIME_SPAN * rng.random())
            system = placer_leaf(plan.get("system") or "")
            if (system, plan.get("emitter")) != DECODED_EMITTER:
                row_engine.code(ctx, "warn", "dp2_random_assumed", "%s: DP2.x spawn random -- drawn as 1 + 3U, the "
                                "Feather emitter's law, assumed here" % where)
        elif column:
            from .. import effect_keys
            chosen = effect_keys.at_choice(effect_keys.choice(ctx), spawn[c] if c < len(spawn) else None, column)
            found.append(float(chosen if chosen is not None else column[0]))
            row_engine.code(ctx, "warn", "dp2_age_driven", "%s: DP2.%s age-driven, static value %s written"
                            % (where, "xyzw"[c], round(found[-1], 5)))
        else:
            found.append(IDENTITY[c])
            row_engine.code(ctx, "warn", "dp2_value_missing", "%s: DP2.%s has no value in the transforms file, the "
                            "identity %s stands" % (where, "xyzw"[c], IDENTITY[c]))
    if found[1] <= 0.0 or found[2] <= 0.0:
        row_engine.code(ctx, "warn", "dp2_degenerate", "%s: Rows / Columns (%s, %s) -- written as they are, the reader "
                        "guards to 1" % (where, found[1], found[2]))
    return tuple(found)


def placer_leaf(path):
    return path.rsplit("/", 1)[-1] if path else ""


def apply(ctx, obj, plan, where):
    """`dp2_attribute` on one placed mesh whose material is an `M_SubUV_MP` copy. Returns the value written or None."""
    if obj is None or obj.type != "MESH" or plan is None:
        return None
    masters = {s.material.get("ww_master") for s in obj.material_slots if s.material is not None}
    if not any(row_engine.has_rule(m, RULE_ATTRIBUTE) for m in masters if m):
        return None
    value = dp2_value(ctx, plan, where)
    if value is None:
        row_engine.code(ctx, "note", "dp2_unbound", "%s: dynamic2 unbound -- no %s (the identity, the game's "
                        "fallback)" % (where, ATTRIBUTE))
        return None
    write(ctx, obj, value, where)
    cell = int((value[1] * value[2]) * (value[0] % 1.0)) if value[1] > 0 and value[2] > 0 else 0
    row_engine.code(ctx, "note", "dp2_attribute", "%s: %s (%s), cell %d of %d x %d" % (
        where, ATTRIBUTE, ", ".join("%.4f" % v for v in value), cell, int(value[2]), int(value[1])))
    return value


def write(ctx, obj, value, where):
    """`ww_DynParam2` = `value` on every point of the object's mesh (POINT FLOAT_COLOR)."""
    mesh = obj.data
    if mesh.users > 1:
        row_engine.code(ctx, "warn", "dp2_shared_mesh", "%s: the mesh is shared by %d objects; they all show one cell"
                        % (where, mesh.users))
    attribute = mesh.attributes.get(ATTRIBUTE)
    if attribute is not None and (attribute.data_type != "FLOAT_COLOR" or attribute.domain != "POINT"):
        mesh.attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = mesh.attributes.new(ATTRIBUTE, "FLOAT_COLOR", "POINT")
    attribute.data.foreach_set("color", list(value) * len(mesh.vertices))
    mesh.update()
