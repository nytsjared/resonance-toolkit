"""`AnimNotifyStateGhost`: the ghost's materials; no ghost objects.

Built for Daniya's Hold01 ghost (`M_AdvancedEffect_CM` ghost permutation `MI_Daniya_Ghost_01`). The add-on does not
know when the game spawns the past-pose copies, so no ghost is placed -- the report says so -- and only its materials
are built, from the notify's `DA_Fx_Ghost_*` (`MaterialRef`, the float-parameter curves):

* a `WW_ES_Master` copy of the MI (the map row; the placer's fill), `UseLayerCount` on, `Layer Count` from
  `data/ghost_layers.json` per character (Daniya: 2 per section, a `_Bangs` copy with 4); a character not in the table
  gets 1 (an exact identity, too faint rather than wrong) and is reported provisional;
* c(age) from the DataAsset's curves on `Base_Alpha_Multiply` and, through the E_Dither fold, `GlobalOpacity` -- at
  age 0 s, since no copy has an age;
* `ParticleColor` (1, 1, 1, 1) / A 1 (a mesh, no particle colour); `UseColorFloor` on (the game's floor, a no-op);
  Blended, Backface Culling on, Transparency Overlap on. Shadow off and the bangs-first order belong to the objects (not placed).

The copies carry a fake user (nothing else uses them) and the notify's animation; importing the clip again replaces
them, Remove Clip Effects removes them.
"""

import json
from pathlib import Path

import bpy

from ..importer import finish
from ..shading import heart, values
from ..core import naming
from . import effect_materials, effect_sources, niagara_values

KIND = "ghost"
TABLE = Path(__file__).resolve().parents[1] / "data" / "ghost_layers.json"
GHOST = "ww_ghost"                  # on a ghost material: its animation's name
OWNER = "ww_ghost_owner"            # and the armature it belongs to
BANGS_SUFFIX = "_Bangs"
LAYER_SWITCH, LAYER_COUNT = "UseLayerCount", "Layer Count"
ALPHA, OPACITY = "Base_Alpha_Multiply", "GlobalOpacity"
DITHER, USE_DITHER = "E_Dither_DitherValue", "E_Dither_UseDither"


def table():
    try:
        return json.loads(TABLE.read_text(encoding="utf-8")).get("characters") or {}
    except (OSError, ValueError):
        return {}


def curve_at(keys, t):
    """An editor curve's value at `t`: linear between keys, constant outside them."""
    points = sorted((float(k.get("Time", 0.0)), float(k.get("Value", 0.0))) for k in keys or [])
    if not points:
        return None
    if t <= points[0][0]:
        return points[0][1]
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return points[-1][1]


def parameter_at(properties, name, t):
    """A `FloatParameters` entry of the DataAsset at age `t` (its curve, else its constant)."""
    for entry in properties.get("FloatParameters") or []:
        if entry.get("Key") != name:
            continue
        value = entry.get("Value") or {}
        if value.get("bUseCurve"):
            return curve_at(((value.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys"), t)
        return float(value.get("Constant", 0.0))
    return None


def remove(armature, anim):
    """The ghost materials an earlier import of `anim` made for `armature`. Returns the count."""
    found = [m for m in bpy.data.materials if m.get(GHOST) == anim
             and m.get(OWNER) == (armature.name if armature is not None else "")]
    for material in found:
        material.use_fake_user = False
        bpy.data.materials.remove(material)
    return len(found)


def build(ctx, root, notify, anim, where):
    """The materials of one ghost notify. Returns the materials made."""
    from . import row_engine
    asset = effect_sources.norm((notify.get("properties") or {}).get("EffectDataAssetRef"))
    data = effect_sources.load_package(root, asset) if asset else None
    if not data:
        ctx.report.warn(effect_sources.CATEGORY, "%s: ghost DataAsset %s is not in the export; no ghost"
                                         % (where, effect_sources.leaf(asset) or "?"))
        return []
    properties = data[0].get("Properties") or {}
    mi = effect_sources.norm(properties.get("MaterialRef"))
    info = effect_sources.material_info(root, mi, ctx.report) if mi else None
    afterimage = (row_engine.row_of(info.master).get("afterimage") or {}) if info is not None and info.master else {}
    if afterimage.get("family") == "GhostAbsorbed":
        # The Absorbed ghost copies are placed by Effects > Afterimage (the `GhostAbsorbed_*` types).
        row_engine.code(ctx, "note", "ghost_placed_by_afterimage", "%s: placed by Effects > Afterimage (a GhostAbsorbed "
                        "type), not as ES materials" % effect_sources.leaf(asset))
        return []
    if afterimage.get("family") == "GhostHolo":
        # The hologram ghost copies are placed by Effects > Afterimage (type `GhostHolo_*`), not as ES materials.
        row_engine.code(ctx, "note", "ghost_placed_by_afterimage", "%s: placed by Effects > Afterimage (type GhostHolo_Aimisi), "
                        "not as ES materials" % effect_sources.leaf(asset))
        return []
    if info is None or not effect_sources.filled(info.status):
        ctx.report.warn(effect_sources.CATEGORY, "%s: ghost material %s has no filled map row (%s); no "
                                         "ghost material" % (where, effect_sources.leaf(mi) or "?",
                                                             getattr(info, "status", None)))
        return []
    template = heart.append_material(ctx, info.template, effect_sources.CATEGORY,
                                     "the ghost of %s keeps no material" % where)
    if template is None:
        return []
    owner = ctx.armature.name if ctx.armature is not None else ""
    remove(ctx.armature, anim)
    model = Path(str(ctx.armature.get(finish.MODEL_PROPERTY, ""))).stem if ctx.armature else ""
    entry = table().get(model)
    sections = int(entry.get("sections", 1)) if entry else 1
    bangs = int(entry.get("Bangs", sections)) if entry else 1
    copies = [(effect_materials.MATERIAL_PREFIX + info.name, sections)]
    if bangs != sections:
        copies.append((effect_materials.MATERIAL_PREFIX + info.name + BANGS_SUFFIX, bangs))
    alpha = parameter_at(properties, ALPHA, 0.0)
    dither = parameter_at(properties, DITHER, 0.0)
    made = []
    for name, count in copies:
        material = template.copy()
        material.name = name
        material.use_fake_user = True
        if "ww_appended" in material:
            del material["ww_appended"]
        material[effect_materials.MI_PROPERTY] = info.name
        material["ww_master"], material["ww_master_status"] = info.master, info.status
        material[GHOST], material[OWNER] = anim, owner
        effect_materials.fill(ctx, material, info, None, row_engine.MESH)
        node = effect_materials.group_node(material)
        if node is None:
            made.append(material)
            continue
        view = effect_materials.merged(info.json)
        # UseColorFloor: the game's ghost shader takes max(C, 0) (a no-op there). It is set for this
        # permutation only, not forced on the row, because the master's other users (Lupa's fire) are
        # not known to clamp.
        for socket_name, value in ((LAYER_SWITCH, True), (LAYER_COUNT, float(count)),
                                   ("UseColorFloor", True),
                                   (niagara_values.PARTICLE_COLOR, (1.0, 1.0, 1.0, 1.0)),
                                   (niagara_values.PARTICLE_ALPHA, 1.0)):
            if socket_name in node.inputs:
                values.set_socket(node.inputs[socket_name], value)
        if alpha is not None and ALPHA in node.inputs:
            values.set_socket(node.inputs[ALPHA], alpha)
        if dither is not None and OPACITY in node.inputs:
            use = float(view.scalars.get(USE_DITHER, 0.0) or 0.0)
            base = float(view.scalars.get(OPACITY, 1.0))
            # On the depth-fade node when it feeds the master's GlobalOpacity.
            row_engine.write_opacity(node, base * (1.0 + (dither - 1.0) * use))
        material.surface_render_method = "BLENDED"
        material.use_backface_culling = True
        material.use_transparency_overlap = True
        made.append(material)
    row_engine.code(ctx, "warn", "ghost_not_placed", "%s: ghost of %s (%s, life %s s): materials only "
                    "-- %s; the copies are not placed (their spawn timing is not supported)"
                    % (where, naming.strip_suffix(owner) or "?", effect_sources.leaf(asset),
                       (notify.get("properties") or {}).get("GhostLifeTime"),
                       ", ".join("%s (Layer Count %d)" % (m.name, c) for m, (_n, c)
                                 in zip(made, copies))))
    if entry is None:
        row_engine.code(ctx, "warn", "ghost_layers_provisional", "%s: %s is not in %s: Layer Count 1 "
                        "(too faint, not wrong) until the game's draw count for it is known"
                        % (where, model or "the character", TABLE.name))
    row_engine.code(ctx, "note", "ghost_age", "%s: Base_Alpha_Multiply %s and GlobalOpacity from the "
                    "DataAsset's curves at 0 s (no placed copy has an age)"
                    % (where, None if alpha is None else round(alpha, 6)))
    return made
