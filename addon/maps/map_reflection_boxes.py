"""Reflection volumes dim the level's sky reflection.

Inside one of the level's reflection volumes the game reflects what that volume saw, scaled by the volume's
`Brightness`, not the outdoor sky. The scene materials here reflect the sky picture everywhere, so a self-contained
level (a building interior, a dungeon: its manifest names no world partition) whose volumes have a `Brightness` below 1
gets one sky reflection strength, their Brightness averaged by volume, as `ww_sky_reflection_level`; the sky
reflection's scene value (`map_environment.apply_sky_cube`) is scaled by it, so the scene lighting group needs no
change. An open-world chunk keeps 1, since its volumes cover only parts of it.

A box volume reaches its scale (game cm, half the box's side) about its place; a sphere volume is taken as the box
around its `InfluenceRadius`.
"""

from . import map_environment, map_space


def volumes(manifest, scale_factor=map_space.SCALE):
    """The level's reflection volumes that dim the sky reflection: (half sizes in Blender metres, dim = 1 -
    Brightness)."""
    entries = (manifest.block("environment") or {}).get("reflection_captures") or ()
    found = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("world"), dict):
            continue
        props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
        brightness = props.get("Brightness")
        if not isinstance(brightness, (int, float)) or not 0.0 <= brightness < 1.0:
            continue
        radius = props.get("InfluenceRadius")
        if radius is None and entry.get("actor_class") == "SphereReflectionCapture":
            radius = 3000.0         # a sphere capture's default influence radius (game cm), left out of the export
        if entry.get("actor_class") == "BoxReflectionCapture" or not radius:
            half = [abs(float(s)) * scale_factor for s in (entry["world"].get("scale") or ())]
        else:
            half = [float(radius) * scale_factor] * 3
        if len(half) == 3 and all(half):
            found.append((half, 1.0 - float(brightness)))
    return found


def level_strength(manifest):
    """The sky reflection strength for the whole level: the volume-weighted Brightness of its dimming volumes for a
    self-contained level, else 1."""
    header = getattr(manifest, "header", None) or {}
    if header.get("world") or header.get("runtime_hash"):
        return 1.0
    found = volumes(manifest)
    sizes = [half[0] * half[1] * half[2] for half, _dim in found]
    if not sum(sizes):
        return 1.0
    return 1.0 - sum(s * dim for s, (_half, dim) in zip(sizes, found)) / sum(sizes)


def apply(scene, manifest):
    """Write the level's sky reflection strength into the scene. Returns it."""
    strength = level_strength(manifest)
    scene[map_environment.SKY_LEVEL] = strength
    return strength
