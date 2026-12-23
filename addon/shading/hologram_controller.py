"""The hologram's values: which material controller a model's hologram uses, and what it says.

**Which controller.** A hologram controller is a material controller with a custom float `USE Hologram` whose Loop
value is at least 0.5. A character's are found by the State list's own rules (`controller_index.for_model`); a
monster's the same way, in `MaterialController/DA_Lord/<its model folder>` (Hypatia's `ML1HypatiaMd00501` holds the only one). A
model with none takes Luosela's TouYing controller, reported. A model with several (Lucy: Quanxi, Quanxi1, Quanxi2)
offers each; the first by file name is the default.

**What it says**, at the Loop phase, mapped onto the hologram nodes' sockets by name: the base and emission colours,
the rim (its channel through `controller_states.CHANNELS`), the dither, the outline colour times its intensity, the
custom floats and colours each to the group that has a socket of that name (a name no socket has is reported), the
mask texture's file, tiling and offset. The burst jitter strength is the maximum of the jitter's Start curve.
"""

import functools
import json
import re
from pathlib import Path

MATERIAL_CONTROLLER = "Client/Content/Aki/Effect/MaterialController"
FALLBACK = MATERIAL_CONTROLLER + "/DA_Character/Luosela/DA_Fx_Luosela_S1A03_TouYing.json"
USE = "USE Hologram"
CONTAINER = "KuroMaterialContainerDataCache"
BOTH_SLOTS = {"SlotSpecifiedType": "EKuroCharSlotSpecifiedType::BodyAndOutline"}
SCREEN_UV = ("ScreenUV", "NewEnumerator4")
CURVE_SAMPLES = 100001

# The sockets each target node has, so a custom value goes to the node that can take it.
SOCKETS = {
    "GN_HologramJitter": {"E_Hologram_JitterStrength", "E_MotionRange", "E_Hologram_WPOVector", "Burst JitterStrength",
                          "Trigger Time", "Burst Duration", "UV0 Attr"},
    "Holo Apply": {"E_Hologram_Color", "E_Hologram_HightColor", "E_Hologram_Width", "E_Emission_Color",
                   "E_Emission_Intensity", "Actor Height Offset", "E_Rim_UseRim", "E_Rim_RimColor", "E_Rim_Channel",
                   "E_Rim_Channel_A", "E_Rim_UseTex", "E_Rim_RimRange", "E_Rim_Intensity", "E_Dither_UseDither",
                   "E_Dither_DitherValue", "E_Dither_DitherValue_MainPass", "Dither Pixel Scale",
                   "UseFlatCharacterClip", "FlattenPlaneSpin", "FlattenPlaneY", "FlattenClipSide", "UnitScale"},
    "Holo RT3": {"E_Base_Color", "E_Base_Intensity", "E_Hologram_RampColor"},
    "Holo Clip": {"E_Dither_UseDither", "E_Dither_DitherValue", "E_Dither_DitherValue_MainPass", "Dither Pixel Scale",
                  "UseFlatCharacterClip", "FlattenPlaneSpin", "FlattenPlaneY", "FlattenClipSide", "UnitScale"},
}


# ---------------------------------------------------------------------- reading a controller

def properties(path):
    """The controller's `Properties`, or None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    found = next((e for e in data if isinstance(e, dict) and e.get("Type") == CONTAINER
                  and isinstance(e.get("Properties"), dict)), None)
    return found["Properties"] if found else None


def customs(props):
    """{name: (kind, holder)} of the controller's custom floats and colours."""
    found = {}
    params = (props or {}).get("CustomParam") or {}
    for kind in ("CustomFloatParameters", "CustomColorParameters"):
        for entry in params.get(kind) or []:
            if isinstance(entry, dict) and entry.get("Name"):
                found[entry["Name"]] = (kind, entry.get("Group") or {})
    return found


def is_hologram(path):
    from ..states import controller_states
    found = customs(properties(path)).get(USE)
    if not found or found[0] != "CustomFloatParameters":
        return False
    value = controller_states.loop_value(found[1])
    return isinstance(value, float) and value >= 0.5


@functools.lru_cache(maxsize=64)
def _found(export_root, model_path):
    from ..core import kinds
    from ..states import controller_index
    kind = kinds.kind_of(model_path)
    if kind in (kinds.ROLE, kinds.MONSTER):
        candidates = controller_index.for_model(export_root, model_path)
    else:
        candidates = []
    return tuple(sorted((str(p) for p in candidates if is_hologram(p)), key=lambda p: Path(p).name.lower()))


def controllers(export_root, model_path):
    """The model's hologram controllers, sorted by file name (the first is the default); [] when none."""
    if not export_root or not model_path:
        return []
    return list(_found(str(export_root), str(model_path)))


def fallback(export_root):
    return str(Path(export_root) / FALLBACK)


def label(path):
    """`Quanxi1` from `DA_Fx_Luyc_R1s_Quanxi1.json`: the part after the last underscore."""
    return Path(path).stem.rsplit("_", 1)[-1]


# ---------------------------------------------------------------------- values

def curve_keys(holder, phase):
    curve = (holder or {}).get(phase) or {}
    return ((curve.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or []


def curve_peak(keys):
    """The highest value of an Unreal curve (cubic Hermite, linear and constant keys), sampled."""
    if not keys:
        return None
    points = [(k["Time"], k["Value"], k.get("InterpMode", "RCIM_Linear"), k.get("ArriveTangent", 0.0),
               k.get("LeaveTangent", 0.0)) for k in keys]
    best = max(p[1] for p in points)
    steps = CURVE_SAMPLES // max(1, len(points) - 1)
    for (t0, v0, mode, _a0, leave), (t1, v1, _m1, arrive, _l1) in zip(points[:-1], points[1:]):
        span = t1 - t0
        if span <= 0 or mode == "RCIM_Constant":
            continue
        for i in range(steps + 1):
            u = i / float(steps)
            if mode == "RCIM_Linear":
                value = v0 + (v1 - v0) * u
            else:
                value = ((2 * u ** 3 - 3 * u ** 2 + 1) * v0 + (u ** 3 - 2 * u ** 2 + u) * leave * span
                         + (-2 * u ** 3 + 3 * u ** 2) * v1 + (u ** 3 - u ** 2) * arrive * span)
            best = max(best, value)
    return best


def load(path, export_root):
    """{'values': {target: {socket: value}}, 'image', 'scale', 'offset', 'filter', 'notes', 'unmatched', 'path'}.
    Targets: Holo RT3, Holo Apply, Holo Clip, NG_Outline, GN_HologramJitter."""
    from ..states import controller_states
    found = {"values": {"Holo RT3": {}, "Holo Apply": {}, "Holo Clip": {}, "NG_Outline": {}, "GN_HologramJitter": {}},
             "image": None, "scale": None, "offset": None, "filter": None, "notes": [], "unmatched": [],
             "path": str(path)}
    props = properties(path)
    if props is None:
        found["notes"].append("controller %s could not be read" % Path(path).name)
        return found
    values = found["values"]

    def color(holder, name):
        loop = (holder or {}).get("LoopCurve") or {}
        if curve_keys(holder, "LoopCurve") and loop.get("bUseCurve"):
            found["notes"].append("%s: the Loop colour has curve keys; its constant is used" % name)
        constant = loop.get("Constant")
        return tuple(float(constant.get(c, 0.0)) for c in "RGBA") if isinstance(constant, dict) else None

    def number(holder):
        value = controller_states.loop_value(holder)
        return value if isinstance(value, float) else None

    params = props.get("ColorParam") or {}
    if props.get("bUseColor", True) and params:
        for key, target, socket in (("BaseColor", "Holo RT3", "E_Base_Color"),
                                    ("EmissionColor", "Holo Apply", "E_Emission_Color")):
            value = color(params.get(key), key)
            if value:
                values[target][socket] = value[:3]
        for key, target, socket in (("BaseIntensity", "Holo RT3", "E_Base_Intensity"),
                                    ("EmissionIntensity", "Holo Apply", "E_Emission_Intensity")):
            if number(params.get(key)) is not None:
                values[target][socket] = number(params.get(key))
    rim_params = props.get("RimParam") or {}
    if rim_params:
        rim = {}
        value = color(rim_params.get("RimColor"), "RimColor")
        if value:
            rim["E_Rim_RimColor"] = value[:3]
        for key, socket in (("RimIntensity", "E_Rim_Intensity"), ("RimRange", "E_Rim_RimRange")):
            if number(rim_params.get(key)) is not None:
                rim[socket] = number(rim_params.get(key))
        if "bRimUseTex" in rim_params:
            rim["E_Rim_UseTex"] = 1.0 if rim_params["bRimUseTex"] else 0.0
        channel = str(rim_params.get("RimChannel", "")).rsplit("::", 1)[-1]
        if channel in controller_states.CHANNELS:
            rim["E_Rim_Channel"], rim["E_Rim_Channel_A"] = controller_states.CHANNELS[channel]
        values["Holo Apply"].update(rim)
        values["NG_Outline"].update(rim)
    if "bUseRim" in props:
        values["Holo Apply"]["E_Rim_UseRim"] = bool(props["bUseRim"])
        values["NG_Outline"]["E_Rim_UseRim"] = 1.0 if props["bUseRim"] else 0.0
    dither = props.get("DitherParam") or {}
    if dither and number(dither.get("DitherValue")) is not None:
        values["Holo Apply"]["E_Dither_DitherValue"] = values["Holo Clip"]["E_Dither_DitherValue"] = \
            number(dither.get("DitherValue"))
    if "bUseDither" in props:
        values["Holo Apply"]["E_Dither_UseDither"] = values["Holo Clip"]["E_Dither_UseDither"] = \
            bool(props["bUseDither"])
    outline = props.get("OutlineParam") or {}
    if outline:
        value = color(outline.get("OutlineColor"), "OutlineColor")
        strength = number(outline.get("OutlineIntensity"))
        if value and strength is not None:
            values["NG_Outline"]["E_Outline_EmissionColor"] = tuple(c * strength for c in value[:3])
    sample = props.get("TextureSampleParam") or {}
    if sample:
        texture = (sample.get("MaskTexture") or {}).get("ObjectPath")
        if texture:
            found["image"] = str(Path(export_root).joinpath(*re.sub(r"\.\d+$", "", texture).split("/"))) + ".png"
        tiling = color(sample.get("TextureScaleAndOffset"), "TextureScaleAndOffset")
        if tiling:
            found["scale"], found["offset"] = (tiling[0], tiling[1], 1.0), (tiling[2], tiling[3], 0.0)
        uv = sample.get("UvSelection") or sample.get("UVSelection")
        if uv and not str(uv).endswith(SCREEN_UV):
            found["notes"].append("UV selection %s is not the screen UV; the window UV is kept"
                                  % str(uv).rsplit("::", 1)[-1])
    found["filter"] = props.get("Filter")
    for name, (kind, holder) in customs(props).items():
        if name == USE:
            continue
        value = color(holder, name) if kind == "CustomColorParameters" else number(holder)
        if value is None:
            continue
        if kind == "CustomColorParameters":
            value = value[:3]
        if name == "E_Hologram_JitterStrength":
            values["GN_HologramJitter"][name] = value
            start = (holder.get("StartCurve") or {})
            peak = curve_peak(curve_keys(holder, "StartCurve"))
            if peak is not None and start.get("bUseCurve"):
                values["GN_HologramJitter"]["Burst JitterStrength"] = peak
            continue
        targets = [t for t in ("GN_HologramJitter", "Holo Apply", "Holo RT3", "Holo Clip") if name in SOCKETS[t]]
        for target in targets:
            values[target][name] = value
        if not targets:
            found["unmatched"].append(name)
    return found


def slot_filter(path):
    """The controller's properties with a missing Filter read as body and outline: a controller without one acts on
    every slot, and the hologram's outline is part of the mode (the slot rule alone would leave the outlines out)."""
    props = properties(path)
    if props is not None and not props.get("Filter"):
        props = dict(props, Filter=dict(BOTH_SLOTS))
    return props
