"""Update Scene Dependencies (Scene Settings): one button for what depends on the scene as a whole.

0. The scene's own collections, made again from the template scene where one was deleted
   (`importer/scene_collections.py`).
1. Refresh Scene Effects: the glass, black hole and Distortion states.
2. Every outline's ViewSizeX / ViewSizeY from the render resolution (`outlines.refresh`).
3. Everything that follows the camera onto the active scene camera: the FSM light pair, the four see-through lamps
   (`see_through.retarget`), the placer's camera-facing empties (`WW Face Camera`), the fur fins' `Camera` input; and the values read from the
   camera and the render size at import -- HalfFOV / ViewSizeX of the distortion offsets, the monster overlay and the
   Com_Special StarrySky. What was *placed* relative to the camera (the draw order's 1 mm steps, the vertex
   animation's CameraOffset, the buff offsets) stays as placed.
4. The env lights' shadow linking (`env_lights.link_lights`), and the FSM pair's receiver set
   (`face_shadow.sync_receivers`: only the Face / Eye receivers, so lit materials elsewhere never see the pair); the
   see-through scene parts (`see_through.scene_state`: sets, lamps, opacity value, Solid-view state), the parts of the
   earlier see-through route removed (`see_through.drop_old_route`), and the characters that have no copies listed.
5. The front layer, where the scene has `WW_AlwaysFront`: `front_layer.ensure` checks and
   repairs `WW_Preview` (that collection alone, Use for Rendering on), the effect group and its place in the stack.
"""


import bpy

from . import black_hole, distortion, env_lights, face_shadow, fur, glass, outlines, see_through
from ..core import modifiers, naming

FACING_CONSTRAINT = "WW Face Camera"          # placer.COPY_CAMERA
CAMERA_GROUPS = ("NG_DistortionOffset", "NG_MonsterSPDistortion", "NG_StarrySkyFX_Final", "NG_Shader_Character_V2")
HALF_FOV, VIEW_SIZE_X = "HalfFOV", "ViewSizeX"


def camera_values(scene):
    from ..core import camera_view
    return camera_view.half_fov(scene), float(camera_view.pixels(scene)[0])


def retarget(scene):
    """The camera followers and the camera-derived values (item 3 above). Returns {what: count}."""
    camera = scene.camera
    done = {"FSM lights": len(face_shadow.retarget(scene)), "see-through lamps": len(see_through.retarget(scene)),
            "facing empties": 0, "fur fins": 0, "HalfFOV / ViewSizeX": 0}
    if camera is None:
        return done
    for obj in bpy.data.objects:
        for constraint in obj.constraints:
            if constraint.type != "COPY_ROTATION" or constraint.target is camera:
                continue
            if constraint.name == FACING_CONSTRAINT:
                constraint.target = camera
                done["facing empties"] += 1
        for modifier in obj.modifiers:
            group = getattr(modifier, "node_group", None)
            if modifier.type != "NODES" or group is None or naming.strip_suffix(group.name) != fur.FINS_GROUP:
                continue
            for item in group.interface.items_tree:
                if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.name == fur.CAMERA:
                    if modifiers.get_input(modifier, item.identifier) is not camera:
                        modifiers.set_input(modifier, item.identifier, camera)
                        obj.update_tag()
                        done["fur fins"] += 1
    outlines.write_view(scene)
    fov, width = camera_values(scene)
    # A material only objects of another scene wear keeps that scene's camera values.
    here = set(scene.objects)
    worn = {}
    for obj in bpy.data.objects:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material is not None:
                worn.setdefault(slot.material, set()).add(obj)
    for material in bpy.data.materials:
        if worn.get(material) and not worn[material] & here:
            continue
        for node in (material.node_tree.nodes if material.node_tree else ()):
            if node.type != "GROUP" or node.node_tree is None \
                    or naming.strip_suffix(node.node_tree.name) not in CAMERA_GROUPS:
                continue
            for name, value in ((HALF_FOV, fov), (VIEW_SIZE_X, width)):
                socket = node.inputs.get(name)
                if value is not None and socket is not None and not socket.is_linked:
                    socket.default_value = value
                    done["HalfFOV / ViewSizeX"] += 1
            height = node.inputs.get("ViewSizeY")
            if height is not None and not height.is_linked and node.node_tree.name.startswith("NG_Shader_Character_V2"):
                from ..core import camera_view
                height.default_value = float(camera_view.pixels(scene)[1])
    return done


def update(scene, report):
    """Every item above, in order. Returns the operator's one-line summary."""
    parts = []
    # First the scene's own collections, which every step below relies on, made again where one was deleted.
    from ..importer import scene_collections
    remade = scene_collections.restore(scene, report)
    if remade:
        parts.append("made again: %s" % ", ".join(remade))
    from . import heta
    states = [("glass", glass.scene_state(scene, report)), ("black hole", black_hole.scene_state(scene, report, convert=True)),
              ("Distortion", distortion.scene_state(scene, report)), ("HETA", heta.scene_state(scene, report))]
    parts.append(", ".join("%s %s" % (name, "on" if on else "off") for name, on in states))
    count, (width, height) = outlines.refresh(scene)
    parts.append("%d outline(s) at %d x %d" % (count, width, height))
    from . import hologram
    count, (width, height) = hologram.refresh_view(scene)
    if count:
        parts.append("hologram %d node(s) at %d x %d" % (count, width, height))
    if scene.camera is None:
        report.warn("setup", "the scene has no camera, so nothing was retargeted")
        parts.append("no camera")
    else:
        done = retarget(scene)
        parts.append("camera %s: %s" % (scene.camera.name, ", ".join(
            "%s %d" % (k, v) for k, v in done.items() if v) or "nothing to retarget"))
    lights, casters = env_lights.link_lights(scene)
    kept = sorted(name for name, what in lights.items() if what.startswith("kept"))
    for name in kept:
        report.note("env lights: %s %s" % (name, lights[name]))
    parts.append("%d env light(s) linked, %d caster(s) excluded" % (
        sum(1 for what in lights.values() if what in ("set", "already")), len(casters)))
    members, moved = face_shadow.sync_receivers(scene)
    if members or moved:
        parts.append("FSM receivers %d%s" % (len(members), ", lights moved onto them" if moved else ""))
    state = see_through.scene_state(scene, report)
    if state.get("copies") or state.get("casters"):
        parts.append("see-through: %d copies, %d casters, lamps %s" % (
            state["copies"], state["casters"], "on" if state["lamps"] else "off"))
    removed = see_through.drop_old_route(scene, report)
    if removed:
        parts.append("old see-through parts removed: %s" % ", ".join(removed))
    missing = see_through.missing_on(scene)
    if missing:
        report.warn("setup", "see-through missing on %s: use Rebuild See-Through" % ", ".join(missing))
    from ..effects import front_layer
    if front_layer.installed(scene):
        ok, line = front_layer.ensure(scene, report)
        if not ok:
            report.warn("effect", "[front_layer_not_installed] %s: %s" % (scene.name, line))
        parts.append("front layer %s" % ("checked" if ok else "not installed"))
    return "; ".join(parts)
