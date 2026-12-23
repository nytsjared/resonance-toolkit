"""Map import: places a map manifest written by the FModel fork (an interior or an open-world chunk) into the scene.

The manifest is a JSON file, format `wuwa.map`, that lists every mesh placement, instance list, light, landscape
component and environment setting of the levels it covers, in the game's units and axes. The modules here read it,
convert it to Blender's axes, and build the scene from shared meshes and point instancers. Node groups come from the
world .blend; the scene constants (`WW_SceneColors`, the light, Scene Time, fog) stay in the core and are written to,
never copied.
"""
