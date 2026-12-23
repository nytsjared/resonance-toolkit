"""The Absorbed ghost state: a `ReplaceMaterial` controller whose replacement's master row has an `absorbed` block.

Qiushui's `DA_Fx_Qiushui_HideANS1` turns the whole body into a faint rim-lit veil that ripples slowly. Every main
slot the controller reaches gets a per-part copy of the row's template (`copy_name`, filled by input name from the MI
chain over the master's defaults and the controller's phase values), and the part a live geometry modifier (the row's
`gn_group`, shown only while the state is on): the body's world-space wobble, the view-normal push and the spikes,
and the toon hull dropped. The modifier sits directly after the part's outline modifier, or last on a part without
one (the eye). Two Empties feed it: the actor (root-bone parented, at the blueprint's capsule half height) and the
model's anchor (the outline swap's, shared).

The phase is the Loop when its opacity is above 0, else the Start sample with the largest opacity (over 0 and every
Start key time). The row says which groups, nodes, inputs and textures each step uses; nothing here names a master.

`fill` is also what the afterimage families use for their copies (the Vision clones, the ghost copies).
"""

import re
from pathlib import Path

import bpy

from ..core import json_read, naming, package
from ..effects import row_engine
from ..shading import routing

BLOCK = "absorbed"
LIVE_LAST = "outline_or_last"        # the live modifier after the outline modifier, last without one
COMPONENT = " A"                     # `<name> A`: the fourth component of the vector `<name>`
PACKED = ("Mask", "SimpleDissolve")  # image nodes whose texture is a channel-packed mask; the others straight
UV0, UV3 = "UV0", "UV3"
PREDEPTH = "bHasTranslucentPreDepth"
CAPSULE = re.compile(r'"CapsuleHalfHeight":\s*([0-9.eE+-]+)')
LEAF_PREFIX = re.compile(r"^DA_Fx_[A-Za-z]+?_")
START, LOOP = "Start", "Loop"


def row_for(material_json):
    """The chain's master row's `absorbed` block when the row is filled and has one, else None."""
    from ..effects import effect_sources
    if material_json is None:
        return None
    _master, row = routing.map_row(material_json)
    block = (row or {}).get(BLOCK)
    if not isinstance(block, dict) or not effect_sources.filled((row or {}).get("status")):
        return None
    return block


# ---------------------------------------------------------------------- values (no bpy)

def view_of(material_json, phase_values=None):
    """The MI chain over the master's defaults, with the controller's phase values (floats and colours) on top."""
    view = json_read.with_master_defaults(material_json)
    for name, value in (phase_values or {}).items():
        if isinstance(value, (tuple, list)):
            view.colors[name] = tuple(float(c) for c in value)
        else:
            view.scalars[name] = float(value)
    return view


def value_of(name, view, split):
    """An input's value from the view: a float, a vector's RGB, or `<name> A` (a split vector's fourth component);
    None when the chain has no such parameter."""
    if name in view.scalars:
        return float(view.scalars[name])
    if name in view.colors:
        return [float(c) for c in tuple(view.colors[name])[:3]]
    if name.endswith(COMPONENT):
        base = name[:-len(COMPONENT)]
        if base in split and base in view.colors:
            return float(tuple(view.colors[base])[3])
    return None


def statics_of(view, block):
    """{socket: bool} of the row's static switches: the chain's value, else the row's default."""
    return {socket: bool(view.switches.get(name, default)) for name, (socket, default) in
            (block.get("statics") or {}).items()}


def gn_values(view, block):
    """{input name: value} of the live modifier from the chain: the row's `gn_keys`, a split one also `<name> A`."""
    split = set(block.get("split_vectors") or [])
    found = {}
    for name in block.get("gn_keys") or []:
        for wanted in [name] + ([name + COMPONENT] if name in split else []):
            value = value_of(wanted, view, split)
            if value is not None:
                found[wanted] = value
    return found


def phase(properties, base, opacity):
    """(phase, key time or None, {parameter: value}): the Loop values when the opacity they give is above 0, else the
    Start sample with the largest opacity over 0 and every Start key time, the earliest on a tie."""
    from . import controllers
    param = properties.get("MaterialReplaceParam") or {}
    entries = [e for e in list(param.get("ReplaceMaterialFloatParameters") or [])
               + list(param.get("ReplaceMaterialColorParameters") or []) if e.get("Name")]

    def at(name, t):
        found = {}
        for entry in entries:
            value = controllers.value_at(entry, name, t)
            if value is not None:
                found[entry["Name"]] = value
        return found

    loop = at(LOOP, 0.0)
    if float(dict(base, **loop).get(opacity, 0.0)) > 0.0:
        return LOOP, None, loop
    best = None
    for t in controllers.key_times(entries, START):
        sample = at(START, t)
        score = float(dict(base, **sample).get(opacity, 0.0))
        if best is None or score > best[0]:
            best = (score, t, sample)
    return START, best[1], best[2]


def layer_count(slots, part, rule):
    """The draws per section: `base` + `HET` when the model has the part's `HET_` slot + `HETA` for its `HETA_`."""
    return float(rule.get("base", 2) + (rule.get("HET", 1) if "HET_" + part in slots else 0)
                 + (rule.get("HETA", 2) if "HETA_" + part in slots else 0))


def short_leaf(leaf):
    """`HideANS1` from `DA_Fx_Qiushui_HideANS1`."""
    return LEAF_PREFIX.sub("", leaf)


# ---------------------------------------------------------------------- the material

def put_input(node, name, value):
    """One unlinked input: a colour takes rgb and alpha 1. True written, None linked, False absent."""
    socket = node.inputs.get(name)
    if socket is None:
        return False
    if socket.is_linked:
        return None
    current = socket.default_value
    if isinstance(value, (list, tuple)):
        value = tuple(float(v) for v in value)
        if hasattr(current, "__len__") and len(current) > len(value):
            value = value + (1.0,) * (len(current) - len(value))
    elif isinstance(current, bool):
        value = bool(value)
    else:
        value = float(value)
    socket.default_value = value
    return True


def load_texture(written, export_root, colorspace, packed, report):
    from ..shading import textures
    path = json_read.resolve_texture(written, export_root) if written else None
    image = textures.load_image(path, report) if path is not None else None
    if image is not None:
        textures.set_colorspace(image, colorspace)
        textures.set_alpha_mode(image, "CHANNEL_PACKED" if packed else "STRAIGHT")
    return image


def fill(material, view, block, export_root, report, material_json=None):
    """The copy's values by input name from `view` (every input the chain names; split vectors as `<name>` = RGB and
    `<name> A` = A), the row's static switches (unset: the row's default), the textures, and Transparency Overlap =
    not the chain's translucent pre-depth. Returns [inputs or textures not written]."""
    tree = material.node_tree
    split = set(block.get("split_vectors") or [])
    statics = statics_of(view, block)
    unwritten = []
    for node_name in block.get("nodes") or {}:
        node = tree.nodes.get(node_name)
        if node is None:
            unwritten.append(node_name)
            continue
        for socket in node.inputs:
            if socket.name in statics:
                put_input(node, socket.name, statics[socket.name])
                continue
            value = value_of(socket.name, view, split)
            if value is not None and not socket.is_linked:     # a linked input (an image's output) is no value
                put_input(node, socket.name, value)
    for socket in statics:
        if not any(tree.nodes.get(n) is not None and tree.nodes[n].inputs.get(socket) is not None
                   for n in block.get("nodes") or {}):
            unwritten.append(socket)
    for node_name, (parameter, colorspace) in (block.get("textures") or {}).items():
        node = tree.nodes.get(node_name)
        image = load_texture(view.textures.get(parameter), export_root, colorspace, node_name in PACKED, report)
        if node is None or image is None:
            unwritten.append("%s (%s)" % (node_name, json_read.clean_texture_path(view.textures.get(parameter) or "")
                                          or "no texture"))
            continue
        node.image = image
    if block.get("overlap_from_predepth") and material_json is not None:
        material.use_transparency_overlap = not bool(json_read.base_property(material_json, PREDEPTH))
    return unwritten


def unbuilt(material_json, view, block):
    """The chain's settings the graph does not build: the row's `warn_unbuilt` names the chain sets (a switch on), and a
    mask UV switch other than UV0."""
    found = []
    for name in block.get("warn_unbuilt") or []:
        if name in material_json.scalars or material_json.switches.get(name):
            found.append(name)
    for name in ("MaskTexUVSwitch", "Mask"):
        value = view.colors.get(name)
        if value is not None and [round(float(c), 6) for c in tuple(value)[:4]] != [1.0, 0.0, 0.0, 0.0]:
            found.append("%s %s (the dissolve UV is UV0 only)" % (name, tuple(round(float(c), 4) for c in value)))
    return found


# ---------------------------------------------------------------------- groups, Empties

def ensure_groups(ctx, block):
    """The row's groups and template in the file, appended from the effect compendium when missing (never replaced).
    False when they cannot be had (reported)."""
    from ..core import multi
    from ..shading import effect_compendium
    done = getattr(ctx, "absorbed_groups", None)
    if done is not None:
        return done
    ctx.absorbed_groups = False
    as_material = set(block.get("append_materials") or [])

    def present(name):
        return (bpy.data.materials if name in as_material else bpy.data.node_groups).get(name) is not None

    missing = [n for n in block.get("append") or [] if not present(n)]
    if missing:
        compendium = effect_compendium.compendium_path(ctx.shader_blend, getattr(ctx, "compendium_blend", None))
        if compendium is None:
            row_engine.code(ctx, "warn", "controller_absorbed_groups", "%s are not in the file and the effect "
                            "compendium was not found; the Absorbed states are not built" % ", ".join(missing))
            return False
        before_groups, before_materials = set(g.name for g in bpy.data.node_groups), set(m.name for m in bpy.data.materials)
        with bpy.data.libraries.load(str(compendium), link=False) as (source, target):
            absent = [n for n in missing if n not in (source.materials if n in as_material else source.node_groups)]
            if not absent:
                target.materials = [n for n in missing if n in as_material]
                target.node_groups = [n for n in missing if n not in as_material]
        if absent:
            row_engine.code(ctx, "warn", "controller_absorbed_groups", "%s not in %s (%s); the Absorbed "
                            "states are not built" % (", ".join(absent), compendium.name, package.OLDER_COMPENDIUM))
            return False
        # Dependencies the file already had arrive as `.NNN`: folded onto the file's own.
        for collection, before in ((bpy.data.node_groups, before_groups), (bpy.data.materials, before_materials)):
            for item in list(collection):
                base = naming.strip_suffix(item.name)
                if item.name not in before and base != item.name and base in before and base not in missing:
                    item.user_remap(collection[base])
                    collection.remove(item)
        row_engine.code(ctx, "note", "controller_absorbed_groups_appended", "appended from %s: %s"
                        % (compendium.name, ", ".join(missing)))
    multi.keep([bpy.data.materials.get(n) for n in as_material])    # the template stays for the next character
    from ..core import modifiers
    for group_name, wanted in (block.get("requires") or {}).items():
        group = bpy.data.node_groups.get(group_name)
        have = set(modifiers.input_identifiers(group)) if group is not None else set()
        lacking = [n for n in wanted if n not in have]
        if lacking or (group is not None and group_name == block.get("gn_group") and not group.is_modifier):
            row_engine.code(ctx, "warn", "controller_absorbed_groups", "%s lacks %s (%s); the "
                            "Absorbed states are not built" % (group_name, ", ".join(lacking) or "the Modifier flag",
                                                               package.OLDER_COMPENDIUM))
            return False
    ctx.absorbed_groups = True
    return True


def character_folder(model_path):
    """`.../Role/FemaleM/Qiushui` from a model path, or None."""
    parts = Path(str(model_path)).parts
    lowered = [p.lower() for p in parts]
    if "role" not in lowered or len(parts) <= lowered.index("role") + 2:
        return None
    return Path(*parts[:lowered.index("role") + 3])


def capsule_half_height(model_path, default_cm):
    """(cm, the file it came from or None) of `BP_<Char>.json`'s CapsuleHalfHeight."""
    folder = character_folder(model_path)
    path = folder / ("BP_%s.json" % folder.name) if folder is not None else None
    if path is not None and path.is_file():
        match = CAPSULE.search(path.read_text(encoding="utf-8", errors="replace"))
        if match:
            return float(match.group(1)), path
    return float(default_cm), None


def actor_empty(ctx, armature, block):
    """`<armature>_Absorbed_Actor`, parented to the root bone at the blueprint's capsule half height above the
    armature origin (the actor position of a character)."""
    from mathutils import Vector
    from . import controllers
    actor = block.get("actor") or {}
    centimetres, found = capsule_half_height(ctx.model_path, actor.get("default_cm", 85.0))
    if found is None:
        row_engine.code(ctx, "warn", "absorbed_capsule_default", "%s: no CapsuleHalfHeight in the blueprint JSON; %g cm "
                        "used for the Absorbed actor" % (Path(ctx.model_path).stem, centimetres))
    return controllers.anchor_empty(ctx, armature, armature.name + actor.get("suffix", "_Absorbed_Actor"),
                                    Vector((0.0, 0.0, centimetres / 100.0)))


def anchor_for(ctx, armature, block, slot):
    """The model's anchor Empty (the outline swap's `<char><suffix><model>`): reused when it exists, else made at the
    model's ImportedBounds origin, or at the rest-pose bounding-box centre of the import's parts when the two are
    further apart than the row's tolerance (reported)."""
    from ..shading import face_shadow
    from . import controllers
    models = [(p, controllers.model_info(p)) for p in face_shadow.model_paths(ctx)]
    models = [(p, m) for p, m in models if m is not None]
    if not models:
        return None
    path, info = next(((p, m) for p, m in models if slot in controllers.mesh_parts(p)), models[0])
    name = "%s%s%s" % (ctx.character, block.get("anchor_suffix", "_GhostOL_Anchor_"), info[0])
    found = controllers.own_empty(armature, name)      # never another scene's copy of the character
    if found is not None:
        return found
    objects = [o for o in (getattr(ctx, "parts", None) or {}).values() if o is not None and o.type == "MESH"]
    centre = controllers.rest_centre(armature, objects) if len(models) == 1 and objects else None
    local = info[1]
    if centre is not None and (info[1] - centre).length > float(block.get("anchor_tolerance_m", 0.0)):
        row_engine.code(ctx, "warn", "ghostol_anchor_bbox", "%s: ImportedBounds origin %.3f m from the rest-pose "
                        "bounding-box centre; the centre is used" % (info[0], (info[1] - centre).length))
        local = centre
    return controllers.anchor_empty(ctx, armature, name, local)


# ---------------------------------------------------------------------- the state

def model_slots(ctx):
    from ..shading import face_shadow
    from . import controllers
    slots = {}
    for model in face_shadow.model_paths(ctx):
        for slot, mi in controllers.mesh_parts(model).items():
            slots.setdefault(slot, mi)
    return slots


def replace(ctx, controller, properties, target, slot, material_json, block):
    """The part's copy of the row's template for this controller, filled; its live modifier's inputs kept on
    `ctx.absorbed_live` under the returned key. (key, material) or None."""
    from ..effects import effect_sources
    from ..shading import materials
    from . import controllers
    leaf = effect_sources.leaf(controller)
    key = "%s%s%s%s%s" % (material_json.material if getattr(material_json, "material", None) else "absorbed",
                         controllers.KEY_SEPARATOR, leaf, controllers.KEY_SEPARATOR, target)
    cache = getattr(ctx, "absorbed_copies", None)
    if cache is None:
        cache = ctx.absorbed_copies = {}
    if key in cache:
        return key, cache[key]
    if not ensure_groups(ctx, block):
        return None
    armature = getattr(ctx, "armature", None)
    obj = (getattr(ctx, "parts", None) or {}).get(target)
    if armature is None or obj is None:
        return None
    base = json_read.with_master_defaults(material_json)
    opacity = (block.get("phase") or {}).get("opacity") or ["Mask Alpha Multiply"]
    when, t, chosen = phase(properties, dict(base.scalars, **base.colors), opacity[0])
    view = view_of(material_json, chosen)
    part = routing.slot_part(slot) or routing.slot_part(target) or naming.strip_suffix(target)
    name = block["copy_name"].format(part=part, character=ctx.character, controller=short_leaf(leaf))
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials[block["template"]].copy()
        material.name = name
    count = layer_count(model_slots(ctx), part, block.get("layer_rule") or {})
    unwritten = fill(material, view, block, ctx.export_root, ctx.report, material_json)
    put_input(material.node_tree.nodes["Absorbed"], "Layer Count", count)
    put_input(material.node_tree.nodes["Absorbed"], "UseGhostTable", False)
    material[materials.SOURCE_PROPERTY] = getattr(material_json, "material", None) or ""
    material[controllers.CONTROLLER_PROPERTY] = leaf
    material.use_fake_user = True           # unassigned until a state is shown
    cache[key] = material
    noise = None
    for node_name, parameter in (block.get("gn_textures") or {}).items():
        image = load_texture(view.textures.get(parameter), ctx.export_root, "sRGB", True, ctx.report)
        if image is None:
            unwritten.append("modifier %s" % node_name)
        else:
            image.use_fake_user = True
            noise = {node_name: {"id": image.name}}
    actor = actor_empty(ctx, armature, block)
    anchor = anchor_for(ctx, armature, block, slot)
    uvs = [u.name for u in obj.data.uv_layers]
    if UV3 not in uvs:
        row_engine.code(ctx, "warn", "absorbed_uv3_missing", "%s: no UV map %s; the Absorbed textures read (0, 0)"
                        % (obj.name, UV3))
    inputs = dict(gn_values(view, block), **(noise or {}))
    inputs.update({"UV0 Attr": UV0 if UV0 in uvs else (uvs[0] if uvs else UV0), "UnitScale": 0.01,
                   "Drop Outline": True,
                   "Actor Object": {"id": actor.name} if actor is not None else None,
                   "Anchor Object": {"id": anchor.name} if anchor is not None else None})
    live = getattr(ctx, "absorbed_live", None)
    if live is None:
        live = ctx.absorbed_live = {}
    live[key] = {"modifier": block["live_modifier"], "group": block["gn_group"], "after": block.get("live_after"),
                 "inputs": inputs}
    for name in sorted(set(unwritten)):
        row_engine.code(ctx, "warn", "controller_param_missing", "%s: %s not written on %s" % (leaf, name,
                                                                                             material.name))
    for name in unbuilt(material_json, view, block):
        row_engine.code(ctx, "warn", "absorbed_unbuilt", "%s: %s is set on %s; not built" % (
            leaf, name, getattr(material_json, "material", "?")))
    row_engine.code(ctx, "note", "controller_absorbed", "%s (%s%s): %s on %s, n %d, live WPO" % (
        leaf, when, "" if t is None else " t=%.4f" % t, material.name, obj.name, count))
    return key, material
