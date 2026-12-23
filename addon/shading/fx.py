"""Companion effects -- `NG_HairFX_Final` and `NG_SPSkirtFX_Final` after a main shader group.

Some effects are not in the worn material's JSON at all but in a **companion** JSON in the
same model folder that no mesh material wears: Aimisi's hair effect is in
`MI_R2T1AimisiMd10011HairFX.json` (and `HairFX2`), her skirt effect in
`MI_Char_Aimisi_SPSkirt.json`. The compendium holds a hand-built group per effect that goes
**straight after the main shader group**: `Final` and `Albedo` in, `Color` out.

* A companion is found by its parameters: an unworn JSON whose own keys cover at least
  half of a compendium group's inputs.
* It attaches to the worn material whose section the mesh JSON hangs it on
  (`LODSectionExtraMaterialMap`, as Md00301's Up_FX on Up02); else to the one with the
  **same base texture** -- HairFX's `MainTex` is `Hair_D`, so the hair, not the bangs;
  SPSkirt's `BaseColTex` is `Item_D`, so the `Item`. The base-texture match compares no names.
* The group's texture nodes are named after the JSON keys, some one group down, so the
  node's groups are copied for the material (only the node's -- the main group's shared
  texture groups are left alone) and filled by key, like the Heart.
* Several companions for one material are its states: Toggle State moves through them in
  order, `HairFX` -> `HairFX2` -> `HairFX`. A model in `data/fx_states.json` (`fx_states.py`) has one companion per
  look instead, moved with its look by `state_table`.
* The closure form of `NG_SPSkirtFX_Final`: one shared group; its textures
  in a frame of the material rebuilt from the compendium's `Compendium` material; its own
  `FX BaseColTex` where the FX `BaseColTex` is not the base `MainTex`; `Use_CircuitLight` / `Use_FlowLight` /
  `Use_TextRain` / `Use_MilkSpark` from the JSON (absent = off), `UseFrontFaceOnly` = not `TwoSided`.
"""

import bpy

from . import effect_compendium, heart, routing, textures, values
from ..core import json_read, linked, naming, paths

GROUPS = ("NG_HairFX_Final", "NG_SPSkirtFX_Final")
FINAL, ALBEDO = "Final", "Albedo"
# Inputs every such group has that say nothing about which effect it is.
GENERIC = {"Time", FINAL, ALBEDO, "Offset", "Matrix", "String_Speed", "Rain_Intensity",
           "NormalStrength"}
COVERAGE = 0.5
BASE_TEXTURES = ("MainTex", "BaseColTex")
SIDECARS = ("_OL", "_HET", "_HETA", "_FS", "_Shadow")
# Masters whose instances are companion effects whatever their name: Aimisi's Mech form hangs her head's circuit
# effect on the `OL_Hair` slot as `Head1FX_OL`, an `_OL` name on the SPSkirt master, not an outline.
FX_MASTERS = ("M_Char_Aimisi_SPSkirt",)

# On the material: the companions in state order, and which one is showing.
STATES = "ww_fx_states"
STATE = "ww_fx_state"
AS_BUILT = "ww_fx_as_built"

# The closure form of `NG_SPSkirtFX_Final`: one shared group, its textures in the
# material -- the `CircuitMask` / `StringTex` closures and the `Normal_Metallic_EffMask` image -- rebuilt from the
# compendium's `Compendium` material.
SKIRT = "NG_SPSkirtFX_Final"
CLOSURE_INPUTS = ("CircuitMask", "StringTex", "CommonNoiseMap")
EFFMASK_INPUTS = ("EffMask_Color", "EffMask_Alpha")
# Absent = off, though the group's default is on. `Use_CircuitLight` is skipped on an older compendium without it.
FROM_JSON = ("Use_CircuitLight", "Use_FlowLight", "Use_TextRain", "Use_MilkSpark")
# Every SPSkirt chain dithers its FX layer (`UseDissolveAndDither`), which scales it to 2/3 in the game.
FX_OPACITY, FX_OPACITY_VALUE = "FX Opacity", 0.667
# The master's default where the chain leaves it unset.
UNSET_VALUES = {"ScanLine_Speed": 0.0}
HALF_FOV = "HalfFOV"                                  # the scene camera's horizontal half angle at import
FRONT_ONLY = "UseFrontFaceOnly"                       # = not TwoSided
TEXTURE_FRAME = "SPSkirt Textures"
FX_NODES = "ww_fx_nodes"                              # on the material: its image nodes the companion fills
FX_ALBEDO, FX_UV = "FX BaseColTex", "FX UV0"          # only where the FX BaseColTex is not the base MainTex
FX_ALBEDO_KEY = "BaseColTex"


# ------------------------------------------------------------------------------ finding companions

def group_inputs(compendium):
    """{group: its input names}, read through a link so nothing lands in the file."""
    found, library = {}, None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            target.node_groups = [g for g in GROUPS if g in source.node_groups]
        for group in target.node_groups:
            if group is None:
                continue
            library = group.library
            found[group.name] = {i.name for i in group.interface.items_tree
                                 if getattr(i, "item_type", "") == "SOCKET"
                                 and i.in_out == "INPUT"}
        return found
    finally:
        linked.end(before)


def own_keys(path):
    """The JSON's own keys, without what its parents add: the library fills in every
    material's common parameters, which would make anything look like a companion."""
    parsed = json_read.normalise(json_read.load(path))
    return (set(parsed["scalars"]) | set(parsed["colors"]) | set(parsed["switches"])
            | set(parsed["textures"]))


def companions(ctx, inputs):
    """[(group, JSON path)] for every unworn JSON in the model folder that is an effect."""
    model_dir = paths.to_path(ctx.model_path).parent
    worn = {naming.strip_suffix(name) for name in ctx.json}
    found = []
    for path in sorted(model_dir.glob("MI_*.json")):
        if path.stem in worn:
            continue
        if any(marker in path.stem for marker in SIDECARS) and master_of(ctx, path) not in FX_MASTERS:
            continue
        keys = own_keys(path)
        best = None
        for group, names in inputs.items():
            own = names - GENERIC
            share = len(own & keys) / len(own) if own else 0.0
            if share >= COVERAGE and (best is None or share > best[1]):
                best = (group, share)
        if best is not None:
            found.append((best[0], path))
    return found


def master_of(ctx, path):
    """The master at the top of a JSON's parent chain (its stem), or None."""
    from pathlib import Path
    material = json_read.read_material(path.stem, path.parent, ctx.export_root, None, ctx.model_materials)
    chain = list(getattr(material, "parents", []) or [])
    return Path(chain[-1]).stem if chain else None


def base_file(material_json):
    for key in BASE_TEXTURES:
        path = material_json.resolved.get(key)
        if path is not None:
            return textures.key(path)
    return None


def attach(ctx, found):
    """{worn material name: (group, [companion MaterialJson, ...])}: the section the mesh JSON hangs the
    companion on (`LODSectionExtraMaterialMap`, as Md00301's Up_FX -> Up02), else by base texture."""
    from . import face_shadow
    model_dir = paths.to_path(ctx.model_path).parent
    by_base = {}
    for name, material_json in ctx.json.items():
        key = base_file(material_json)
        if key is not None:
            by_base.setdefault(key, []).append(name)
    hosts = face_shadow.all_extra_hosts(ctx)          # every model of the import (a split character)
    attached = {}
    for group, path in found:
        companion = json_read.read_material(path.stem, model_dir, ctx.export_root, None,
                                            ctx.model_materials)
        host = next((h for k, h in hosts.items() if naming.same_asset(k, path.stem)), None)
        key = base_file(companion)
        if host is not None:
            targets = [name for name in ctx.json if naming.same_asset(name, host)]
        else:
            targets = by_base.get(key, []) if key else []
        if len(targets) != 1:
            ctx.report.warn("effect", "%s (%s) matches %d worn material(s) by its %s, so it was not "
                                      "attached: %s"
                                      % (path.stem, group, len(targets),
                                         "host section %s" % host if host else "base texture",
                                         targets or "none"))
            continue
        entry = attached.setdefault(targets[0], (group, []))
        if entry[0] != group:
            ctx.report.warn("effect", "%s asks for %s and %s; only %s was kept"
                                      % (targets[0], entry[0], group, entry[0]))
            continue
        entry[1].append(companion)
    from . import fx_states
    for name, (group, states) in list(attached.items()):
        states.sort(key=lambda m: (len(m.material), m.material))   # HairFX before HairFX2
        ordered = fx_states.order(ctx.model_path, name, states)
        if ordered is not None:
            attached[name] = (group, ordered)
            ctx.fx_tabled = set(getattr(ctx, "fx_tabled", set())) | {name}
    return attached


def append_groups(ctx, compendium, wanted):
    """The groups the companions need -- and Sparkle, Second/Rim, fire hair, distortion and
    the refraction effects -- reused from an earlier character when it brought them, helpers
    folded only onto identical ones."""
    from ..core import multi
    found = multi.append_groups(compendium, sorted(wanted), ctx.report, "effect")
    for name in wanted:
        if name not in found:
            ctx.report.warn("effect", "%s did not arrive from %s" % (name, effect_compendium.COMPENDIUM))
    return found


def prepare(ctx):
    """Find the companions, attach them, append their groups."""
    ctx.fx = {}
    ctx.fx_groups = {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None or ctx.model_path is None:
        return {}
    inputs = group_inputs(compendium)
    if not inputs:
        return {}
    found = companions(ctx, inputs)
    if not found:
        return {}
    ctx.fx = attach(ctx, found)
    if ctx.fx:
        ctx.fx_groups = append_groups(ctx, compendium, {g for g, _s in ctx.fx.values()})
        ctx.report.note("effect: %s" % "; ".join(
            "%s <- %s (%s)" % (name, group, ", ".join(m.material if m is not None else "no effect"
                                                      for m in states))
            for name, (group, states) in ctx.fx.items()))
    return ctx.fx


# ------------------------------------------------------------------------------ the node

def own_node_groups(node):
    """The node's group, and every texture-holding group inside it, as copies of the
    material's own. Only this node's: the main group's texture groups stay shared."""
    memo, copies = {}, {}

    def owned(tree):
        for inner in tree.nodes:
            group = inner.node_tree if inner.type == "GROUP" else None
            if group is None or not heart.holds_textures(group, memo):
                continue
            if group.name not in copies:
                copies[group.name] = group.copy()
                owned(copies[group.name])
            inner.node_tree = copies[group.name]

    node.node_tree = node.node_tree.copy()
    owned(node.node_tree)


def trees_under(node):
    trees, seen, memo = [], set(), {}

    def walk(tree):
        if tree is None or tree.name in seen:
            return
        seen.add(tree.name)
        trees.append(tree)
        for inner in tree.nodes:
            if (inner.type == "GROUP" and inner.node_tree is not None
                    and heart.holds_textures(inner.node_tree, memo)):
                walk(inner.node_tree)

    walk(node.node_tree)
    return trees


def insert(ctx, name, material, group):
    """Straight after the main group: Final and Albedo in, Color to what Final fed."""
    template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
    main = effect_compendium.main_group(material, template)
    if main is None or FINAL not in main.outputs or ALBEDO not in main.outputs:
        ctx.report.warn("effect", "%s has no main group with %s and %s, so %s was not "
                                  "inserted" % (material.name, FINAL, ALBEDO, group.name))
        return None
    from ..core import chain
    tree = material.node_tree
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.name = node.label = naming.strip_suffix(group.name)
    node.location = (main.location.x + 260, main.location.y + 200)
    # The character-specific slot of the colour chain (`chain.py`).
    if not chain.insert(material, main, node):
        tree.nodes.remove(node)
        ctx.report.warn("effect", "%s's main group has no linked %s, so %s was not "
                                  "inserted" % (material.name, FINAL, group.name))
        return None
    if closure_form(group):
        build_textures(ctx, material, node)         # shared group, its textures in the material
    else:
        own_node_groups(node)
    tree.links.new(main.outputs[ALBEDO], node.inputs[ALBEDO])
    return node


# ------------------------------------------------------------------------------ the closure form

def closure_form(group):
    """The closure version of `NG_SPSkirtFX_Final`, by its closure inputs."""
    return any(getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT" and i.name in CLOSURE_INPUTS
               and i.socket_type == "NodeSocketClosure" for i in group.interface.items_tree)


def skirt_recipe(ctx):
    """The compendium `Compendium` material's nodes upstream of its SPSkirt node's closure and `EffMask_*` inputs (to
    their Closure Inputs), and their links into it. Read once per run, through a link."""
    if hasattr(ctx, "spskirt_recipe"):
        return ctx.spskirt_recipe
    from . import glass, second_rim
    ctx.spskirt_recipe, library = None, None
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        return None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            if glass.COMPENDIUM_MATERIAL not in source.materials:
                return None
            target.materials = [glass.COMPENDIUM_MATERIAL]
        material = target.materials[0]
        library = material.library
        tree = material.node_tree
        skirt = next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
                      and naming.strip_suffix(n.node_tree.name) == SKIRT), None)
        if skirt is None:
            return None
        sockets = [s for s in skirt.inputs if s.name in CLOSURE_INPUTS + EFFMASK_INPUTS]
        nodes, todo = [], [link.from_node for s in sockets for link in s.links]
        while todo:
            found = todo.pop()
            if found in nodes:
                continue
            nodes.append(found)
            if found.bl_idname != "NodeClosureInput":
                todo.extend(link.from_node for s in found.inputs for link in s.links)
        if not nodes:
            return None
        recipe = second_rim.recipe_of(tree, nodes, TEXTURE_FRAME)
        recipe["into"] = [(link.from_node.name, link.from_socket.identifier, link.from_socket.name, s.name)
                          for s in sockets for link in s.links]
        ctx.spskirt_recipe = recipe
        return recipe
    finally:
        linked.end(before)


def build_textures(ctx, material, node):
    """The compendium's SPSkirt texture frame in this material, into the node; its image nodes listed on the
    material for `fill`."""
    from . import second_rim
    recipe = skirt_recipe(ctx)
    if recipe is None:
        ctx.report.warn("effect", "[spskirt_textures_missing] %s: the compendium's Compendium material has no %s "
                                  "texture wiring, so %s has no masks" % (material.name, SKIRT, node.name))
        return {}
    x, y = second_rim.location_of(node)
    made = second_rim.build_frame(ctx, material, recipe, (x - 900.0, y - 300.0), groups={})
    for from_name, from_id, from_label, to_name in recipe["into"]:
        source = made.get(from_name)
        out = second_rim.socket_by(source.outputs, from_id, from_label) if source is not None else None
        if out is None or node.inputs.get(to_name) is None:
            ctx.report.warn("effect", "%s: %s.%s -> %s.%s could not be made" % (material.name, from_name,
                                                                               from_label, node.name, to_name))
            continue
        material.node_tree.links.new(out, node.inputs[to_name])
    material[FX_NODES] = [n.name for n in made.values() if n.type == "TEX_IMAGE"]
    return made


def material_images(material, node):
    """The image nodes a companion fills: inside the node's groups, and the material's own (closure form)."""
    found = [n for t in trees_under(node) for n in t.nodes if n.type == "TEX_IMAGE"]
    names = list(material.get(FX_NODES) or [])
    found += [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE" and n.name in names]
    return found


def texture_sources(companion, keys, report, where):
    """{key: file} -- the companion's textures, and for a key of `keys` the chain leaves unset the SPSkirt master's
    default (`CachedExpressionData`, never the compendium's leftover image)."""
    sources = dict(companion.resolved)
    missing = [k for k in keys if k not in sources]
    if not missing:
        return sources
    master = (json_read.master_defaults(companion) or {}).get("textures", {})
    root = paths.find_export_root(companion.path) if getattr(companion, "path", None) else None
    for key in missing:
        written = master.get(key)
        found = json_read.resolve_texture(written, root) if written and root is not None else None
        if found is not None:
            sources[key] = found
            report.note("effect: %s: %s unset in %s, the master's %s" % (where, key, companion.material,
                                                                         found.name))
        else:
            report.warn("effect", "%s: %s unset in %s and no master default found; the node stays empty"
                                  % (where, key, companion.material))
    return sources


def skirt_switches(material, node, companion, scene=None):
    """On every SPSkirt node: `Use_CircuitLight` / `Use_FlowLight` / `Use_TextRain` / `Use_MilkSpark` from the JSON
    (absent = off), `UseFrontFaceOnly` = not `TwoSided` (resolved up the chain), `FX Opacity` 0.667, `ScanLine_Speed`
    the master's 0 when unset, `HalfFOV` from the scene camera (it does not follow the camera afterwards)."""
    if naming.strip_suffix(node.node_tree.name) != SKIRT:
        return
    socket = node.inputs.get(FX_OPACITY)
    if socket is not None and not socket.is_linked:
        socket.default_value = FX_OPACITY_VALUE
    for name, value in UNSET_VALUES.items():
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked and not values.has_key(companion, name):
            socket.default_value = value
    socket = node.inputs.get(HALF_FOV)
    if socket is not None and not socket.is_linked and scene is not None:
        from ..core import camera_view
        fov = camera_view.half_fov(scene)
        if fov is not None:
            socket.default_value = fov
    for name in FROM_JSON:
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            socket.default_value = bool(companion.switches.get(name, False))
    socket = node.inputs.get(FRONT_ONLY)
    if socket is not None and not socket.is_linked:
        socket.default_value = not bool(json_read.base_property(companion, "TwoSided"))


def fx_albedo(ctx, name, material, node, companion):
    """`Albedo` is the base shader's, unless the companion's `BaseColTex` is another file than
    the base `MainTex` (Md00301's Up_FX: `UPSp_D`): then its own image node on UV0."""
    path = companion.resolved.get(FX_ALBEDO_KEY)
    if path is None or textures.key(path) == base_file(ctx.json[name]):
        return None
    tree = material.node_tree
    image_node = tree.nodes.new("ShaderNodeTexImage")
    image_node.name = image_node.label = FX_ALBEDO
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.name = uv.label = FX_UV
    uv.uv_map = "UV0"
    image_node.interpolation, image_node.extension = "Linear", "REPEAT"
    x, y = node.location
    image_node.location, uv.location = (x - 320.0, y + 260.0), (x - 520.0, y + 260.0)
    tree.links.new(uv.outputs["UV"], image_node.inputs["Vector"])
    image = textures.load_image(path, ctx.report)
    if image is not None:
        textures.apply_settings(image, path, ctx.report)
        image_node.image = image
    tree.links.new(image_node.outputs["Color"], node.inputs[ALBEDO])
    ctx.report.note("effect: %s: %s's %s is %s, not the base MainTex, so the FX layer reads its own" % (
        material.name, companion.material, FX_ALBEDO_KEY, path.name))
    return image_node


def fill(material, node, companion, report, scene=None):
    """The companion's textures into the node's texture nodes by key, then its
    values onto the node's inputs, then the SPSkirt switches."""
    placed = []
    images = material_images(material, node)
    keys = {heart.key_of(n.name) for n in images}
    where = "%s/%s" % (material.name, node.name)
    own = {heart.key_of(n) for n in material.get(FX_NODES) or []}
    for key, path in texture_sources(companion, own, report, where).items():
        nodes = [n for n in images if heart.key_of(n.name) == key]
        if not nodes or key not in keys:
            continue
        image = textures.load_image(path, report)
        if image is None:
            continue
        textures.apply_settings(image, path, report)
        for texture in nodes:
            texture.image = image
        placed.append(key)
    _written, missed = values.write_matches(node, companion, report=report, where=where)
    skirt_switches(material, node, companion, scene)
    missed = [m for m in missed if m != "Time" and m not in FROM_JSON + (FRONT_ONLY, FX_OPACITY, HALF_FOV)
              and m not in UNSET_VALUES]
    if missed:
        report.warn("effect", "%s/%s kept %d default(s): %s"
                              % (material.name, node.name, len(missed), ", ".join(missed)))
    return placed


# ------------------------------------------------------------------------------ states

def snapshot(material, node):
    """The node as it came from the compendium, to go back to before each state."""
    images = {}
    for tree in trees_under(node):
        for inner in tree.nodes:
            if inner.type == "TEX_IMAGE" and inner.image is not None:
                images["%s|%s" % (tree.name, inner.name)] = {
                    "name": inner.image.name,
                    "path": inner.image.filepath,
                    "colorspace": inner.image.colorspace_settings.name,
                    "alpha": inner.image.alpha_mode}
    inputs = {}
    for socket in node.inputs:
        if socket.is_linked or not hasattr(socket, "default_value"):
            continue
        value = socket.default_value
        inputs[socket.identifier] = list(value) if hasattr(value, "__len__") else value
    material[AS_BUILT] = {"node": node.name, "images": images, "inputs": inputs}


def restore_image(entry):
    """The very image the snapshot saw, when it is still there -- a reload by path would
    hand back whichever datablock of that file came first -- else the file again."""
    image = bpy.data.images.get(entry.get("name", ""))
    if image is not None and image.filepath == entry["path"]:
        return image
    try:
        return bpy.data.images.load(bpy.path.abspath(entry["path"]), check_existing=True)
    except RuntimeError:
        return None


def reset(material):
    built = material.get(AS_BUILT)
    node = material.node_tree.nodes.get(built["node"]) if built else None
    if node is None:
        return None
    trees = {tree.name: tree for tree in trees_under(node)}
    for key, entry in built["images"].items():
        tree_name, node_name = key.split("|", 1)
        inner = trees[tree_name].nodes.get(node_name) if tree_name in trees else None
        if inner is None:
            continue
        image = restore_image(entry)
        if image is None:
            continue
        textures.set_colorspace(image, entry["colorspace"])
        textures.set_alpha_mode(image, entry["alpha"])
        inner.image = image
    by_id = {s.identifier: s for s in node.inputs}
    for identifier, value in built["inputs"].items():
        socket = by_id.get(identifier)
        if socket is not None and not socket.is_linked:
            socket.default_value = value
    return node


def run(ctx):
    """Per worn material with a companion: insert (which owns or builds its textures), snapshot,
    fill with the first state."""
    built = {}
    for name, (group_name, states) in getattr(ctx, "fx", {}).items():
        group = ctx.fx_groups.get(group_name)
        material = ctx.materials.get(name)
        if group is None or material is None:
            continue
        node = insert(ctx, name, material, group)
        if node is None:
            continue
        from . import fx_states
        snapshot(material, node)
        real = [m for m in states if m is not None]
        if real:
            fx_albedo(ctx, name, material, node, real[0])
        start = 0                                       # the import's look
        if name in getattr(ctx, "fx_tabled", set()):
            material[fx_states.TABLE_PROPERTY] = paths.to_path(ctx.model_path).stem
        if states[start] is None:
            fx_states.effect_off(node)
        else:
            fill(material, node, states[start], ctx.report, getattr(ctx, "scene", None))
        material[STATES] = fx_states.names_of(states)
        material[STATE] = start
        built[name] = node
    return built


def go_to(armature, material, index, report):
    """One material to its state `index`: the node back as built, then that companion's fill (or the effect off for a
    state with none), then, for a tabled material, its outlines. Returns (old, new) state names, or None."""
    from ..states import state_switch
    from . import fx_states
    model = state_switch.model_path_of(armature)
    states = list(material.get(STATES) or [])
    if model is None or not (0 <= index < len(states)):
        return None
    current = int(material.get(STATE, 0))
    node = reset(material)
    if node is None:
        return None
    if states[index] == fx_states.NONE:
        fx_states.effect_off(node)
    else:
        companion = json_read.read_material(states[index], model.parent, paths.find_export_root(model), report)
        fill(material, node, companion, report, bpy.context.scene)
    material[STATE] = index
    if material.get(fx_states.TABLE_PROPERTY):
        from . import materials as materials_module
        source = material.get(materials_module.SOURCE_PROPERTY) or material.name
        fx_states.show_outlines(armature, model, source, index, report)
    return states[current], states[index]


def cycle(armature, report, tabled=True):
    """Toggle State: every material with more than one companion takes the next one. `tabled` False leaves the
    materials whose companions follow the looks where they are (`state_table` moves those with the look)."""
    from ..states import state_switch
    from . import fx_states
    model = state_switch.model_path_of(armature)
    if model is None:
        return []
    moved = []
    for material, _source in state_switch.materials_on(armature):
        states = list(material.get(STATES) or [])
        if len(states) < 2 or (not tabled and material.get(fx_states.TABLE_PROPERTY)):
            continue
        current = int(material.get(STATE, 0))
        step = go_to(armature, material, (current + 1) % len(states), report)
        if step is not None:
            moved.append(step)
    for old, new in moved:
        report.note("effect: %s -> %s" % (old, new))
    if moved:
        # The reset puts back the images the effect was built with, which can be the compendium's packed copies.
        from types import SimpleNamespace
        from . import shader_assets
        shader_assets.complete(SimpleNamespace(export_root=paths.find_export_root(model), report=report))
    return moved
