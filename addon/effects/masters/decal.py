"""`EffectModelDecal_C` DataAssets as flat Blended planes (`M_Decal_MP`).

Seen on Lupa's ground cracks (`DA_Fx_Decal_R1b_*`, `MI_Decal_24009_MP`). The material, the plane and the curve
group follow the shader's own reference build, and the tests check their values against it. Curve groups are generated per DataAsset, the plane sits at the box
centre, the panel has a "Decal age (s)" field (0.4663 s), and the GN groups are appended with the material.

* `effect_sources.asset` hands an `EffectModelDecal_C` export to `read`; `placer.plan_steps` makes a
  step carrying `decal` and the cue's and group's transforms; `placer.build_step` calls `build`.
* The box is the cue (or notify) x group x DataAsset transform composed as UE's
  `FTransform` does: rotations multiply, scales multiply per component, a child's location is
  scaled by the parent's scale, then rotated. A matrix product rotates the parent's scale onto
  the child's axes; with Burst01's notify scale (1, 1.5, 1.2) it would make the game's 12 x 6 m
  volumes 4 x 15 m. One empty per group carries the parent's location and
  rotation (the user moves it); each plane is built from the box corners at depth `PX` in that
  empty's frame, its origin their mean, the normal up, UV `UV0` = (u, 1 - v).
* The `WW_ES_Master` copy per material instance (and per DataAsset constants that differ):
  every free input reset (the row's `reset_unset` / `reset_keep`), the MI's values under the
  renames of `PARAMS`, the statics, the row's `force`, the DataAsset's constants, the fade node
  reset, the ten particle links, the four added nodes, five images, Blended / culling off /
  overlap on.
* The three runtime curves (`SLOTS`) as `FRichCurve` Bezier segments on a geometry-node
  group writing `ww_ParticleColor` / `ww_DynParam0` / `ww_DynParam1`; the compendium's
  `GN_DecalCurves` when the curve set is the cracks', else `GN_DecalCurves_<name>` built on
  `GN_RichCurveSegment`. A notify's decal ages with the scene time from its spawn frame; a cue's
  stands at the panel's age.
"""

import json
import struct

import bpy
from mathutils import Matrix, Quaternion, Vector

from ...core import json_read, modifiers, naming
from .. import placer, effect_materials, effect_sources, ue_space, model_effects, row_engine
from ...shading import textures, values
from ...core import reroute

DECAL = "EffectModelDecal_C"
MASTER = "M_Decal_MP"
NAME_PREFIX = "DA_Fx_Decal_"
CATEGORY = "effect"

# The plane sits at the box centre; the floor in the game's frame is at -0.0215.
PX = 0.0
UV_LAYER = "UV0"
CORNERS = ((PX, -1.0, -1.0), (PX, -1.0, 1.0), (PX, 1.0, 1.0), (PX, 1.0, -1.0))   # decal space
EMPTY_SUFFIX = "_Decals"
DECAL_PROPERTY = "ww_decal"             # on the plane: the DataAsset; on the copy: its constants

# NG_ES_Master input <- M_Decal_MP parameter (the decal's Emissive texture sits in the
# Base slot). Component: None scalar, "xyz" / 3 a vector's colour / w, "xy0", "rgb1" with alpha 1,
# "iii1" the intensity as a white tint.
PARAMS = (
    ("UVParam", "Noise_UV", "xyz"), ("UVParam A", "Noise_UV", 3),
    ("Noise_Offset", "Noise_Offset", None), ("Noise_Strength", "Noise_Strength", None),
    ("Rotation", "Noise_Rotation", None), ("bScreenUV", "Noise_bScreenUV", None),
    ("Base_Rotation", "Emissive_Rotation", None),
    ("Base_UV", "Emissive_UV", "xyz"), ("Base_UV A", "Emissive_UV", 3),
    ("Base_NoiseStrength", "Emissive_NoiseStrength", None),
    ("Base_bClamp", "Emissive_bClamp", None),
    ("Base_EmissiveSwitch", "Emissive_ChannelSwitch", "xyz"),
    ("Base_EmissiveSwitch A", "Emissive_ChannelSwitch", 3),
    ("Base_bUseChannelAsEmissive", "Emissive_bUseChannelAsEmissive", None),
    ("Base_Refine", "Emissive_Refine", "xyz"), ("Base_Refine A", "Emissive_Refine", 3),
    ("Base_ColorTint", "Emissive_Intensity", "iii1"),
    ("Mask_Rotation", "Mask_Rotation", None),
    ("Mask_UV", "Mask_UV", "xyz"), ("Mask_UV A", "Mask_UV", 3),
    ("Mask_UV_Offset", "Mask_UV_Offset", "xy0"),
    ("Mask_NoiseStrength", "Mask_NoiseStrength", None), ("Mask_bClamp", "Mask_bClamp", None),
    ("Mask_bScreenUV", "Mask_bScreenUV", None),
    ("Mask_AlphaSwitch", "Mask_AlphaSwitch", "xyz"), ("Mask_AlphaSwitch A", "Mask_AlphaSwitch", 3),
    ("Mask_Invert", "Mask_Invert", None), ("Mask_Alpha_Multiply", "Mask_Alpha_Multiply", None),
    ("DIssolve_Rotation", "DIssolve_Rotation", None),
    ("Dissolve_UV", "Dissolve_UV", "xyz"), ("Dissolve_UV A", "Dissolve_UV", 3),
    ("Dissolve_UOffset", "Dissolve_UOffset", None), ("Dissolve_VOffset", "Dissolve_VOffset", None),
    ("Dissolve_NoiseStrength", "Dissolve_NoiseStrength", None),
    ("Dissolve_bClamp", "Dissolve_bClamp", None), ("Dissolve_bScreenUV", "Dissolve_bScreenUV", None),
    ("Dissolve_ChannelSwitch", "Dissolve_ChannelSwitch", "xyz"),
    ("Dissolve_ChannelSwitch A", "Dissolve_ChannelSwitch", 3),
    ("Dissolve_MaskLerp", "Dissolve_MaskLerp", None), ("Dissolve_Invert", "Dissolve_Invert", None),
    ("Dissolve_Smooth", "Dissolve_Smooth", None),
    ("Dissolve_EdgeColor", "Dissolve_EdgeColor", "rgb1"),
    ("Dissolve ClampTime", "DIssolve_TimeOffset", None),
    ("LightColorStrength", "LightColorStrength", None),
)
# One `Base UV` feeds the Emissive and the Base (opacity) images: the MI's Base block
# must equal its Emissive block.
SHARED_UV = (("Base_Rotation", "Emissive_Rotation"), ("Base_UV", "Emissive_UV"),
             ("Base_NoiseStrength", "Emissive_NoiseStrength"))
SWITCHES = ("UseNoise", "UseSecondTex", "UseMaskTex", "UseDissolve")
ADDITIVE = "Additive"
# MI_Decal_24009_MP's statics and blend, the rebuilt permutation; other permutations are reported.
DECODED_STATICS = {"UseBase": True, "UseNoise": True, "UseMaskTex": True, "UseDissolve": True,
                   "UseEmissive": True}
DECODED_BLEND = "BLEND_Translucent"

# The MI's textures on the copy's image nodes; `Image Second` stays empty.
IMAGES = (("Emissive", "Image Base"), ("Base", "Image Base Alpha"), ("Noise", "Image Noise"),
          ("Mask", "Image Mask"), ("Dissolve", "Image Dissolve"))
IMAGE_NODES = ("Image Base", "Image Base Alpha", "Image Second", "Image Mask", "Image Dissolve",
               "Image Noise")
IMAGE_SETTINGS = dict(interpolation="Linear", extension="REPEAT", projection="FLAT")
UNBOUND_TEXTURES = ("BumpMap", "Normal")

# The nodes added to the copy, and the template links removed and added (by socket identifier or name).
ADDED_IMAGE, ALPHA_R, TRANSPARENT, MIX = ("Image Base Alpha.001", "Base Alpha R",
                                          "Transparent ZFade", "Mix ZFade")
REMOVE_LINKS = (("Image Base", "Alpha", "Closure Output", "Base Tex A"),
                ("Group", "Shader", "Material Output", "Surface"))
ADD_LINKS = (("Closure Input", "Base UV", ADDED_IMAGE, "Vector"),
             (ADDED_IMAGE, "Color", ALPHA_R, "Color"),
             (ALPHA_R, "Red", "Closure Output", "Base Tex A"),
             (TRANSPARENT, "BSDF", MIX, "Shader"),
             ("Group", "Shader", MIX, "Shader_001"),
             (MIX, "Shader", "Material Output", "Surface"))
MAIN_FRAME = "Main Textures"
FADE_GROUP = "NG_ES_SceneDepthFade"
# DecalFade, ZFadeScale, ZFadePower: per-decal engine values, not in the MI or master (the game
# draws Lupa's decal with (1, ., 1, 1)); assumed for every decal, reported.
ENGINE_FADE = (1.0, 1.0, 1.0)

# The runtime curves: slot, DataAsset parameter, colour channel.
SLOTS = (("EmR", "Emissive_ColorTint", 0), ("EmG", "Emissive_ColorTint", 1),
         ("EmB", "Emissive_ColorTint", 2), ("BAM", "Base_Alpha_Multiply", None),
         ("Dis", "Dissolve_Dissolve", None))
RUNTIME = ("Emissive_ColorTint", "Base_Alpha_Multiply", "Dissolve_Dissolve")
CHANNELS = ("ColorCurves", "ColorCurves[1]", "ColorCurves[2]", "ColorCurves[3]")
FLOAT_CURVE = "EditorCurveData"
CONSTANT, LINEAR, CUBIC = "RCIM_Constant", "RCIM_Linear", "RCIM_Cubic"
UNWEIGHTED = "RCTWM_WeightedNone"
EXTRAPOLATION = "RCCE_Constant"
NEUTRAL = 1.0           # the three sockets' interface default, when nothing gives a value
DP0 = (0.0, 0.0, 1.0, 0.0)          # no particle data
DP1_GYZW = (1.0, 0.0, 1.0)
ATTRIBUTES = ("ww_ParticleColor", "ww_DynParam0", "ww_DynParam1")
# A decal DataAsset's transform when the export leaves a value out: the export only writes values that differ from
# the class's own, and the class's rotation is Pitch -90 (X Roll, Y Pitch, Z Yaw), the box projecting straight
# down, so a decal with no rotation of its own lies on the ground. No decal DataAsset writes (0, -90, 0) while
# hundreds leave the rotation out and a few write (0, 0, 0); location 0 and scale 1 are never written either.
DEFAULT_TRANSFORM = {"Location": (0.0, 0.0, 0.0), "Rotation": (0.0, -90.0, 0.0), "Scale": (1.0, 1.0, 1.0)}

# The groups.
HELPER = "GN_RichCurveSegment"
COMPENDIUM_GROUP = "GN_DecalCurves"
GROUP_PREFIX = "GN_DecalCurves_"
SIGNATURE_PROPERTY = "ww_decal_curves"
AGE, USE_SCENE_TIME, SPAWN, LIFE = "Age", "UseSceneTimeAge", "Spawn Time", "Life"
NO_END = 1.0e9      # Life for a decal with no end (it loops): the life gate never closes
# An **invented** default (the age of the game frame the decal was checked on), the panel's "Decal age (s)".
DEFAULT_AGE = 0.4663
F_AGE, F_LIFE, F_VAL, F_WRITE = "Age", "Life gate", "Particle values", "Write"
FRAME_OF = {"EmR": "Emissive_ColorTint", "EmG": "Emissive_ColorTint", "EmB": "Emissive_ColorTint",
            "BAM": "Base_Alpha_Multiply", "Dis": "Dissolve_Dissolve"}

# The PolarUV permutation (Qiushui's decoy smoke `MI_Decal_50003_MP`). The decoy is fired as a
# bullet whose moment no table gives, so it is built wherever a cue, notify or display-pose group reaches it, not
# from the bullet; a curve with no loop value is not placed.
POLAR_UV = "UsePolarUV"
POLAR_KIND = "polar_uv"                 # the row's branch: its `force` over the row's
POLAR_STATICS = {"UseBase": False, "UseMaskTex": True, "UseEmissive": True, "UsePolarUV": True}
EMISSIVE_UV, IDENTITY_UV = "Emissive_UV", (1.0, 1.0, 0.0, 0.0)
TINT, INTENSITY, LOOP_PARAM = "Emissive_ColorTint", "Emissive_Intensity", "Base_Alpha_Multiply"
POLAR_GROUP, POLAR_NODE, ALPHA_ONE = "NG_ES_PolarUV", "PolarUV", "Base Alpha One"
# The PolarUV node's inputs <- the chain (master defaults, then the leaf), as `PARAMS`.
POLAR_PARAMS = (("PolarUV_UOffset", "PolarUV_UOffset", None),
                ("PolarUV_VOffset", "PolarUV_VOffset", None),
                ("PolarUV_UV", "PolarUV_UV", "xyz"), ("PolarUV_UV A", "PolarUV_UV", 3),
                ("PolarUV_bClamp", "PolarUV_bClamp", None),
                ("PolarUV_bRotation180", "PolarUV_bRotation180", None))
POLAR_OUTPUTS = ("Polar UV", "Base_UV", "Base_UV A", "Base_bClamp", "Base_UV_Offset")
POLAR_REMOVE = (("UV Map UV0", "UV", "Group", "UV0"), ("UV Map UV1", "UV", "Group", "UV1"),
                ("Image Base", "Alpha", "Closure Output", "Base Tex A"),
                ("Group", "Shader", "Material Output", "Surface"))
POLAR_ADD = (("UV Map UV0", "UV", POLAR_NODE, "UV"), (POLAR_NODE, "Polar UV", "Group", "UV0"),
             ("UV Map UV0", "UV", "Group", "UV1")) + tuple(
    (POLAR_NODE, s, "Group", s) for s in POLAR_OUTPUTS[1:]) + (
    (ALPHA_ONE, "Value", "Closure Output", "Base Tex A"),
    (TRANSPARENT, "BSDF", MIX, "Shader"), ("Group", "Shader", MIX, "Shader_001"),
    (MIX, "Shader", "Material Output", "Surface"))
POLAR_IMAGES = (("Emissive", "Image Base"), ("Mask", "Image Mask"))
POLAR_FED = ("Emissive_UV", "Emissive_bClamp", INTENSITY)     # `PARAMS` the PolarUV node or the tint replace
# Every other input stays at its interface default: the noise and dissolve blocks (UseNoise and
# UseDissolve off in the rebuilt statics) are not written from the chain.
POLAR_OFF_BLOCKS = ("Noise_", "Dissolve", "DIssolve")


def polar_unwritten(param):
    return param.startswith(POLAR_OFF_BLOCKS) or param.endswith("_NoiseStrength")


class CurveError(ValueError):
    pass


# ---------------------------------------------------------------------- reading the DataAsset

def short(name):
    """`DA_Fx_Decal_R1b_Dilie` -> `R1b_Dilie`."""
    return name[len(NAME_PREFIX):] if name.startswith(NAME_PREFIX) else name


def read(properties, package):
    """One decal DataAsset's export -> {name, package, mi, location, rotation, scale, life,
    params, notes}. `params`: {Key: {curve, constant, value}} from both parameter lists."""
    name = effect_sources.leaf(package)
    found = {"name": name, "package": package, "notes": [],
             "mi": effect_sources.norm(properties.get("DecalMaterialRef") or "") or None}
    for key in effect_sources.TRANSFORM_KEYS:
        value = effect_sources.transform_of(properties, key)
        if value == effect_sources.CURVE and (properties.get(key) or {}).get("bUseCurve"):
            found["notes"].append("%s: animated (curve) %s, not read; the class's %s kept"
                                  % (name, key.lower(), list(DEFAULT_TRANSFORM[key])))
        if value is None or value == effect_sources.CURVE:     # left out, or a curve with the constant left out
            value = list(DEFAULT_TRANSFORM[key])
        found[key.lower()] = value
    # EffectLifeTime = StartTime + LoopTime + EndTime, as for notify effects; None (no end) when it loops.
    times = [properties.get(k) for k in ("StartTime", "LoopTime", "EndTime")]
    found["life"] = effect_sources.own_lifetime(properties)
    found["start"], found["loop"] = (float(t) if isinstance(t, (int, float)) else None
                                     for t in times[:2])
    params = {}
    for block, kind in (("MaterialFloatParameters", "float"), ("MaterialColorParameters", "color")):
        for entry in properties.get(block) or []:
            value = entry.get("Value") or {}
            constant = value.get("Constant")
            if kind == "color" and isinstance(constant, dict):
                constant = tuple(float(constant.get(c, 0.0)) for c in "RGBA")
            elif isinstance(constant, (int, float)):
                constant = float(constant)
            params[str(entry.get("Key"))] = {"kind": kind, "curve": bool(value.get("bUseCurve")),
                                             "constant": constant, "value": value}
    found["params"] = params
    return found


def item(decal):
    """The planned step's `item`: the DataAsset stands where a mesh would."""
    return {"mesh": decal["package"], "materials": [decal["mi"]] if decal["mi"] else [],
            "facing": None, "export": None, "sort": 0}


# ---------------------------------------------------------------------- curve segments, pure

def segments(curve):
    """One `FRichCurve` as Bezier segments [{T0, T1, P0..P3, mode}], as UE's `FRichCurve::Eval` reads them.
    One key: a constant segment. Refuses weighted tangents
    and an extrapolation other than constant (CurveError)."""
    for side in ("PreInfinityExtrap", "PostInfinityExtrap"):
        if curve.get(side, EXTRAPOLATION) != EXTRAPOLATION:
            raise CurveError("%s %s" % (side, curve.get(side)))
    keys = list(curve.get("Keys") or [])
    if not keys:
        raise CurveError("no keys")
    if len(keys) == 1:
        v = float(keys[0]["Value"])
        t = float(keys[0]["Time"])
        return [dict(T0=t, T1=t + 1.0, P0=v, P1=v, P2=v, P3=v, mode=CONSTANT)]
    out = []
    for k1, k2 in zip(keys[:-1], keys[1:]):
        t0, t1 = float(k1["Time"]), float(k2["Time"])
        v1, v2 = float(k1["Value"]), float(k2["Value"])
        d = t1 - t0
        mode = k1.get("InterpMode", CUBIC)
        if mode == CONSTANT:
            p = (v1, v1, v1, v1)
        elif mode == LINEAR:
            p = (v1, v1 + (v2 - v1) / 3.0, v2 - (v2 - v1) / 3.0, v2)
        else:
            for k in (k1, k2):
                if k.get("TangentWeightMode", UNWEIGHTED) != UNWEIGHTED:
                    raise CurveError("weighted tangents (%s)" % k.get("TangentWeightMode"))
            p = (v1, v1 + float(k1.get("LeaveTangent", 0.0)) * d / 3.0,
                 v2 - float(k2.get("ArriveTangent", 0.0)) * d / 3.0, v2)
        out.append(dict(T0=t0, T1=t1, P0=p[0], P1=p[1], P2=p[2], P3=p[3], mode=mode))
    return out


def bezier(segment, x):
    """de Casteljau at clamp((x - T0) / (T1 - T0)), as `GN_RichCurveSegment` does."""
    span = segment["T1"] - segment["T0"]
    a = min(max((x - segment["T0"]) / span, 0.0), 1.0) if span else 0.0
    p = [segment[k] for k in ("P0", "P1", "P2", "P3")]
    while len(p) > 1:
        p = [u * (1.0 - a) + v * a for u, v in zip(p, p[1:])]
    return p[0]


def value(curve, x):
    """The chain of the group: segment 0, then each next segment once x >= its T0."""
    if not isinstance(curve, list):
        return curve
    found = bezier(curve[0], x)
    for segment in curve[1:]:
        if x >= segment["T0"]:
            found = bezier(segment, x)
    return found


def attributes_at(curves, age, life):
    """What the group writes at `age` (s): {attribute: (r, g, b, a)}."""
    alive = age >= 0.0 and (life is None or age <= life)
    return {ATTRIBUTES[0]: (value(curves["EmR"], age), value(curves["EmG"], age),
                            value(curves["EmB"], age), value(curves["BAM"], age) if alive else 0.0),
            ATTRIBUTES[1]: DP0,
            ATTRIBUTES[2]: (value(curves["Dis"], age),) + DP1_GYZW}


def f32(x):
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def signature(curves):
    """The curve set as the group's float32 constants (JSON text)."""
    return json.dumps({slot: ([[f32(s[k]) for k in ("T0", "T1", "P0", "P1", "P2", "P3")]
                               for s in curve] if isinstance(curve, list) else f32(curve))
                       for slot, curve in sorted(curves.items())}, sort_keys=True)


# ---------------------------------------------------------------------- the curve set

def mi_value(view, param, channel):
    found = view.colors.get(param) if channel is not None else view.scalars.get(param)
    if found is None:
        return None
    return float(tuple(found)[channel]) if channel is not None else float(found)


def curve_set(decal, view, where):
    """{slot: segments or a constant} and [(kind, tag, message)]. A curved parameter is
    its curve; a constant one the DataAsset's value; an absent one the MI's (the game keeps it);
    nothing at all the socket's neutral 1."""
    curves, notes = {}, []
    for slot, param, channel in SLOTS:
        entry = decal["params"].get(param)
        if entry is not None and entry["curve"]:
            raw = (entry["value"].get("Curve") or {}).get(
                FLOAT_CURVE if channel is None else CHANNELS[channel]) or {}
            try:
                curves[slot] = segments(raw)
                continue
            except CurveError as error:
                notes.append(("warn", "decal_curve_refused", "%s: %s%s: %s, so the MI's value stands"
                              % (where, param, "" if channel is None else "[%d]" % channel, error)))
        elif entry is not None and entry["constant"] is not None:
            constant = entry["constant"]
            curves[slot] = float(constant[channel] if channel is not None else constant)
            continue
        found = mi_value(view, param, channel)
        if found is None:
            notes.append(("warn", "decal_value_missing", "%s: %s has no value in the DataAsset or "
                          "the MI chain, so the shader's neutral %s stands" % (where, param, NEUTRAL)))
            found = NEUTRAL
        curves[slot] = found
    for key, entry in sorted(decal["params"].items()):
        if entry["curve"] and key not in RUNTIME:
            notes.append(("warn", "decal_curve_not_placed", "%s: curve not placed: %s (no attribute "
                          "slot; the socket keeps the MI's value)" % (where, key)))
    return curves, notes


# ---------------------------------------------------------------------- groups

def _input(node, key):
    for s in node.inputs:
        if s.identifier == key and s.enabled:
            return s
    return next(s for s in node.inputs if s.name == key and s.enabled)


def _output(node, key):
    for s in node.outputs:
        if s.identifier == key and s.enabled:
            return s
    return next(s for s in node.outputs if s.name == key and s.enabled)


def _feed(tree, node, key, source):
    """A socket from another node's output, or a constant."""
    socket = _input(node, key)
    if isinstance(source, bpy.types.NodeSocket):
        tree.links.new(source, socket)
    else:
        socket.default_value = source


def build_group(group, helper, curves, life):
    """The curve group for any curve set, laid out as the compendium's `GN_DecalCurves`: the age, a
    `GN_RichCurveSegment` per key pair and a Switch chain per curve, the life gate on the alpha, the three attribute
    writes."""
    tree = group
    tree.is_modifier = True
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    for name, kind, default in ((AGE, "NodeSocketFloat", DEFAULT_AGE),
                                (USE_SCENE_TIME, "NodeSocketBool", False),
                                (SPAWN, "NodeSocketFloat", 0.0),
                                (LIFE, "NodeSocketFloat", life if life is not None else NO_END)):
        tree.interface.new_socket(name, in_out="INPUT", socket_type=kind).default_value = default
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    frames = {}

    def node(name, kind, frame, location, **props):
        made = tree.nodes.new(kind)
        made.name = made.label = name
        for key, setting in props.items():
            setattr(made, key, setting)
        if frame is not None:
            if frame not in frames:
                frames[frame] = tree.nodes.new("NodeFrame")
                frames[frame].name = frames[frame].label = frame
            made.parent = frames[frame]
        made.location = location
        return made

    def switch(name, frame, location, condition, false, true):
        made = node(name, "GeometryNodeSwitch", frame, location, input_type="FLOAT")
        _feed(tree, made, "Switch", condition)
        _feed(tree, made, "False", false)
        _feed(tree, made, "True", true)
        return _output(made, "Output")

    inputs = node("Group Input Age", "NodeGroupInput", F_AGE, (0, 0))
    clock = node("Scene Time", "GeometryNodeInputSceneTime", F_AGE, (0, -330))
    since = node("T - Spawn", "ShaderNodeMath", F_AGE, (320, -200), operation="SUBTRACT")
    _feed(tree, since, "Value", _output(clock, "Seconds"))
    _feed(tree, since, "Value_001", _output(inputs, SPAWN))
    age = switch("age", F_AGE, (640, -60), _output(inputs, USE_SCENE_TIME), _output(inputs, AGE),
                 _output(since, "Value"))
    result, y = {}, 0
    for slot, _param, _channel in SLOTS:
        curve = curves[slot]
        if not isinstance(curve, list):
            result[slot] = float(curve)
            continue
        frame = FRAME_OF[slot]
        last = None
        for i, segment in enumerate(curve):
            seg = node("Seg %s %d" % (slot, i), "GeometryNodeGroup", frame, (1000, y - 330 * i),
                       node_tree=helper)
            _feed(tree, seg, "X", age)
            for key in ("T0", "T1", "P0", "P1", "P2", "P3"):
                _feed(tree, seg, key, float(segment[key]))
            last = _output(seg, "Value") if i == 0 else switch(
                "Pick %s %d" % (slot, i), frame, (1000 + 340 * i, y - 330 * i + 120),
                _output(seg, "Active"), last, _output(seg, "Value"))
        result[slot] = last
        y -= 330 * len(curve) + 370
    lives = node("Group Input Life", "NodeGroupInput", F_LIFE, (2700, -2000))
    above = node("age >= 0", "FunctionNodeCompare", F_LIFE, (3040, -1700), data_type="FLOAT",
                 operation="GREATER_EQUAL")
    _feed(tree, above, "A", age)
    _feed(tree, above, "B", 0.0)
    below = node("age <= Life", "FunctionNodeCompare", F_LIFE, (3040, -2050), data_type="FLOAT",
                 operation="LESS_EQUAL")
    _feed(tree, below, "A", age)
    _feed(tree, below, "B", _output(lives, LIFE))
    alive = node("In Life", "FunctionNodeBooleanMath", F_LIFE, (3380, -1870), operation="AND")
    _feed(tree, alive, "Boolean", _output(above, "Result"))
    _feed(tree, alive, "Boolean_001", _output(below, "Result"))
    alpha = switch("BAM Gated", F_LIFE, (3720, -2200), _output(alive, "Boolean"), 0.0, result["BAM"])
    combined = []
    for name, channels, y in (("Particle Color", (result["EmR"], result["EmG"], result["EmB"], alpha),
                               -1500),
                              ("DynParam0", DP0, -2100),
                              ("DynParam1", (result["Dis"],) + DP1_GYZW, -2700)):
        made = node(name, "FunctionNodeCombineColor", F_VAL, (4000, y), mode="RGB")
        for key, source in zip(("Red", "Green", "Blue", "Alpha"), channels):
            _feed(tree, made, key, source)
        combined.append(_output(made, "Color"))
    geometry = _output(node("Group Input Geo", "NodeGroupInput", F_WRITE, (4400, -1500)), "Geometry")
    for i, (name, attribute) in enumerate(zip(("Store ParticleColor", "Store DynParam0",
                                               "Store DynParam1"), ATTRIBUTES)):
        store = node(name, "GeometryNodeStoreNamedAttribute", F_WRITE, (4740 + 340 * i, -1500),
                     data_type="FLOAT_COLOR", domain="POINT")
        _feed(tree, store, "Geometry", geometry)
        _feed(tree, store, "Name", attribute)
        _feed(tree, store, "Value", combined[i])
        geometry = _output(store, "Geometry")
    output = node("Group Output", "NodeGroupOutput", F_WRITE, (5760, -1500))
    tree.links.new(geometry, output.inputs[0])
    for made in tree.nodes:
        if made.bl_idname == "NodeGroupInput":
            for socket in made.outputs:
                socket.hide = bool(socket.name) and not socket.is_linked
    return group


def read_signature(group):
    """The compendium group's curve set from its `Seg <slot> <i>` nodes, or None when a slot has
    none (it was built for curves on all five)."""
    curves = {}
    for slot, _param, _channel in SLOTS:
        found = []
        i = 0
        while ("Seg %s %d" % (slot, i)) in group.nodes:
            seg = group.nodes["Seg %s %d" % (slot, i)]
            found.append({k: float(_input(seg, k).default_value)
                          for k in ("T0", "T1", "P0", "P1", "P2", "P3")})
            i += 1
        if not found:
            return None
        curves[slot] = found
    return signature(curves)


def group_for(ctx, decal, curves, where):
    """(group, how): the compendium's `GN_DecalCurves` when the curve set is its,
    else `GN_DecalCurves_<name>`, reused while its curves stay the same."""
    from . import refraction_mp
    had = {name for name in (COMPENDIUM_GROUP, HELPER) if naming.find(bpy.data.node_groups, name) is not None}
    found = refraction_mp.groups_named(ctx, (COMPENDIUM_GROUP, HELPER))
    helper = found.get(HELPER)
    wanted = signature(curves)
    compendium = found.get(COMPENDIUM_GROUP)
    if compendium is not None and read_signature(compendium) == wanted:
        return compendium, "the compendium's"
    drop_unused(compendium, COMPENDIUM_GROUP, had)
    if helper is None:
        row_engine.code(ctx, "warn", "decal_group_missing", "%s: %s is not in the compendium, so the "
                        "plane gets no curve group (colour 0, alpha 1)" % (where, HELPER))
        return None, None
    name = GROUP_PREFIX + short(decal["name"])
    group = naming.find(bpy.data.node_groups, name)
    if group is not None and group.get(SIGNATURE_PROPERTY) == wanted:
        return group, "reused"
    if group is None:
        group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    else:
        group.nodes.clear()
        group.interface.clear()
    group[placer.PLACED] = True
    group[SIGNATURE_PROPERTY] = wanted
    build_group(group, helper, curves, decal["life"])
    drop_unused(helper, HELPER, had)            # a curve set of constants only needs no segment
    return group, "generated"


def drop_unused(group, name, had):
    """A group this run appended only to compare or to build with, and nothing uses: not left in the file
    (test_run's "nothing unused")."""
    if group is not None and name not in had and group.users - int(group.use_fake_user) == 0:
        bpy.data.node_groups.remove(group)


# ---------------------------------------------------------------------- material

def component(found, how):
    if how is None:
        return float(found)
    found = tuple(float(v) for v in found)
    if how == "xyz":
        return found[:3]
    if how == "xy0":
        return found[:2] + (0.0,)
    if how == "rgb1":
        return found[:3] + (1.0,)
    return found[how]


def socket_values(view):
    """{NG_ES_Master input: value} from the chain under `PARAMS`, and the parameters absent."""
    found, missing = {}, []
    for socket, param, how in PARAMS:
        if how == "iii1":
            source = view.scalars.get(param)
            if source is not None:
                found[socket] = (float(source),) * 3 + (1.0,)
            else:
                missing.append(param)
            continue
        source = view.scalars.get(param) if how is None else view.colors.get(param)
        if source is None:
            missing.append(param)
        else:
            found[socket] = component(source, how)
    return found, missing


def constants_of(decal):
    """The DataAsset's constant (`bUseCurve` false) parameters as {input: value}, and the
    ones not built."""
    by_param = {}
    for socket, param, how in PARAMS:
        by_param.setdefault(param, []).append((socket, how))
    found, dropped = {}, []
    for key, entry in sorted(decal["params"].items()):
        if entry["curve"] or key in RUNTIME or entry["constant"] is None:
            continue
        if key not in by_param:
            dropped.append(key)
            continue
        for socket, how in by_param[key]:
            constant = entry["constant"]
            found[socket] = ((float(constant),) * 3 + (1.0,) if how == "iii1"
                             else component(constant, how))
    return found, dropped


def fade(px=PX):
    """The z-fade: DecalFade x sat(ZFadeScale (1 - |px|))^ZFadePower."""
    decal_fade, scale, power = ENGINE_FADE
    return decal_fade * min(max(scale * (1.0 - abs(px)), 0.0), 1.0) ** power


def _node(material, name):
    return next((n for n in material.node_tree.nodes if naming.same(n.name, name)), None)


def _socket(node, key, out):
    for s in (node.outputs if out else node.inputs):
        if s.identifier == key and s.enabled:
            return s
    return next((s for s in (node.outputs if out else node.inputs) if s.name == key and s.enabled),
                None)


def reset_fade_node(material):
    """The template's `NG_ES_SceneDepthFade` node at its interface defaults (UseDepthFade off)."""
    node = values.group_node(material, FADE_GROUP)
    if node is None:
        return False
    items = {i.identifier: i for i in node.node_tree.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    for socket in node.inputs:
        item = items.get(socket.identifier)
        if socket.is_linked or item is None or not hasattr(item, "default_value"):
            continue
        socket.default_value = item.default_value
    return True


def add_nodes(ctx, material, image, zfade, where):
    """`Image Base Alpha.001` + `Base Alpha R` in the Main Textures frame (opacity = the
    Base texture's red), `Transparent ZFade` + `Mix ZFade` after the group."""
    reference, out = _node(material, "Image Base"), _node(material, "Material Output")
    made, frame = added_nodes(material, ((ADDED_IMAGE, "ShaderNodeTexImage", True),
                                         (ALPHA_R, "ShaderNodeSeparateColor", True),
                                         (TRANSPARENT, "ShaderNodeBsdfTransparent", False),
                                         (MIX, "ShaderNodeMixShader", False)))
    made[ADDED_IMAGE].image = image
    for key, setting in IMAGE_SETTINGS.items():
        setattr(made[ADDED_IMAGE], key, setting)
    made[ALPHA_R].mode = "RGB"
    made[TRANSPARENT].inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    made[MIX].inputs["Fac"].default_value = zfade
    if reference is not None and frame is not None:
        ax, ay = reference.location_absolute
        fx, fy = frame.location_absolute
        made[ADDED_IMAGE].location = (ax - fx, ay - 320.0 - fy)
        made[ALPHA_R].location = (ax + 320.0 - fx, ay - 320.0 - fy)
    if out is not None:
        mx, my = out.location
        out.location = (mx + 300.0, my)
        made[MIX].location = (mx, my)
        made[TRANSPARENT].location = (mx - 20.0, my + 180.0)
    relink(ctx, material, made, REMOVE_LINKS, ADD_LINKS, where)
    return made


def relink(ctx, material, made, remove, add, where):
    """The recipe's link edits: `remove` the template's, then `add` (nodes in `made` first)."""
    nt = material.node_tree
    for fn, fs, tn, ts in remove:
        link = next((l for l in reroute.links(nt) if naming.same(l.from_node.name, fn)
                     and l.from_socket.name == fs and naming.same(l.to_node.name, tn)
                     and l.to_socket.name == ts), None)
        if link is None:
            row_engine.code(ctx, "warn", "decal_template", "%s: the template has no link %s.%s -> "
                            "%s.%s" % (where, fn, fs, tn, ts))
        else:
            nt.links.remove(link.link)
            reroute.prune(nt)
    for fn, fs, tn, ts in add:
        a = made.get(fn) or _node(material, fn)
        b = made.get(tn) or _node(material, tn)
        source = _socket(a, fs, True) if a is not None else None
        target = _socket(b, ts, False) if b is not None else None
        if source is None or target is None:
            row_engine.code(ctx, "warn", "decal_template", "%s: no %s.%s -> %s.%s to link"
                            % (where, fn, fs, tn, ts))
            continue
        nt.links.new(source, target)


def added_nodes(material, specs):
    """New nodes [(name, bl_idname, in the Main Textures frame)] -> {name: node}."""
    nt = material.node_tree
    frame = next((n for n in nt.nodes if n.bl_idname == "NodeFrame" and n.label == MAIN_FRAME), None)
    made = {}
    for name, kind, in_frame in specs:
        node = nt.nodes.new(kind)
        node.name = name
        node.label = name[:-4] if name.endswith(".001") else name
        if in_frame and frame is not None:
            node.parent = frame
        made[name] = node
    return made, frame


def polar_node(material):
    """The copy's `NG_ES_PolarUV` node, by its group."""
    return next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == POLAR_GROUP), None)


def add_polar_nodes(ctx, material, group, polar_inputs, zfade, where):
    """The `PolarUV` node (no frame) on `NG_ES_PolarUV` with the chain's values, `Base Alpha One` (1,
    in the Main Textures frame: UseBase off, the cloud's own alpha unused), `Transparent ZFade` +
    `Mix ZFade` after the group; four removed links and eleven new ones. The template's own
    `NG_ES_PolarUV` node (`WW_ES_Master` holds one, `UV Map UV0 -> UV` linked, as for `NG_ES_Ray`)
    is reused, found by its group; else one is added."""
    made, frame = added_nodes(material, ((ALPHA_ONE, "ShaderNodeValue", True),
                                         (TRANSPARENT, "ShaderNodeBsdfTransparent", False),
                                         (MIX, "ShaderNodeMixShader", False)))
    polar = polar_node(material)
    if polar is None:
        polar = material.node_tree.nodes.new("ShaderNodeGroup")
        polar.node_tree = group
    made[POLAR_NODE] = polar
    polar.name = polar.label = POLAR_NODE
    polar.parent = None
    polar.width = 240.0
    for item in group.interface.items_tree:     # interface defaults: the template's node may hold anything
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" \
                and hasattr(item, "default_value"):
            socket = next((s for s in polar.inputs if s.identifier == item.identifier), None)
            if socket is not None and not socket.is_linked:
                socket.default_value = item.default_value
    for socket_name, setting in polar_inputs.items():
        values.set_socket(polar.inputs[socket_name], setting)
    made[ALPHA_ONE].outputs[0].default_value = 1.0
    made[TRANSPARENT].inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    made[MIX].inputs["Fac"].default_value = zfade
    uv0, reference = _node(material, "UV Map UV0"), _node(material, "Image Base")
    out = _node(material, "Material Output")
    if uv0 is not None:
        polar.location = (uv0.location[0] + 190.0, uv0.location[1] + 270.0)
    if reference is not None and frame is not None:
        ax, ay = reference.location_absolute
        fx, fy = frame.location_absolute
        made[ALPHA_ONE].location = (ax + 40.0 - fx, ay + 190.0 - fy)
    if out is not None:
        mx, my = out.location
        out.location = (mx + 300.0, my)
        made[MIX].location = (mx, my)
        made[TRANSPARENT].location = (mx - 20.0, my + 180.0)
    relink(ctx, material, made, POLAR_REMOVE, POLAR_ADD, where)
    return made


def image_of(ctx, info, view, key, where):
    """The MI's texture `key` as a Blender image (colour space from the colour table), or None (reported)."""
    written = view.textures.get(key)
    if not written or json_read.is_ignored(written):
        row_engine.code(ctx, "warn", "decal_texture_missing", "%s: the MI chain has no %s texture, "
                        "so its node stays empty" % (where, key))
        return None
    path = info.json.resolved.get(key) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
    image = model_effects.image_for(ctx, None, written, path) if path is not None else None
    if image is None:
        row_engine.code(ctx, "warn", "decal_texture_missing", "%s: no file for %s (%s), so its "
                        "node stays empty" % (where, key, effect_sources.leaf(effect_sources.norm(written))))
        return None
    textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def permutation_notes(info, view, where):
    statics = {k: bool(v) for k, v in view.switches.items()}
    notes = []
    for base, emissive in SHARED_UV:
        a = view.scalars.get(base, view.colors.get(base))
        b = view.scalars.get(emissive, view.colors.get(emissive))
        if a is not None and b is not None and any(
                abs(x - y) > 1e-6 for x, y in zip(*(tuple(v) if hasattr(v, "__len__") else (v,)
                                                    for v in (a, b)))):
            notes.append(("warn", "decal_base_uv", "%s: %s %s differs from %s %s; one Base UV "
                          "feeds both images, so the Base texture uses the Emissive's"
                          % (where, base, a, emissive, b)))
    if statics != DECODED_STATICS or info.blend != DECODED_BLEND:
        notes.append(("warn", "decal_permutation", "%s: statics %s, %s -- only "
                      "MI_Decal_24009_MP's permutation (%s, %s) is rebuilt; built with the same recipe"
                      % (where, sorted(k for k, v in statics.items() if v), info.blend,
                         sorted(DECODED_STATICS), DECODED_BLEND)))
    return notes


def is_polar(view):
    """The chain sets the static `UsePolarUV` true."""
    return view.switches.get(POLAR_UV) is True


def loop_value(entry, decal):
    """A curved parameter's loop value: its curve through StartTime .. StartTime + LoopTime, held
    there (a constant, not keyed over the life). (value, None) or (None, why)."""
    start, loop = decal.get("start"), decal.get("loop")
    if not loop or start is None:
        return None, "no LoopTime, so no loop value"
    try:
        curve = segments((entry["value"].get("Curve") or {}).get(FLOAT_CURVE) or {})
    except CurveError as error:
        return None, str(error)
    a, b = value(curve, start), value(curve, start + loop)
    if abs(a - b) > 1e-6:
        return None, "the curve moves through the loop (%.4g at %.4g s, %.4g at %.4g s)" % (
            a, start, b, start + loop)
    return a, None


def polar_group(ctx, where):
    """The compendium's `NG_ES_PolarUV` (never built here), fake user set (Append drops it);
    a same-named group without the recipe's sockets is refused. None when not usable (reported)."""
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (POLAR_GROUP,)).get(POLAR_GROUP)
    if group is None:
        row_engine.code(ctx, "warn", "decal_group_missing", "%s: %s is not in the compendium, so it "
                        "is not placed" % (where, POLAR_GROUP))
        return None
    sockets = {(i.in_out, i.name) for i in group.interface.items_tree
               if getattr(i, "item_type", "") == "SOCKET"}
    wanted = {("INPUT", "UV")} | {("INPUT", s) for s, _p, _h in POLAR_PARAMS} | {
        ("OUTPUT", s) for s in POLAR_OUTPUTS}
    if group.bl_idname != "ShaderNodeTree" or not wanted <= sockets:
        row_engine.code(ctx, "warn", "decal_template", "%s: the file's %s differs from the recipe's "
                        "(missing %s), so it is not placed" % (where, group.name, sorted(
                            s for _k, s in wanted - sockets) or group.bl_idname))
        return None
    group.use_fake_user = True
    return group


def polar_plan(ctx, info, decal, view, where):
    """{"master": NG_ES_Master inputs written after the force, "node": the PolarUV
    node's inputs}, or None when the permutation is not the rebuilt one or `Base_Alpha_Multiply`
    has no loop value (reported, not placed)."""
    statics = {k: bool(v) for k, v in view.switches.items()}
    uv = view.colors.get(EMISSIVE_UV)
    off = []
    if statics != POLAR_STATICS:
        off.append("statics %s" % sorted(k for k, v in statics.items() if v))
    if info.blend != DECODED_BLEND:
        off.append(str(info.blend))
    if uv is not None and any(abs(float(a) - b) > 1e-6 for a, b in zip(tuple(uv), IDENTITY_UV)):
        off.append("%s %s" % (EMISSIVE_UV, tuple(uv)))
    if off:
        row_engine.code(ctx, "warn", "decal_permutation", "%s: %s with %s -- only MI_Decal_50003_MP's "
                        "(%s, %s, %s identity) is rebuilt, so it is not placed"
                        % (where, POLAR_UV, ", ".join(off), sorted(k for k, v in POLAR_STATICS.items()
                                                                   if v), DECODED_BLEND, EMISSIVE_UV))
        return None
    params = decal["params"]
    master, node = {}, {}
    entry = params.get(LOOP_PARAM)
    if entry is not None and entry["curve"]:
        found, why = loop_value(entry, decal)
        if found is None:
            row_engine.code(ctx, "warn", "decal_curve_not_placed", "%s: curve not placed: %s (%s), so "
                            "it is not placed" % (where, LOOP_PARAM, why))
            return None
        master[LOOP_PARAM] = found
        row_engine.code(ctx, "note", "decal_curve_not_placed", "%s: curve not placed: %s (constant "
                        "%.4g used, the loop value)" % (where, LOOP_PARAM, found))
    elif entry is not None and entry["constant"] is not None:
        master[LOOP_PARAM] = float(entry["constant"])
    elif view.scalars.get(LOOP_PARAM) is not None:
        master[LOOP_PARAM] = float(view.scalars[LOOP_PARAM])
    else:
        row_engine.code(ctx, "warn", "decal_value_missing", "%s: %s is not in the DataAsset or the MI "
                        "chain, so the row's force stands" % (where, LOOP_PARAM))
    tint = params.get(TINT)
    tint = (tint["constant"] if tint is not None and not tint["curve"] and tint["constant"] is not None
            else view.colors.get(TINT))
    intensity = view.scalars.get(INTENSITY)
    if tint is None or intensity is None:
        row_engine.code(ctx, "warn", "decal_value_missing", "%s: Base_ColorTint needs %s x %s; %s is "
                        "not in the chain, so the input keeps %s" % (
                            where, TINT, INTENSITY, TINT if tint is None else INTENSITY,
                            "the intensity's white" if tint is None else "the group's default"))
    else:
        master["Base_ColorTint"] = tuple(float(c) * float(intensity) for c in tuple(tint)[:3]) + (1.0,)
    for key, entry in sorted(params.items()):
        if entry["curve"] and key != LOOP_PARAM:
            row_engine.code(ctx, "warn", "decal_curve_not_placed", "%s: curve not placed: %s (the "
                            "socket keeps the MI's value)" % (where, key))
    for socket, param, how in POLAR_PARAMS:
        source = view.scalars.get(param) if how is None else view.colors.get(param)
        if source is None:
            row_engine.code(ctx, "note", "decal_value_missing", "%s: %s is not in the MI chain, so "
                            "the PolarUV input keeps %s's default" % (where, param, POLAR_GROUP))
        else:
            node[socket] = component(source, how)
    return {"master": master, "node": node}


def material(ctx, info, decal, where, polar=None):
    """The copy for this MI and this DataAsset's constants: (material, made?). `polar`
    (`polar_plan` and its `group`) builds the PolarUV recipe instead."""
    constants, dropped = constants_of(decal)
    keyed = dict(constants)
    if polar is not None:
        keyed.update(polar["master"])
        keyed.update({POLAR_NODE + "." + k: v for k, v in polar["node"].items()})
    key = json.dumps({k: (list(v) if isinstance(v, tuple) else v) for k, v in keyed.items()},
                     sort_keys=True)
    copies = [m for m in bpy.data.materials if m.get(effect_materials.MI_PROPERTY) == info.name
              and DECAL_PROPERTY in m]
    existing = next((m for m in copies if m[DECAL_PROPERTY] == key), None)
    for name in dropped:
        row_engine.code(ctx, "note", "decal_not_built", "%s: %s = %s not built (a G-buffer or Base "
                        "block value, no counterpart on a flat plane)"
                        % (where, name, decal["params"][name]["constant"]))
    if existing is not None:
        return existing, False
    template = ctx.placer.templates.get(info.template)
    if template is None:
        return None, False
    base = effect_materials.MATERIAL_PREFIX + info.name
    name = base if not any(naming.same(m.name, base) for m in copies) else \
        "%s__%s" % (base, short(decal["name"]))
    made = template.copy()
    made.name = name
    made.use_fake_user = False
    from ...core import multi
    if multi.APPENDED in made:
        del made[multi.APPENDED]
    made[effect_materials.MI_PROPERTY] = info.name
    made["ww_master"] = info.master
    made["ww_master_status"] = info.status
    made[DECAL_PROPERTY] = key
    node = effect_materials.group_node(made)
    if node is None:
        row_engine.code(ctx, "warn", "decal_template", "%s: the template has no NG_ES_Master node"
                        % name)
        return made, True
    view = effect_materials.merged(info.json)
    row_engine.reset_inputs(node, info.master)                   # every free input, but the keep
    found, missing = socket_values(view)
    if polar is not None:
        off = {s for s, p, _h in PARAMS if polar_unwritten(p)}
        found = {s: v for s, v in found.items() if s not in off}
        missing = [p for p in missing if not polar_unwritten(p)]
    found.update({s: row_engine.switch_value(info.master, view, s) for s in SWITCHES})
    found[ADDITIVE] = info.blend == effect_sources.BLEND_ADDITIVE
    found.update(constants)
    written = 0
    for socket_name, setting in found.items():
        socket = node.inputs.get(socket_name)
        if socket is None or socket.is_linked:
            row_engine.code(ctx, "warn", "decal_template", "%s: NG_ES_Master has no free input %s"
                            % (name, socket_name))
            continue
        values.set_socket(socket, setting)
        written += 1
    row_engine.force(ctx, node, info.master, "decal" if polar is None else POLAR_KIND, name)
    for socket_name, setting in (polar or {}).get("master", {}).items():   # over the row's force
        values.set_socket(node.inputs[socket_name], setting)
    for param in missing:
        if polar is None or param not in POLAR_FED:
            row_engine.code(ctx, "note", "decal_value_missing", "%s: %s is not in the MI chain, so "
                            "its input keeps the group's default" % (name, param))
    for kind, tag, message in (permutation_notes(info, view, name) if polar is None else ()):
        row_engine.code(ctx, kind, tag, message)
    reset_fade_node(made)
    zfade = fade()
    if polar is None:
        from . import simpleeffect_r
        simpleeffect_r.link_inputs(ctx, made, name)              # the ten particle links
        slots = IMAGES
        images = {key: image_of(ctx, info, view, key, name) for key, _node_name in slots}
        add_nodes(ctx, made, images.get("Base"), zfade, name)
    else:                                   # PolarUV: no particle data, no modifier
        slots = POLAR_IMAGES
        images = {key: image_of(ctx, info, view, key, name) for key, _node_name in slots}
        add_polar_nodes(ctx, made, polar["group"], polar["node"], zfade, name)
    for node_name in IMAGE_NODES:
        image_node = _node(made, node_name)
        if image_node is not None and image_node.name != ADDED_IMAGE:
            image_node.image = None
    for key, node_name in slots:
        image_node = made.node_tree.nodes.get(ADDED_IMAGE) if key == "Base" else _node(made, node_name)
        if image_node is None:
            continue
        image_node.image = images.get(key)
        for attribute, setting in IMAGE_SETTINGS.items():
            setattr(image_node, attribute, setting)
    for key in UNBOUND_TEXTURES:
        if view.textures.get(key) and not json_read.is_ignored(view.textures[key]) \
                and not textures.is_white_default(view.textures[key]):
            row_engine.code(ctx, "note", "decal_not_built", "%s: %s is not bound (no G-buffer)"
                            % (name, key))
    made.surface_render_method = "BLENDED"
    made.use_backface_culling = False
    made.use_transparency_overlap = True
    ctx.report.note("effect: %s (%s, %s) from %s: %d input(s) written; z-fade %.4f (DecalFade %s, "
                    "ZFadeScale %s, ZFadePower %s assumed from Lupa's decal in the game, plane at px %s)"
                    % (name, info.master, info.status, info.template, written, zfade,
                       ENGINE_FADE[0], ENGINE_FADE[1], ENGINE_FADE[2], PX))
    return made, True


# ---------------------------------------------------------------------- the plane

def parts(matrix):
    """A placer transform (built by LocRotScale) -> (location, rotation, scale)."""
    location, rotation, scale = matrix.decompose()
    return location, rotation, scale


def compose(parent, child):
    """UE `FTransform` parent x child: scales per component, the child's location scaled by the
    parent's scale, then rotated (UEFormat's mirrored space keeps the rule: the mirror commutes
    with a per-component scale)."""
    (pt, pr, ps), (ct, cr, cs) = parent, child
    return (pt + pr @ Vector(a * b for a, b in zip(ps, ct)), pr @ cr,
            Vector(a * b for a, b in zip(ps, cs)))


def box_of(step):
    """(the empty's matrix: the cue / notify x group location and rotation, the box in the
    empty's frame: (location, rotation, scale))."""
    decal = step["decal"]
    parent = compose(parts(step["frames"][0]), parts(step["frames"][1]))
    own = parts(ue_space.euler_local(decal.get("location"), decal.get("rotation"), decal.get("scale")))
    location, rotation, scale = compose((Vector(), Quaternion(), parent[2]), own)
    return Matrix.LocRotScale(parent[0], parent[1], None), (location, rotation, scale)


def corners(box):
    """The plane's four corners in the empty's frame, with their decal-space points."""
    location, rotation, scale = box
    points = []
    for p in CORNERS:
        local = Vector((p[0] * scale[0], -p[1] * scale[1], p[2] * scale[2]))   # 100 cm x 0.01
        points.append((location + rotation @ local, p))
    return points


def plane_mesh(name, points, world):
    """One quad from the corners, its normal up in the world, `UV0` = (u, 1 - v) with
    u = 0.5 P.z + 0.5, v = 0.5 P.y + 0.5. Returns (mesh, centre)."""
    a, b, c = (world @ points[i][0] for i in range(3))
    if (b - a).cross(c - a).z < 0.0:
        points = points[::-1]
    centre = sum((p for p, _d in points), Vector()) / len(points)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(p - centre) for p, _d in points], [], [(0, 1, 2, 3)])
    layer = mesh.uv_layers.new(name=UV_LAYER)
    for loop in mesh.loops:
        _p, d = points[loop.vertex_index]
        layer.data[loop.index].uv = (0.5 * d[2] + 0.5, 1.0 - (0.5 * d[1] + 0.5))
    layer.active_render = True
    mesh.uv_layers.active = layer
    mesh.update()
    return mesh, centre


def _alive(obj):
    try:
        return obj.name in bpy.data.objects
    except ReferenceError:      # removed by a re-run's clear
        return False


def empty_for(ctx, step, carrier, bone, frame, target, stem, suffix, matrix):
    """One empty per group: made by the group's first decal, shared by the others."""
    cache = getattr(ctx, "decal_empties", None)
    if cache is None:
        cache = ctx.decal_empties = {}
    key = (target.name, stem, step.get("group_key"))
    found = cache.get(key)
    if found is not None and all(_alive(o) for o in found):
        return found, False
    name = "%s%s%s" % (stem, EMPTY_SUFFIX, suffix)
    holder = placer.empty(ctx, name, target)
    holder.empty_display_type = "ARROWS"
    holder.empty_display_size = 0.5
    attached = holder
    if step.get("location_only") and bone is not None:
        attached = placer.location_only(ctx, holder, carrier, bone, matrix,
                                        name + placer.PIVOT_SUFFIX, target)
    else:
        placer.place_on(holder, carrier, bone, frame, matrix, update=False)     # updated by the caller
    cache[key] = (holder, attached)
    return (holder, attached), True


def age_setting(ctx, step):
    """(UseSceneTimeAge, Spawn Time s, Age s, how)."""
    spawn = step.get("spawn_frame")
    if spawn is not None:
        scene = ctx.scene
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        return True, float(spawn) / fps, None, "scene time from frame %.2f (%.4f s)" % (
            spawn, float(spawn) / fps)
    age = float(getattr(ctx, "decal_age", DEFAULT_AGE))
    return False, 0.0, age, "static age %.4f s (the panel's Decal age)" % age


def set_named(modifier, name, setting):
    identifiers = {i.name: i.identifier for i in modifier.node_group.interface.items_tree
                   if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    return name in identifiers and modifiers.set_input(modifier, identifiers[name], setting)


def build(ctx, step, carrier, bone, frame, target, stem, suffix):
    """One decal step: (attached, [plane], made) or None (reported)."""
    decal = step["decal"]
    where = "decal %s (%s)" % (decal["name"], effect_sources.leaf(step.get("group_package") or "") or "no group")
    for note in decal["notes"]:
        row_engine.code(ctx, "note", "decal_transform", note)
    info = ctx.placer.materials.get(decal["mi"]) if decal["mi"] else None
    if effect_sources.skipped(info):
        row_engine.code(ctx, "note", "decal_skipped", "%s: %s, not placed" % (where, effect_sources.skipped(info)))
        return None
    if info is None or not effect_sources.filled(info.status):
        row_engine.code(ctx, "warn", "decal_unmapped", "%s: MI %s, master %s (%s), so it is not "
                        "placed" % (where, effect_sources.leaf(decal["mi"] or "") or "none",
                                    getattr(info, "master", None),
                                    getattr(info, "status", None) or "no MI"))
        return None
    view = effect_materials.merged(info.json)
    polar = None
    if is_polar(view):
        polar = polar_plan(ctx, info, decal, view, where)
        group = polar_group(ctx, where) if polar is not None else None
        if group is None:
            return None
        polar["group"] = group
    copy, _made = material(ctx, info, decal, where, polar)
    if copy is None:
        row_engine.code(ctx, "warn", "decal_unmapped", "%s: no %s template, so it is not placed"
                        % (where, info.template))
        return None
    if polar is None:
        curves, notes = curve_set(decal, view, where)
        for kind, tag, message in notes:
            row_engine.code(ctx, kind, tag, message)
        group, how = group_for(ctx, decal, curves, where)
    else:                                   # PolarUV: constant values, no geometry stage
        group, how = None, "PolarUV: no modifier"

    matrix, box = box_of(step)
    (holder, attached), new = empty_for(ctx, step, carrier, bone, frame, target, stem, suffix,
                                        matrix)
    bpy.context.view_layer.update()
    name = "%s_%s%s" % (stem, decal["name"], suffix)
    mesh, centre = plane_mesh(name, corners(box), holder.matrix_world)
    mesh.materials.append(copy)
    plane = bpy.data.objects.new(name, mesh)
    plane[placer.PLACED] = True
    plane[DECAL_PROPERTY] = decal["package"]
    target.objects.link(plane)
    plane.parent = holder
    plane.matrix_parent_inverse = Matrix.Identity(4)
    plane.location = centre
    plane.visible_shadow = False
    use_scene, spawn, age, age_how = age_setting(ctx, step)
    if group is not None:
        modifier = plane.modifiers.new(short(decal["name"]), "NODES")
        modifier.node_group = group
        set_named(modifier, USE_SCENE_TIME, use_scene)
        set_named(modifier, SPAWN, spawn)
        if age is not None:
            set_named(modifier, AGE, age)
        set_named(modifier, LIFE, float(decal["life"]) if decal["life"] is not None else NO_END)
        if decal["life"] is None:
            row_engine.code(ctx, "note", "decal_life", "%s: the decal loops or has no StartTime, so it has no end"
                            % where)
    size = [(mesh.vertices[1].co - mesh.vertices[0].co).length,
            (mesh.vertices[3].co - mesh.vertices[0].co).length]
    curved = [p for p in RUNTIME if (decal["params"].get(p) or {}).get("curve")]
    row_engine.code(ctx, "note", "decal", "%s: MI %s (%s), plane %.2f x %.2f m, %s; curves %s on %s "
                    "(%s); Life %s s; age: %s"
                    % (where, info.name, info.master, size[0], size[1],
                       "at the box centre (px %s): move the empty %s" % (PX, holder.name),
                       " / ".join(curved) or "none", group.name if group else "no group", how,
                       decal["life"], age_how))
    row_engine.code(ctx, "note", "decal_flat", "%s: a flat plane, floats on uneven ground; the "
                    "floor's darkening is approximated by alpha over black" % where)
    if polar is not None:
        row_engine.code(ctx, "note", "decal_polar", "%s: PolarUV: the drift reads raw Scene "
                        "Time, not the decal's life (always visible); atan2Fast drawn as Arctan2 (<= "
                        "0.22 texel); a faint 1-px seam at theta = +-pi with Linear sampling; a flat "
                        "plane is hidden under raised receivers (stones, slabs)" % where)
    made = [plane] + ([holder] if new else []) + ([attached] if new and attached is not holder else [])
    return attached, [plane], made
