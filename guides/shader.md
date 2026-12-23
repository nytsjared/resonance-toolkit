# Resonance Toolkit: shader guide

This guide is for artists. It explains how to change the light, the colours and the look of an imported character, and which material settings are safe to play with. You don't need to know how shaders work.

Most of it is done in the add-on's panels. Only [section 7](#7-change-a-material-by-hand) opens the Shader Editor.

## Contents

1. [How the look works](#1-how-the-look-works)
2. [The light direction](#2-the-light-direction)
3. [The four colours](#3-the-four-colours)
4. [Normal Blender lamps](#4-normal-blender-lamps)
5. [Outlines, rim and hair](#5-outlines-rim-and-hair)
6. [Face, wet look and states](#6-face-wet-look-and-states)
7. [Change a material by hand](#7-change-a-material-by-hand)
8. [The final picture: glow, tone and grading](#8-the-final-picture-glow-tone-and-grading)
9. [Recipes](#9-recipes)
10. [Limits](#10-limits)

## 1. How the look works

A realistic shader asks "how much light reaches this point?" and draws a smooth fade. This one is a **toon shader**. It splits the character into a **lit side** and a **shadow side**, with a thin coloured edge between them.

Three things decide the result:

1. **Where the light comes from** decides which side is lit.
2. **The scene's colours** decide how bright and which tint each side has.
3. **The material** decides the details: skin, cloth, metal, hair, eyes.

So if a picture feels wrong, change the light direction first, then the colours, and the material last.

![A finished character, rendered with the shader](images/R1.png)

## 2. The light direction

**Look ▸ Light** holds the main light. It is an empty object called `Light Direction`, not a Blender lamp. Only its rotation matters. Moving it does nothing.

- **Rotation** turns it. The arrow button selects it, and then **R** turns it in the viewport.
- **Own: Light** gives the selected character a light of its own. Use it when two characters stand in different light.

A **Blender Sun does not change the main light**.

| Light from | Good for |
|---|---|
| Front, slightly above | clear, friendly pictures. The least shadow |
| The side | the most shape. A good starting point |
| Behind | dramatic pictures. Mostly shadow, with a bright rim |

**The face is special.** Its shadow is drawn by hand for each angle, so that nose and cheeks always look clean. It follows the light when the light turns **around** the head, and barely changes when the light goes up or down.

## 3. The four colours

You find them in two places: **Scene ▸ Colors** for all characters, and **Look ▸ Colors** for one character.

| Colour | What it changes | Tip |
|---|---|---|
| **Ambient** | tints and brightens the whole character | leave it white unless the whole character should change |
| **Shadow** | the shadow side | a blue or purple grey looks better than pure grey |
| **Light** | the lit side | slightly warm for sun, slightly blue for moonlight |
| **Rim** | the bright edge around the character | use the colour of the light behind the character |

- **Own** (Look ▸ Colors) lets one character keep its own colours.
- **World** takes the colours from an imported map, for its place, hour and weather.
- With neither, the character follows the Scene panel.

**Starting points** you can type in as hex values:

| Mood | Shadow | Light | Rim |
|---|---|---|---|
| Neutral | `A6A6A6` | `FFFFFF` | `FFFFFF` |
| Sunset | `8A7A9E` | `FFD9B8` | `FFB37A` |
| Night | `5A668C` | `A9BCE6` | `8FB4FF` |

## 4. Normal Blender lamps

Turn on **Look ▸ Lights: Scene** to let point, spot and area lamps light the character. They are added on top of the main light, in the same toon style. Use them for a lantern, a neon sign or the glow of a weapon.

- Suns are ignored on purpose, because the main light already does that job.
- Each lamp needs some power and should be close to the character.

## 5. Outlines, rim and hair

**Outlines.** **Look ▸ Outlines** switches them. Their thickness follows the picture size, so a small test render and a big final render look the same. If they look wrong after you changed the size or the camera, press **Scene ▸ Update Scene**.

**The rim** is the bright line at the edge of the body. It appears only where the background is clearly further away, so it vanishes when a character stands right in front of a wall. Dark clothes can get a rim in a different tint. The game does this too.

**Hair shine** moves with the camera, not with the light. In a turntable it slides over the hair. That is correct.

**Eyes and brows through the hair:** they show softly through the fringe, as in the game. **Scene ▸ See-Through Opacity** sets how strongly.

![A face close-up: the eyes, the hair shine and the brows showing through the fringe](images/R7.png)

## 6. Face, wet look and states

- **Look ▸ Face:** **Custom** shadow replaces the normal face shadow with a ready-made one, for example for a dark, angry look. **Blush** adds colour to the cheeks. **Amount** at 0 shows none.
- **Look ▸ Wet:** **Wetness** goes from dry to soaked and can be animated. **Wet Darkness** sets how much darker wet clothes get.
- **Look ▸ Tears:** choose a type and place it. **Animate Growth** lets a tear run down the face.
- **State:** buffs and other looks change the materials for you: glowing hair, a hologram, a damaged outfit. You don't need to edit a material for these.

## 7. Change a material by hand

1. Select the part, for example the hair.
2. Open the **Shading** workspace.
3. Find the one large node. Its settings are sorted into groups you can open and close.

Your changes stay when you use **Scene ▸ Refresh Materials** later. Changing a **State** can overwrite the settings that the state uses.

### Safe to change

| Group | Setting | What it does |
|---|---|---|
| Colors | `SubsurfaceColor` | the colour of the shadow side |
| Colors | `SkinSubsurfaceColor` | the same for skin. A warmer red looks more alive |
| Colors | `EmissionColor` | the colour of glowing parts |
| Switches | `Emission` | turns the glow on or off |
| Parameters | `RampInt` | how strong the coloured edge between light and shadow is |
| Parameters | `ShadowWidth` | how soft that edge is. Small is sharp, large is soft |
| Parameters | `SpecStrength` | how strong the highlights are |
| Parameters | `NormalStrength` | how much small folds and details show |
| Matcap (a picture of a reflection, used for metal) | `MetalMatCapInt` | how strongly metal shines |
| Face emotions | `FaceBlushIntensity` | the blush |
| Env lights | `EnvIntensity` | how strongly Blender lamps light this part |

**Settings that start with a number** (`0_…` to `4_…`) belong to one area of the material, for example leather, cloth and metal in one outfit. Change one at a time to see which area it is.

**On the eyes,** `HeightLight_Color` tints the soft light in the iris, and `LightEmissiveInt` sets how bright the white highlight is.

### Better left alone

| Setting | Why |
|---|---|
| Everything under **Textures** and **Closures** | these bring in the character's own pictures |
| `IsFace`, `IsHair`, `UseRegionID` | they tell the shader which part it is. Wrong values give magenta or black areas |
| `ShadowProcess` | it moves the edge of the shadow. Turn the light instead |
| `Time` | it is driven by the scene |

If you got lost, select the character and press **Run Setup** for it again in an empty file, and compare.

![The large shader node in the Shader Editor. The coloured nodes on the left are the character's pictures](images/B-10.png)

## 8. The final picture: glow, tone and grading

After rendering, a few finishing steps run by themselves. You find them in the Properties editor, on the **Compositor & Effects** tab.

| Step | What it does | Useful setting |
|---|---|---|
| **Rim** | draws the bright edge | `Rim Intensity`, `Rim Width` |
| **Bloom** | the soft glow around bright parts | `Threshold` (higher means less glow), `Gain` (strength) |
| **Tonemap** | the game's contrast and colour curve | `Exposure` |
| **Distortion** | the air shimmer of some effects | leave it on |

- The viewport shows them only with **Scene ▸ Compositor** turned on.
- Leave Blender's **View Transform** on **Standard**. AgX and Filmic would change the colours a second time.
- With an imported map, **Map ▸ Grading** gives the picture the colour mood of that place.

## 9. Recipes

**Clean portrait.** Light from the side, about 45° up. Neutral colours. Rim intensity a little lower. Camera lens 85 mm.

**Night scene.** Light from behind. Night colours from section 3. Turn on **Lights: Scene** and put one warm lamp in front.

**Sunset.** Light low and from the side. Sunset colours. A bright, simple background so that the outline stays readable.

**Two characters.** Give each one **Own: Light**, so both faces get a good shadow.

**Turntable.** Rotate the camera, not the character. The light then stays where it is.

## 10. Limits

- The shader is made for **EEVEE** and Blender 5.3. Cycles support is limited.
- Some effects have no finished look yet and show in magenta.
- See-through effects get no rim.
- The bangs' shadow on the face shows only through the camera, not in the free viewport.
- It aims to look like the game. Small differences remain.

This is a fan project. It is not affiliated with or endorsed by Kuro Games. The shaders were made for Blender and contain no game textures.
