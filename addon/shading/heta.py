"""Sheer cloth from its `_HETA` companion, and the glow of a cloth that light comes through.

The game draws such a cloth opaque and then redraws it from the `_HETA` material, blending only the base colour, and only
where a body part with `bIsUsedWithWriteStencil` stamped the stencil first. Here the cloth stays opaque too: the V2 group
works out the `_HETA` opacity from the companion's values and writes `HETAWeight` (one minus that opacity), every stamping
part writes `HETAStamp`, and the compositor mixes in the `NoHETA` layer (the scene without the cloth) where both are set.

A cloth with `UseTranslucentCloth` also glows on its shadow side when the camera looks toward the light. Its first pass
and its `_HETA` pass each have their own strength for that (`LightIntensity`; the `_HETA` one is often 0), so the V2 group
writes both glows and the compositor adds the `_HETA` one where the stamp is and the other one elsewhere. The stamp is
read in `NoHETA` with every such cloth left out (`HETAHide`), so a lining under the cloth counts too.

    stage 6  `run`          -- per material: the companion's values onto the V2 group, the stamp and the hide onto
                               NG_Translucency
    stage 7  `scene_state`  -- from the whole scene: NoHETA used for rendering, the compositor's UseHETASheer and
                               UseTraClothGlow, NoHETA synced from Complete; in a split compositor stack the entry
                               `WW_HETACloth` renders exactly when NoHETA does (never switched for the preview)
"""

from ..core import json_read
from ..importer import finish
from . import routing, values

V2_GROUP = "NG_Shader_Character_V2"
IS_HETA = "IsHETACloth"
HETA_PREFIX = "HETA "
# The opacity values, then the glow values: the `_HETA` pass runs the same glow with its own strength.
HETA_VALUES = ("OpacityIntensity", "OpacityMask_Offset", "OpacityMask_Width", "TransClothMin", "TransClothMax",
               "LightIntensity", "TranslucentMask_Offset", "TranslucentMask_Width", "ViewLightMask_Offset",
               "ViewLightMask_Width", "TraClothFresnelMin", "TraClothFresnelMax", "TraClothFresnelInt")
STAMP = "HETAStamp"
STAMP_FLAG = "bIsUsedWithWriteStencil"
COMPLETE, NO_HETA, NO_HETA_PROPERTY = "Complete", "NoHETA", "ww_noheta"
COMPOSITOR_SWITCH = "UseHETASheer"
COMPOSITOR_ENTRY = "WW_HETACloth"   # the split stack's entry for the sheer mix and the glow add (off for render and preview in the file)
# The cloth switch, also an input of the V2 group by the same name (the value pass writes it there).
CLOTH_SWITCH = "UseTranslucentCloth"
GLOW_SWITCH = "UseTraClothGlow"     # the compositor's glow add
HIDE = "HETAHide"                   # NG_Translucency: this cloth is left out of the NoHETA layer
# The wet-weather variant of the shader remaps the cloth mask once more before its ranges; the others do not.
WET_SWITCH = "Use_Char_Wet"
INNER_REMAP = "HETA InnerRemap"


def heta_values(material_json):
    """The companion's values, the master's defaults under them, or None when the part has no `_HETA` file."""
    heta = getattr(material_json, "heta", None)
    if heta is None:
        return None
    merged = json_read.with_master_defaults(heta)
    return {name: merged.scalars[name] for name in HETA_VALUES if name in merged.scalars}


def run(ctx):
    """Per material. Safe to run twice: it only writes input values."""
    cloth, glowing, stamped = [], [], []
    for name, material in ctx.materials.items():
        material_json = ctx.json.get(name)
        if material_json is None:
            continue
        part = routing.part_of(name) or name
        stamp = bool(json_read.base_property(material_json, STAMP_FLAG))
        glows = bool(material_json.switches.get(CLOTH_SWITCH))
        translucency = values.group_node(material, values.TRANSLUCENCY)
        if translucency is not None and STAMP in translucency.inputs:
            translucency.inputs[STAMP].default_value = 1.0 if stamp else 0.0
            if stamp:
                stamped.append(part)
        if translucency is not None and HIDE in translucency.inputs:
            # The stamp is read with every such cloth out of the way, sheer or not, so the glow knows what lies behind.
            translucency.inputs[HIDE].default_value = 1.0 if glows and not stamp else 0.0
        if glows and stamp:
            ctx.report.warn("material", "%s carries %s and stamps the stencil too, so it stays in the %s layer"
                                        % (material.name, CLOTH_SWITCH, NO_HETA))
        found = heta_values(material_json) if routing.role_of(name) == "body" else None
        node = values.group_node(material, V2_GROUP)
        if node is None or IS_HETA not in node.inputs:
            if found is not None:
                ctx.report.warn("material", "%s has a _HETA companion but its group has no %s input, so it is drawn opaque"
                                        % (material.name, IS_HETA))
            continue
        node.inputs[IS_HETA].default_value = found is not None
        remap = node.inputs.get(INNER_REMAP)
        if remap is not None and not remap.is_linked and (found is not None or glows):
            remap.default_value = bool(material_json.switches.get(WET_SWITCH))
        if glows and node.inputs.get(CLOTH_SWITCH) is not None:
            glowing.append(part)
        if found is None:
            continue
        for key, value in found.items():
            socket = node.inputs.get(HETA_PREFIX + key)
            if socket is not None and not socket.is_linked:
                socket.default_value = value
        cloth.append(part)
    if cloth or glowing:
        ctx.report.note("heta: sheer over the body: %s; glow when backlit: %s; stamping parts: %s"
                        % (", ".join(sorted(cloth)) or "none", ", ".join(sorted(glowing)) or "none",
                           ", ".join(sorted(stamped)) or "none"))
    return cloth


def heta_materials(scene):
    """Every material on an object in `scene` whose V2 group has the sheer switched on."""
    found = []
    for obj in scene.objects:
        for slot in getattr(obj, "material_slots", ()):
            material = slot.material
            if material is None or material.node_tree is None or material in found:
                continue
            node = values.group_node(material, V2_GROUP)
            if node is not None and IS_HETA in node.inputs and node.inputs[IS_HETA].default_value:
                found.append(material)
    return found


def glow_materials(scene):
    """Every material on an object in `scene` whose V2 group has the cloth switch on."""
    found = []
    for obj in scene.objects:
        for slot in getattr(obj, "material_slots", ()):
            material = slot.material
            if material is None or material.node_tree is None or material in found:
                continue
            node = values.group_node(material, V2_GROUP)
            socket = node.inputs.get(CLOTH_SWITCH) if node is not None else None
            if socket is not None and not socket.is_linked and socket.default_value:
                found.append(material)
    return found


def sync_no_heta(scene):
    """`NoHETA` sees what `Complete` sees: exclude, holdout, indirect only."""
    complete = scene.view_layers.get(COMPLETE)
    no_heta = scene.view_layers.get(NO_HETA)
    if complete is None or no_heta is None:
        return 0
    copied = 0

    def walk(layer):
        nonlocal copied
        for child in layer.children:
            twin = finish.layer_for(no_heta.layer_collection, child.collection)
            if twin is not None:
                twin.exclude = child.exclude
                twin.holdout = child.holdout
                twin.indirect_only = child.indirect_only
                copied += 1
            walk(child)

    walk(complete.layer_collection)
    return copied


def scene_state(scene, report):
    """The whole scene decides: a sheer cloth on any object turns the compositor's sheer mix on, a cloth with the cloth
    switch its glow add; either one renders the `NoHETA` layer, whose stamp gates both. The layer and the switches always
    move together: a layer that is not rendered feeds black into a mix that is on. Returns whether either is present."""
    sheer = bool(heta_materials(scene))
    glow = bool(glow_materials(scene))
    present = sheer or glow
    no_heta = scene.view_layers.get(NO_HETA)
    if no_heta is None:
        if present:
            report.warn("setup", "the scene has no %s view layer, so the sheer cloth stays opaque and the cloth "
                                 "does not glow" % NO_HETA)
        return False
    no_heta.use = present
    from ..importer import compositor
    for switch, on, what in ((COMPOSITOR_SWITCH, sheer, "the sheer cloth stays opaque"),
                             (GLOW_SWITCH, glow, "the cloth does not glow when backlit")):
        written = compositor.set_input(scene, switch, 1.0 if on else 0.0)
        if on and not written:
            report.warn("setup", "the compositor has no %s input, so %s" % (switch, what))
    # The split stack's entry renders only while NoHETA does; the preview keeps the file's setting (the entry is off there, and
    # NoHETA is not drawn in the viewport). Not compositor.switch(): on a file without the entry it would overwrite
    # UseHETASheer with `present`.
    entry = compositor.entry(scene, COMPOSITOR_ENTRY)
    if entry is not None:
        entry.enable_for_render = present       # render only; preview stays as the file has it
        compositor.follow_aovs(scene)           # its AOVs collected only while it is on
    copied = sync_no_heta(scene)
    report.note("heta: sheer cloth %s, glowing cloth %s -- %s %s for rendering, %s = %d, %s = %d, %s %s; %s synced from %s "
                "(%d collection(s))"
                % ("present" if sheer else "absent", "present" if glow else "absent", NO_HETA,
                   "used" if present else "not used", COMPOSITOR_SWITCH, int(sheer), GLOW_SWITCH, int(glow),
                   COMPOSITOR_ENTRY, ("render %s, preview %s" % ("on" if entry.enable_for_render else "off",
                                                                 "on" if entry.enable_for_preview else "off"))
                   if entry is not None else "not in the stack",
                   NO_HETA, COMPLETE, copied))
    return present
