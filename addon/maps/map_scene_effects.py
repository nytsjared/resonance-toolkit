"""Three scene-wide extras of the scene materials that cost nothing while they are off.

* Fog Follows Sun Shadow: the sunlight in the volumetric fog is dimmed where the surface behind it is in shadow.
* Lamps Light the Map: the map's point and spot lamps light the scene surfaces with the game's falloff and cone.
* Sun Through the Light Loop: the map's sun, and only the sun, gives the scene surfaces their sunlight and shadow, found
  by a shadow ray per light instead of a white shader that counts every light as sun.

The lamps and the sun loop share one pass over the scene's lights in the lighting group, so their five nodes are set
together from both switches (`DEFERRED_STATES`). Each switch is otherwise one muted node in a group the scene materials share. A muted node passes its first input through, so the
materials stay as they were and the node's upstream is left out of the compiled shader. Turning a switch on unmutes
the node and sets the scene value the node's group reads, together; the shader then compiles once more (a few seconds
for a map). The nodes live in shared groups, so the state is the same for every scene of the file: it is on when any
scene asks for it. A file that does not have the groups (older world file) is left as it is.
"""

import re

import bpy
from bpy.app.handlers import persistent

FOG = "ww_fog_sun_shadow"                     # scene property: the fog switch
LAMPS = "ww_scene_lamps_light"                # scene property: the lamps switch
FOG_KEY = "ww_fog_volume_sun_shadow"          # the scene value the fog group reads
LAMPS_KEY = "ww_scene_lamps"                  # the scene value the lamp group reads
SUN = "ww_scene_sun_loop"                     # scene property: the sun loop switch
SUN_KEY = "ww_sun_loop"                       # the scene value that records it (the group is switched by muting)
GAIN_KEY = "ww_scene_lamp_gain"               # the lamps' strength, the scene's Lamp Strength
FOG_AUTO_ABOVE = 50.0                         # a level turns the fog switch on only with a volumetric intensity above this
INTENSITY = "ww_fog_volume_intensity"
# switch: (group, node muted while the switch is off)
TARGETS = {FOG: ("NG_SceneFog", "Scatter Shadowed")}
KEYS = {FOG: FOG_KEY, LAMPS: LAMPS_KEY, SUN: SUN_KEY}
LIGHTING = "NG_SceneDeferredLight"
DEFERRED = (LAMPS, SUN)                       # the switches that set the lighting group's nodes together


def deferred_states(lamps, sun):
    """{node: muted} of the lighting group for the two switches: the sun gates are muted while the sun loop is on, the loop
    and lamp gates while their half is off, and the lamp add while both are off."""
    return {"Sun Shadow Gate": bool(sun), "Sky Shadow Gate": bool(sun), "Sun Loop Gate": not sun,
            "Lamp Loop Gate": not lamps, "Lamp Add": not (lamps or sun)}


def _base(name):
    return re.sub(r"\.\d{3}$", "", name)


def set_mute(tree, node_name, muted):
    """Mute or unmute one node of a group; True when it changed."""
    node = tree.nodes.get(node_name) if tree is not None else None
    if node is None or node.mute == bool(muted):
        return False
    node.mute = bool(muted)
    return True


def groups(name):
    return [g for g in bpy.data.node_groups if _base(g.name) == name]


def wanted(switch):
    """True when any scene asks for the switch."""
    return any(bool(getattr(sc, switch, False)) for sc in bpy.data.scenes)


def sync(switch=None):
    """Make the muted nodes match the scenes' switches (all switches by default); returns how many nodes changed."""
    changed = 0
    for key in ([switch] if switch else list(TARGETS)):
        if key not in TARGETS:
            continue
        group, node = TARGETS[key]
        on = wanted(key)
        for tree in groups(group):
            changed += set_mute(tree, node, not on)
    if switch is None or switch in DEFERRED:
        states = deferred_states(wanted(LAMPS), wanted(SUN))
        for tree in groups(LIGHTING):
            for node, muted in states.items():
                changed += set_mute(tree, node, muted)
    return changed


def write_key(scene, switch):
    scene[KEYS[switch]] = 1.0 if getattr(scene, switch, False) else 0.0


def _changed(switch):
    def update(self, context):
        write_key(self, switch)
        sync(switch)
        if switch == SUN:                     # the lamps' watts follow the sun loop (map_lights.watts_per_unit)
            from . import map_lights
            map_lights.update_shadows(self)
        self.update_tag()
    return update


def level_intensity(data):
    """The largest volumetric scattering intensity any weather of a level's stored time-of-day data gives (0 when none)."""
    best = 0.0
    for weather in (data or {}).get("weathers", {}).values():
        values = (weather.get("skybox") or {}).get(INTENSITY) or ()
        for v in (values if isinstance(values, (list, tuple)) else [values]):
            try:
                best = max(best, float(v))
            except (TypeError, ValueError):
                pass
    return best


def apply_level(scene, data):
    """After an import: the fog switch goes on for a level whose volumetric intensity is above `FOG_AUTO_ABOVE` (the heavy
    interior fogs), and stays off for the others. The lamps switch is the user's. Returns the fog switch."""
    on = level_intensity(data) > FOG_AUTO_ABOVE
    setattr(scene, FOG, on)
    write_key(scene, FOG)
    sync(FOG)
    return on


def sun_loop_by_default(header, bounded=False):
    """True for a map that is one self-contained level tree (a building interior, a dungeon: its manifest names no world
    partition, `world` / `runtime_hash`), and for an open-world chunk imported with a Render Area (`bounded`). A whole
    open-world chunk keeps the switch as it is: the loop needs more memory to render that much of the map at once."""
    if not isinstance(header, dict):
        return False
    return bool(bounded) or not (header.get("world") or header.get("runtime_hash"))


def apply_sun_loop(scene, header, bounded=False):
    """After an import: turn the sun loop and the lamps' light on the scene surfaces on where `sun_loop_by_default`
    says so; never turn them off. Returns the sun loop switch."""
    if sun_loop_by_default(header, bounded):
        for switch in (SUN, LAMPS):
            if not getattr(scene, switch, False):
                setattr(scene, switch, True)
    return bool(getattr(scene, SUN, False))


@persistent
def _on_load(_unused=None, *_args):
    """A saved file reopens with the muted nodes matching its switches (also when the switches and the nodes were saved apart)."""
    for sc in bpy.data.scenes:
        for switch in KEYS:
            if sc.get(KEYS[switch]) is not None:
                write_key(sc, switch)
    sync()


def register():
    setattr(bpy.types.Scene, FOG, bpy.props.BoolProperty(
        name="Fog Follows Sun Shadow", default=False, update=_changed(FOG),
        description="Dim the fog's sunlight where the surface behind it is in shadow, so a shaded room is not filled with "
                    "bright haze. Off costs nothing; on makes the first render of the scene start slower and use more "
                    "memory. The fog is worked out from the scene camera's position, so a viewport far from the scene "
                    "camera shows much thicker fog: look through the scene camera or move the viewport near it. "
                    "Blender-side control"))
    setattr(bpy.types.Scene, LAMPS, bpy.props.BoolProperty(
        name="Lamps Light the Map", default=False, update=_changed(LAMPS),
        description="Let the map's point and spot lamps light the scene surfaces with the game's falloff and cone. "
                    "Off costs nothing; on makes the first render of the scene start slower and use more memory, so "
                    "use it for interiors. Blender-side control"))
    setattr(bpy.types.Scene, SUN, bpy.props.BoolProperty(
        name="Sun Through the Light Loop", default=False, update=_changed(SUN),
        description="Let only the map's sun give the scene surfaces their sunlight and shadow, found with a shadow ray per "
                    "light, instead of counting every light and the sky as sun. Off costs nothing; on makes the first render "
                    "of the scene start slower and use more memory. Needs a world file that has the sun loop. Blender-side control"))
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    for name in (FOG, LAMPS, SUN):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
