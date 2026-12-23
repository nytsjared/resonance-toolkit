"""A slider bone's track limit, and the driver off it.

Every face control is the same two pieces: a bone that slides inside a `Limit Location`,
and one driver per key reading that bone's local position. One two-sided bone on the real
`B_Up_Add` / `B_Down_Add` keys, at a travel of 0.05, gives:

    expressions            'var * 20.0' and '-var * 20.0'
    is_simple_expression   True, True

    slider y      B_Up_Add   B_Down_Add
    centre          0.0000     0.0000
    +half           0.5000     0.0000
    -half           0.0000     0.5000
    +full           1.0000     0.0000
    -full           0.0000     1.0000

The shape key does clamp, so there is no `max()` here. The negative side of a two-sided
control reads exactly 0.0000, not a negative number: `ShapeKey.value` is held to
`[slider_min, slider_max]`. Which is also why `slider_min` must never be widened below 0 on
a driven key -- do that and the other side of every two-sided control leaks in.

`LOCAL_SPACE`, not `TRANSFORM_SPACE`, and the difference is invisible at the default slider
range. Pushing the bone to twice its track, with `slider_max` opened to 10 so the
key's own clamp cannot hide it:

    LOCAL_SPACE       reads 1.0000    the Limit Location result
    TRANSFORM_SPACE   reads 2.0000    the raw channel

At the default `slider_max` of 1 both read 1.0 and the two look identical -- so switching
to `TRANSFORM_SPACE` would pass every casual check and then let an
imported animation curve drive the key past its track.
"""


# Read after constraints, so the track limit is already applied.
SPACE = "LOCAL_SPACE"
LIMIT_NAME = "WW Face Track"
VARIABLE = "var"
DATA_PATH = "value"

VERTICAL = "LOC_Y"
HORIZONTAL = "LOC_X"


def track(pose, travel, two_sided, horizontal=False):
    """The `Limit Location` that is the slider's track.

    A one-sided slider rests at the bottom of its track and runs 0 .. T; a two-sided one
    rests at the centre and runs -T .. +T.
    """
    for constraint in list(pose.constraints):
        if constraint.name == LIMIT_NAME:
            pose.constraints.remove(constraint)

    limit = pose.constraints.new("LIMIT_LOCATION")
    limit.name = LIMIT_NAME
    limit.owner_space = "LOCAL"
    # Without this the gizmo keeps travelling and only the result is held, so the
    # handle drifts away from the slider the user can see.
    limit.use_transform_limit = True

    low = -travel if two_sided else 0.0
    if horizontal:
        limit.use_min_x = limit.use_max_x = True
        limit.min_x, limit.max_x = low, travel
    else:
        limit.use_min_y = limit.use_max_y = True
        limit.min_y, limit.max_y = low, travel
    return limit


def clear(block):
    """Take this addon's driver off a shape key."""
    block.driver_remove(DATA_PATH)


def add(block, rig, bone, travel, sign=1.0, channel=VERTICAL, extra=()):
    """One driver on one shape key. Returns the driver.

    `extra` names further slider bones whose channel adds into the same expression --
    the both-eyes pupil pad, which adds into each per-eye driver so either pad works.
    """
    block.driver_remove(DATA_PATH)
    fcurve = block.driver_add(DATA_PATH)
    driver = fcurve.driver
    driver.type = "SCRIPTED"

    names = [VARIABLE] + ["%s%d" % (VARIABLE, i + 1) for i in range(len(extra))]
    for _index, (name, source) in enumerate(zip(names, [bone] + list(extra))):
        variable = driver.variables.new()
        variable.name = name
        variable.type = "TRANSFORMS"
        target = variable.targets[0]
        target.id = rig
        target.bone_target = source
        target.transform_type = channel
        target.transform_space = SPACE

    total = names[0] if len(names) == 1 else "(%s)" % " + ".join(names)
    driver.expression = "%s%s * %r" % ("-" if sign < 0 else "", total, 1.0 / travel)
    return driver


def simple(driver):
    """Whether the driver is a simple expression: one that needs Python dies silently
    without Auto Run Python Scripts."""
    return bool(getattr(driver, "is_simple_expression", False))
