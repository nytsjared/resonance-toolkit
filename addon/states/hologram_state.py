"""Hologram States of `M_Character_EffectBase_Hologram`.

The seven sibling MIs of the character hologram are ReplaceMaterial controllers (Aimisi, Daniya, Lucy on the outline slot;
Rover's three on the body and the outline). They ride the outline-swap path (`controllers.outline_swap_items`,
the map row's `controller_outline`): this module is what that path calls when the row's `kind` is `hologram_v1` --

* `merge_combined`: the row's `combined_states` (Aimisi's `GhostBody` + `GhostStart`) become one State;
* `sample_time` / `es_values` / `note_es` / `apply_es`: the GhostBody ES copy of a combined State takes one Start sample
  (the row's `sample`) and, after the fill, the row's layer counts and transparency overlap;
* `finish_hologram_state`: the controller's copy of `WW_HologramV1` with the chain's values, the model's anchor Empty and
  the live modifier `WW_Holo` (group `GN_HologramV1`, `UseState` on) recorded on every part the controller reaches. The
  modifier drops the outline hull `GN_Outlines` made and shells the part's other faces (Keep Source off for Rover: the
  body goes too).

Everything else is the landed swap path unchanged: Kamola's rows have no `kind`, `body` or `combined_states`.
"""

from types import SimpleNamespace

import bpy

from ..core import json_read, naming, package
from ..effects import row_engine

KIND = "hologram_v1"
GROUP_BLOCK = "hologram_v1"             # the map row's block naming the groups, the template and the requirements
HOLO, MASK_UV, BASE_UVS, SECOND_UVS = "Holo", "Mask UV", "Base UVs", "Second UVs"
WHITE = "T_DefaultColorWhite_D"
CHANNELS = {"R": (1.0, 0.0, 0.0), "G": (0.0, 1.0, 0.0), "B": (0.0, 0.0, 1.0)}
OPACITY = "Opactiy"                     # the master's own spelling
OWN_LIVE = ("Geometry", "Material", "Noise", "Anchor Object", "UV0 Attr", "UseState", "Keep Source", "UseSpikes",
            "Exclude Attribute", "UnitScale")
SOCKET_KINDS = {"NodeSocketFloat": "VALUE", "NodeSocketInt": "INT", "NodeSocketBool": "BOOLEAN",
                "NodeSocketVector": "VECTOR", "NodeSocketColor": "RGBA"}
HOLO_PROPERTY = "ww_holo_v1"


def map_rows():
    from ..effects import effect_sources
    return (effect_sources.master_map().get("masters") or {})


# ---------------------------------------------------------------------- combined States (folder_states)

def merge_combined(found):
    """`found` (the folder's states: {buff, name, controllers: [package]}) with each map row's `combined_states` entry
    whose controllers are all in it replaced by one state `{buff: <key>, name, controllers: [packages], combined: <key>}`.
    Rows without `combined_states` (Kamola's) change nothing."""
    from ..effects import effect_sources
    for row in map_rows().values():
        block = (row or {}).get("controller_outline") or {}
        for key, combo in (block.get("combined_states") or {}).items():
            leaves = list(combo.get("controllers") or [])
            by_leaf = {}
            for state in found:
                if len(state.get("controllers") or []) == 1:
                    by_leaf.setdefault(effect_sources.leaf(state["controllers"][0]), state)
            if not leaves or any(leaf not in by_leaf for leaf in leaves):
                continue
            hit = [by_leaf[leaf] for leaf in leaves]
            found = [s for s in found if not any(s is h for h in hit)]
            found.append({"buff": key, "name": combo.get("name") or key, "combined": key,
                          "controllers": [by_leaf[leaf]["controllers"][0] for leaf in leaves]})
    return found


def combo_of(state):
    """The combined-state block of `state`, or None."""
    key = (state or {}).get("combined")
    if not key:
        return None
    for row in map_rows().values():
        combo = (((row or {}).get("controller_outline") or {}).get("combined_states") or {}).get(key)
        if combo:
            return combo
    return None


def sample_time(state, controller):
    """The Start time (key units) the combined state samples `controller`'s ReplaceMaterial curves at, or None (the
    Loop path)."""
    from ..effects import effect_sources
    combo = combo_of(state)
    return ((combo or {}).get("sample") or {}).get(effect_sources.leaf(controller))


def es_values(properties, t):
    """({name: float}, {name: (R, G, B, A)}, [skipped]) of the ReplaceMaterial parameters at Start time `t` (the landed
    rich-curve evaluator; a colour channel without keys reads 0)."""
    from . import controllers
    param = properties.get("MaterialReplaceParam") or {}
    scalars, colors, skipped = {}, {}, []
    for kind, store in (("Float", scalars), ("Color", colors)):
        for entry in param.get("ReplaceMaterial%sParameters" % kind) or []:
            if not entry.get("Name"):
                continue
            value = controllers.value_at(entry, controllers.START, t)
            if value is None:
                skipped.append("%s (no Start value)" % entry["Name"])
            else:
                store[entry["Name"]] = value
    return scalars, colors, skipped


def note_es(ctx, state, key, slot):
    """A combined state's ES copy made for `slot`: remembered for `apply_es`."""
    pending = getattr(ctx, "hologram_es", None)
    if pending is None:
        pending = ctx.hologram_es = []
    pending.append({"state": state, "key": key, "slot": slot})


def apply_es(ctx):
    """After the fill: the combined state's `es_layer_count` (by the part's mesh slot, 1 elsewhere) and `es_overlap` on
    each ES copy."""
    for item in getattr(ctx, "hologram_es", None) or []:
        combo = combo_of(item["state"]) or {}
        material = ctx.materials.get(item["key"])
        tree = getattr(material, "node_tree", None)
        group = next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
                      and naming.strip_suffix(n.node_tree.name) == "NG_ES_Master"), None) if tree is not None else None
        if group is None:
            row_engine.code(ctx, "warn", "controller_hologram_es", "%s: the GhostBody copy has no NG_ES_Master node; "
                            "layer count and overlap not set" % item["key"])
            continue
        count = float((combo.get("es_layer_count") or {}).get(item["slot"], 1))
        for name, value in (("UseLayerCount", count > 1.0), ("Layer Count", count)):
            socket = group.inputs.get(name)
            if socket is not None and not socket.is_linked:
                socket.default_value = value
        if "es_overlap" in combo:
            material.use_transparency_overlap = bool(combo["es_overlap"])


# ---------------------------------------------------------------------- the state's values

def phase_values(properties, base, names):
    """(phase, key time or None, {name: value}, [dead names]) of a hologram controller: the Loop values when the
    state's opacity (`Mask Alpha Multiply` x the MI's `Opactiy`) draws, else the one Start sample with the largest
    opacity over 0 and every Start key time (the earliest on a tie). Names the master does not have are dead."""
    from . import controllers
    param = properties.get("MaterialReplaceParam") or {}
    entries = [e for e in list(param.get("ReplaceMaterialFloatParameters") or [])
               + list(param.get("ReplaceMaterialColorParameters") or []) if e.get("Name")]
    live = [e for e in entries if e["Name"] in names]
    dead = [e["Name"] for e in entries if e["Name"] not in names]
    base_opacity = float(base.get(OPACITY, 1.0))

    def at(phase, t):
        found = {}
        for entry in live:
            value = controllers.value_at(entry, phase, t)
            if value is not None:
                found[entry["Name"]] = value
        return found

    def key(values):
        return float(values.get("Mask Alpha Multiply", base.get("Mask Alpha Multiply", 1.0))) * base_opacity

    loop = at(controllers.PHASE, 0.0)
    if key(loop) > 0.0:
        return controllers.PHASE, None, loop, dead
    best = None
    for t in controllers.key_times(live, controllers.START):
        sample = at(controllers.START, t)
        score = key(sample)
        if best is None or score > best[0] + 1e-12:
            best = (score, t, sample)
    return controllers.START, best[1], best[2], dead


def mask_letter(material_json):
    flags = (getattr(material_json, "masks", None) or {}).get("Mask Alpha Channel")
    if flags:
        for letter, on in zip("RGBA", flags):
            if on:
                return letter
    return "B"                          # the master's static default


def merged_view(view, chosen):
    scalars, colors = dict(view.scalars), dict(view.colors)
    for name, value in chosen.items():
        if isinstance(value, tuple):
            colors[name] = value
        else:
            scalars[name] = value
    return SimpleNamespace(scalars=scalars, colors=colors, switches=dict(view.switches), textures=dict(view.textures),
                           material=getattr(view, "material", None))


def uv_values(merged, second_on):
    """The two texture-UV helpers' values from the chain (`Base UV` / `Second UV` + rotations, the world point)."""
    base = tuple(merged.colors.get("Base UV") or (1.0, 1.0, 0.0, 0.0))
    world = float(merged.scalars.get("开启高度UV采样", 0.0)) >= 0.5
    rotation = float(merged.scalars.get("Base Rotation", 0.0))
    second = tuple(merged.colors.get("Second UV") or (1.0, 1.0, 0.0, 0.0))
    return ({"Tile Pan": list(base[:3]), "Tile Pan A": base[3], "Rotation": rotation, "UV Weight": 0.0 if world else 1.0,
             "UseTransform": bool(world or base != (1.0, 1.0, 0.0, 0.0) or rotation != 0.0)},
            {"Tile Pan": list(second[:3]), "Tile Pan A": second[3], "Rotation": float(merged.scalars.get("Second Rotation", 0.0)),
             "UV Weight": 1.0, "UseTransform": bool(second_on)})


def hologram_state(properties, view, material_json, row):
    """The state's values (no bpy data): phase, the merged view, statics, UV helper values, the spike switch."""
    names = set(view.scalars) | set(view.colors)
    base = dict(view.scalars)
    phase, t, chosen, dead = phase_values(properties, base, names)
    merged = merged_view(view, chosen)
    switches = merged.switches
    letter = mask_letter(material_json)
    second = effect_leaf(merged.textures.get("Second")) != WHITE and merged.textures.get("Second") is not None
    base_uv, second_uv = uv_values(merged, second)
    plain = bool(switches.get("Use Noise")) and letter == "R" and not switches.get("UseAllUV") \
        and not switches.get("显隐效果开关")
    spikes = row.get("spikes") or {}
    use_spikes = bool(spikes.get("P", False) if plain else spikes.get("default", True)) and bool(switches.get("Use Noise", True))
    return {"phase": phase, "t": t, "chosen": chosen, "dead": dead, "merged": merged, "mask": letter, "second": second,
            "base_uv": base_uv, "second_uv": second_uv, "spikes": use_spikes,
            "additive": json_read.base_property(material_json, "BlendMode") == "BLEND_Additive"}


def effect_leaf(path):
    from ..effects import effect_sources
    return effect_sources.leaf(effect_sources.norm(path)) if path else None


# ---------------------------------------------------------------------- the copy and the live record

def put(node, name, value):
    from . import controllers
    return controllers.put_input(node, name, value)


def make_copy(ctx, row, state, leaf, mi, layers):
    """The controller's copy of the row's template: the chain's values by name on `Holo` / `Mask UV`, the statics, the UV
    helpers, the images, the camera's view size. (copy, [problems])."""
    from ..shading import outlines, textures, values
    from . import controllers
    hv = map_rows()[state["master"]][GROUP_BLOCK]
    template = bpy.data.materials.get(hv["template"])
    name = row["copy_name"].format(character=ctx.character, controller=leaf)
    material = bpy.data.materials.get(name)
    if material is None:
        material = template.copy()
        material.name = name
    # The copy keeps the template's fake user (it waits unassigned until the state is shown) and is on no object, so
    # it records its character: Remove Character finds it by that.
    from ..core import multi
    material[multi.CHARACTER_PROPERTY] = ctx.character
    nodes = material.node_tree.nodes
    problems = []
    merged = state["hv"]["merged"]
    for node_name in (HOLO, MASK_UV):
        node = nodes.get(node_name)
        if node is None:
            problems.append(node_name)
        else:
            values.write_matches(node, merged)
    holo = nodes.get(HOLO)
    if holo is not None:
        for input_name, value in (("Mask Channel", CHANNELS[state["hv"]["mask"]]), ("UseSecondTex", state["hv"]["second"]),
                                  ("Additive", state["hv"]["additive"]), ("Layer Count", float(layers)),
                                  ("UseGhostTable", False),
                                  ("显隐效果开关", bool(merged.switches.get("显隐效果开关", False)))):
            if put(holo, input_name, value) is False:
                problems.append(input_name)
    for node_name, wanted in ((BASE_UVS, state["hv"]["base_uv"]), (SECOND_UVS, state["hv"]["second_uv"])):
        node = nodes.get(node_name)
        for input_name, value in wanted.items():
            if node is None or put(node, input_name, value) is False:
                problems.append("%s.%s" % (node_name, input_name))
    scene = getattr(ctx, "scene", None)
    if scene is not None:
        width, height = outlines.view_size(scene)
        for input_name, value in (("ViewSizeX", width), ("ViewSizeY", height)):
            if nodes.get(MASK_UV) is not None:
                put(nodes[MASK_UV], input_name, float(value))
    mask_image = None
    for node_name, (parameter, colorspace) in row.get("textures", {}).items():
        written = merged.textures.get(parameter)
        for single in node_name.split("|"):
            node = nodes.get(single)
            if node is None:
                continue
            if single == "Second Tex" and not state["hv"]["second"]:
                continue
            path = json_read.resolve_texture(written, ctx.export_root) if written else None
            image = textures.load_image(path, ctx.report) if path is not None else None
            if image is None:
                row_engine.code(ctx, "warn", "controller_outline_texture", "%s: %s not loaded (%s); the template's image "
                                "stays" % (name, single, json_read.clean_texture_path(written) if written else parameter))
                continue
            textures.set_colorspace(image, colorspace)
            textures.set_alpha_mode(image, "CHANNEL_PACKED" if parameter == "Mask" else "STRAIGHT")
            node.image = image
            if parameter == "Mask":
                mask_image = image
    quad = nodes.get("Mask Quad")
    if quad is not None and mask_image is not None and mask_image.size[0] and mask_image.size[1]:
        put(quad, "Width", float(mask_image.size[0]))
        put(quad, "Height", float(mask_image.size[1]))
    from ..shading import materials
    material[materials.SOURCE_PROPERTY] = mi
    material[controllers.CONTROLLER_PROPERTY] = leaf
    material[controllers.SWAP_COPY] = 1            # Refresh Outlines writes the view size (VIEW_INPUTS present on `Mask UV`)
    material[HOLO_PROPERTY] = 1
    material.use_fake_user = True
    return material, problems


def noise_image(ctx, state, row):
    """The modifier's `Noise` image (the chain's `Noise` texture, sRGB bytes read as written)."""
    from ..shading import textures
    written = state["hv"]["merged"].textures.get("Noise")
    path = json_read.resolve_texture(written, ctx.export_root) if written else None
    image = textures.load_image(path, ctx.report) if path is not None else None
    if image is not None:
        textures.set_alpha_mode(image, "CHANNEL_PACKED")
        image.use_fake_user = True              # only the recorded modifier input names it: kept until the State shows it
    return image


def gn_inputs(group, merged):
    """The chain's values on the modifier's value inputs by name (vectors as xyz, `<name> A` the fourth component)."""
    from ..shading import values
    found = {}
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" or item.name in OWN_LIVE:
            continue
        kind = SOCKET_KINDS.get(item.socket_type)
        if kind is None:
            continue
        value = values.value_for(SimpleNamespace(type=kind), merged, item.name)
        if value is values.MISSING:
            continue
        if kind == "VECTOR":
            value = [float(c) for c in tuple(value)[:3]]
        elif kind == "RGBA":
            value = [float(c) for c in tuple(value)[:4]]
        elif kind == "BOOLEAN":
            value = bool(value)
        elif kind == "INT":
            value = int(round(value))
        else:
            value = float(value)
        found[item.name] = value
    return found


def finish_hologram_state(ctx, items):
    """One hologram controller's state (`items`: its state items from `controllers.outline_swap_items`, one per outline
    copy): the row's groups, the controller's copy of the template, the anchors and the live modifier recorded on every
    part object the items reach. True when it was built."""
    from ..effects import effect_sources
    from ..importer import mesh_split
    from . import controllers
    first = items[0]
    row, properties, material_json = first["row"], first["properties"], first["material_json"]
    leaf = effect_sources.leaf(first["controller"])
    groups = map_rows()[first["master"]].get(GROUP_BLOCK) or {}
    needs = dict(groups, live_group=row["live_group"], template=groups.get("template"))
    if not controllers.swap_groups(ctx, needs):
        row_engine.code(ctx, "warn", "controller_hologram_groups", "%s: the hologram groups are not usable (%s); "
                        "not built" % (leaf, package.OLDER_COMPENDIUM))
        return False
    view = json_read.with_master_defaults(material_json)
    try:
        hv = hologram_state(properties, view, material_json, row)
    except (KeyError, ValueError) as error:
        row_engine.code(ctx, "warn", "controller_outline_values", "%s: %s cannot be read (%s); not built" % (
            leaf, first["master"], error))
        return False
    body = any(item.get("body") for item in items)
    layers = (row.get("layer_count") or {}).get("BodyAndOutline", 1) if body else 1
    state = {"master": first["master"], "hv": hv}
    copy, problems = make_copy(ctx, row, state, leaf, material_json.material, layers)
    noise = noise_image(ctx, state, row)
    anchors = controllers.swap_anchors(ctx, row)
    group = bpy.data.node_groups.get(row["live_group"])
    shared = gn_inputs(group, hv["merged"]) if group is not None else {}
    reached = []
    for item in items:
        empty = anchors.get(item["outline"].name)
        for source in item["sources"]:
            obj = mesh_split.object_for(ctx, source)
            if obj is None or obj in reached:
                continue
            layers_uv = [layer.name for layer in obj.data.uv_layers]
            inputs = dict(shared, UseState=True, **{"Material": {"id": copy.name},
                                                    "Anchor Object": {"id": empty.name} if empty is not None else None,
                                                    "Noise": {"id": noise.name} if noise is not None else None,
                                                    "UV0 Attr": "UV0" if "UV0" in layers_uv else (layers_uv[0] if layers_uv else "UV0"),
                                                    "Keep Source": not item.get("body"), "UseSpikes": hv["spikes"]})
            live = {"modifier": row["live_modifier"], "group": row["live_group"], "inputs": inputs}
            controllers.record(obj, item["buff"], None, live=live)
            reached.append(obj)
    if not reached:
        return False
    for name in sorted(set(hv["dead"])):
        row_engine.code(ctx, "note", "controller_dead_parameter", "%s: %s is no parameter of the master; skipped" % (leaf, name))
    if problems:
        row_engine.code(ctx, "warn", "controller_param_missing", "%s: no input %s on %s; the template's value stays" % (
            leaf, ", ".join(sorted(set(problems))), copy.name))
    noted = getattr(ctx, "swap_noted", None)
    if noted is None:
        noted = ctx.swap_noted = set()
    if leaf in noted:
        return True
    noted.add(leaf)
    row_engine.code(ctx, "note", "controller_hologram", "%s (%s%s): %s on %s (%s)" % (
        leaf, hv["phase"], "" if hv["t"] is None else " t=%.4f" % hv["t"], copy.name,
        ", ".join(sorted(o.name for o in reached)), "body + outline" if body else "outline"))
    return True
