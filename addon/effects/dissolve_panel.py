"""Effects > Dissolve: put the character E_ dissolve (`NG_FireDissolve`) on any selected part and pick its look.

Type (`dissolve_data.TYPES`): **Fire** (the UV3 flow edge) or **Texture Burn** (a mask texture burns the part with a
glowing edge; the same group with the flow terms folded away). Screen UV, Dither and Portal / WPO are listed as not
built. Look: one of the game's controllers of that type (`dissolve_data.library`, searchable) or Custom; picking
one fills the fields. Colours are shown as a colour and a strength (the game's glow is HDR, e.g. (50, 3.98, 1.49) =
strength 50 x (1, 0.08, 0.03)). UV Map: the map the texture reads (any map of the mesh: chosen,
not refused); Fire also has the Flow UV (the gradient it burns along, `UV3` in game).

Apply: the module is inserted where it is missing (body and its outline copy, `fire_dissolve.attach`), the values
written and the dissolve switched **on** (`GN_SharedValues` `UseDissolve`; `Dissolve Progress` there is the keyable
progress for body and outline). Turn Off switches it off again (an identity; the nodes stay). While a part carries
the dissolve, editing a field updates it live.

Character materials only (a main character group and `NG_Translucency`); anything else is reported.
"""

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty

from ..core import naming

TYPE_PROPERTY = "ww_dissolve_type"
LOOK_PROPERTY = "ww_dissolve_look"
UV_PROPERTY = "ww_dissolve_uv"
FLOW_UV_PROPERTY = "ww_dissolve_flow_uv"
COLOR_PROPERTY = "ww_dissolve_color"
STRENGTH_PROPERTY = "ww_dissolve_strength"
DARK_PROPERTY = "ww_dissolve_dark"
DARK_STRENGTH_PROPERTY = "ww_dissolve_dark_strength"
MULTI_PROPERTY = "ww_dissolve_multi"
PROGRESS_PROPERTY = "ww_dissolve_progress"
SMOOTH_PROPERTY = "ww_dissolve_smooth"
FIELDS = (TYPE_PROPERTY, LOOK_PROPERTY, UV_PROPERTY, FLOW_UV_PROPERTY, COLOR_PROPERTY, STRENGTH_PROPERTY,
          DARK_PROPERTY, DARK_STRENGTH_PROPERTY, MULTI_PROPERTY, PROGRESS_PROPERTY, SMOOTH_PROPERTY)
CUSTOM = "CUSTOM"
DEFAULT_IMAGE = "Client/Content/Aki/Effect/Texture/Tile/T_Tile_30079.png"     # Custom: ChangLi's fire tile
LOOK_VALUES = "ww_dissolve_values"          # on the scene: the picked look's full socket values (JSON)
_updating = False


# ---------------------------------------------------------------------- reading

def export_root(context):
    from ..core import prefs
    from ..states import state_switch
    obj = context.active_object if context else None
    armature = obj.find_armature() if obj is not None and obj.type == "MESH" else None
    armature = armature or (obj.parent if obj is not None and obj.parent and obj.parent.type == "ARMATURE" else None)
    model = state_switch.model_path_of(armature) if armature is not None else None
    if model is not None:
        return prefs.export_root(model, context)
    from ..ui import parts_list
    first = parts_list.first_path(context.scene) if context else None
    return prefs.export_root(first, context) if first else None


def looks(context):
    from ..shading import dissolve_data
    root = export_root(context)
    return dissolve_data.library(str(root) if root else "").get(getattr(context.scene, TYPE_PROPERTY), [])


# The enum items are kept alive here, filled in place: Blender keeps pointers to the strings a callback returns.
_LOOK_ITEMS, _UV_ITEMS, _FLOW_UV_ITEMS = [], [], []


def look_items(self, context):
    items = [(CUSTOM, "Custom", "Your own values")]
    for look_id, label, path, _values in looks(context):
        items.append((look_id, label, path))
    _LOOK_ITEMS[:] = items
    return _LOOK_ITEMS


def _uv_list(context):
    obj = context.active_object if context else None
    names = [uv.name for uv in obj.data.uv_layers] if obj is not None and obj.type == "MESH" else []
    for name in ("UV0", "UV1", "UV2", "UV3"):
        if name not in names:
            names.append(name)
    return [(n, n, "UV map %s" % n) for n in names]


def uv_items(self, context):
    _UV_ITEMS[:] = _uv_list(context)
    return _UV_ITEMS


def flow_uv_items(self, context):
    """UV3 first: the game's flow map."""
    _FLOW_UV_ITEMS[:] = sorted(_uv_list(context), key=lambda item: item[0] != "UV3")
    return _FLOW_UV_ITEMS


def split_color(rgb):
    """HDR colour -> (colour 0..1, strength)."""
    strength = max(max(rgb[:3]), 0.0)
    return (tuple(c / strength for c in rgb[:3]) if strength > 0 else (0.0, 0.0, 0.0)), strength


def joined(color, strength):
    return tuple(float(c) * float(strength) for c in color[:3])


def values_from_scene(scene):
    """{"sockets", "noise_uv", "flow_uv", "image"} from the panel's fields over the picked look's values."""
    import json
    from ..shading import dissolve_data
    try:
        base = json.loads(scene.get(LOOK_VALUES, "") or "{}")
    except ValueError:
        base = {}
    kind = getattr(scene, TYPE_PROPERTY)
    sockets = dict(dissolve_data.group_values(base)) if base else default_sockets(kind)
    glow = joined(getattr(scene, COLOR_PROPERTY), getattr(scene, STRENGTH_PROPERTY))
    sockets["E_Dissolve_Emission"] = glow
    sockets["E_Dissolve_EmissionDark"] = glow if kind == dissolve_data.TEXTURE else \
        joined(getattr(scene, DARK_PROPERTY), getattr(scene, DARK_STRENGTH_PROPERTY))
    sockets["E_Dissolve_Multi"] = getattr(scene, MULTI_PROPERTY)
    sockets["E_Dissolve_Progress"] = getattr(scene, PROGRESS_PROPERTY)
    sockets["E_Dissolve_Smooth"] = getattr(scene, SMOOTH_PROPERTY)
    return dict(sockets=sockets, noise_uv=getattr(scene, UV_PROPERTY), flow_uv=getattr(scene, FLOW_UV_PROPERTY),
                image=base.get("image") or DEFAULT_IMAGE)


def default_sockets(kind):
    """Custom with no look picked: ChangLi's fire (Changli_Up_3) or a plain red-channel burn."""
    from ..shading import dissolve_data
    fire = kind == dissolve_data.FIRE
    return {"E_Dissolve_Channel RGB": (1.0, 0.0, 0.0), "E_Dissolve_Channel A": 1.0 if fire else 0.0,
            "UV3DissolveNoiseScale": 0.12 if fire else 1.0, "UV3DissolveAlphaReverse": 0.0, "UseRegionMask": False,
            "DissolveDarkPower": 1.0, "E_Tex_ScaleAndOffset XY": (1.2, 0.5, 0.0) if fire else (1.0, 1.0, 0.0),
            "E_Tex_ScaleAndOffset ZW": (0.0, 0.0, 0.0), "E_Tex_Speed": (0.0, 0.1, 0.0) if fire else (0.0, 0.0, 0.0)}


# ---------------------------------------------------------------------- applying

def targets(context):
    """[(object, body material)] of the selected meshes' character materials."""
    from ..shading import values as values_module
    found = []
    for obj in context.selected_objects if context else []:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material.node_tree is None:
                continue
            if any(n.type == "GROUP" and n.node_tree is not None and naming.strip_suffix(n.node_tree.name) in
                   (values_module.V1_GROUP, values_module.V2_GROUP) for n in material.node_tree.nodes):
                found.append((obj, material))
    return found


def outline_of(obj, material):
    from ..states import state_switch
    armature = obj.find_armature() or (obj.parent if obj.parent and obj.parent.type == "ARMATURE" else None)
    return state_switch.outline_for(armature, material.get("ww_source")) if armature is not None else None


def write_values(obj, material, outline, values, on=True):
    """Write `values` into the body's and the outline's NG_FireDissolve, the UV maps, the image; the modifier's
    progress and UseDissolve."""
    from ..shading import fire_dissolve, textures, values as values_module
    from pathlib import Path
    sockets = dict(values["sockets"])
    progress = sockets.pop("E_Dissolve_Progress", None)
    sockets.pop(fire_dissolve.USE_DISSOLVE, None)
    root = export_root(bpy.context)
    for target, prefix in ((material, ""), (outline, fire_dissolve.OUTLINE_PREFIX)):
        if target is None or target.node_tree is None:
            continue
        nodes = target.node_tree.nodes
        node = nodes.get(prefix + fire_dissolve.GROUP)
        if node is None:
            continue
        for key, value in sockets.items():
            socket = node.inputs.get(key)
            if socket is not None and not socket.is_linked:
                values_module.set_socket(socket, fire_dissolve.fit(socket, list(value) if isinstance(value, tuple)
                                                                   else value))
        if node.inputs.get(fire_dissolve.USE_DISSOLVE) is not None:
            node.inputs[fire_dissolve.USE_DISSOLVE].default_value = bool(on)
        if progress is not None and not node.inputs[fire_dissolve.PROGRESS].is_linked:
            node.inputs[fire_dissolve.PROGRESS].default_value = progress
        for name, uv in (("E_ Noise UV", values.get("noise_uv")), ("E_ UV3", values.get("flow_uv"))):
            uv_node = nodes.get(prefix + name)
            if uv_node is not None and uv:
                uv_node.uv_map = uv
        tex = nodes.get(prefix + "E_Tex")
        image = values.get("image")
        if tex is not None and image and root is not None:
            path = Path(root) / image
            if path.is_file():
                tex.image = bpy.data.images.load(str(path), check_existing=True)
                textures.set_colorspace(tex.image, "sRGB")
                textures.set_alpha_mode(tex.image, "CHANNEL_PACKED")
    modifier = fire_dissolve.shared_modifier(obj)
    if modifier is not None:
        fire_dissolve.set_shared(modifier, fire_dissolve.SHARED_USE, bool(on))
        if progress is not None:
            fire_dissolve.set_shared(modifier, fire_dissolve.SHARED_INPUT, float(progress))
        obj.update_tag()


def carries(material):
    from ..shading import fire_dissolve
    return material is not None and material.node_tree is not None \
        and material.node_tree.nodes.get(fire_dissolve.GROUP) is not None


def live_update(self, context):
    """A field changed: refresh the selected parts that already carry the dissolve."""
    if _updating or context is None:
        return
    found = [(o, m) for o, m in targets(context) if carries(m)]
    if not found:
        return
    values = values_from_scene(context.scene)
    from ..shading import fire_dissolve
    for obj, material in found:
        modifier = fire_dissolve.shared_modifier(obj)
        on = True
        if modifier is not None:
            on = any(getattr(modifier.properties.inputs, i.identifier).value for i in modifier.node_group.interface
                     .items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT" and i.name == "UseDissolve")
        write_values(obj, material, outline_of(obj, material), values, on)


def look_changed(self, context):
    """A look picked: fill the fields from it."""
    global _updating
    import json
    scene = context.scene
    picked = getattr(scene, LOOK_PROPERTY)
    found = next((v for i, _l, _p, v in looks(context) if i == picked), None)
    if found is None:
        scene[LOOK_VALUES] = ""
        return
    scene[LOOK_VALUES] = json.dumps(found, default=list)
    _updating = True
    try:
        color, strength = split_color(found["E_Dissolve_Emission"])
        setattr(scene, COLOR_PROPERTY, color)
        setattr(scene, STRENGTH_PROPERTY, strength)
        dark, dark_strength = split_color(found["E_Dissolve_EmissionDark"])
        setattr(scene, DARK_PROPERTY, dark)
        setattr(scene, DARK_STRENGTH_PROPERTY, dark_strength)
        setattr(scene, MULTI_PROPERTY, found["E_Dissolve_Multi"])
        setattr(scene, PROGRESS_PROPERTY, found.get("E_Dissolve_Progress") or 0.0)
        setattr(scene, SMOOTH_PROPERTY, 50.0 if found.get("E_Dissolve_Smooth") is None else found["E_Dissolve_Smooth"])
        if found.get("noise_uv"):
            try:
                setattr(scene, UV_PROPERTY, found["noise_uv"])
            except TypeError:
                pass
    finally:
        _updating = False
    live_update(self, context)


def type_changed(self, context):
    try:
        setattr(context.scene, LOOK_PROPERTY, CUSTOM)
    except TypeError:
        pass


def register_properties():
    scene = bpy.types.Scene
    from ..shading import dissolve_data
    setattr(scene, TYPE_PROPERTY, EnumProperty(
        name="Dissolve type", description="Which dissolve the Apply button puts on the selected parts",
        items=dissolve_data.TYPES, update=type_changed))
    setattr(scene, LOOK_PROPERTY, EnumProperty(
        name="Look", description="One of the game's dissolve controllers of this type (its values fill the fields), "
                                 "or Custom", items=look_items, update=look_changed))
    setattr(scene, UV_PROPERTY, EnumProperty(
        name="UV Map", description="The UV map the dissolve texture is read on", items=uv_items,
        update=live_update))
    setattr(scene, FLOW_UV_PROPERTY, EnumProperty(
        name="Flow UV", description="Fire: the UV map whose V the fire burns along (UV3 in game)", items=flow_uv_items,
        update=live_update))
    setattr(scene, COLOR_PROPERTY, FloatVectorProperty(
        name="Fire Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 0.08, 0.03),
        update=live_update))
    setattr(scene, STRENGTH_PROPERTY, FloatProperty(
        name="Strength", description="The glow colour's strength (HDR)", default=50.0, min=0.0, soft_max=100.0,
        update=live_update))
    setattr(scene, DARK_PROPERTY, FloatVectorProperty(
        name="Dark Color", description="Fire: the colour away from the edge", subtype="COLOR", size=3, min=0.0,
        max=1.0, default=(1.0, 0.506, 0.082), update=live_update))
    setattr(scene, DARK_STRENGTH_PROPERTY, FloatProperty(
        name="Dark Strength", default=1.0, min=0.0, soft_max=100.0, update=live_update))
    setattr(scene, MULTI_PROPERTY, FloatProperty(
        name="Glow", description="E_Dissolve_Multi: the glow multiplier (x / 100)", default=50.0, min=0.0,
        soft_max=200.0, update=live_update))
    setattr(scene, SMOOTH_PROPERTY, FloatProperty(
        name="Edge Sharpness", description="E_Dissolve_Smooth: higher = a thinner edge", default=50.0, min=0.0,
        soft_max=200.0, update=live_update))
    setattr(scene, PROGRESS_PROPERTY, FloatProperty(
        name="Progress", description="How far the part is burnt (0 = whole). After Apply, key the part's "
                                     "GN_SharedValues Dissolve Progress to animate it", default=0.3, min=0.0,
        max=1.0, update=live_update))


def unregister_properties():
    for name in FIELDS:
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)


# ---------------------------------------------------------------------- operators

class WW_OT_dissolve_apply(bpy.types.Operator):
    """Put the dissolve on the selected parts (inserted where missing) with the panel's values, switched on"""

    bl_idname = "ww.dissolve_apply"
    bl_label = "Apply Dissolve"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(o.type == "MESH" for o in context.selected_objects)

    def execute(self, context):
        from ..shading import fire_dissolve
        found = targets(context)
        if not found:
            self.report({"WARNING"}, "No character material on the selected objects")
            return {"CANCELLED"}
        values = values_from_scene(context.scene)
        root = export_root(context)
        done, lines = 0, []
        for obj, material in found:
            outline = outline_of(obj, material)
            if not carries(material):
                node, more = fire_dissolve.attach(obj, material, outline, dict(values), root, context)
                lines += more
                if node is None:
                    continue
            write_values(obj, material, outline, values, True)
            done += 1
        self.report({"INFO"} if done else {"WARNING"},
                    "Dissolve on %d part(s)%s" % (done, (" -- " + lines[0]) if lines else ""))
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_dissolve_off(bpy.types.Operator):
    """Switch the dissolve off on the selected parts (the nodes stay; off is an exact identity)"""

    bl_idname = "ww.dissolve_off"
    bl_label = "Turn Off Dissolve"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from ..shading import fire_dissolve
        count = 0
        for obj, material in targets(context):
            if not carries(material):
                continue
            for target, prefix in ((material, ""), (outline_of(obj, material), fire_dissolve.OUTLINE_PREFIX)):
                node = target.node_tree.nodes.get(prefix + fire_dissolve.GROUP) if target and target.node_tree \
                    else None
                if node is not None and node.inputs.get(fire_dissolve.USE_DISSOLVE) is not None:
                    node.inputs[fire_dissolve.USE_DISSOLVE].default_value = False
            modifier = fire_dissolve.shared_modifier(obj)
            if modifier is not None:
                fire_dissolve.set_shared(modifier, fire_dissolve.SHARED_USE, False)
                obj.update_tag()
            count += 1
        self.report({"INFO"}, "Dissolve off on %d part(s)" % count)
        return {"FINISHED"}


class WW_OT_dissolve_look_search(bpy.types.Operator):
    """Search the game's dissolve looks of this type"""

    bl_idname = "ww.dissolve_look_search"
    bl_label = "Find Look"
    bl_property = "look"

    look: EnumProperty(name="Look", items=look_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        setattr(context.scene, LOOK_PROPERTY, self.look)
        return {"FINISHED"}


CLASSES = (WW_OT_dissolve_apply, WW_OT_dissolve_off, WW_OT_dissolve_look_search)


# ---------------------------------------------------------------------- drawing

def draw(layout, context):
    """The Dissolve section."""
    from ..shading import dissolve_data
    scene = context.scene
    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    column.prop(scene, TYPE_PROPERTY, text="Type")
    note = column.row()
    note.active = False
    note.label(text="Not built yet: " + ", ".join(dissolve_data.NOT_BUILT))
    row = column.row(align=True)
    row.prop(scene, LOOK_PROPERTY, text="Look")
    row.operator("ww.dissolve_look_search", text="", icon="VIEWZOOM")
    column.prop(scene, UV_PROPERTY, text="UV Map")
    fire = getattr(scene, TYPE_PROPERTY) == dissolve_data.FIRE
    if fire:
        column.prop(scene, FLOW_UV_PROPERTY, text="Flow UV")
    column.prop(scene, COLOR_PROPERTY, text="Fire Color" if fire else "Edge Color")
    column.prop(scene, STRENGTH_PROPERTY, text="Strength")
    if fire:
        column.prop(scene, DARK_PROPERTY, text="Dark Color")
        column.prop(scene, DARK_STRENGTH_PROPERTY, text="Dark Strength")
    column.prop(scene, MULTI_PROPERTY, text="Glow")
    column.prop(scene, SMOOTH_PROPERTY, text="Edge Sharpness")
    column.prop(scene, PROGRESS_PROPERTY, text="Progress")
    # One button per row: at sidebar width two text buttons side by side are clipped.
    layout.operator("ww.dissolve_apply", text="Apply Dissolve", icon="MOD_EXPLODE")
    layout.operator("ww.dissolve_off", text="Turn Off Dissolve", icon="X")
