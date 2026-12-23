"""`M_Weapon_SP`: weapon gems, prop crystals and bike tyres on `NG_WeaponSP`, in a copy of the compendium's
`WW_Weapon_SP` template.

One fill serves every place the master is drawn: a weapon or prop model's own slot (`prepare` and `run` here, from
the pipeline), an effect mesh an animation notify places (`effects/masters/weapon_sp_mesh.py`), and any other caller
that holds a copy of the template and the material's JSON (`fill`).

* Every free input of the `Weapon SP` node goes back to its interface default (the master's defaults), then the chain
  over the master JSON's own defaults fills it by name. A four-number parameter fills `<name>` (x, y, z) and
  `<name> A` (w); a colour takes its RGB with alpha 1.
* The render switches (`Render_Structure`, `Render_FlashDiamond`, `Render_FlashDiamond_Out`) come from the chain's
  statics, off when it does not name them; `TwoSided` from the chain's resolved setting; `UseELayer` off. The E-layer
  inputs keep their defaults: a material controller sets them while the game runs, the chain never does.
* Images by parameter (`SLOTS`). A parameter the chain leaves unset takes the master's default texture from the
  export, as the game does; `MainTex`'s default is a 1x1 white, so its image is unlinked and the input's own white
  acts. Colour space from each texture's own JSON (a `_D` texture in the normal slot stays sRGB), Linear, Repeat,
  alpha Channel Packed. `E_Tex` stays empty (the E-layer is off).
* `BLEND_Translucent` draws Blended with Transparency Overlap on; every other blend mode Dithered. Back faces are
  culled, for the camera and for shadows, unless the material is two-sided. The object casts shadows in every
  permutation, and gets UV0-UV3 (a missing set copied from the last one).
* The permutation follows from the switches and the blend mode. Those never seen in a game frame, only in the
  shader maps (two-sided `P-C`, structure-off `P-D`, all switches off), are reported `permutation_unverified`; a
  combination outside the known ones is reported `permutation_not_decoded` and still filled.
"""

from ..core import json_read, naming
from . import routing, textures
from ..core import reroute

MASTER = "M_Weapon_SP"
TEMPLATE = routing.WEAPON_SP
GROUP, NODE = "NG_WeaponSP", "Weapon SP"
RENDER_SWITCHES = ("Render_Structure", "Render_FlashDiamond", "Render_FlashDiamond_Out")
TWO_SIDED, E_LAYER = "TwoSided", "UseELayer"
# Fed by the template's own nodes (the light, the scene time, the MainTex image) or closures.
LINKED = ("Light Direction", "Time", "MainTex", "Textures", "Voronoi", "E_Tex")
E_PREFIX = "E_"
# Texture parameter -> image node.
MAIN_TEX = "MainTex"
SLOTS = {MAIN_TEX: "MainTex", "Base_NormalMap": "Image Char", "Structure_Light_Tex": "Image Structure",
         "Diamond_MainTex": "Image Diamond", "StructureNormal_Tex": "Image StructureNormal",
         "VoronoiNormal_Tex": "Image Voronoi"}
E_TEX_NODE = "E_Tex"
TRANSLUCENT = "BLEND_Translucent"
UV_LAYERS = ("UV0", "UV1", "UV2", "UV3")
# (structure, flash diamond, flash diamond out, two-sided, translucent) -> permutation, and whether a game frame
# checked it.
PERMUTATIONS = {(True, False, False, False, False): ("P-A", True),
                (True, True, True, False, False): ("P-B", True),
                (True, True, False, True, False): ("P-C", False),
                (False, True, False, False, False): ("P-D", False),
                (True, True, True, False, True): ("P-E", True),
                (False, False, False, False, False): ("master", False)}


# ---------------------------------------------------------------------- the chain

def group_node(material):
    if material is None or material.node_tree is None:
        return None
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def switches(material_json):
    """The group's five switches from the chain: statics absent = off, `TwoSided` resolved, `UseELayer` off."""
    found = {name: bool(material_json.switches.get(name, False)) for name in RENDER_SWITCHES}
    found[TWO_SIDED] = json_read.two_sided(material_json)
    found[E_LAYER] = False
    return found


def blend_of(material_json):
    return json_read.base_property(material_json, "BlendMode")


def permutation(found, translucent):
    """(name, checked against a game frame) of a switch set; ('undecoded', False) outside the known ones."""
    key = (found["Render_Structure"], found["Render_FlashDiamond"],
           found["Render_FlashDiamond"] and found["Render_FlashDiamond_Out"], found[TWO_SIDED], bool(translucent))
    return PERMUTATIONS.get(key, ("undecoded", False))


def reset_inputs(node):
    """Every free input to its interface default."""
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" or not hasattr(item, "default_value"):
            continue
        socket = next((s for s in node.inputs if s.identifier == item.identifier), None)
        if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
            try:
                socket.default_value = item.default_value
            except (TypeError, ValueError, AttributeError):
                pass


def write_values(ctx, node, material_json, where):
    """Interface defaults, the switches, then the chain over the master's defaults by name. Returns (written,
    missed)."""
    from . import values
    reset_inputs(node)
    found = switches(material_json)
    for name, value in found.items():
        if name in node.inputs:
            values.write(node.inputs[name], value)
    handled = set(found) | set(LINKED) | {s.name for s in node.inputs if s.name.startswith(E_PREFIX)}
    view = json_read.with_master_defaults(material_json)
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    if missed:
        ctx.report.warn("value", "%s: neither the chain nor the master names %s, so they keep the group's defaults"
                                 % (where, ", ".join(missed)))
    return written, missed


# ---------------------------------------------------------------------- images

def image_node(material, name):
    return next((n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"
                 and naming.strip_suffix(n.name) == name), None)


def texture_for(material_json, key, root):
    """(written, path, from the master) for one texture parameter: the chain's, else the master's default."""
    written = material_json.textures.get(key)
    master = False
    if not written:
        written = ((json_read.master_defaults(material_json) or {}).get("textures") or {}).get(key)
        master = bool(written)
    if not written:
        return None, None, master
    path = (getattr(material_json, "resolved", None) or {}).get(key) if not master else None
    if path is None:
        path = json_read.resolve_texture(written, root, getattr(material_json, "model_dir", None),
                                         getattr(material_json, "home_dirs", ()))
    return written, path, master


def main_tex_link(material, node, on):
    """Link `MainTex` from its image node, or unlink it so the input's white acts."""
    socket = node.inputs.get(MAIN_TEX)
    source = image_node(material, SLOTS[MAIN_TEX])
    if socket is None:
        return
    links = material.node_tree.links
    if not on:
        reroute.unlink(material.node_tree, socket)
    elif source is not None and not socket.is_linked:
        links.new(source.outputs["Color"], socket)


def images(ctx, material, node, material_json, root, where):
    """The slots' textures, the master's default for an unset one. Returns the slots filled."""
    filled = []
    for key, node_name in SLOTS.items():
        target = image_node(material, node_name)
        if target is None:
            ctx.report.warn("texture", "%s has no %s node, so %s is not drawn" % (material.name, node_name, key))
            continue
        written, path, master = texture_for(material_json, key, root)
        if key == MAIN_TEX:
            default_white = master or not written
            main_tex_link(material, node, not default_white)
            if default_white:
                target.image = None
                continue
        if not written:
            ctx.report.warn("texture", "%s: neither the chain nor the master names %s, so %s stays empty"
                                       % (where, key, node_name))
            continue
        if path is None or not path.is_file():
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keeps the template's"
                                       % (where, key, routing.clean_stem(written), node_name))
            continue
        image = textures.load_image(path, ctx.report)
        if image is None:
            continue
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
        target.image = image
        target.interpolation = "Linear"
        target.extension = "REPEAT"
        filled.append(key)
    e_tex = image_node(material, E_TEX_NODE)
    if e_tex is not None:
        e_tex.image = None              # the E-layer is off
    return filled


# ---------------------------------------------------------------------- settings and the object

def settings(material, translucent, two_sided):
    if translucent:
        material.surface_render_method = "BLENDED"
        material.use_transparency_overlap = True
    else:
        material.surface_render_method = "DITHERED"
    material.use_backface_culling = not two_sided
    material.use_backface_culling_shadow = not two_sided


def pad_uvs(ctx, obj, where):
    """UV0-UV3 present: a missing set is a copy of the last one (the vertex shader reads the last set it has)."""
    layers = obj.data.uv_layers if obj is not None and obj.type == "MESH" else None
    if layers is None or not len(layers):
        return []
    padded = []
    for name in UV_LAYERS:
        if name in layers:
            continue
        last = layers[len(layers) - 1]
        source = [loop.uv[:] for loop in last.data]
        made = layers.new(name=name)
        if made is None:
            # A mesh holds at most 8 UV maps.
            ctx.report.warn("material", "%s: no room for UV set %s on %s (8 UV maps already); not padded"
                            % (where, name, obj.name))
            break
        for loop, co in zip(made.data, source):
            loop.uv = co
        padded.append("%s = %s" % (name, last.name))
    if padded:
        ctx.report.note("material: %s: UV sets copied, %s" % (where, ", ".join(padded)))
    return padded


def prepare_object(ctx, obj, where):
    """The object casts shadows and has UV0-UV3."""
    if obj is None:
        return
    obj.visible_shadow = True
    pad_uvs(ctx, obj, where)


def report_permutation(ctx, material_json, found, translucent, where):
    name, checked = permutation(found, translucent)
    on = sorted(k for k, v in found.items() if v)
    if name == "undecoded":
        ctx.report.warn("effect", "[permutation_not_decoded] %s: switches %s, %s: not among the known "
                                  "permutations; filled by the same rules, unverified"
                        % (where, on or "none", blend_of(material_json)))
    elif not checked:
        ctx.report.warn("effect", "[permutation_unverified] %s: permutation %s (switches %s) is read from the "
                                  "shader maps only; no game frame checked it" % (where, name, on or "none"))
    return name


def fill(ctx, material, material_json, obj=None, root=None, where=None):
    """A `WW_Weapon_SP` copy from one material's chain: values, switches, images, settings; the object, when given,
    casts shadows and gets UV0-UV3. `root`: the export root the textures resolve from (the context's by default).
    Returns (inputs written, inputs missed)."""
    where = where or "%s/%s" % (material.name, NODE)
    node = group_node(material)
    if node is None:
        ctx.report.warn("material", "%s has no %s node, so it keeps the template's values" % (material.name, GROUP))
        return 0, 0
    root = root if root is not None else getattr(ctx, "export_root", None)
    written, missed = write_values(ctx, node, material_json, where)
    images(ctx, material, node, material_json, root, where)
    found = switches(material_json)
    translucent = blend_of(material_json) == TRANSLUCENT
    settings(material, translucent, found[TWO_SIDED])
    prepare_object(ctx, obj, where)
    report_permutation(ctx, material_json, found, translucent, where)
    return len(written) + len(found), len(missed)


# ---------------------------------------------------------------------- model slots

def wants(material_json):
    return routing.is_weapon_sp(material_json)


def prepare(ctx):
    """Stage 5 -- append `WW_Weapon_SP` from the compendium, once, before the material stage copies it."""
    ctx.weapon_sp_template = None
    if not any(wants(m) for m in (getattr(ctx, "json", None) or {}).values()):
        return None
    from . import heart
    ctx.weapon_sp_template = heart.append_material(
        ctx, TEMPLATE, "material", "the M_Weapon_SP slots keep their imported materials")
    return ctx.weapon_sp_template


def run(ctx):
    """Stage 6 -- every model material on `WW_Weapon_SP`, filled from its chain. Returns the parts filled."""
    from ..importer import mesh_split
    done = []
    for name, material in (getattr(ctx, "materials", None) or {}).items():
        material_json = ctx.json.get(name)
        if material is None or not wants(material_json):
            continue
        obj = mesh_split.object_for(ctx, name)
        fill(ctx, material, material_json, obj, ctx.export_root)
        done.append(routing.part_of(name) or name)
    if done:
        ctx.report.note("material: %s on %s, from %s" % (MASTER, ", ".join(done), TEMPLATE))
    return done
