"""The game's colour grading table, built in numpy: a 32 x 32 x 32 table that turns the display curve's output into the
graded, display-encoded colour.

The game builds this table every frame from the scene's grading settings and a 256 x 16 colour strip (16 slices of a
16-cube, in sRGB-encoded space). The steps, in order, on the curve's linear output:

* white balance (temperature and tint), then into the wide working gamut, with the gamut expansion of bright,
  saturated colours;
* colour correction in three ranges (shadows, midtones, highlights), each the global value times the range's own
  (saturation, contrast, gamma, gain, offset), clamped to [0, 1] and blended by luminance; then a last group with no
  ranges;
* blue correction and back to sRGB primaries, the sRGB encode;
* the strip lookup: `sum(w * strip(enc)) + (1 - sum(w)) * enc`, one weight per strip (its intensity);
* back to linear sRGB, then the 1/2.2 display encode, and the factor 1/1.05 the display stage multiplies back.

The grid is the inverse of the display stage's log encode, so a table cell holds the graded colour of the curve output
that maps to it. Nothing here touches Blender: `map_grading` reads the strips and writes the image.

Settings are UE post-process names (`ColorGamma`, `ColorGammaShadows`, `WhiteTemp`, ...); a vector setting is
[x, y, z, w] (w multiplies x, y and z, or adds to them for an offset), a scalar one a float.
"""

import numpy as np

SIZE = 32
WIDTH = SIZE * SIZE                                    # the image: 32 slices of 32 x 32 side by side

LUMA_AP1 = np.array([0.272228717803955078125, 0.674081742763519287109375, 0.053689517080783843994140625])

VECTOR_FIELDS = tuple(
    "Color%s%s" % (kind, part) for part in ("", "Shadows", "Midtones", "Highlights")
    for kind in ("Saturation", "Contrast", "Gamma", "Gain", "Offset"))
SCALAR_FIELDS = ("WhiteTemp", "WhiteTint", "ColorCorrectionShadowsMax", "ColorCorrectionHighlightsMin",
                 "BlueCorrection", "ExpandGamut")
FIELDS = VECTOR_FIELDS + SCALAR_FIELDS

DEFAULTS = {name: ([0.0, 0.0, 0.0, 0.0] if name.startswith("ColorOffset") else [1.0, 1.0, 1.0, 1.0])
            for name in VECTOR_FIELDS}
DEFAULTS.update({"WhiteTemp": 6500.0, "WhiteTint": 0.0, "ColorCorrectionShadowsMax": 0.09,
                 "ColorCorrectionHighlightsMin": 0.5, "BlueCorrection": 0.6, "ExpandGamut": 1.0})

DISPLAY_GAMMA = 0.4545454680919647216796875           # the output exponent (1 / 2.2)
OUTPUT_SCALE = 0.95238101482391357421875              # 1 / 1.05: the display stage multiplies by 1.05


def defaults():
    """The engine's grading settings: the game's neutral grade with no strip."""
    return {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}


def value_of(raw):
    """A setting as stored in a game JSON ({"X", "Y", "Z", "W"} or a number) as [x, y, z, w] or a float; None when it
    is neither."""
    if isinstance(raw, dict):
        return [float(raw.get(k, 1.0 if k == "W" else 0.0)) for k in ("X", "Y", "Z", "W")]
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def own_fields(settings):
    """{name: value} of the grading settings a post-process block sets (those with their override flag on)."""
    found = {}
    for name in FIELDS:
        if settings.get("bOverride_" + name) and name in settings:
            value = value_of(settings[name])
            if value is not None:
                found[name] = value
    return found


# ------------------------------------------------------------------- maths helpers

def _exp2(x):
    return np.exp2(x)


def _log2(x):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.log2(x)


def srgb_encode(x):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(x < 0.00313066993840038776397705078125, x * 12.92,
                        _exp2(_log2(x) * 0.4166666567325592041015625) * 1.05499994754791259765625
                        - 0.054999999701976776123046875)


def srgb_decode(x):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(x > 0.040449999272823333740234375,
                        _exp2(_log2(x * 0.94786727428436279296875 + 0.0521326996386051177978515625)
                              * 2.400000095367431640625),
                        x * 0.077399380505084991455078125)


def _bilinear(tex, u, v):
    """Linear filter with clamped edges, texel centres at (i + 0.5) / N."""
    height, width = tex.shape[:2]
    x = u * width - 0.5
    y = v * height - 0.5
    x0 = np.floor(x)
    y0 = np.floor(y)
    fx = (x - x0)[..., None]
    fy = (y - y0)[..., None]
    x0i = np.clip(x0.astype(int), 0, width - 1)
    x1i = np.clip(x0.astype(int) + 1, 0, width - 1)
    y0i = np.clip(y0.astype(int), 0, height - 1)
    y1i = np.clip(y0.astype(int) + 1, 0, height - 1)
    top = tex[y0i, x0i] * (1 - fx) + tex[y0i, x1i] * fx
    bottom = tex[y1i, x0i] * (1 - fx) + tex[y1i, x1i] * fx
    return top * (1 - fy) + bottom * fy


def _to_hsv(red, green, blue):
    """(hue in sextants, saturation, value), worked out in float32 as the game does. The hue is not wrapped: a red-max
    colour with more blue than green gives a hue in [-1, 0). The division is a multiply by the reciprocal, which decides
    the case where red and blue are both the largest."""
    f32 = np.float32
    red, green, blue = red.astype(f32), green.astype(f32), blue.astype(f32)
    top = np.maximum(red, np.maximum(green, blue))
    spread = top - np.minimum(red, np.minimum(green, blue))
    with np.errstate(divide="ignore", invalid="ignore"):
        inverse = (f32(1.0) / np.where(spread != 0, spread, f32(1.0)).astype(f32)).astype(f32)
        saturation = np.where(spread != 0, spread * (f32(1.0) / np.where(top != 0, top, f32(1.0)).astype(f32)),
                              f32(0.0))
        hue = np.where(red == top, (green - blue) * inverse,
                       np.where(green == top, (blue - red) * inverse + f32(2.0),
                                np.where(blue == top, (red - green) * inverse + f32(4.0), f32(0.0))))
    hue = np.where(spread != 0, hue, f32(0.0))
    return hue.astype(np.float64), saturation.astype(np.float64), top.astype(np.float64)


def _from_hsv(shift, hue, saturation, value):
    turned = shift + hue
    sector = np.floor(turned)
    f = turned - sector
    p = 1.0 - saturation
    q = 1.0 - f * saturation
    t = 1.0 - (1.0 - f) * saturation
    one = np.ones_like(turned)
    picks = [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4]
    red = np.select(picks, [one, q, p, p, t], one)
    green = np.select(picks, [t, one, one, q, p], p)
    blue = np.select(picks, [p, p, t, one, one], q)
    return red * value, green * value, blue * value


def _correct(colour, luma, scale, saturation, contrast, gamma, gain, offset):
    x = np.maximum(0.0, saturation * (colour - luma[..., None]) + luma[..., None])
    x = _exp2(contrast * _log2(x * 5.5555553436279296875)) * 0.180000007152557373046875
    x = _exp2(_log2(x) * (1.0 / gamma))
    return np.clip(scale * (offset + gain * x), 0.0, 1.0)


def _range(rows, part, colour, luma, scale):
    """One range's correction: the global values times the range's own (the w of each multiplies its x, y, z)."""
    def times(kind):
        a, b = np.asarray(rows["Color" + kind], float), np.asarray(rows["Color" + kind + part], float)
        return a[:3] * b[:3] * (a[3] * b[3])
    a, b = np.asarray(rows["ColorOffset"], float), np.asarray(rows["ColorOffset" + part], float)
    offset = a[:3] + b[:3] + (a[3] + b[3])
    return _correct(colour, luma, scale, times("Saturation"), times("Contrast"), times("Gamma"), times("Gain"), offset)


def white_balance_matrix(temperature, tint):
    """The white balance as a 3 x 3 on linear sRGB: the scene white at `temperature` (K) and `tint` moved to the standard daylight white."""
    t = np.float32(temperature)
    tint = np.float32(tint)
    scaled = t * 1.00055634975433349609375
    if scaled <= 7000.0:
        daylight_x = ((((2967800.0 - (4604438528.0 / t)) / scaled) + 99.1100006103515625) / scaled
                      + 0.24406300485134124755859375)
    else:
        daylight_x = ((((1901800.0 - (2005284352.0 / t)) / scaled) + 247.4799957275390625) / scaled
                      + 0.23703999817371368408203125)
    u = ((((t * 1.2864121856637211749330163002014e-07) + 0.00015411825734190642833709716796875) * t
          + 0.860117733478546142578125)
         / (((t * 7.0814513719597016461193561553955e-07) + 0.0008424202096648514270782470703125) * t + 1.0))
    v = ((((t * 4.2048167614439080352894961833954e-08) + 4.2280626075807958841323852539062e-05) * t
          + 0.317398726940155029296875)
         / ((1.0 - (t * 2.8974181986995972692966461181641e-05)) + ((t * t) * 1.6145605741257895715534687042236e-07)))
    denominator = ((u * 2.0) + 4.0) - (v * 8.0)
    planck_x = (u * 3.0) / denominator
    planck_y = (v * 2.0) / denominator
    below = t < 4000.0
    length = 1.0 / np.sqrt(u * u + v * v)
    step = tint * 0.0500000007450580596923828125
    tinted_u = u - ((step * v) * length)
    tinted_v = ((step * u) * length) + v
    tinted_d = (4.0 - (tinted_v * 8.0)) + (tinted_u * 2.0)
    x = (((tinted_u * 3.0) / tinted_d) - planck_x) + (planck_x if below else daylight_x)
    y = (((tinted_v * 2.0) / tinted_d) - planck_y) + (
        planck_y if below else (((daylight_x * 2.86999988555908203125) + (-0.2750000059604644775390625))
                                - ((daylight_x * daylight_x) * 3.0)))
    y = max(y, 1.0000000133514319600180897396058e-10)
    big_x = x / y
    big_z = ((1.0 - x) - y) / y
    # Bradford cone responses of the source white against the standard daylight white.
    cone_l = 0.941379249095916748046875 / (-0.16140000522136688232421875 * big_z
                                           + ((big_x * 0.89509999752044677734375) + 0.2664000093936920166015625))
    cone_m = 1.04043638706207275390625 / (0.0366999991238117218017578125 * big_z
                                          + (1.71350002288818359375 - (big_x * 0.750199973583221435546875)))
    cone_s = 1.08976650238037109375 / (1.02960002422332763671875 * big_z
                                       + ((big_x * 0.0388999991118907928466796875) + (-0.06849999725818634033203125)))
    m_scaled = (cone_m * -0.750199973583221435546875, cone_m * 1.71350002288818359375,
                cone_m * 0.0366999991238117218017578125)
    s_scaled = (cone_s * 0.0388999991118907928466796875, cone_s * -0.06849999725818634033203125,
                cone_s * 1.02960002422332763671875)
    inverse_rows = ((0.883457362651824951171875, 0.2629349231719970703125, -0.1593006551265716552734375,
                     -0.14705429971218109130859375, 0.15996269881725311279296875),
                    (0.3869564831256866455078125, 0.115166135132312774658203125, -0.06977407634258270263671875,
                     0.518360316753387451171875, 0.049291200935840606689453125),
                    (-0.0076340395025908946990966796875, -0.0022720457054674625396728515625,
                     0.00137653225101530551910400390625, 0.0400427989661693572998046875,
                     0.968486726284027099609375))
    adapted = []                                            # 3 rows x 3 columns, XYZ side
    for a, b, c, d, e in inverse_rows:
        adapted.append((e * s_scaled[0] + (d * m_scaled[0] + cone_l * a),
                        e * s_scaled[1] + (d * m_scaled[1] + cone_l * b),
                        e * s_scaled[2] + (d * m_scaled[2] + cone_l * c)))
    rgb_to_xyz = ((0.41245639324188232421875, 0.21267290413379669189453125, 0.01933390088379383087158203125),
                  (0.3575761020183563232421875, 0.715152204036712646484375, 0.119191996753215789794921875),
                  (0.180437505245208740234375, 0.072175003588199615478515625, 0.950304090976715087890625))
    columns = []                                            # per input channel: the XYZ of that primary, adapted
    for row in adapted:
        columns.append(tuple(row[2] * rgb_to_xyz[j][2] + (row[1] * rgb_to_xyz[j][1] + row[0] * rgb_to_xyz[j][0])
                             for j in range(3)))
    # columns[k][j]: adapted row k (X, Y, Z) for input channel j
    xyz_to_rgb = ((3.2409698963165283203125, -1.53738319873809814453125, -0.4986107647418975830078125),
                  (-0.96924364566802978515625, 1.875967502593994140625, 0.0415550582110881805419921875),
                  (0.055630080401897430419921875, -0.2039769589900970458984375, 1.05697154998779296875))
    matrix = np.zeros((3, 3))
    for i, w in enumerate(xyz_to_rgb):
        for j in range(3):
            matrix[i, j] = w[0] * columns[0][j] + w[1] * columns[1][j] + w[2] * columns[2][j]
    return matrix


SRGB_TO_AP1 = np.array([[0.613191545009613037109375, 0.3395121395587921142578125, 0.0473663508892059326171875],
                        [0.070206917822360992431640625, 0.916335761547088623046875, 0.013450006954371929168701171875],
                        [0.02061887271702289581298828125, 0.10956729948520660400390625, 0.869606792926788330078125]])
AP1_TO_SRGB = np.array([[1.70505154132843017578125, -0.621790587902069091796875, -0.0832584798336029052734375],
                        [-0.130257189273834228515625, 1.14080274105072021484375, -0.0105485282838344573974609375],
                        [-0.0240032784640789031982421875, -0.12896876037120819091796875, 1.15297186374664306640625]])
WIDE_TO_AP1 = np.array([[1.3704128265380859375, -0.3292913138866424560546875, -0.06368283927440643310546875],
                        [-0.083434261381626129150390625, 1.09709084033966064453125, -0.010861567221581935882568359375],
                        [-0.02579325996339321136474609375, -0.09862564504146575927734375, 1.20369446277618408203125]])
BLUE_FIX = np.array([[0.9386394023895263671875, -4.540197551250457763671875e-09, 0.06136064231395721435546875],
                     [6.775371730327606201171875e-08, 0.83079421520233154296875, 0.1692059040069580078125]])
BLUE_FIX_INVERSE = np.array(
    [[1.06537473201751708984375, 1.451815478503704071044921875e-06, -0.065371036529541015625],
     [-2.57161445915699005126953125e-07, 1.20366346836090087890625, -0.203667700290679931640625],
     [1.86264514923095703125e-08, 2.09547579288482666015625e-08, 0.99999964237213134765625]])


def _apply(matrix, colour):
    return np.einsum("ij,...j->...i", matrix, colour)


# ------------------------------------------------------------------- the table

def grid(size=SIZE):
    """The curve outputs the cells stand for, (size, size, size, 3) indexed [blue][green][red]: the inverse of the
    display stage's log encode at the texel centres."""
    i = np.arange(size, dtype=np.float64)
    centre = (i + 0.5) / size
    blue, green, red = np.meshgrid(i, centre, centre, indexing="ij")

    def linear(code):
        return _exp2(code) * 0.180000007152557373046875 - 0.00266771926544606685638427734375
    return np.stack([linear((red - 0.015625) * 14.4516124725341796875 - 6.0762462615966796875),
                     linear((green - 0.015625) * 14.4516124725341796875 - 6.0762462615966796875),
                     linear(blue * 0.451612889766693115234375 - 6.0762462615966796875)], -1)


def grade(linear, rows=None, strips=()):
    """The graded colour the table stores for curve outputs `linear` (..., 3). `rows`: the grading settings (missing
    ones take the engine's default); `strips`: [(strip (16, 256, 3) in [0, 1], top row first, weight)]."""
    settings = defaults()
    settings.update(rows or {})
    balanced = _apply(white_balance_matrix(settings["WhiteTemp"], settings["WhiteTint"]), linear)
    wide = _apply(SRGB_TO_AP1, balanced)
    luma = wide @ LUMA_AP1
    with np.errstate(divide="ignore", invalid="ignore"):
        chroma = wide / luma[..., None] - 1.0
    amount = ((1.0 - _exp2((luma * luma) * -4.0 * settings["ExpandGamut"]))
              * (1.0 - _exp2(np.sum(chroma * chroma, -1) * -4.0)))
    wide = (_apply(WIDE_TO_AP1, wide) - wide) * amount[..., None] + wide
    luma = wide @ LUMA_AP1
    scale, hue_shift = 1.0, 0.0
    shadows = _range(settings, "Shadows", wide, luma, scale)
    highlights = _range(settings, "Highlights", wide, luma, scale)
    midtones = _range(settings, "Midtones", wide, luma, scale)
    parts = []
    for corrected in (shadows, highlights, midtones):
        hue, saturation, value = _to_hsv(*np.moveaxis(corrected, -1, 0))
        parts.append((_from_hsv(hue_shift, hue, saturation, 1.0), value))
    (shadow_rgb, shadow_v), (high_rgb, high_v), (mid_rgb, mid_v) = parts
    low = np.clip(luma / settings["ColorCorrectionShadowsMax"], 0.0, 1.0)
    low = (low * low) * (3.0 - (low * 2.0))
    high = np.clip((luma - settings["ColorCorrectionHighlightsMin"])
                   / (1.0 - settings["ColorCorrectionHighlightsMin"]), 0.0, 1.0)
    high = (high * high) * (3.0 - (high * 2.0))
    middle = mid_v * (low - high)
    blended = np.stack([(high_rgb[c] * high_v) * high + (shadow_rgb[c] * shadow_v) * (1.0 - low) + middle * mid_rgb[c]
                        for c in range(3)], -1)
    luma = blended @ LUMA_AP1
    one = np.ones(3)
    last = _correct(blended, luma, scale, one, one, one, one, np.zeros(3))
    hue, saturation, value = _to_hsv(*np.moveaxis(last, -1, 0))
    graded = np.stack(_from_hsv(hue_shift, hue, saturation, value), -1)
    blue = settings["BlueCorrection"]
    fixed = np.stack([(_apply(BLUE_FIX[0:1], graded)[..., 0] - graded[..., 0]) * blue + graded[..., 0],
                      (_apply(BLUE_FIX[1:2], graded)[..., 0] - graded[..., 1]) * blue + graded[..., 1],
                      (-2.3283064365386962890625e-10 * graded[..., 1] + graded[..., 0] * -9.31322574615478515625e-10)
                      * blue + graded[..., 2]], -1)
    fixed = (_apply(BLUE_FIX_INVERSE, fixed) - fixed) * blue + fixed
    display_linear = np.maximum(0.0, _apply(AP1_TO_SRGB, fixed))
    encoded = srgb_encode(np.clip(display_linear, 0.0, 1.0))
    looked = encoded * (1.0 - sum(w for _s, w in strips))
    if strips:
        v = encoded[..., 1] * 0.9375 + 0.03125
        slice_at = encoded[..., 2] * 15.0
        slice_low = np.floor(slice_at)
        between = (slice_at - slice_low)[..., None]
        u = (slice_low + (encoded[..., 0] * 0.9375 + 0.03125)) * 0.0625
        for strip, weight in strips:
            low_tap = _bilinear(strip, u, v)
            high_tap = _bilinear(strip, u + 0.0625, v)
            looked = looked + ((high_tap - low_tap) * between + low_tap) * weight
    looked = np.maximum(6.1035199905745685100555419921875e-05, looked)
    linear_out = srgb_decode(looked)
    out = _exp2(DISPLAY_GAMMA * _log2(_apply(AP1_TO_SRGB, _apply(SRGB_TO_AP1, np.maximum(0.0, linear_out)))))
    return out * OUTPUT_SCALE


def build_volume(rows=None, strips=()):
    """The table, (32, 32, 32, 3) indexed [blue][green][red]. No strips: the game's neutral grade."""
    return grade(grid(), rows, strips)


def quantise(volume):
    """The values as the game stores them: ten bits, NaN as 0."""
    v = np.nan_to_num(np.asarray(volume, np.float64), nan=0.0)
    return np.floor(np.clip(v, 0.0, 1.0) * 1023.0 + 0.5) / 1023.0


def image_pixels(volume):
    """The table as the image's RGBA pixels, (32, 1024, 4) float32, bottom row first: pixel (32 b + r, row g)."""
    v = quantise(volume)
    pixels = np.ones((SIZE, WIDTH, 4), np.float32)
    pixels[:, :, :3] = np.transpose(v, (1, 0, 2, 3)).reshape(SIZE, WIDTH, 3)
    return pixels


def combined_strips(weighted):
    """[(key, weight)] with repeated keys added and zero weights dropped, in first-seen order."""
    total = {}
    for key, weight in weighted:
        if weight > 0.0:
            total[key] = total.get(key, 0.0) + weight
    return list(total.items())


def logenc(curve):
    """The display stage's lookup coordinate of a curve output (0..1 per channel)."""
    return np.clip(np.log2(np.asarray(curve, np.float64) + 0.00266771926544606685638427734375) / 14.0
                   + 0.61072695255, 0.0, 1.0)


def sample(volume, curve):
    """The display value the game shows for curve outputs `curve` (..., 3): a trilinear lookup times 1.05, at most 1."""
    position = logenc(curve) * (SIZE - 1)
    i0 = np.clip(np.floor(position).astype(int), 0, SIZE - 1)
    i1 = np.clip(i0 + 1, 0, SIZE - 1)
    t = position - np.floor(position)
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    r1, g1, b1 = i1[..., 0], i1[..., 1], i1[..., 2]
    tr, tg, tb = t[..., 0:1], t[..., 1:2], t[..., 2:3]

    def row(b, g):
        return volume[b, g, r0] * (1 - tr) + volume[b, g, r1] * tr
    near = row(b0, g0) * (1 - tg) + row(b0, g1) * tg
    far = row(b1, g0) * (1 - tg) + row(b1, g1) * tg
    return np.minimum((near * (1 - tb) + far * tb) * 1.05, 1.0)
