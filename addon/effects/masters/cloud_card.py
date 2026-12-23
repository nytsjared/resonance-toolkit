"""`M_CloudCard` and `M_CloudCard_PCOpt`: Lili's cloud prop `ELiliYunduoMd10011`, its five cloud meshes.

Both masters fill one template, `WW_CloudCard`, with two group nodes: `NG_CloudCardUV` (sparkle size, SubUV, dissolve
UV) and `NG_CloudCard` (the rest). The PCOpt row is `same_as` the PC row with `UseCardMask` on.

* Routing (`cloud_card_paths`): `M_CloudCard` also names the scene and GI sky-card graphs (`SceneObjMatLib`,
  `RuntimeBP/GI`), which are other shaders. Only the prop's own masters are built (`PATHS`); the others stay unmapped,
  reported `cloud_card_other_master`, and get the placeholder.
* Fill: every unlinked input of both nodes to its interface default, then the chain by name (a colour's alpha 1), the
  PCOpt names through the row's `key_map`, the row's `force` last (PC: `Opacity` 0.25 / `OpPwer` 0.75, the values the
  game drives at runtime, not the MI's 1.0 / 0.5). `SceneLightColor` / `Ambient Color` are linked to `WW_SceneColors` (revision 3, self-lit).
* `cloud_card_bounds` (PC): `HeightBoundsMinZ` / `HeightBoundsExtentZ` and `Bounds Origin` / `Bounds Size` from the
  mesh's `ImportedBounds` (UE cm), so each (MI, mesh) gets its own copy (`copy_key`). PCOpt takes its heights from the
  MI.
* `cloud_card_dissolve` (PC): `UseDissolve` on only when the chain sets the dissolve progress above 0 (no Lili MI or
  controller does). PCOpt forces it off.
* Images by the row's `images`: colour space from the texture's JSON, extension from its address mode
  (`T_CloudCardMask_Soft` clamps: Extend), Channel Packed, Linear.
* Object (`setup`, on every object that wears a copy): `GN_LightVectors` first, `rest_position` on, no shadow;
  PCOpt (`cloud_card_billboard`) `GN_CloudCardBillboard` last, `BillboardEnable` from the MI.
* Family (`pick_family`): a clip whose conditional notifies carry both cloud sets (`..._DSJ<nn>_PCOpt` and
  `..._<nn>`) places the PC set; the preference `cloud_card_family` = PCOpt places the PCOpt set. The other set is
  reported dropped.
"""

import re

from ...core import json_read, modifiers, package
from .. import row_engine
from ...shading import textures, values

MASTER, PCOPT = "M_CloudCard", "M_CloudCard_PCOpt"
FAMILY = (MASTER, PCOPT)
# The master graphs built here: the chain's top JSON below `Client/Content/Aki/`, lower case, no extension.
PATHS = ("character/prop/roleprop/liliprop/eliliyunduomd10011/platform/pc/material/m_cloudcard",
         "render/shaders/effect/cloudcard/m_cloudcard",
         "character/prop/roleprop/liliprop/eliliyunduomd10011/platform/pcoptimizedtrial/material/m_cloudcard_pcopt")
CONTENT = "client/content/aki/"
UV_GROUP, MAIN_GROUP = "NG_CloudCardUV", "NG_CloudCard"
BILLBOARD = "GN_CloudCardBillboard"
INSTALLER = package.OLDER_COMPENDIUM
SWITCHES = ("UseCardMask", "UseDissolve", "UseSunNdotL")
DISSOLVE = "溶解进度"          # the dissolve progress
DISSOLVE_ON = 1e-4
RULE_PATHS, RULE_BOUNDS, RULE_DISSOLVE, RULE_BILLBOARD = (
    "cloud_card_paths", "cloud_card_bounds", "cloud_card_dissolve", "cloud_card_billboard")
# Inputs no JSON key carries: geometry and taps (linked in the template), the bounds (written here), the scene
# light (linked to WW_SceneColors). Not reported as kept.
NOT_JSON = ("Bounds Origin", "Bounds Size", "HeightBoundsMinZ", "HeightBoundsExtentZ", "SceneLightColor",
            "Ambient Color", "Time", "Light Direction")
ADDRESS = {"TA_Wrap": "REPEAT", "TA_Clamp": "EXTEND", "TA_Mirror": "MIRROR"}
MESH_PROPERTIES = ("ww_mesh", "ww_related_model")    # the mesh package: a BP attachment's, a notify DataAsset's
PCOPT_GROUP = re.compile(r"^(?P<stem>.+)_DSJ(?P<n>\d+)_PCOpt$")
PC, PCOPT_FAMILY = "PC", "PCOpt"


def handles(master):
    return master in FAMILY


# ---------------------------------------------------------------------- routing

def content_path(path):
    text = str(path).replace("\\", "/").lower()
    at = text.find(CONTENT)
    text = text[at + len(CONTENT):] if at >= 0 else text
    return text[:-len(".json")] if text.endswith(".json") else text


def route(info, top, report=None):
    """An `M_CloudCard` / `M_CloudCard_PCOpt` chain whose master is not one of the prop's graphs: unmapped, reported."""
    if not handles(info.master) or content_path(top) in PATHS:
        return
    info.status, info.template = "unmapped", None
    if report is not None:
        report.warn("effect", "[cloud_card_other_master] %s: its %s is %s, another graph than the rebuilt cloud "
                              "prop's, so it is not built" % (info.name, info.master, content_path(top)))


# ---------------------------------------------------------------------- copies

def mesh_package(obj):
    for key in MESH_PROPERTIES:
        found = obj.get(key) if obj is not None else None
        if found:
            return str(found)
    return None


def copy_key(info, obj):
    """(signature part, label) setting a PC copy apart per mesh (its bounds), else ("", None)."""
    if info is None or not row_engine.has_rule(info.master, RULE_BOUNDS):
        return "", None
    package = mesh_package(obj)
    if not package:
        return "", None
    leaf = package.replace("\\", "/").rsplit("/", 1)[-1]
    return "|mesh:" + leaf.lower(), leaf


def bounds_of(ctx, package):
    """(origin, extent) of a mesh's `ImportedBounds` (UE cm), or None."""
    from .. import effect_sources
    for entry in effect_sources.load_package(effect_sources.root_of(ctx), package) or []:
        if not isinstance(entry, dict):
            continue
        found = entry.get("ImportedBounds") or (entry.get("Properties") or {}).get("ImportedBounds")
        if isinstance(found, dict) and found.get("Origin") and found.get("BoxExtent"):
            return (tuple(float(found["Origin"][c]) for c in "XYZ"),
                    tuple(float(found["BoxExtent"][c]) for c in "XYZ"))
    return None


def keyed_view(master, view):
    """The PCOpt keys under the PC input names (`key_map`), the leaf's own name kept if it has one."""
    for socket_name, key in (row_engine.row_of(master).get("key_map") or {}).items():
        for table in (view.scalars, view.colors):
            if key in table and socket_name not in table:
                table[socket_name] = table[key]
    return view


def reset(node):
    """Every unlinked input to the group's interface default."""
    by_identifier = {s.identifier: s for s in node.inputs}
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" or not hasattr(item, "default_value"):
            continue
        socket = by_identifier.get(item.identifier)
        if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
            try:
                values.write(socket, item.default_value)
            except (TypeError, ValueError, AttributeError):
                pass


def free(node, name):
    return name in node.inputs and not node.inputs[name].is_linked


def fill(ctx, material, info, obj):
    """Both group nodes from the chain, the bounds, the images and the settings. Returns (written, kept)."""
    from .. import effect_materials
    from ...shading import scene_colors
    master = info.master
    uv, main = values.group_node(material, UV_GROUP), values.group_node(material, MAIN_GROUP)
    where = "%s/%s" % (material.name, MAIN_GROUP)
    if uv is None or main is None:
        row_engine.code(ctx, "warn", "cloud_card_install", "%s has no %s, so it keeps the template's values (%s)"
                        % (material.name, " / ".join(n for n, g in ((UV_GROUP, uv), (MAIN_GROUP, main)) if g is None),
                           INSTALLER))
        return 0, 0
    reset(uv)
    reset(main)
    scene_colors.wire_tree(material.node_tree)          # SceneLightColor / Ambient Color from WW_SceneColors
    view = keyed_view(master, effect_materials.merged(info.json))
    if json_read.master_defaults(info.json) is None:
        row_engine.code(ctx, "warn", "master_defaults_missing", "%s: the master's defaults are not in the export, so "
                        "an input the chain leaves unset keeps the group's own value" % where)
    switches = {name: False for name in SWITCHES}
    if row_engine.has_rule(master, RULE_DISSOLVE):
        switches["UseDissolve"] = float(view.scalars.get(DISSOLVE, 0.0)) > DISSOLVE_ON
    for name, value in switches.items():
        if free(main, name):
            values.set_socket(main.inputs[name], value)
    forced = row_engine.forced(master, row_engine.MESH)
    handled = set(switches) | set(forced)
    written, kept = [], []
    for node in (uv, main):
        done, missed = values.write_matches(node, view, handled, report=ctx.report,
                                            where="%s/%s" % (material.name, node.node_tree.name))
        for socket_name in done:
            socket = node.inputs[socket_name]
            if socket.type == "RGBA":
                values.write(socket, tuple(socket.default_value)[:3] + (1.0,))
        written += done
        kept += [m for m in missed if m not in NOT_JSON]
    if row_engine.has_rule(master, RULE_BOUNDS):
        written += write_bounds(ctx, uv, main, obj, where)
    row_engine.force(ctx, main, master, row_engine.MESH, where)
    images(ctx, material, info, view, where)
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = False
    material.use_transparency_overlap = True
    if kept:
        row_engine.code(ctx, "note", "cloud_card_defaults", "%s: %d input(s) not in the chain keep the interface "
                        "default: %s" % (where, len(kept), ", ".join(kept)))
    return len(written) + len(switches), len(kept)


def write_bounds(ctx, uv, main, obj, where):
    """The PC height range and the dissolve box from the mesh's `ImportedBounds`. Returns the inputs written."""
    package = mesh_package(obj)
    found = bounds_of(ctx, package) if package else None
    if found is None:
        row_engine.code(ctx, "warn", "cloud_card_bounds_missing", "%s: no ImportedBounds for %s, so the height range "
                        "and the dissolve box keep the interface defaults" % (where, package or "the mesh"))
        return []
    origin, extent = found
    out = {(main, "HeightBoundsMinZ"): origin[2] - extent[2], (main, "HeightBoundsExtentZ"): 2.0 * extent[2],
           (uv, "Bounds Origin"): origin, (uv, "Bounds Size"): tuple(2.0 * e for e in extent)}
    done = []
    for (node, name), value in out.items():
        if free(node, name):
            values.set_socket(node.inputs[name], value)
            done.append(name)
    return done


def address(path):
    """The texture's address mode from its JSON beside the file: Extend when both axes clamp, else Repeat."""
    from pathlib import Path
    data = json_read.load(Path(path).with_suffix(".json")) if path else None
    for entry in data if isinstance(data, list) else []:
        props = (entry.get("Properties") or {}) if isinstance(entry, dict) else {}
        modes = {props.get("AddressX", "TA_Wrap"), props.get("AddressY", "TA_Wrap")}
        if len(modes) == 1:
            return ADDRESS.get(modes.pop(), "REPEAT")
    return "REPEAT"


def images(ctx, material, info, view, where):
    from .. import effect_sources, model_effects
    root = effect_sources.root_of(ctx)
    for node_name, key in (row_engine.row_of(info.master).get("images") or {}).items():
        image_node = model_effects.image_node_named(material, node_name)
        written_path = view.textures.get(key)
        if image_node is None:
            row_engine.code(ctx, "warn", "cloud_card_install", "%s has no image node %s (%s)"
                            % (material.name, node_name, INSTALLER))
            continue
        if not written_path:
            ctx.report.warn("texture", "%s: the chain binds no %s, so %s stays empty" % (where, key, node_name))
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written_path, root)
        image = model_effects.image_for(ctx, material, written_path, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s stays empty"
                                       % (where, key, effect_sources.leaf(effect_sources.norm(written_path)), node_name))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        image_node.image = image
        image_node.interpolation = "Linear"
        image_node.extension = address(path)


# ---------------------------------------------------------------------- object

def setup(ctx, obj, material, info):
    """The object stack and settings of a mesh wearing a cloud copy."""
    if info is None or not handles(info.master) or obj is None or obj.type != "MESH":
        return
    obj.add_rest_position_attribute = True          # height and card radius read the pre-skinned position
    obj.visible_shadow = False
    light = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
                  and m.node_group.name.split(".")[0] == modifiers.LIGHT_VECTORS), None)
    if light is None:
        light = modifiers.add_modifier(ctx, obj, modifiers.LIGHT_VECTORS, modifiers.LIGHT_VECTORS)
        if light is not None:
            modifiers.fill_light_vectors(ctx, light)
    if light is not None:
        obj.modifiers.move(list(obj.modifiers).index(light), 0)      # lightDir for NdotL
    if row_engine.has_rule(info.master, RULE_BILLBOARD):
        billboard(ctx, obj, info)


def billboard(ctx, obj, info):
    """`GN_CloudCardBillboard` last on the object, `BillboardEnable` from the MI."""
    from .. import effect_materials
    from . import refraction_mp
    modifier = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
                     and m.node_group.name.split(".")[0] == BILLBOARD), None)
    if modifier is None:
        group = refraction_mp.groups_named(ctx, (BILLBOARD,)).get(BILLBOARD)
        if group is None:
            row_engine.code(ctx, "warn", "cloud_card_install", "%s: %s is not in the compendium, so the PCOpt cards "
                            "are not turned to the camera (%s)" % (obj.name, BILLBOARD, INSTALLER))
            return
        modifier = obj.modifiers.new(BILLBOARD, "NODES")
        modifier.node_group = group
    obj.modifiers.move(list(obj.modifiers).index(modifier), len(obj.modifiers) - 1)
    view = effect_materials.merged(info.json)
    ids = modifiers.input_identifiers(modifier.node_group)
    if "BillboardEnable" in ids and "BillboardEnable" in view.scalars:
        modifiers.set_input(modifier, ids["BillboardEnable"], float(view.scalars["BillboardEnable"]))
    if getattr(ctx.scene, "camera", None) is None:
        row_engine.code(ctx, "note", "cloud_card_no_camera", "%s: the scene has no camera, so the cards face none "
                        "until one is set" % obj.name)


# ---------------------------------------------------------------------- notify family

def family(ctx):
    """`PC` (the default) or `PCOpt`: the test's `ctx.cloud_card_family`, else the preference."""
    chosen = getattr(ctx, "cloud_card_family", None)
    if chosen is None:
        from ...core import prefs
        chosen = getattr(prefs.get(), "cloud_card_family", None)
    return PCOPT_FAMILY if chosen == PCOPT_FAMILY else PC


def pick_family(ctx, chosen):
    """[(notify, where)] without the cloud set the family does not place: among a clip's conditional notifies, a
    group `<stem>_DSJ<nn>_PCOpt` whose twin `<stem>_<nn>` is there too is a PC / PCOpt pair; one side is dropped,
    reported."""
    from .. import effect_sources

    def leaf_of(notify):
        return effect_sources.leaf(effect_sources.norm((notify.get("effect") or {}).get("group") or ""))

    conditional = {leaf_of(n) for n, _w in chosen if (n.get("effect") or {}).get("conditional")}
    pairs = {}
    for name in conditional:
        match = PCOPT_GROUP.match(name)
        twin = "%s_%s" % (match.group("stem"), match.group("n")) if match else None
        if twin in conditional:
            pairs[name], pairs[twin] = PCOPT_FAMILY, PC
    if not pairs:
        return chosen
    keep = family(ctx)
    kept, dropped = [], []
    for notify, where in chosen:
        name = leaf_of(notify)
        side = pairs.get(name) if (notify.get("effect") or {}).get("conditional") else None
        (dropped if side is not None and side != keep else kept).append((notify, where))
    if dropped:
        row_engine.code(ctx, "note", "cloud_card_family", "%s cloud family placed (preference cloud_card_family); the "
                        "%s set's %d notify(s) not placed: %s" % (keep, PC if keep == PCOPT_FAMILY else PCOPT_FAMILY,
                                                                 len(dropped), ", ".join(sorted({leaf_of(n) for n, _w
                                                                                                in dropped}))))
    return kept
