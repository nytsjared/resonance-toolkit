"""The texture colour-space rules. Pure Python, no bpy.

A texture's colour space comes from its own JSON, which the export writes beside every texture image: `SRGB`
(absent means true), unless its compression setting or pixel format forces linear, as the engine does. Where an
image has no JSON (a hand-made or renamed file, an older export), the name rule guesses. Nothing here imports from
the package.
"""

SRGB = "sRGB"
NON_COLOR = "Non-Color"

TEXTURE_TYPE = "Texture2D"

# The name rule, first match wins. The XingStar and matcap rules come before the suffix rule
# because both of those names also end in `_D`.
SRGB_SUFFIXES = ("_D", "_EM", "_Skin", "_HET")
XINGSTAR_DIFFUSE = "XingStar_D"
MATCAP_PREFIX = "T_MC_premake"

# Settings that force linear whatever `SRGB` says.
LINEAR_COMPRESSION = frozenset((
    "TC_Normalmap", "TC_Masks", "TC_Displacementmap", "TC_VectorDisplacementmap",
    "TC_DistanceFieldFont", "TC_HDR", "TC_HDR_Compressed", "TC_HalfFloat",
    "TC_SingleFloat", "TC_HDR_F32", "TC_BC7_HDR", "TC_EncodedReflectionCapture"))
LINEAR_PIXEL_FORMATS = frozenset((
    "PF_BC5", "PF_BC6H", "PF_FloatRGBA", "PF_FloatRGB", "PF_R16F", "PF_R32_FLOAT",
    "PF_G16", "PF_A32B32G32R32F"))


# ---------------------------------------------------------------------- texture JSONs

def texture_entry(data):
    """The `Texture2D` object of a texture JSON, or None.

    **Not the first object**: many files hold an `OodleTextureStorageProviderFactory`
    first, with no `Properties`.
    """
    if not isinstance(data, list):
        return None
    for entry in data:
        if isinstance(entry, dict) and entry.get("Type") == TEXTURE_TYPE:
            return entry
    return None


def srgb_of(entry):
    """`Properties.SRGB`; absent -> True (UE omits defaults)."""
    properties = entry.get("Properties") or {}
    if "SRGB" not in properties:
        return True
    return bool(properties["SRGB"])


def compression_of(entry):
    return (entry.get("Properties") or {}).get("CompressionSettings")


def pixel_format_of(entry):
    # The export writes it beside `Properties`, not inside; read both anyway.
    return entry.get("PixelFormat") or (entry.get("Properties") or {}).get("PixelFormat")


def forced_linear(entry):
    """The setting that forces linear, or None."""
    compression = compression_of(entry)
    if compression in LINEAR_COMPRESSION:
        return compression
    pixel_format = pixel_format_of(entry)
    if pixel_format in LINEAR_PIXEL_FORMATS:
        return pixel_format
    return None


def effective_colorspace(entry):
    """The colour space of one `Texture2D` object: linear when its settings force it, else its `SRGB`."""
    if forced_linear(entry):
        return NON_COLOR
    return SRGB if srgb_of(entry) else NON_COLOR


# -------------------------------------------------------------------------- name rule

def name_rule(stem):
    """The rule used when nothing else knows the texture."""
    if XINGSTAR_DIFFUSE in stem:
        return SRGB
    if stem.startswith(MATCAP_PREFIX):
        return NON_COLOR
    if stem.endswith(SRGB_SUFFIXES):
        return SRGB
    return NON_COLOR
