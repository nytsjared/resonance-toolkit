"""The game's dissolve controllers as `NG_FireDissolve` values.

A material controller (`KuroMaterialContainerDataCache`, `DA_Fx_*` under `Effect/MaterialController`) with
`bUseDissolve` drives the character masters' E_ dissolve. Two kinds run through `NG_FireDissolve`:

* **FIRE** -- custom float `E_FlowEffectEdgeSwitch` = 1: the UV3 mode (ChangLi, Jingran, Lili, Calbrena).
* **TEXTURE** -- no switch: a plain texture burn. It is the same group with the UV3 mode's terms folded away:
  noise scale 1, alpha reverse 0, channel A 0 and the dark colour equal to the glow colour (exact against the
  reference oracle, `Effects/Fire/DATA_FireDissolve.md` 4).

Not built (reported): a screen-UV sample (`UvSelection` ScreenUV), a texture burn on the alpha channel (the group's
alpha term is the UV3 gradient), and the WPO / portal / dither custom parameters.

Field -> socket (evidence in `DATA_FireDissolve.md` 2): Progress `DissolveProgress`; Smooth custom `E_Dissolve_Smooth`
else `DissolveSmooth`; noise scale custom `E_FlowEffectEdge_Strength` x 0.1; reverse `E_FlowEffectEdgerRevert`;
channel custom `E_Dissolve_Channel` else `DissolveChannel`; glow custom `E_Dissolve_Emission` else `DissolveColor`;
dark custom `E_Dissolve_EmissionDark` else (0, 0, 0); multiplier custom `E_Dissolve_Multi` else 100; tiling
`TextureScaleAndOffset`; speed `TextureSpeed`; image `MaskTexture`; noise UV map from `UvSelection` (game 1-based:
`UV4` -> Blender `UV3`, absent -> `UV0`); region mask on when the selection is not `UV4` (probable: it matches the game in three cases).

No bpy here: the tests and the panel read it alike.
"""

import functools
import json
from pathlib import Path

FIRE, TEXTURE = "FIRE", "TEXTURE"
TYPES = ((FIRE, "Fire", "Flowing fire edge along UV3 (ChangLi, Jingran, Lili, Calbrena)"),
         (TEXTURE, "Texture Burn", "A mask texture burns the part away with a glowing edge"))
# Shown greyed in the panel: not built yet.
NOT_BUILT = ("Screen UV", "Dither", "Portal / WPO")

CONTAINER = "KuroMaterialContainerDataCache"
CONTROLLERS = "Client/Content/Aki/Effect/MaterialController"
SWITCH = "E_FlowEffectEdgeSwitch"
STRENGTH = "E_FlowEffectEdge_Strength"
REVERT = "E_FlowEffectEdgerRevert"
NOISE_FACTOR = 0.1                      # E_FlowEffectEdge_Strength -> UV3DissolveNoiseScale (probable)
DEFAULT_MULTI = 100.0                   # E_Dissolve_Multi when the controller sets none (Kamola 1837: 100)
PHASES = ("LoopCurve", "StartCurve", "EndCurve")
CHANNELS = {"R": (1.0, 0.0, 0.0, 0.0), "G": (0.0, 1.0, 0.0, 0.0), "B": (0.0, 0.0, 1.0, 0.0),
            "A": (0.0, 0.0, 0.0, 1.0)}
# Custom parameters of kinds the group does not build.
UNBUILT_CUSTOM = ("E_UV3Dissolve_", "UsePortalDissolve", "UseDitherDissolve", "UseShadowLordMaterialDynamic")
# Custom parameters that are this module's own fields, not group inputs of the same name.
OWN_CUSTOM = (SWITCH, STRENGTH, REVERT, "E_Dissolve_Channel", "E_Dissolve_Emission", "E_Dissolve_EmissionDark",
              "E_Dissolve_Multi", "E_Dissolve_Smooth")


# ---------------------------------------------------------------------- reading

def phase_value(holder, phase=None):
    """A controller value at one phase (default Loop, then Start, then End when Loop has none): the curve's first
    key when curved, else the constant. RGBA dicts come back as 4-tuples. The export leaves out a constant of 0: a
    phase that is there with no constant and no curve in use reads 0."""
    for name in ((phase,) if phase else PHASES):
        curve = (holder or {}).get(name) or {}
        keys = ((curve.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or []
        value = keys[0]["Value"] if curve.get("bUseCurve") and keys else curve.get("Constant")
        if isinstance(value, dict):
            return tuple(float(value.get(c, 0.0)) for c in "RGBA")
        if isinstance(value, (int, float)):
            return float(value)
        if value is None and isinstance((holder or {}).get(name), dict):
            return 0.0
    return None


def custom(properties):
    """{name: Loop value} of the controller's custom float and colour parameters."""
    found = {}
    if not properties.get("bUseCustom", True):
        return found
    for block in (properties.get("CustomParam") or {}).values():
        for item in block if isinstance(block, list) else []:
            value = phase_value(item.get("Group"))
            if value is not None and item.get("Name"):
                found[item["Name"]] = value
    return found


def uv_selection(properties):
    sample = properties.get("TextureSampleParam") or {}
    return str(sample.get("UvSelection") or "UV1").rsplit("::", 1)[-1]


def blender_uv(selection):
    """Game `UVn` (1-based) -> the import's UV map name, `UV<n-1>`; None for ScreenUV."""
    if selection.startswith("UV") and selection[2:].isdigit():
        return "UV%d" % (int(selection[2:]) - 1)
    return None


def channel_of(properties, values=None):
    values = custom(properties) if values is None else values
    if "E_Dissolve_Channel" in values:
        return tuple(values["E_Dissolve_Channel"])
    name = str((properties.get("DissolveParam") or {}).get("DissolveChannel") or "R").rsplit("::", 1)[-1]
    return CHANNELS.get(name)


def kind(properties):
    """(FIRE / TEXTURE / None, reason when None) of one controller's Properties."""
    if not properties.get("bUseDissolve"):
        return None, "no dissolve"
    values = custom(properties)
    unbuilt = [n for n in values if n.startswith(UNBUILT_CUSTOM)]
    if unbuilt:
        return None, "custom %s not built" % ", ".join(sorted(unbuilt))
    if values.get(SWITCH, 0.0) > 0.5:
        return FIRE, ""
    if blender_uv(uv_selection(properties)) is None:
        return None, "screen-UV dissolve not built"
    channel = channel_of(properties, values)
    if channel is None:
        return None, "unknown dissolve channel"
    if channel[3] > 0.0 and not any(channel[:3]):
        return None, "texture burn on the alpha channel not built"
    return TEXTURE, ""


def glows(properties):
    """A controller that shows something: a channel to read and a glow multiplier above 0 (the hide-only ends,
    `Cloth_Diss2`, set both to 0)."""
    values = custom(properties)
    channel = channel_of(properties, values)
    return bool(channel and any(channel)) and values.get("E_Dissolve_Multi", DEFAULT_MULTI) > 0.0


def sockets(properties):
    """{group input: value} plus `noise_uv` and `image` (export-relative path, or None) for one controller; None
    when the kind is not built."""
    which, _why = kind(properties)
    if which is None:
        return None
    values = custom(properties)
    dissolve = properties.get("DissolveParam") or {}
    sample = properties.get("TextureSampleParam") or {}
    channel = channel_of(properties, values)
    glow = values.get("E_Dissolve_Emission") or phase_value(dissolve.get("DissolveColor")) or (1.0, 1.0, 1.0)
    out = {
        "E_Dissolve_Progress": phase_value(dissolve.get("DissolveProgress")),
        "E_Dissolve_Smooth": values.get("E_Dissolve_Smooth", phase_value(dissolve.get("DissolveSmooth"))),
        "E_Dissolve_Channel RGB": tuple(channel[:3]),
        "E_Dissolve_Channel A": float(channel[3]),
        "E_Dissolve_Emission": tuple(glow[:3]),
        "E_Dissolve_Multi": float(values.get("E_Dissolve_Multi", DEFAULT_MULTI)),
        "DissolveDarkPower": 1.0,
    }
    selection = uv_selection(properties)
    if which == FIRE:
        out["UV3DissolveNoiseScale"] = float(values.get(STRENGTH, 1.0)) * NOISE_FACTOR
        out["UV3DissolveAlphaReverse"] = float(values.get(REVERT, 0.0))
        out["E_Dissolve_EmissionDark"] = tuple((values.get("E_Dissolve_EmissionDark") or (0.0, 0.0, 0.0))[:3])
        out["UseRegionMask"] = selection != "UV4"
    else:
        out["UV3DissolveNoiseScale"] = 1.0
        out["UV3DissolveAlphaReverse"] = 0.0
        out["E_Dissolve_Channel A"] = 0.0
        out["E_Dissolve_EmissionDark"] = out["E_Dissolve_Emission"]
        out["UseRegionMask"] = False
    scale = phase_value(sample.get("TextureScaleAndOffset")) if properties.get("bUseTextureSample", True) else None
    scale = scale or (1.0, 1.0, 0.0, 0.0)
    out["E_Tex_ScaleAndOffset XY"] = (scale[0], scale[1], 0.0)
    out["E_Tex_ScaleAndOffset ZW"] = (scale[2], scale[3], 0.0)
    speed = phase_value(sample.get("TextureSpeed")) or (0.0, 0.0, 0.0, 0.0)
    out["E_Tex_Speed"] = (speed[0], speed[1], 0.0)
    out = {k: v for k, v in out.items() if v is not None}
    path = (sample.get("MaskTexture") or {}).get("ObjectPath")
    out["image"] = (path.rsplit(".", 1)[0] + ".png") if path else None
    out["noise_uv"] = blender_uv(selection)
    out["kind"] = which
    return out


def group_values(found):
    """Only the group's inputs of a `sockets` result."""
    return {k: v for k, v in found.items() if k not in ("image", "noise_uv", "kind")}


# ---------------------------------------------------------------------- picking

def default_of(entries):
    """The controller whose values a part rests at: glowing ones first, highest Loop progress, ties to the value
    set most of them share, then by name. `entries` = [(name, sockets)]."""
    if not entries:
        return None
    glowing = [e for e in entries if e[1]["E_Dissolve_Multi"] > 0 and any(e[1]["E_Dissolve_Channel RGB"])
               or e[1]["E_Dissolve_Channel A"] > 0] or list(entries)

    def key(entry):
        return json.dumps({k: (round(v, 5) if isinstance(v, float) else v) for k, v in entry[1].items()
                           if k != "E_Dissolve_Progress"}, sort_keys=True, default=str)
    shared = {}
    for entry in glowing:
        shared[key(entry)] = shared.get(key(entry), 0) + 1
    return sorted(glowing, key=lambda e: (-(e[1].get("E_Dissolve_Progress") or 0.0), -shared[key(e)], e[0]))[0]


# ---------------------------------------------------------------------- the library (panel Look list)

def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return next((o for o in data if isinstance(o, dict) and o.get("Type") == CONTAINER), None) \
        if isinstance(data, list) else None


@functools.lru_cache(maxsize=4)
def library(export_root):
    """{kind: [(look id, label, controller path, sockets)]} -- every dissolve controller of the export that this
    group can show, one entry per distinct value set (the first name in sorted order labels it)."""
    root = Path(export_root) / CONTROLLERS if export_root else None
    found = {FIRE: [], TEXTURE: []}
    if root is None or not root.is_dir():
        return found
    seen = set()
    for path in sorted(root.rglob("DA_Fx_*.json")):
        entry = load(path)
        if entry is None:
            continue
        properties = entry.get("Properties") or {}
        values = sockets(properties)
        if values is None or not glows(properties):
            continue
        signature = json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in values.items()
                                if k != "E_Dissolve_Progress"}, sort_keys=True, default=str)
        if signature in seen:
            continue
        seen.add(signature)
        character = path.parent.name if path.parent != root else ""
        label = "%s %s" % (character, path.stem.replace("DA_Fx_", "")) if character else path.stem
        found[values["kind"]].append((path.stem, label.strip(), str(path), values))
    return found
