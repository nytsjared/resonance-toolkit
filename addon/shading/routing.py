"""Which template a material gets, and where its textures go.

Only the textures the routing sends to a node are loaded, so the routing has to be decided
before stage 4 can know what to load. Stage 5 assigns through these same tables rather than
restating them. Nothing here touches Blender.
"""

import re
from pathlib import Path

from ..core import naming

# The part is whatever follows the model number.
# ⚠ **Any number of digits after `Md`, not exactly five.** Most materials are
# `Md10011<part>`, but the export has nine spelled one digit short -- Bailian's, Chun's and
# Jiyan's `Md1001Eye`, and Nanzhu's `Md1001Face_HET` and `Md2001Face_HET` beside
# `Md10011Face` -- and four one digit long, Xuanling's `Md100111Bangs_HETA`. With `\d{5}`
# those eyes would match no rule and go unshaded, and the `_HET` files would drop out of
# the slot map that pairs them. The part is what follows the digits, and
# always starts with a letter.
PART_NAME = re.compile(r"^MI_R2T1(?P<char>[A-Za-z]+)Md\d+(?P<part>[A-Za-z].*)$")

XINGSTAR = "XingStar"

# The templates on Sphere.
EYE = "WW_Shader_Eye"
OUTLINE = "WW_Shader_Outline"
# Old shading has one template for every part: `WW_Shader_Character_V1` with
# `NG_Shader_Character_V1`. Hair and body are told apart by the part: `IsFace` / `IsHair`,
# the `BangsMask` input of its `NG_AOVs`, and which `MaskTex` it takes (an `_SDF` on a face,
# the `_HM` on hair).
OLD_CHARACTER = "WW_Shader_Character_V1"
HAIR_KINDS = ("Hair", "Bangs")
# New shading has one template for every part: `WW_Shader_Character_V2` with
# `NG_Shader_Character_V2`. The role is the part, as on the old template: `IsFace` /
# `IsHair`; the face SDF goes in its own `MaskTex_Face` node, the hair's `_HM` in `MaskTex`.
NEW_CHARACTER = "WW_Shader_Character_V2"
XINGSTAR_TEMPLATE = "WW_XingStar"
# The glasses lens (Yuanwu, Zhezhi), a template of its own.
GLASS = "WW_Glass"
LENS_TEXTURES = ("MatCapTex", "HeightLightTex")
LENS_SCALAR = "HLScale"
BLUR_GLASS = "UseBlurTranslucentGlass"
# Aimisi's heart and AimisiGD's horn: the compendium's own material.
HEART = "WW - Heart"
HEART_PREFIX = "Heart"
# The texture nodes inside the template's groups, by the JSON key they take.
HEART_TEXTURES = ("BaseCol", "Heart_ColorBlend", "XingHen_Tex", "FlowLight_ColorTex",
                  "FlowLight_NoiseTex", "Heart_FlowLight_Height", "String_Tex",
                  "HightLight_Normal", "Diamond_MainTex", "StructureNormal_Tex",
                  "HeightLightTex")

# Daniya's EffectSpace material: the compendium's own, built by hand, used as it is. No JSON
# value or texture reaches it.
EFFECT_SPACE = "WW - DaniyaFXMaterial"
EFFECT_SPACE_KEY = "bEffectSpaceWrite"

# Zanni's fire distortion shell (`Hair1_FX`): the compendium's material, built by hand, used
# as it is. Found by its parent, `M_Distortion_ZanniFireHair`.
DISTORTION = "WW - Distortion"
DISTORTION_PARENT = "M_Distortion"

# `M_Refraction_CM` effect meshes (WuMing's Fx2 tendrils): one template for all, the
# compendium's `WW_ES_Master` (the one template of the `NG_ES_Master` family), filled by
# `refraction.py`.
REFRACTION = "WW_ES_Master"
REFRACTION_MASTER = "M_Refraction_CM"
# Every other master whose `data/master_map.json` row is filled on `WW_ES_Master` (ToonMask,
# the MP / S / Depth_CM effects) goes the same way on a model: a copy of the one template, `refraction.py`.
MASTER_MAP = Path(__file__).resolve().parents[1] / "data" / "master_map.json"
FILLED_STATUS = ("decoded", "provisional")
# A filled row may name its permutations after the first word of its status.
FILLED_PREFIX = FILLED_STATUS[0] + " "

# Hair whose chain reaches `M_Char_WPOHair` (Lorelei's `Hair2`, Jue's hair): the compendium's unlit
# `WW_MonsterHairWPO`, by the master's `data/master_map.json` row. Its sway is the `GN_MonsterHairWPO` modifier
# (`hair_wpo.py`). Never Zanni's fire hair, although Lorelei's chain turns `UseFireHair` on.
WPO_HAIR = "WW_MonsterHairWPO"

# Weapon gems, prop crystals and bike tyres whose chain reaches `M_Weapon_SP`: the compendium's `WW_Weapon_SP`
# (`NG_WeaponSP`), by the master's `data/master_map.json` row, filled by `weapon_sp.py` with its own images.
WEAPON_SP = "WW_Weapon_SP"

# Weapon sections drawn by `M_AdvancedEffect_IridHueShift` (a hue-shifting, unlit colour on Knife, Knuckles, Sword,
# Scabbard, Device and Gun weapons): the compendium's `WW_IridHueShift` (`WW_IridHueShift` group), by the master's
# `data/master_map.json` row, filled by `irid_hue.py` with its own images.
IRID_HUE = "WW_IridHueShift"

# The overlay `M_Char_Spectralrift` draws over a part (a section's extra material): the compendium's
# `WW_Spectralrift`, by the master's `data/master_map.json` row, filled by `spectralrift.py` with its own images.
SPECTRALRIFT = "WW_Spectralrift"

# Bike frames, wraps and props whose chain reaches `M_Motor_Com`: the compendium's `WW_Shader_Motor`
# (`NG_Shader_Motor`), by the master's `data/master_map.json` row, filled by `motor.py` with its own images.
MOTOR = "WW_Shader_Motor"
# The mech's `M_Jaeger_Com`: the motor shader plus a four-colour dye and a glow, by its own map row, filled by `jaeger.py`.
JAEGER = "WW_Shader_Jaeger"

# A material whose chain reaches a monster master is a monster's, whatever its part is called:
# `WW_Shader_Monster`, its core `NG_Shader_Monster`. Anything else on a monster keeps the
# character routing.
MONSTER = "WW_Shader_Monster"
MONSTER_MASTERS = ("M_CharMonster", "M_CharMonster_SP", "M_CharMonsterDarkTide")
# DarkTide is an `M_CharMonster` permutation with a detail normal: a monster master,
# `WW_Shader_Monster`, its `UseDetailNormal` from `UseBumpOffset` (`values.detail_normal`).
DARK_TIDE_MASTER = "M_CharMonsterDarkTide"
# The DarkTide detail-normal images: unnamed in the chain, they take the master's defaults (`routes_for`).
DARK_TIDE_DEFAULT_NODES = ("DetailNormalTex", "RangeMaskTex")
# Masters that compile UE DefaultLit: the saved
# `WW_Shader_MonsterPBR` (V2), core `NG_Shader_MonsterPBR`. Still monsters (`is_monster`).
MONSTER_PBR = "WW_Shader_MonsterPBR"
MONSTER_PBR_MASTERS = ("M_TitanMonster_Com",)

# The texture nodes of each template, every one at the material's top level. The ones a
# shared node group would otherwise hold (Ramp, MatCap, the face SDF, HairRamp, HairNoise, the
# eye's EM and HeightLightMap, the XingStar) are top-level nodes too, in closure zones, so
# every material carries -- and is given -- its own.
LOCAL_NODES = {
    EYE: ("MainTex", "MaskHET", "EM", "HeightLightMap", "MaskTex"),
    OUTLINE: ("MainTex", "TypeMask"),
    OLD_CHARACTER: ("MainTex", "TypeMask", "PM_Normals", "MaskHET", "Ramp", "MatCapTex",
                    "MaskTex", "Diamond_MainTex"),
    NEW_CHARACTER: ("MainTex", "TypeMask", "RegionIDTex", "PM_Normals", "MaskHET", "Ramp",
                    "MatCapTex", "MaskTex", "MaskTex_Face", "HairUVMap", "HairRamp",
                    "HairNoise"),
    XINGSTAR_TEMPLATE: ("XingStar",),
    GLASS: LENS_TEXTURES,
    HEART: HEART_TEXTURES,
    EFFECT_SPACE: (),
    DISTORTION: (),
    # The cube and matcap in their closure zones; then the zone images (`MONSTER_ZONES`): the
    # TypeMask image, the four Ramp taps and MaskTex.
    MONSTER: ("MainTex", "Normal_Roughness_Metallic", "AOMap", "MatCapTex", "PBRCubeMap",
              "CommonNoise", "TypeMask", "Ramp 00", "Ramp 10", "Ramp 01", "Ramp 11", "MaskTex",
              # The DarkTide detail normal and the face animation atlas: JSON key = node name.
              "DetailNormalTex", "RangeMaskTex", "FaceAniMap"),
    # Two top-level images, four in closure zones; JSON key = node name.
    MONSTER_PBR: ("MainTex", "Normal_Tex", "ID_Tex", "DetailBaseNormal_Tex",
                  "DetailDustNormal_Tex", "DetailDustCol_Tex"),
    REFRACTION: (),             # `refraction.fill` places its four images
    # The two DissolveTex taps take the one JSON texture.
    WPO_HAIR: ("MainTex", "DissolveTex 1", "DissolveTex 2"),
    WEAPON_SP: (),              # `weapon_sp.fill` places its images
    IRID_HUE: (),               # `irid_hue.fill` places its images
    SPECTRALRIFT: (),           # `spectralrift.fill` places its images
    MOTOR: (),                  # `motor.fill` places its images
    JAEGER: (),                 # `jaeger.fill` places its images
}

# MaskHET comes from the _HET file's `Mask` key, not from the main JSON.
HET_NODE = "MaskHET"

# The new face has three ways of handling the ramp, and only the third reads an
# `_RGID`. A face that does not turn `UseRegionID` on has none, so its `RegionIDTex` keeps
# the template's placeholder in silence, the way a body's `MaskHET` does.
REGION_ID_NODE = "RegionIDTex"
USE_REGION_ID = "UseRegionID"

# The one placeholder image the addon leaves on purpose. Really old characters have no `_ID`
# for their body or their face, so the old template (`WW_Shader_Character_V1`) ships with
# `Placeholder_ID.png` in its `TypeMask` node. Every copy of that template inherits it, so
# every copy that has not earned it gives it back.
TYPE_MASK_NODE = "TypeMask"
PLACEHOLDER_PARTS = ("Body", "Face")

# A node whose key is not simply its own name. Older JSONs call the normal map
# `Normal_Roughness_Metallic`; it is the same texture as `PM_Normals`. First key wins.
# ⚠ `Normal_Roughness_Metallic` first. Of the 157 JSONs with both, 153 name one file; in
# the other four `PM_Normals` is the wrong one -- an effect flowmap
# (`T_Normal_Flowmap_40001_2` on Zanni's skin `Up3` and `Fur`, Daniya's `Cloth`) or the
# undamaged state's map on QianXia's `AlphaDamage` -- and the second key is the part's own `_N`.
NODE_KEYS = {
    "PM_Normals": ("Normal_Roughness_Metallic", "PM_Normals"),
    # The monster JSONs spell these `AOmap` and `CommonNoiseMap`.
    "AOMap": ("AOmap", "AOMap"),
    "CommonNoise": ("CommonNoiseMap", "CommonNoise"),
    # The monster template's four ramp taps all read the JSON's one `Ramp`.
    "Ramp 00": ("Ramp",), "Ramp 10": ("Ramp",), "Ramp 01": ("Ramp",), "Ramp 11": ("Ramp",),
    # The monster hair WPO template's two taps of the one `DissolveTex`.
    "DissolveTex 1": ("DissolveTex",), "DissolveTex 2": ("DissolveTex",),
}
# The monster template's zone images. A `Render/Common` default the JSON names for one of them (`T_DefaultColorWhite_D`
# on Md00301's Hair Ramp) is taken from the model's folder when FModel exported it there; skipping it would leave the
# node empty, which reads black. Their alpha is Channel Packed (`_Skin` ramps carry alpha 0).
MONSTER_ZONES = ("TypeMask", "Ramp 00", "Ramp 10", "Ramp 01", "Ramp 11", "MaskTex")
MONSTER_NORMAL_NODE = "Normal_Roughness_Metallic"
# An NPC face's expression atlas goes in MainTex.
MAIN_TEX = "MainTex"
FACE_ANI_SWITCH, FACE_ANI_KEY = "UseFaceAniMap", "FaceAniMap"

MATCAP_KEY = "MatCapTex"
MATCAP_NODE = "MatCapTex"
MATCAP_SWITCH = "UseMatCap"

# New shading draws its matcap from an atlas of the matcap's mip levels, and a PBR monster its reflection from an atlas
# of the cube map's faces and mips. Neither exists in the game: the export's "Essentials > Shader assets" run builds them
# next to the texture they come from (`.../T_MC_premake07_D_Atlas.png`, `.../T_Env_02_CUBE_Atlas.exr`). Old shading
# keeps the game's matcap, and so does a monster.
ATLAS_TEMPLATES = (NEW_CHARACTER,)
MATCAP_STEM = re.compile(r"^T_MC_(?P<name>premake\d*)_D$")
ATLAS_SUFFIX = "_Atlas.png"
CUBE_NODE = "PBRCubeMap"
CUBE_STEM = re.compile(r"^T_Env_\d+_CUBE$")
CUBE_SUFFIX = "_Atlas.exr"
CUBE_MATCAP_WHITE = "Client/Content/Aki/Render/Common/T_DefaultColorWhite_D.T_DefaultColorWhite_D"
# Monster nodes a switch brings into play; with it off and no key, the template's image
# stays in silence.
# `CommonNoise` is never reported: the template's own image is the master's default
# (`Role\CommonTexture\Monster\CommonNoise.png`), so an unnamed one is the right one.
SPARK_SWITCH, SPARK_MASK_NODE = "UseSparkEffect", "AOMap"     # Spark reads the AO map's G as its mask
MONSTER_QUIET = {"AOMap": ("UseAOMAP", SPARK_SWITCH), "MatCapTex": ("UseMatCap",), "CommonNoise": (),
                 CUBE_NODE: ("UsePBR",),
                 # MaskTex only where a JSON names it (Md00301's Face SDF, Down); the normal map
                 # with no `_N` named stays unlinked.
                 "MaskTex": (), "Normal_Roughness_Metallic": (),
                 # DarkTide only; `values.detail_normal` reports a missing one.
                 "DetailNormalTex": (), "RangeMaskTex": ()}

# MaskTex is overloaded. In these templates the node is the face SDF and takes only an
# `_SDF`; in the hair it is the `_HM` and takes anything else. A body's `MaskTex` that is not
# an SDF (no node of that kind) is ignored. The old template serves
# both: its hair parts take the `_HM`, everything else the SDF (`mask_is_sdf`).
SDF_SUFFIX = "_SDF"
MASK_TEX = "MaskTex"
SDF_TEMPLATES = (OLD_CHARACTER, NEW_CHARACTER, EYE)
# The new template's face SDF node; its `MaskTex` is the hair's `_HM` only.
MASK_TEX_FACE = "MaskTex_Face"
# A face's MaskTex (the SDF) extends; a hair's keeps the template's.
FACE_MASK_EXTENSION = "EXTEND"

# The old template's nodes that hair does not use. A hair part that names none of them keeps
# the template's image in silence (TypeMask's placeholder is still emptied).
OLD_HAIR_QUIET = ("TypeMask", "MaskHET", "MatCapTex")

# The new template's nodes each role uses. A node outside its role's set that the JSON does
# not name keeps the template's image in silence.
NEW_ROLE_NODES = {
    "body": ("MainTex", "TypeMask", "RegionIDTex", "PM_Normals", "Ramp", "MatCapTex"),
    "face": ("MainTex", "TypeMask", "MaskHET", "RegionIDTex", "MaskTex_Face", "Ramp"),
    "hair": ("MainTex", "HairUVMap", "MaskTex", "TypeMask", "Ramp", "HairRamp", "HairNoise"),
}
NORMAL_NODE = "PM_Normals"

# Nodes a template carries that only some materials name, left on the template's
# image in silence when the JSON says nothing: the face SDF matters to a Face and an Eye
# only (the old template serves bodies too).
QUIET_UNLESS = {MASK_TEX: ("Face", "Eye"), MASK_TEX_FACE: ("Face",)}

# A diamond material (`UseDiamond` on, `diamond.py`) takes the JSON's `Diamond_MainTex` into
# the template's closure zone, and keeps the template's **packed** `T_MC_premake_D` in
# MatCapTex (the CommonTexture asset differs, up to 15/255 in red).
# Every other V1 material leaves the diamond node alone, silently.
USE_DIAMOND = "UseDiamond"
DIAMOND_NODE = "Diamond_MainTex"


def is_diamond(material_json):
    return bool(material_json is not None and material_json.switches.get(USE_DIAMOND))

# The star is the XingStar JSON's `D` (read from the library parent). Only when there
# is no JSON, or it names no `D`, does the material name decide. Relative to the export
# root, without the extension. The node is `XingStar`, in the template's closure zone; on
# a body with the mark the same name, in the zone `effect_compendium.py` builds.
XINGSTAR_NODE = "XingStar"
XINGSTAR_ROOT = "Client/Content/Aki/Character/Role/CommonTexture/Star/"
XINGSTAR_TEXTURES = {
    "MI_3XingStar": XINGSTAR_ROOT + "T_3XingStar_D",
    "MI_5XingStar": XINGSTAR_ROOT + "T_5XingStar_D",
    "MI_6XingStar": XINGSTAR_ROOT + "T_6XingStar_D",
}

# The new-generation Tacet Mark is drawn inside the body shader instead of on a
# material of its own, and it takes its star through a closure from a `XingStar` node. A
# `UseXingHen` material names that star under the key **`D`** -- usually `T_5XingStar_D`,
# but `T_3XingStar_D` and `T_6XingStar02_D` both occur, so the name cannot be assumed.
# `D` is ignored on every other material.
USE_XINGHEN = "UseXingHen"
XINGHEN_STAR_KEY = "D"
# Sanhua's eye (on `MI_Char_Eye`) spells the switch `UseCharXingHen`; the mark is the same
# compendium `NG_XingHen`.
XINGHEN_SWITCHES = (USE_XINGHEN, "UseCharXingHen")


def uses_xinghen(material_json):
    """The material's JSON turns the mark on, under either spelling."""
    return material_json is not None and any(material_json.switches.get(key)
                                             for key in XINGHEN_SWITCHES)

# The _HET file is only expected for these parts.
HET_EXPECTED_PARTS = ("Face", "Eye")


# Nodes that keep their own rule instead of the master's default: `PM_Normals` stays unlinked when the material names
# no normal map (an empty node keeps the shader's PBR gate shut), and TypeMask keeps its placeholder rule.
NO_MASTER_DEFAULT = ("PM_Normals", "TypeMask")
DEFAULTS_BY_OWN_RULES = (MONSTER, MONSTER_PBR)


class Route:
    """One texture, and the node it belongs in."""

    __slots__ = ("key", "common", "group", "node", "written", "default")

    def __init__(self, key, node, written, group=None, default=False):
        self.key = key          # the JSON key it came from
        self.default = default  # the master's default, for a node the chain names nothing for
        self.node = node        # the node's name
        self.group = group      # the node group, for a common node; None for a local one
        self.common = group is not None
        self.written = written  # the texture path as the JSON writes it

    def __repr__(self):
        where = "%s/%s" % (self.group, self.node) if self.common else self.node
        return "<Route %s -> %s>" % (self.key, where)


# NPC, weapon and prop materials follow no one name pattern
# (`MI_NH_FemaleM_185_Suit`, `MI_FemaleM_Face15`, `MI_R5Sword509Md20001`, `MI_P1Lxsls01`); their
# model's material slots do (`MI_Suit`, `MI_Sword`). {material name: part}, filled from the slots
# when the JSONs are read (`json_read.run`). A record of the export, the same for every run that
# reads the same model -- not a stage's result.
_SLOT_PARTS = {}
MAIN_SLOT_PREFIX = "MI_"


def register_parts(slots):
    """Record each material's part from its slot ({slot name: material name}, or (slot name,
    material name) pairs), in slot order: a material in several slots (a sword's `MI_Effcet01` …
    `03`) takes its first. A slot name shared by several materials (R5Knife507's `MI_Knife`: the
    blade, then `Effect_01`) gives the first its part and the next ones the part and a number,
    `Knife2`, `Knife3`: one part, one copy name."""
    seen, holders = set(), {}
    for slot, name in (slots.items() if isinstance(slots, dict) else slots):
        stem, part = naming.strip_suffix(name), slot_part(slot)
        if not part or stem in seen:
            continue
        holders.setdefault(slot, []).append(stem)
        count = len(holders[slot])
        _SLOT_PARTS[stem] = part if count == 1 else "%s%d" % (part, count)
        seen.add(stem)


def register_part(material_name, part):
    """One material's part: an NPC variant takes its slot material's."""
    if part:
        _SLOT_PARTS[naming.strip_suffix(material_name)] = part


# A monster material's own name, `MI_ML1ShiXiangGuiMd10201Body`: the model code, `Md`, the number, the part. Read only
# for a mesh with no model JSON beside it (a variant in `Model\SP1\<variant>\`), which has no slots to give parts.
MONSTER_PART_NAME = re.compile(r"^MI_M[A-Z]\d[A-Za-z]+Md\d+(?P<part>[A-Za-z][A-Za-z0-9]*)$")


def part_from_name(material_name):
    """`Body` from `MI_ML1ShiXiangGuiMd10201Body`; "" for any other name."""
    match = MONSTER_PART_NAME.match(naming.strip_suffix(material_name))
    return match.group("part") if match else ""


def slot_part(slot_name):
    """`Suit` from the slot `MI_Suit`; "" for an outline or `_HET` slot."""
    slot = str(slot_name or "")
    return slot[len(MAIN_SLOT_PREFIX):] if slot.startswith(MAIN_SLOT_PREFIX) else ""


def part_of(material_name):
    """`Hair` from `MI_R2T1LuhesiMd10011Hair`; an NPC, weapon or prop material's slot
    part. Empty when neither knows the name."""
    stem = naming.strip_suffix(material_name)
    registered = _SLOT_PARTS.get(stem)
    if registered:
        return registered
    match = PART_NAME.match(stem)
    return match.group("part") if match else ""


# A Tacet Mark material is also known by its master, whatever it is called: NM006_2's
# `MI_NM006Star` sits on `M_Char_XinHen` like `MI_6XingStar` does, with a star of its own in
# `D`. Filled when the model's materials are read
# (`json_read.character_materials`), like the slot parts.
XINHEN_MASTER = "M_Char_XinHen"
_XINGSTAR_STEMS = set()


def register_xingstar(material_name):
    _XINGSTAR_STEMS.add(naming.strip_suffix(material_name))


def is_xingstar(material_name):
    """The first part rule, and the only one that ignores the part."""
    stem = naming.strip_suffix(material_name)
    return XINGSTAR in stem or stem in _XINGSTAR_STEMS


# The part rules match by **containment**, in this order, first match winning. A character
# with more than one state carries a numbered part per state: TaiDaoNv has `Face01` and
# `Face02`, `Hair01` and `Hair02`. Matching exactly would send every one of those to the body
# shader. Containment also settles `HairFx01` and `HairFX`: they are hair-shaded in the game,
# and so they are here.
#
# ⚠ Each row is (kind, the word looked for). Bangs is found by **`Bang`**: Chun's bangs
# material is `MI_R2T1ChunMd10011Bang`, the one in 1009, and `"Bangs" in "Bang"` is
# false -- looking for `Bangs` would give her bangs no hair shader. The kind is still
# reported as `Bangs`, which is what the bangs split and every other caller compares against.
PART_KINDS = (("Eye", "Eye"), ("Face", "Face"), ("Hair", "Hair"), ("Bangs", "Bang"))
OTHER = "Other"


# A part called `Face` that is no face: a cube's, a robot's (no face SDF, not on a face parent). It takes the body rule.
# Filled when the model's materials are read (`json_read.character_materials`), like the slot parts.
_NOT_FACE_STEMS = set()


def register_not_face(material_name):
    _NOT_FACE_STEMS.add(naming.strip_suffix(material_name))


def part_kind(material_name):
    """Which part rule a material matches: XingStar, Eye, Face, Hair, Bangs, Other, or ""."""
    if is_xingstar(material_name):
        return XINGSTAR
    part = part_of(material_name)
    if not part:
        return ""
    for kind, word in PART_KINDS:
        if word in part:
            if kind == "Face" and naming.strip_suffix(material_name) in _NOT_FACE_STEMS:
                return OTHER
            return kind
    return OTHER


# Models whose bangs geometry does not carry a `Bangs` material. Nanzhu's two are
# the only ones in the export: `R2T1PlayerMaleMd20011` has no `Bangs` material at all, and
# `R2T1PlayerMaleMd10011` has `Hair` and `Bangs` the wrong way round on the mesh. On both,
# the faces wearing `Hair` are the ones the bangs collection wants.
#
# This is a list of models, not a rule read off the data, because nothing in the data tells
# the two apart from a character who simply has no bangs. Add a model here; do not try to
# infer it.
BANGS_FROM_HAIR = ("R2T1PlayerMaleMd10011", "R2T1PlayerMaleMd20011",
                   # One mesh for the whole hair, no `MI_Bangs`; their `FS_Face`
                   # and `HETA_Hair` hang on `MI_Hair` -- Aalto, Mortefi, Yuanwu.
                   "R2T1QiushuiMd10011", "R2T1BaerMd10011", "R2T1YuanwuMd10011")
HAIR_PART = "Hair"
BANGS_PART = "Bangs"


def bangs_part_kind(model_path):
    """Which part kind marks the bangs on this model.

    `Bangs` everywhere but the models listed above, where it is `Hair`. One answer feeds
    both the bangs split and the `BangsAOV`, so the mask and the collection can never
    disagree about which faces are the bangs.
    """
    if model_path is None:
        return BANGS_PART
    stem = naming.strip_suffix(Path(str(model_path)).stem)
    return HAIR_PART if stem in BANGS_FROM_HAIR else BANGS_PART


def is_lens(material_json):
    """A glasses lens: both lens textures and `HLScale`, and not the
    refraction glass.

    ⚠ **Not by name.** Mone's skin `MI_R2T1MoneMd20011Glass` is called Glass too, but it is
    her `Down` with `UseBlurTranslucentGlass`. And not by any one lens parameter:
    AimisiGD's `Corn01`-`03` carry `HeightLightTex` and `HLScale` without `MatCapTex`.
    All three together match exactly Yuanwu's and Zhezhi's `Glass`.
    """
    if material_json is None:
        return False
    return (all(material_json.textures.get(key) for key in LENS_TEXTURES)
            and LENS_SCALAR in material_json.scalars
            and not material_json.switches.get(BLUR_GLASS))


def is_heart(material_json):
    """A JSON that names any `Heart*` texture or scalar.

    In the export exactly six do -- Aimisi's `Fx01`-`03` and AimisiGD's
    `Corn01`-`03`, 25 or 26 such keys each. No other material carries one.
    """
    if material_json is None:
        return False
    return any(key.startswith(HEART_PREFIX)
               for key in list(material_json.textures) + list(material_json.scalars))


def is_effect_space(material_json):
    """A JSON whose material overrides say `bEffectSpaceWrite`.

    In the export three do -- Daniya's `Fx` and `Fx_Boss`, and a weapon prop the
    addon never imports. Only `Fx` is worn, by `R2T1DaniyaMd10011_Up2`.
    """
    if material_json is None:
        return False
    return bool(getattr(material_json, "overrides", {}).get(EFFECT_SPACE_KEY))


# Zanni's burning hair. It has no outline.
USE_FIRE_HAIR = "UseFireHair"


def is_fire_hair(material_json):
    """A JSON whose switches say `UseFireHair`, unless its chain is on the monster hair WPO master, which has fire
    hair of its own (`is_wpo_hair`)."""
    if material_json is None:
        return False
    return bool(getattr(material_json, "switches", {}).get(USE_FIRE_HAIR)) and not is_wpo_hair(material_json)


def is_distortion(material_json):
    """A JSON whose parent chain holds an `M_Distortion*` material
    (Zanni's `Hair1_FX` <- `M_Distortion_ZanniFireHair`)."""
    if material_json is None:
        return False
    return any(Path(parent).stem.startswith(DISTORTION_PARENT)
               for parent in getattr(material_json, "parents", ()))


def is_refraction(material_json):
    """A JSON whose parent chain reaches `M_Refraction_CM`."""
    if material_json is None:
        return False
    return any(naming.strip_suffix(Path(parent).stem) == REFRACTION_MASTER
               for parent in getattr(material_json, "parents", ()))


_map_rows = None
# A map row that names another master's row: the master is a permutation of it with the same parameters (the
# skeletal-mesh `_SK` effect masters of their `_CM` siblings) and takes that row's fields under its own.
SAME_AS = "same_as"


def resolve_rows(rows):
    """The map's rows with every `same_as` row filled from the row it names, its own fields on top."""
    resolved = dict(rows)
    for name, row in rows.items():
        target = rows.get(row.get(SAME_AS)) if isinstance(row, dict) else None
        if isinstance(target, dict):
            resolved[name] = {**target, **row}
    return resolved


def canonical_master(master):
    """The master whose row a `same_as` row copies, else the master itself."""
    return (master_rows().get(master) or {}).get(SAME_AS) or master


def master_rows():
    """`data/master_map.json`'s rows, read once."""
    global _map_rows
    if _map_rows is None:
        import json
        try:
            with open(MASTER_MAP, encoding="utf-8") as handle:
                _map_rows = resolve_rows(json.load(handle).get("masters") or {})
        except (OSError, ValueError):
            _map_rows = {}
    return _map_rows


def map_row(material_json):
    """(master, row) for the first master in the parent chain that has a map row, else
    (None, None)."""
    for parent in getattr(material_json, "parents", ()) if material_json is not None else ():
        master = naming.strip_suffix(Path(parent).stem)
        row = master_rows().get(master)
        if row is not None:
            return master, row
    return None, None


def effect_master(material_json):
    """The master when the chain's map row is filled on `WW_ES_Master`, else None.
    `M_Refraction_CM` is one of them."""
    master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    if row is not None and (status in FILLED_STATUS or status.startswith(FILLED_PREFIX)) \
            and row.get("template") == REFRACTION:
        return master
    return None


def is_wpo_hair(material_json):
    """A JSON whose chain's map row is filled on `WW_MonsterHairWPO` (`M_Char_WPOHair`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == WPO_HAIR


def is_weapon_sp(material_json):
    """A JSON whose chain's map row is filled on `WW_Weapon_SP` (`M_Weapon_SP`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == WEAPON_SP


def is_irid_hue(material_json):
    """A JSON whose chain's map row is filled on `WW_IridHueShift` (`M_AdvancedEffect_IridHueShift`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == IRID_HUE


def is_spectralrift(material_json):
    """A JSON whose chain's map row is filled on `WW_Spectralrift` (`M_Char_Spectralrift`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == SPECTRALRIFT


def is_motor(material_json):
    """A JSON whose chain's map row is filled on `WW_Shader_Motor` (`M_Motor_Com`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == MOTOR


def is_jaeger(material_json):
    """A JSON whose chain's map row is filled on `WW_Shader_Jaeger` (`M_Jaeger_Com`)."""
    if material_json is None:
        return False
    _master, row = map_row(material_json)
    status = str(row.get("status") or "") if row is not None else ""
    filled = status in FILLED_STATUS or status.startswith(FILLED_PREFIX)
    return row is not None and filled and row.get("template") == JAEGER


def is_es_master(material_json):
    """A model material that becomes a `WW_ES_Master` copy."""
    return is_refraction(material_json) or effect_master(material_json) is not None


def is_monster_pbr(material_json):
    """A JSON whose parent chain reaches `M_TitanMonster_Com`."""
    if material_json is None:
        return False
    return any(naming.strip_suffix(Path(parent).stem) in MONSTER_PBR_MASTERS
               for parent in getattr(material_json, "parents", ()))


def is_dark_tide(material_json):
    """A JSON whose parent chain reaches `M_CharMonsterDarkTide`."""
    if material_json is None:
        return False
    return any(naming.strip_suffix(Path(parent).stem) == DARK_TIDE_MASTER
               for parent in getattr(material_json, "parents", ()))


def is_monster(material_json):
    """A JSON whose parent chain reaches `M_CharMonster`, `M_CharMonster_SP` or
    `M_CharMonsterDarkTide` (an `_OL` sits on `M_MonsterOutline` and is never one), or a PBR
    monster master."""
    if material_json is None:
        return False
    return any(naming.strip_suffix(Path(parent).stem) in MONSTER_MASTERS + MONSTER_PBR_MASTERS
               for parent in getattr(material_json, "parents", ()))


def no_outline(material_json):
    """The JSONs whose material gets no outline copy: an EffectSpace material, fire hair, the monster hair WPO
    (the game draws no outline for it). A Heart is outlined like any part, from the `OL_*` slot its section
    carries."""
    return is_effect_space(material_json) or is_fire_hair(material_json) or is_wpo_hair(material_json)


def template_for(material_name, generation, material_json=None):
    """The template a material gets, or None when no rule matches its name.

    With its JSON, a material the JSON marks goes to its own template whatever its part is
    called (the name still has to give a part): a glasses lens to `WW_Glass`, a Heart, an
    EffectSpace or a distortion material to the compendium's, an effect master to
    `WW_ES_Master`, `M_Char_WPOHair` hair to `WW_MonsterHairWPO`, a monster to `WW_Shader_MonsterPBR` or
    `WW_Shader_Monster`.
    """
    if is_lens(material_json) and part_kind(material_name):
        return GLASS
    if is_heart(material_json) and part_kind(material_name):
        return HEART
    if is_effect_space(material_json) and part_kind(material_name):
        return EFFECT_SPACE
    if is_distortion(material_json) and part_kind(material_name):
        return DISTORTION
    if is_es_master(material_json) and part_kind(material_name):
        return REFRACTION
    if is_wpo_hair(material_json) and part_kind(material_name):
        return WPO_HAIR
    if is_weapon_sp(material_json) and part_kind(material_name):
        return WEAPON_SP
    if is_irid_hue(material_json) and part_kind(material_name):
        return IRID_HUE
    if is_spectralrift(material_json) and part_kind(material_name):
        return SPECTRALRIFT
    if is_motor(material_json) and part_kind(material_name):
        return MOTOR
    if is_jaeger(material_json) and part_kind(material_name):
        return JAEGER
    if is_monster_pbr(material_json) and part_kind(material_name):
        return MONSTER_PBR
    if is_monster(material_json) and part_kind(material_name):
        return MONSTER
    kind = part_kind(material_name)
    if kind == XINGSTAR:
        return XINGSTAR_TEMPLATE
    if not kind:
        return None
    if kind == "Eye":
        return EYE
    return OLD_CHARACTER if generation == "old" else NEW_CHARACTER


def role_of(material_name):
    """`face`, `hair` or `body` -- what the part is on a merged template."""
    kind = part_kind(material_name)
    if kind == "Face":
        return "face"
    if kind in HAIR_KINDS:
        return "hair"
    return "body"


def is_old_hair(material_name, template):
    """A hair or bangs part on the old template (`IsHair`, the `_HM` MaskTex)."""
    return template == OLD_CHARACTER and part_kind(material_name) in HAIR_KINDS


def mask_is_sdf(material_name, template):
    """Does this material's MaskTex node take the SDF (else the hair's `_HM`)?"""
    return template in SDF_TEMPLATES and not is_old_hair(material_name, template)


def mask_node_for(material_name, template, sdf):
    """The node the JSON's `MaskTex` goes in, by what the file is (`sdf`), or None.

    Old template: an SDF into `MaskTex` on every part but hair, the `_HM` on hair. New
    template: the SDF into `MaskTex_Face` on a face, the `_HM` into `MaskTex` on
    hair, nothing on a body. The eye takes its SDF in `MaskTex`.
    """
    if template == NEW_CHARACTER:
        role = role_of(material_name)
        if role == "face" and sdf:
            return MASK_TEX_FACE
        if role == "hair" and not sdf:
            return MASK_TEX
        return None
    if template == MONSTER:
        return MASK_TEX         # the monster's MaskTex zone takes what the JSON names
    if MASK_TEX not in LOCAL_NODES.get(template, ()):
        return None
    return MASK_TEX if sdf == mask_is_sdf(material_name, template) else None


def new_name_for(material_name, character, generation, material_json=None):
    """What the copy is called. None when no rule matches.

    A XingStar copy is `WW_XingStar_<Char>`; every other copy carries its part:
    `WW_Shader_<Part>_<Char>` for an eye, a prefix of its own for the templates the JSON picks
    (`WW_Glass_`, `WW_Heart_`, `WW_Monster_` ...), else `WW_OldShader_` / `WW_NewShader_` by
    generation -- an old-shading Face is on `WW_Shader_Character_V1` but its copy is
    `WW_OldShader_Face_<Char>`.
    """
    kind = part_kind(material_name)
    if kind == XINGSTAR:
        return "%s_%s" % (XINGSTAR_TEMPLATE, character)
    part = part_of(material_name)
    if not part:
        return None
    if kind == "Eye":
        # The part, not the word Eye: a character with Eye01 and Eye02 would otherwise
        # give both copies the same name.
        return "WW_Shader_%s_%s" % (part, character)
    if is_lens(material_json):
        return "%s_%s_%s" % (GLASS, part, character)
    if is_heart(material_json):
        return "WW_Heart_%s_%s" % (part, character)
    if is_effect_space(material_json):
        return "WW_EffectSpace_%s_%s" % (part, character)
    if is_distortion(material_json):
        return "WW_Distortion_%s_%s" % (part, character)
    if is_refraction(material_json):
        return "WW_Refraction_%s_%s" % (part, character)
    if is_es_master(material_json):
        return "WW_Effect_%s_%s" % (part, character)
    if is_wpo_hair(material_json):
        return "WW_HairWPO_%s_%s" % (part, character)
    if is_weapon_sp(material_json):
        return "WW_WeaponSP_%s_%s" % (part, character)
    if is_irid_hue(material_json):
        return "WW_IridHue_%s_%s" % (part, character)
    if is_spectralrift(material_json):
        return "WW_Spectralrift_%s_%s" % (part, character)
    if is_motor(material_json):
        return "WW_Motor_%s_%s" % (part, character)
    if is_jaeger(material_json):
        return "WW_Jaeger_%s_%s" % (part, character)
    if is_monster(material_json):
        return "WW_Monster_%s_%s" % (part, character)
    prefix = "WW_OldShader" if generation == "old" else "WW_NewShader"
    return "%s_%s_%s" % (prefix, part, character)


def outline_name_for(material_name, character):
    """`WW_Shader_Outline_<Part>_<Char>`."""
    part = part_of(material_name)
    return "%s_%s_%s" % (OUTLINE, part, character) if part else None


def het_expected(material_name):
    """A missing _HET file is reported for Face and Eye only."""
    return part_kind(material_name) in HET_EXPECTED_PARTS


def keeps_type_mask_placeholder(material_name, generation, material_json):
    """May an unfilled `TypeMask` keep the template's placeholder?

    All three conditions have to hold: **old** shading, **no `TypeMask` key** in the JSON,
    and a part named **`Body`** or **`Face`**. Yangyang is the whole case in one character:
    her `Body` and `Face` name no `_ID` at all and keep it, her `Down` names one and is
    replaced anyway, and her `Up` names none and is emptied -- an `_ID` placeholder on a
    clothing part is not a missing texture, it is the wrong one.

    A JSON that names a `TypeMask` whose file was never exported also fails this: the gap
    is an export problem and the report already says so, and standing a placeholder in front of it
    would be the invented fallback the addon does not do.
    """
    if generation != "old":
        return False
    if TYPE_MASK_NODE in material_json.textures:
        return False
    return any(kind in part_of(material_name) for kind in PLACEHOLDER_PARTS)


def region_id_expected(material_json, template, material_name=""):
    """Whether a missing `RegionIDTex` is worth reporting.

    Always on a new body and on any other template: neither has a switch for it. On a new
    face, only when the JSON turns `UseRegionID` on -- Linnaea's skin does, Xuanling's face sets
    `UseRampIDMask` alone, and Aimisi's names neither key. Never on hair, which has none.
    """
    if template != NEW_CHARACTER:
        return True
    role = role_of(material_name)
    if role == "hair":
        return False
    if role == "body":
        return True
    return bool(material_json.switches.get(USE_REGION_ID))


def routes_for(material, generation):
    """Every texture of one MaterialJson that the routing puts somewhere.

    Keys with no matching node are left out -- `PM_Diffuse`, `D` (except as a Tacet Mark's
    star), `R_Noise_A_Mask` and the rest are ignored. A node the chain names nothing for takes
    the master's default, except on the monster templates and `NO_MASTER_DEFAULT`'s nodes.
    """
    template = template_for(material.material, generation, material)
    if template is None or template in (EFFECT_SPACE, DISTORTION, REFRACTION, WEAPON_SP, IRID_HUE, SPECTRALRIFT,
                                        MOTOR, JAEGER):
        return []               # the compendium's textures stay

    if template == XINGSTAR_TEMPLATE:
        written = (material.textures.get(XINGHEN_STAR_KEY)
                   or XINGSTAR_TEXTURES.get(naming.strip_suffix(material.material)))
        if written is None:
            return []
        return [Route(XINGSTAR, XINGSTAR_NODE, written)]

    routes = []
    local = LOCAL_NODES[template]

    # With the face atlas on, MainTex is the atlas.
    atlas = (template == OLD_CHARACTER and material.switches.get(FACE_ANI_SWITCH)
             and material.textures.get(FACE_ANI_KEY))
    for node in local:
        if node in (HET_NODE, MASK_TEX, MASK_TEX_FACE):
            continue  # handled below
        if node == MATCAP_NODE and is_diamond(material):
            continue  # the template's packed matcap stays
        if node == MAIN_TEX and atlas:
            routes.append(Route(FACE_ANI_KEY, node, atlas))
            continue
        for source_key in NODE_KEYS.get(node, (node,)):
            written = material.textures.get(source_key)
            if written:
                if (node == MATCAP_NODE and template not in ATLAS_TEMPLATES
                        and CUBE_STEM.match(clean_stem(written))):
                    # A cube map named as the 2D matcap: the game binds 1x1 white there, not the cube and not the
                    # master's matcap (Adam Smasher's weapon).
                    routes.append(Route(source_key, node, CUBE_MATCAP_WHITE, default=True))
                else:
                    routes.append(Route(source_key, node, written))
                break

    if HET_NODE in local and material.het_mask:
        routes.append(Route("Mask", HET_NODE, material.het_mask))

    # MaskTex by its path: an SDF only into an SDF node, anything else only into
    # the hair's `_HM` node.
    written = material.textures.get(MASK_TEX)
    if written:
        node = mask_node_for(material.material, template,
                             clean_stem(written).endswith(SDF_SUFFIX))
        if node is not None:
            routes.append(Route(MASK_TEX, node, written))

    # The Tacet Mark's star, on a material that asks for the mark. Its node is made by
    # `effect_compendium.insert`, which places this image; the routing only plans the file.
    if uses_xinghen(material):
        from ..core import json_read
        # Unnamed in the chain: the master's own star (`T_3XingStar_D`), as in the game. The star node is not in the
        # template, so the master-default pass below never reaches it.
        written = material.textures.get(XINGHEN_STAR_KEY)
        if written:
            routes.append(Route(XINGHEN_STAR_KEY, XINGSTAR_NODE, written))
        else:
            written = ((json_read.master_defaults(material) or {}).get("textures") or {}).get(XINGHEN_STAR_KEY)
            if written:
                routes.append(Route(XINGHEN_STAR_KEY, XINGSTAR_NODE, written, default=True))

    # A node the chain names nothing for shows its master's default, as in the game. Monsters fill their zones and
    # defaults by their own rules (`monster.py`), so they are left to those, except a MainTex the chain names nothing
    # for: the master's is white (`T_DefaultColorWhite_D`), and an empty node reads black. On a DarkTide chain the two
    # detail-normal images do the same: its master's `RangeMaskTex` is white (the detail everywhere), its
    # `DetailNormalTex` the flat default normal. A Spark chain that names no `AOmap` (GuLong `Ring02`, HaiYao `Ring`)
    # takes the master's too, `T_DefaultMaskWhite_M`: Spark reads its G as the spark mask, so an empty node (black)
    # would show no Spark where the game shows it over the whole part.
    # A MatCap chain that names no `MatCapTex` takes the master's too (`M_CharMonster`: `T_MC_premake_D`), not the
    # template's placeholder (Sagittario `Gongxian`).
    if template in DEFAULTS_BY_OWN_RULES:
        own = [MAIN_TEX] + (list(DARK_TIDE_DEFAULT_NODES) if is_dark_tide(material) else [])
        if material.switches.get(SPARK_SWITCH):
            own.append(SPARK_MASK_NODE)
        if template == MONSTER and material.switches.get(MATCAP_SWITCH):
            own.append(MATCAP_NODE)
        named = {route.node for route in routes}
        for node in own:
            if node in local and node not in named:
                from ..core import json_read
                master = (json_read.master_defaults(material) or {}).get("textures") or {}
                for source_key in NODE_KEYS.get(node, (node,)):
                    written = master.get(source_key)
                    if written:
                        routes.append(Route(source_key, node, written, default=True))
                        break
        return routes
    from ..core import json_read
    named = {route.node for route in routes}
    master = (json_read.master_defaults(material) or {}).get("textures") or {}
    for node in local:
        if node in named or node in NO_MASTER_DEFAULT or (node == MATCAP_NODE and is_diamond(material)):
            continue
        for source_key in NODE_KEYS.get(node, (node,)):
            written = master.get(source_key)
            if written:
                routes.append(Route(source_key, node, written, default=True))
                break

    return routes


def clean_stem(written):
    """The file name a written path points at, without folders or the trailing `.T_X`."""
    path = str(written).replace("\\", "/")
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0]


# ------------------------------------------------------------------------------ the plan

# The order the plan reads materials in, so the report lists them in the same order every
# run.
COMMON_PRIORITY = ("Face", "Hair", "Bangs", "Eye")


def material_order(material_jsons):
    """Face, Hair, Bangs, Eye, then the rest in slot order."""
    by_kind = {}
    for name in material_jsons:
        by_kind.setdefault(part_kind(name), name)
    order = [by_kind[kind] for kind in COMMON_PRIORITY if kind in by_kind]
    order.extend(name for name in material_jsons if name not in order)
    return order


def exported_beside(written, export_root, suffix):
    """The file `suffix` names next to a texture's place in the export, or None without an export root."""
    from ..core import json_read
    if export_root is None:
        return None
    base = Path(export_root) / json_read.clean_texture_path(written)
    return base.parent / (base.name + suffix)


def atlas_for(written, export_root):
    """The matcap atlas for a JSON's premake matcap, or None when the name is not a premake matcap. The path is
    returned whether or not the file is there."""
    return exported_beside(written, export_root, ATLAS_SUFFIX) if MATCAP_STEM.match(clean_stem(written)) else None


def cube_atlas_for(written, export_root):
    """The cube-map atlas for a JSON's `T_Env_<nn>_CUBE`, or None when the name is not one. The path is returned
    whether or not the file is there."""
    return exported_beside(written, export_root, CUBE_SUFFIX) if CUBE_STEM.match(clean_stem(written)) else None


def file_for(material_json, route, export_root, template):
    """The file a route puts in its node: the atlas for a new-shading matcap or a monster's
    cube, else `path_for`'s."""
    if route.node == MATCAP_NODE and template in ATLAS_TEMPLATES:
        return atlas_for(route.written, export_root)
    if route.node == CUBE_NODE and template == MONSTER:
        return cube_atlas_for(route.written, export_root)
    return path_for(material_json, route, export_root)


def path_for(material_json, route, export_root):
    """The file on disk a route wants, or None."""
    from ..core import json_read
    if route.default or route.key == XINGSTAR:
        return json_read.resolve_texture(route.written, export_root, getattr(material_json, "model_dir", None),
                                         getattr(material_json, "home_dirs", ()))
    if route.node == HET_NODE:
        return material_json.het_mask_file
    return material_json.resolved.get(route.key)


# Why a node was left on its placeholder. NO_FILE means the export is short something.
NO_FILE = "no file"
NO_ATLAS = "no atlas in the export (built by Essentials > Shader assets)"
NO_DEFAULT = "the master's default is not in the export (Essentials > Shader assets brings it)"
NOT_IN_JSON = "not in the JSON"


class Plan:
    """What the texture assignment will do, worked out before anything is loaded or assigned.

    Only textures the routing sends to a node are loaded, and a slot conflict means one of
    two textures never reaches a node at all. Deciding the whole thing once is what keeps
    stage 4 from loading an image that stage 5 will not use.
    """

    def __init__(self):
        self.local = {}           # material -> {node: Path}
        self.outline = {}         # material -> {node: Path}
        self.missing_local = []   # (material, node, why, detail)
        self.clear_local = []     # (material, node) -- empty it, placeholder and all
        self.templates = {}       # material -> template

    def files(self):
        """Every file the plan needs, once each."""
        found = []
        for nodes in list(self.local.values()) + list(self.outline.values()):
            found.extend(nodes.values())
        return found


def build_plan(material_jsons, generations, export_root):
    """Work out where every texture goes, and what is left on a placeholder."""
    plan = Plan()

    from ..core import json_read

    for name in material_order(material_jsons):
        material_json = material_jsons[name]
        generation = generations.of(name)
        template = template_for(name, generation, material_json)
        if template is None:
            continue
        local = plan.local.setdefault(name, {})
        plan.templates[name] = template
        silent = set()

        for route in routes_for(material_json, generation):
            if json_read.is_ignored(route.written) and not route.default:
                # `Aki/Render/Common/` is not exported and is passed over in silence. The
                # node keeps its placeholder and nothing is said, here or in the unfilled
                # pass below. A monster zone takes the default from the model's folder when
                # FModel put it there, and so does a monster's MainTex: an empty one reads black where the
                # game's `T_DefaultColorWhite_D` is white (Sagittario `Gongxian`).
                found = (json_read.resolve_texture(route.written, export_root,
                                                   getattr(material_json, "model_dir", None),
                                                   getattr(material_json, "home_dirs", ()))
                         if (template == MONSTER and route.node in MONSTER_ZONES)
                         or (template in DEFAULTS_BY_OWN_RULES and route.node == MAIN_TEX) else None)
                if found is not None and found.is_file():
                    local[route.node] = found
                    continue
                silent.add(route.node)
                continue
            path = file_for(material_json, route, export_root, template)
            if (((route.node == MATCAP_NODE and template in ATLAS_TEMPLATES)
                 or (route.node == CUBE_NODE and template == MONSTER))
                    and (path is None or not path.is_file())):
                plan.missing_local.append((name, route.node, NO_ATLAS,
                                           clean_stem(route.written)))
                continue
            if path is None or not path.is_file():
                if route.default:
                    plan.missing_local.append((name, route.node, NO_DEFAULT, clean_stem(route.written)))
                elif route.node != HET_NODE or het_expected(name):
                    plan.missing_local.append(
                        (name, route.node, NO_FILE, clean_stem(route.written)))
                continue
            local[route.node] = path

        # Nodes the JSON said nothing about keep the template's placeholder.
        for node in LOCAL_NODES.get(template, ()):
            if node in local or node in silent:
                continue
            if node == HET_NODE and not het_expected(name):
                # A body material with a MaskHET node keeps its placeholder silently.
                continue
            if node == REGION_ID_NODE and not region_id_expected(material_json, template, name):
                # A new face that does not use the region ID likewise.
                continue
            if node in QUIET_UNLESS and part_kind(name) not in QUIET_UNLESS[node]:
                continue
            if node in (DIAMOND_NODE, MATCAP_NODE) and (node == DIAMOND_NODE) != is_diamond(
                    material_json):
                continue    # by design, either way
            if node in OLD_HAIR_QUIET and is_old_hair(name, template):
                continue
            if (template == NEW_CHARACTER
                    and node not in NEW_ROLE_NODES[role_of(name)]):
                continue
            if template == MONSTER and node in MONSTER_QUIET and not any(
                    material_json.switches.get(s) for s in MONSTER_QUIET[node]):
                continue    # its switch is off
            if not any(entry[0] == name and entry[1] == node
                       for entry in plan.missing_local):
                plan.missing_local.append((name, node, NOT_IN_JSON, ""))

        # An unfilled TypeMask keeps the placeholder only where it belongs. This
        # covers every reason it is unfilled, the silent ones included, because the rule
        # is about what the material is, not about why the texture is not there.
        if (TYPE_MASK_NODE in LOCAL_NODES[template] and TYPE_MASK_NODE not in local
                and not keeps_type_mask_placeholder(name, generation, material_json)):
            plan.clear_local.append((name, TYPE_MASK_NODE))

        # An outline copy's MainTex is its own `_OL` chain's, never the
        # body's (`outlines.main_texture`); `plan.outline` stays empty.

    return plan


def plan_for(ctx):
    """The plan for this run, worked out once and kept on the context."""
    if ctx.plan is None:
        ctx.plan = build_plan(ctx.json, ctx.generations, ctx.export_root)
        # Textures an imported part brings (Zanni's _Up3 eye).
        from . import part_textures
        part_textures.apply(ctx, ctx.plan)
    return ctx.plan
