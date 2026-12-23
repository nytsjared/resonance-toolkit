"""The colour of the sun's shadow edges at the hour, from the map's weather.

Where the sun's shadow softens, the game fades the sun toward a colour before it reaches full shadow: the shadow edge
colour. Below the edge point (the share of sunlight where the fade starts) the sun is that colour; above it the colour
blends back to the sun's own.

Each weather gives the edge colour and the edge point:
* the colour is the weather's shadow tint when it sets one, else 0.7 x its main-light tint; it is then made 1.5 times
  more saturated about its brightness (0.3 R + 0.59 G + 0.11 B), which may leave a channel below zero (kept as it is);
* the edge point is the weather's shadow tint intensity when it sets one, else 0.4.

The hour blends the weathers' colours (before the saturation, which is linear) and edge points with the time-of-day
weights; a weather without a main-light tint leaves the colour to the others. A weather that marks the shadow tint as
set but gives no colour uses the main-light rule. Inside a post-process volume, the volume's weather replaces only the
values it sets.

The values go to the scene properties `ww_shadow_knee` (the edge point) and `ww_shadow_knee_color` (the colour, linear),
which the scene lighting reads; without them the lighting keeps its own default. With them the render's shadow rays
are raised to at least 4: with one ray each sample sees the sun either lit or shadowed, and the edge colour averages
away.
"""

KNEE = "ww_shadow_knee"
KNEE_COLOR = "ww_shadow_knee_color"
SCALE = 0.7                       # the main-light tint's share in the edge colour
SATURATION = 1.5
LUMA = (0.3, 0.59, 0.11)
DEFAULT_KNEE = 0.4
SHADOW_RAYS = 4                   # fewest shadow rays that keep the edge colour


def _rgb(value):
    if isinstance(value, dict) and all(k in value for k in ("R", "G", "B")):
        return [float(value["R"]), float(value["G"]), float(value["B"])]
    return None


def saturate(colour):
    """The colour made 1.5 times more saturated about its brightness; no clamp."""
    brightness = sum(w * c for w, c in zip(LUMA, colour))
    return [brightness + SATURATION * (c - brightness) for c in colour]


def fields(main):
    """{"c", "k", "guess"} of one weather's main-light settings: the edge colour before saturation (None: the weather
    sets none), the edge point (None: the weather sets none) and whether the colour fell back to the main-light rule
    although the weather marks a shadow tint. None for a weather not in the export."""
    if main is None:
        return None
    tint = _rgb(main.get("MainLightTint"))
    marked = bool(main.get("bOverride_ShadowTintColor"))
    own = _rgb(main.get("ShadowTintColor"))
    guess = False
    if marked and own is not None:
        colour = own
    elif tint is not None:
        colour = [SCALE * c for c in tint]
        guess = marked
    else:
        colour = None
    knee = None
    if main.get("bOverride_ShadowTintIntensity") and main.get("ShadowTintIntensity") is not None:
        knee = float(main["ShadowTintIntensity"])
    return {"c": colour, "k": knee, "guess": guess}


def at(weights, weathers, volume_weather=None):
    """{"k", "K", "guess"} at the hour's [(weather, weight)], with the volume's weather (or None) over it; `guess` lists
    the weathers whose colour fell back to the main-light rule. None when no weather in force gives a colour (or the
    map data predates the shadow edge)."""
    colour, colour_total, knee, knee_total, guessed = [0.0, 0.0, 0.0], 0.0, 0.0, 0.0, []
    for weather, weight in weights:
        found = (weathers.get(weather) or {}).get("shadow")
        if found is None or weight <= 0.0:
            continue
        if found["c"] is not None:
            colour = [a + weight * c for a, c in zip(colour, found["c"])]
            colour_total += weight
            if found["guess"]:
                guessed.append(weather)
        knee += weight * (DEFAULT_KNEE if found["k"] is None else found["k"])
        knee_total += weight
    if colour_total <= 0.0:
        return None
    colour = [c / colour_total for c in colour]
    knee /= knee_total
    over = (weathers.get(volume_weather) or {}).get("shadow") if volume_weather else None
    if over is not None:
        if over["c"] is not None:
            colour = list(over["c"])
            guessed = [volume_weather] if over["guess"] else []
        if over["k"] is not None:
            knee = over["k"]
    return {"k": knee, "K": saturate(colour), "guess": guessed}


def write(scene, knee):
    """Set the scene's edge point and colour; None removes them (the lighting's own default)."""
    if knee is None:
        for name in (KNEE, KNEE_COLOR):
            if name in scene:
                del scene[name]
        return
    scene[KNEE] = float(knee["k"])
    scene[KNEE_COLOR] = tuple(float(c) for c in knee["K"])
    eevee = getattr(scene, "eevee", None)
    if eevee is not None and eevee.shadow_ray_count < SHADOW_RAYS:
        eevee.shadow_ray_count = SHADOW_RAYS
