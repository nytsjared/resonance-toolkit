"""The game's chain physics settings: the KawaiiPhysics groups in a model's animation blueprint.

The hair, skirt, Piao, ribbons and chest of a playable character are moved in game by KawaiiPhysics nodes
(`AnimGraphNode_KawaiiPhysicsGroup`) in `<model folder>/ABP_<model>_PC.json`, one node per group of chains. Each node
(or, in an older blueprint, `AnimGraphNode_KawaiiPhysics`, with one root bone) names its root bones and carries the settings the simulation reads: damping, world damping, stiffness, collision
radius and limit angle (each optionally scaled along the chain by a `CurveFloat` asset), the dummy tip length and
the bone's forward axis, gravity, the collision spheres and capsules hung on body bones, and the node's weight
(`Alpha`, or a curve of the clip). Units are the game's: cm and degrees.

This module only reads; `physics_source` finds the blueprint of a model that is not a playable character,
`kawaii_sim` simulates and `physics_bake` puts the result on the armature.
"""

from pathlib import Path

from ..core import kinds

NODE = "AnimGraphNode_KawaiiPhysics"
BLUEPRINT = "ABP_%s_PC.json"
CURVE_FIELDS = (("damping", "DampingCurve"), ("world_location", "WorldDampingLocationCurve"),
                ("world_rotation", "WorldDampingRotationCurve"), ("stiffness", "StiffnessCurve"),
                ("radius", "RadiusCurve"), ("limit_angle", "LimitAngleCurve"))
SETTING_FIELDS = (("damping", "Damping"), ("world_location", "WorldDampingLocation"),
                  ("world_rotation", "WorldDampingRotation"), ("stiffness", "Stiffness"),
                  ("radius", "Radius"), ("limit_angle", "LimitAngle"))
# The KawaiiPhysics plugin's own values, for a field the export leaves out because it equals them.
SETTING_DEFAULTS = {"Damping": 0.1, "WorldDampingLocation": 0.8, "WorldDampingRotation": 0.8, "Stiffness": 0.05,
                    "Radius": 3.0, "LimitAngle": 0.0}
CURVE_ALPHA = "EAnimAlphaInputType::Curve"
SPHERICAL = "EPhyCollisionShape::Spherical"
OUTER = "ESphericalLimitType::Outer"


def blueprint_path(model_path):
    """`<model folder>/ABP_<model>_PC.json` beside the model's `Model` folder. Its name does not always follow the
    model's (`R2T1XinMd10011`'s is `ABP_R2T1XinyuehuMd10011_PC`), so without that name the folder's one gameplay
    blueprint is taken: an `ABP_R2T1..._PC`, not the role screen's (`ABP_Team_`) or a cutscene's
    (`ABP_Performance_`)."""
    model = Path(model_path)
    folder = model.parent.parent
    named = folder / (BLUEPRINT % model.stem)
    if named.is_file() or not folder.is_dir():
        return named
    found = sorted(folder.glob(BLUEPRINT % "R2T1*"))
    return found[0] if len(found) == 1 else named


def nodes(data):
    """Every KawaiiPhysics node's properties in a blueprint's JSON, in file order."""
    found = []

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.startswith(NODE) and isinstance(item, dict) and ("RootBones" in item or "RootBone" in item):
                    found.append((key, item))
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(data)
    return found


def xyz(value, default=(0.0, 0.0, 0.0)):
    if not isinstance(value, dict):
        return tuple(default)
    return tuple(float(value.get(k, d)) for k, d in zip(("X", "Y", "Z"), default))


def rotator(value):
    if not isinstance(value, dict):
        return (0.0, 0.0, 0.0)
    return tuple(float(value.get(k, 0.0)) for k in ("Pitch", "Yaw", "Roll"))


def bone_name(value):
    return (value or {}).get("BoneName") or ""


# ---------------------------------------------------------------------- curves

def root_bones(node):
    """The bones a node's chains start at. An older node has a single `RootBone`; an unset one is `None`."""
    listed = list(node.get("RootBones") or []) + [node.get("RootBone")]
    return [name for name in map(bone_name, listed) if name and name != "None"]


def read_curve(export_root, reference):
    """A `CurveFloat` asset's keys [(time, value, interp, arrive, leave)], or (None, its file) when missing."""
    path = (reference or {}).get("ObjectPath")
    if not path:
        return None, None
    file = Path(export_root) / (path.rsplit(".", 1)[0] + ".json")
    data = kinds.read_json(file)
    if not data:
        return None, file
    keys = (((data[0].get("Properties") or {}).get("FloatCurve") or {}).get("Keys")) or []
    return [(float(k.get("Time", 0.0)), float(k.get("Value", 0.0)), k.get("InterpMode") or "RCIM_Linear",
             float(k.get("ArriveTangent", 0.0)), float(k.get("LeaveTangent", 0.0))) for k in keys], file


def evaluate(keys, x):
    """A rich curve at `x`, held flat past its ends: linear, constant or cubic (Bezier from the tangents)."""
    if not keys:
        return 1.0
    if x <= keys[0][0]:
        return keys[0][1]
    if x >= keys[-1][0]:
        return keys[-1][1]
    for (t0, v0, mode, _a0, leave), (t1, v1, _m1, arrive, _l1) in zip(keys, keys[1:]):
        if t0 <= x <= t1:
            span = t1 - t0
            if span <= 0.0:
                return v1
            u = (x - t0) / span
            if mode == "RCIM_Constant":
                return v0
            if mode == "RCIM_Cubic":
                p1, p2 = v0 + leave * span / 3.0, v1 - arrive * span / 3.0
                w = 1.0 - u
                return w * w * w * v0 + 3.0 * w * w * u * p1 + 3.0 * w * u * u * p2 + u * u * u * v1
            return v0 + (v1 - v0) * u
    return keys[-1][1]


# ---------------------------------------------------------------------- groups

def group(key, node, export_root, missing):
    """One node as a plain dict the simulation reads. `missing` collects curve files the export lacks."""
    settings = node.get("PhysicsSettings") or {}
    found = {
        "node": key,
        "roots": root_bones(node),
        "exclude": {bone_name(b) for b in node.get("ExcludeBones") or [] if bone_name(b)},
        "settings": {name: float(settings.get(field, SETTING_DEFAULTS[field])) for name, field in SETTING_FIELDS},
        "shape": settings.get("Shape") or SPHERICAL,
        "dummy_length": float(node.get("DummyBoneLength") or 0.0),
        "forward": (node.get("BoneForwardAxis") or "EBoneForwardAxis::X_Positive").split("::")[-1],
        "planar": (node.get("PlanarConstraint") or "EPlanarConstraint::None").split("::")[-1],
        "gravity": xyz(node.get("Gravity")),
        "wind": bool(node.get("bEnableWind")),
        "wind_scale": float(node.get("WindScale") if node.get("WindScale") is not None else 1.0),
        "target_framerate": int(node.get("TargetFramerate") or 60),
        "teleport_distance": float(node.get("TeleportDistanceThreshold") or 300.0),
        "teleport_rotation": float(node.get("TeleportRotationThreshold") if node.get("TeleportRotationThreshold")
                                   is not None else 10.0),
        "alpha": float(node.get("Alpha") if node.get("Alpha") is not None else 1.0),
        "alpha_curve": node.get("AlphaCurveName") if node.get("AlphaInputType") == CURVE_ALPHA else None,
        "enabled": bool(node.get("bEnableSimulate", True)),
        "spheres": [], "capsules": [], "planes": len(node.get("PlanarLimits") or []),
        "limits_asset": bool(node.get("LimitsDataAsset")),
        "curves": {},
    }
    for limit in node.get("SphericalLimits") or []:
        found["spheres"].append({"bone": bone_name(limit.get("DrivingBone")),
                                 "offset": xyz(limit.get("OffsetLocation")),
                                 "rotation": rotator(limit.get("OffsetRotation")),
                                 "radius": float(limit.get("Radius") or 0.0),
                                 "outer": (limit.get("LimitType") or OUTER) == OUTER})
    for limit in node.get("CapsuleLimits") or []:
        found["capsules"].append({"bone": bone_name(limit.get("DrivingBone")),
                                  "offset": xyz(limit.get("OffsetLocation")),
                                  "rotation": rotator(limit.get("OffsetRotation")),
                                  "radius": float(limit.get("Radius") or 0.0),
                                  "length": float(limit.get("Length") or 0.0)})
    for name, field in CURVE_FIELDS:
        if node.get(field):
            keys, file = read_curve(export_root, node[field])
            if keys is None:
                if file is not None:
                    missing.add(str(file))
                continue
            found["curves"][name] = keys
    return found


def read(path, export_root):
    """(the groups of the blueprint at `path`, curve files the export lacks). No blueprint: ([], set())."""
    data, missing = kinds.read_json(path), set()
    return [group(key, node, export_root, missing) for key, node in nodes(data or [])], missing


def groups(model_path, export_root):
    """(the character's groups, the blueprint read, curve files missing). No blueprint: ([], path, set())."""
    path = blueprint_path(model_path)
    found, missing = read(path, export_root)
    return found, path, missing
