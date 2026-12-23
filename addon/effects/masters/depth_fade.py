"""`UseDepthFade` on `M_AdvancedEffect_MP` (Lupa's ground burst `MI_Add_Liudong_13859_MP`).

The live `WW_ES_Master` carries the fade (frame `Depth Fade`: `NG_ES_SceneDepth` -> `NG_ES_SceneDepthFade` -> `Group >
GlobalOpacity`), off by default; `row_engine.route_opacity` puts every copy's `GlobalOpacity` on the fade node.
For a row with the rule `depth_fade`:

* `UseDepthFade` resolved through the chain (leaf wins; unset = off).
* On: the fade node's `UseDepthFade` on, `DepthFade_Opacity` / `DepthFade_FadeDistance` from the chain (0
  passes through: the group guards it, a hard cut). Off: the node keeps its defaults.
* The fade node's five further inputs from the chain beside them: `Use_InvertDepthFade` (never clamped: two
  Aimisi MIs use -25.25), `EdgeLight_Intensity`, `EdgeLight_Range`, `EdgeLight_Alpha`, `EdgeLight_Color` (defaults
  0 / 0 / 0.2 / 0.1 / black, an identity). No Masked MI uses the fade (0 of 127): not checked.
* The raycast caveats, one note per faded copy; the camera's far clip is not touched.

A copy without the fade nodes (an older template) with `UseDepthFade` on is reported `depthfade_no_nodes`; a master
without the rule, `depthfade_not_decoded`.

Rule `subuv1_depth_fade` (`M_SubUV1`): the master has no `UseDepthFade` static, its fade is always on. The fade
goes on with `DepthFade_Opacity` 1 and `DepthFade_FadeDistance` from the chain (the row's `base_ref` params map the JSON
`Depth` onto it); the rest as above.

Rule `vafog_depth_fade` (`M_VertexAnimation_Fog_MP`): the rule `depth_fade` for a master whose pixel shader has no
`GlobalOpacity` parameter, so the fade node's `GlobalOpacity` is written 1 (the five `DepthFade_*` / `EdgeLight_*` inputs
by name, `UseDepthFade` the MI's static).
"""

from .. import row_engine
from ...shading import values

RULE = "depth_fade"
RULE_VAFOG = "vafog_depth_fade"            # M_VertexAnimation_Fog_MP: the rule's fade, GlobalOpacity 1
RULE_ALWAYS = "subuv1_depth_fade"          # no static: the fade is always on (M_SubUV1)
SWITCH = "UseDepthFade"
FADE_INPUTS = ("DepthFade_Opacity", "DepthFade_FadeDistance", "Use_InvertDepthFade",
               "EdgeLight_Intensity", "EdgeLight_Range", "EdgeLight_Alpha")
FADE_COLOURS = ("EdgeLight_Color",)
CAVEATS = ("the fade raycasts the first opaque surface (Blended effects are invisible to it); no hit reads 1000 m "
           "or the camera's far clip; a tilted surface under-reads by about a pixel of depth slope; checked in F12 "
           "renders only")


def honoured(master):
    """The static the rule honours without a group input (not `switches_not_in_group`)."""
    return (SWITCH,) if row_engine.has_rule(master, RULE) or row_engine.has_rule(master, RULE_VAFOG) else ()


def apply(ctx, material, node, master, view, material_json, where):
    """The depth fade on one filled copy. Returns True when the fade is on."""
    always = row_engine.has_rule(master, RULE_ALWAYS)
    on = always or bool(view.switches.get(SWITCH))
    if not on:
        return False
    if not always and not row_engine.has_rule(master, RULE) and not row_engine.has_rule(master, RULE_VAFOG):
        row_engine.code(ctx, "warn", "depthfade_not_decoded", "%s: UseDepthFade on, but %s's depth-fade "
                        "permutation is not supported; drawn without it" % (where, master))
        return False
    fade = row_engine.fade_node(node)
    if fade is None:
        row_engine.code(ctx, "warn", "depthfade_no_nodes", "%s: UseDepthFade on, but the template has no "
                        "%s feeding GlobalOpacity; drawn without the fade" % (where, row_engine.FADE_GROUP))
        return False
    values.set_socket(fade.inputs[SWITCH], True)
    written = []
    if row_engine.has_rule(master, RULE_VAFOG):
        # The master compiles the fade without a GlobalOpacity parameter: the node's 1.
        row_engine.write_opacity(node, 1.0)
        written.append("GlobalOpacity 1")
    if always and "DepthFade_Opacity" not in view.scalars:
        values.set_socket(fade.inputs["DepthFade_Opacity"], 1.0)      # the master's fade has no opacity parameter
        written.append("DepthFade_Opacity 1")
    missing = []
    for name in FADE_INPUTS:
        if name not in view.scalars:
            continue
        if name not in fade.inputs:
            missing.append(name)
            continue
        values.set_socket(fade.inputs[name], float(view.scalars[name]))     # unclamped
        written.append("%s %s" % (name, round(float(view.scalars[name]), 6)))
    for name in FADE_COLOURS:
        if name not in view.colors:
            continue
        if name not in fade.inputs:
            missing.append(name)
            continue
        colour = tuple(float(c) for c in tuple(view.colors[name])[:3])
        values.set_socket(fade.inputs[name], colour + (1.0,))         # RGB, A 1
        written.append("%s %s" % (name, tuple(round(c, 4) for c in colour)))
    if missing:
        row_engine.code(ctx, "warn", "depthfade_inputs_missing", "%s: the chain sets %s, which this "
                        "template's %s has no input for (an older group: re-append it)"
                        % (where, ", ".join(missing), row_engine.FADE_GROUP))
    row_engine.code(ctx, "note", "depth_fade", "%s: UseDepthFade on (%s); %s" % (
        where, ", ".join(written) or "the group's defaults", CAVEATS))
    return True
