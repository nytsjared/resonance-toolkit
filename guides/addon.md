# Resonance Toolkit: add-on guide

Import Wuthering Waves characters, monsters, NPCs, weapons, bikes and mechs into Blender with their in-game look. Pose them, play their game animations with the effects, and render.

New here? Do [From game to first render](start.md) first. It takes you to a finished picture; this guide explains the rest.

## Contents

1. [What you need](#1-what-you-need)
2. [Install](#2-install)
3. [Import a character](#3-import-a-character)
4. [Change the look](#4-change-the-look)
5. [Pose](#5-pose)
6. [Play a game animation](#6-play-a-game-animation)
7. [Add single effects](#7-add-single-effects)
8. [Render](#8-render)
9. [Weapons](#9-weapons)
10. [Bikes and mechs](#10-bikes-and-mechs)
11. [Maps (Beta)](#11-maps-beta)
12. [Remove things](#12-remove-things)
13. [Update, move and share files](#13-update-move-and-share-files)
14. [Known limits](#14-known-limits)
15. [When something goes wrong](#15-when-something-goes-wrong)

## 1. What you need

- **Windows and Blender 5.3.** Other Blender versions are not supported. Use EEVEE for rendering. Cycles support is limited: some of the add-on's features don't work there.
- **[UEFormat 0.10.0](https://github.com/h4lfheart/UEFormat/releases/tag/v10)**, a free Blender extension by h4lfheart. The add-on does not run without it.
- **[Resonance Toolkit: Studio](https://github.com/nytsjared/resonance-toolkit-studio/releases)** and an installed copy of the game.
- **A graphics card that Blender 5.3 supports.** 8 GB of graphics memory is comfortable. With 4 GB, use simple scenes or render smaller pictures.
- **16 GB of memory** and several GB of disk space for the exported files.

## 2. Install

1. In Blender, open Edit ▸ Preferences ▸ Get Extensions. Click the arrow at the top right, choose **Install from Disk** and pick `ueformat-blender.zip`.
2. Do the same with the [Resonance Toolkit zip](https://github.com/nytsjared/resonance-toolkit/releases). Don't unzip it.
3. In the 3D view, press **N**. The add-on is on the **RK WuWa** tab.

The shader files are inside the add-on. You don't open or choose them.

**New versions:** the add-on can look for them and install them itself. See [Update the add-on](#update-the-add-on).

**The first time**, the Import panel shows a **Get Started** box. Press **Choose Export Folder** and pick your exports folder: the one the Studio shows at **Export into**. The box disappears when everything is set.

![The Import panel with the Get Started box](images/B-1.png)

## 3. Import a character

1. Start from an empty file, or from a scene you already prepared.
2. In the **Import** panel, press **Add Model** and type the character's name. Skins are listed by their in-game name.
3. Optional: press the tick beside Run Setup. This is **Check Export**. It tells you what is missing and where in the Studio to get it.
4. Press **Run Setup**.

When it is done, a line under the button shows the result. **A number of warnings is normal**, even 50 or more: most of them only say that a setting kept its default value. If the character looks right, you can ignore them. The button beside the line opens the full report.

The add-on makes a scene called `WW_Scene` with the light, colours and render settings the shaders need. Your own camera, objects and frame range are copied into it.

**A second character:** stay in `WW_Scene`, choose another model and press Run Setup again.

**A picture library (optional):** **Set Up Model Library…** builds tiles for every model you exported, so you can click instead of typing. It needs the thumbnails from the Studio's Essentials page.

![The Import panel after Run Setup, with the result line under the button](images/B-2.png)

## 4. Change the look

Select the character. The **Look** panel shows its name at the top and everything about its appearance.

| Control | What it does |
|---|---|
| **State** (the button under the name) | Other looks, buffs (temporary effects from the game, such as a glow), extra parts and special modes of this character. Looks replace each other; buffs can be combined. **Default** goes back |
| **Outlines** | The drawn lines around the character and the models its effects bring in. This only changes the viewport: a final render always has them |
| **Damage** | The damaged clothes, for characters that have them |
| **Lights: Scene** | Lets normal Blender lamps light the character as well |
| **Light** | The direction the main light comes from. Turn it with **Rotation** |
| **Own: Light** | Gives this character its own light direction |
| **Colors** | This character's own shadow, light and rim colours |
| **Face** | A different face shadow, and blush |
| **Wet** | Makes the character wet. It can also follow the rain of a map |
| **Tears** | Places tears on the face |
| **See-Through** | Eyes and brows showing through the hair |

A normal Blender **Sun does not change the main light**. Use the Light section instead. The [shader guide](shader.md) explains light and colours with pictures.

![The Look panel with the Light and Colors sections open](images/B-3.png)

## 5. Pose

1. Select the character. In the **Rig** panel, press **Generate Rig**. You get a normal Rigify control rig in Pose Mode.
2. For hair, ribbons or a tail: select the bones of one strand from top to tip, and press **Rig Bone Chain**.
3. For the face, open the **Face** panel. **Setup Face Panel** adds sliders. **Expression** picks a ready expression from the game.
4. Let hair and cloth settle: **Physics** panel ▸ **Bake Physics**, with **Still**.

**Monsters and NPCs** can have a rig too, when they have a human body: two arms, two legs, standing upright. Satoris and Scar are examples, and most NPCs. Select the model and press **Generate Rig**. For a model that walks on four legs, the Rig panel says that it can't have one. The face sliders are only for characters.

**Monsters, NPCs, weapons and hats** can have physics too. Select the model and open the **Physics** panel:

- When the game has physics settings for the model, the add-on uses them. For monsters and NPCs, export the model with the newest Studio.
- Most monsters and NPCs have none in the game. The add-on then estimates the settings from the model's bones, and the panel says **Estimated from the bones**.
- Under **Physics Groups** you can switch each part on or off and change its strength. **Single Cloth Bones** is off at first, because these bones are often armour or buttons.
- Without hair or cloth bones, there is no Physics panel.

**If hair cuts into the body**, raise **Margin** in **Bake Physics**, or open **Physics ▸ Collider ▸ Show Collider** and edit the body shape that the hair collides with. It is never rendered. If a strand gets caught on the body after a fast move, choose **Game Shapes** under **Collision** when you bake.

![A character with its generated rig, and the Rig and Face panels](images/B-4.png)

## 6. Play a game animation

Game animations play on the imported skeleton, not on the generated rig. If you made a rig, remove it first (Clean Up ▸ **Remove Rig**).

The clips (the game's animations) must be exported first: in the Studio, tick **All animations** under **Export options** before you export the character.

1. Select the character. In the **Animation** panel, press **Import Animation** and pick a clip. Tick **Set Frame Range to Clip** if you want the scene to be as long as the clip.
2. Press **Import Effects**. The clip's effects appear at the same moments as in the game.
3. Physics panel ▸ **Bake Physics** for the hair and cloth. If the panel says that the physics files are missing, export the character again with the newest Studio.

Big attacks can hold thousands of effect objects, so importing takes a while. **Scene ▸ Hide Effects** keeps the viewport smooth while you work.

![A clip with its effects, and the Animation and Blocks panels after Import Effects](images/B-5.png)

## 7. Add single effects

The **Blocks** panel adds one effect or one buff at a frame you choose.

- **Browse Effects…** shows the character's effects as pictures. Click one and set its start frame.
- **Browse States…** does the same for buffs and looks. A timed one gets its own start and length.
- **Browse Saved Blocks…** holds blocks you saved, for use on any character.

Every block has a row in the panel:

| Button | What it does |
|---|---|
| Eye | hides or shows it |
| Sphere | changes its strength, colour and transparency |
| Arrow | selects its handle, so you can move it in time in Blender's NLA editor (Nonlinear Animation) |
| Clock | changes its start frame and speed |
| Library | saves it for later |
| X | removes it |

An effect marked **◇** has a look that is not finished yet. It appears in flat magenta.

**Recipes** are ready combinations: **As in Game (State)…** plays a buff the way the game does, **Starter Look** goes back to the plain character, and **Save Preset…** and **Apply Preset…** store your own setup.

**Effect Tools** adds afterimages, trails and the dissolve effect.

## 8. Render

1. Set the picture size in Blender's Output properties.
2. Press **F12**.

- **The viewport looks simpler than the render.** Turn on **Scene ▸ Compositor** to see glow and glass while you work. It is slower.
- **After a change of size or camera**, press **Scene ▸ Update Scene** if the outlines look too thick or thin.
- **Test renders:** **Scene ▸ Draft (No Effects)** leaves out the effects and renders much faster. Turn it off for the final picture.
- **64 samples** are a good setting. Slight grain in glowing effects is normal.
- **Before a heavy render**, switch the viewport to Solid. This frees 1 to 1.5 GB of graphics memory.

![The Scene panel with the Colors section open](images/B-7.png)

## 9. Weapons

Select the character and open the **Weapon** panel.

- **Attach Weapon** puts an exported weapon in the character's hand.
- **Attach Terminal** adds the terminal the character carries.
- **Detach Weapon** takes it off again.

You can also import a weapon alone, like a character.

## 10. Bikes and mechs

Both need the game's names and icons: in the Studio, open **Essentials ▸ Shader assets and tables**, tick **Model names** and export.

**Bikes:** in the **Vehicle** panel, press **Import Vehicle**. Then choose **Wraps** (the paint design, for each part), **Accessories** and **Frame Parts**. **Default Effects** adds the bike's own light and smoke.

**Mechs:** in the **Mech** panel, press **Import Mech**. Choose one of the **Presets**, or change **Parts** one by one. Each part has its own paint colours; the arrow beside a part resets its paint.

![A mech, and the Mech panel with its presets, parts and paint colours](images/B-8.png)

## 11. Maps (Beta)

You can import a piece of the game's world with its lighting. This part is new: some surfaces will look wrong, imports take long, and large areas need a lot of memory. **Start small.**

1. In the Studio, open **Map export**, choose an area and export it. It uses the same exports folder as the other pages, unless you choose another one there.
2. In Blender, open the **Map (Beta)** panel and choose the map and section. A new export appears there by itself after a few seconds. If the list is empty, the panel tells you which folder it looks in.
3. Turn on **Import Only an Area** and place the box. **Open Map Window** shows the game's map under it.
4. Look at the memory estimate, then press **Import Map**.

After the import:

| Control | What it does |
|---|---|
| **Hour** and **Weather** | change the light, the sky and the fog |
| **Rain** | wet ground and ripples. Characters can follow it |
| **Fill Area** | adds the objects inside the box, if you only imported the ground |
| **Import Far Ring** (globe) | adds the towns and towers in the distance |
| **Grading** | the colour mood of the picture |
| **Shot ▸ Prepare Shot** | leaves out what the camera does not see, which saves memory |
| Trash icon | removes that piece of map |

**Match a character to the map:** in Look ▸ Colors, turn on **World**. The character then takes its light and colours from the place and hour.

**Single objects** such as a tree or a lamp: export them from the Studio's **World assets** page and add them with **Map Objects**.

![An imported map, and the Map panel](images/B-9.png)

## 12. Remove things

Everything is in the **Clean Up** panel, and each button asks first:

| Button | Removes |
|---|---|
| **Remove Rig** | the control rig |
| **Remove Animation** | the game clip and its face animation. Its effects stay |
| **Remove Clip Effects** | the effects of a clip |
| **Unkey Effects** | only the effects' keyframes |
| **Remove Model** | the whole character |

A single block is removed with the X on its row.

## 13. Update, move and share files

### Update the add-on

1. Save your file.
2. Open the **Updates** panel at the bottom of the RK WuWa tab and press **Check for Updates**. If Blender may not go online yet, press **Allow Online Access…** first.
3. When there is a new version, press **Update**. **What's New** opens its release page in your browser.
4. Restart Blender.

Your settings, your model library and your scenes stay. If something goes wrong, the old version stays and the panel says why.

The same buttons are in Edit ▸ Preferences ▸ Add-ons ▸ Resonance Toolkit. There you can also tick **Check for Updates Once a Day**. It is off at first. The add-on asks GitHub for the newest version and sends only your Blender version, nothing about you or your files.

**Version 1.0.0 doesn't have these buttons yet.** Install the new zip over it once, with **Install from Disk**.

### Older scenes, exports and other computers

- **Older scenes** keep their old shaders until you open them and press **Scene ▸ Refresh Materials**. It keeps your own changes.
- **After a game update:** export your characters again, and also **Essentials ▸ Shader assets and tables**.
- **You moved or renamed the export folder:** choose it again in Edit ▸ Preferences ▸ Add-ons ▸ Resonance Toolkit, with the folder button in the **Export** row. The open scene finds its pictures there, and older scenes do the same when you open them.
- **Rendering on another computer:** use File ▸ External Data ▸ **Pack Resources** and save. The file then holds its textures and renders without the add-on.

### Install from the update address

This is another way: Blender's own update list shows new versions too. You don't need it if you use the Updates panel.

1. Open Edit ▸ Preferences ▸ Get Extensions ▸ **Repositories**, press **+** and choose **Add Remote Repository**.
2. Paste this address, tick **Check for Updates on Startup** and confirm. Blender may ask you to allow online access.

   ```
   https://github.com/nytsjared/resonance-toolkit/releases/latest/download/index.json
   ```

3. Search for **Resonance Toolkit** in Get Extensions and press **Install**.

Use the zip or the update address, not both. If you already installed the zip, uninstall it first. Blender keeps separate settings for the two, so choose your export folder again and set up the model library again if you use it.

## 14. Known limits

- Only Blender 5.3 and Windows. Made for EEVEE; Cycles support is limited.
- Some effects are not finished and appear in magenta. **Scene ▸ Placeholders ▸ Hide** hides them.
- Game clips do not play on the generated rig.
- The first time you pick a buff, it takes a while.
- Maps are a beta feature.
- A very heavy attack at 1920 x 1080 needs about 7 GB of memory and 4 to 5 GB of graphics memory.
- A game update can move files. Get the newest Studio when an export stops working.

## 15. When something goes wrong

| Problem | Try this |
|---|---|
| Run Setup does nothing | Read the line under the button. It names what is missing |
| Grey or black parts | Press **Check Export**. Textures are often shared with another character, which you need to export too |
| There are no clips to import | Export the character again in the Studio with **All animations** ticked |
| The light does not change | Turn the light in **Look ▸ Light**, not a Blender Sun |
| The render looks different from the viewport | Turn on **Scene ▸ Compositor** |
| Outlines are too thick | **Scene ▸ Update Scene** |
| Blender runs out of memory | Smaller picture, Solid viewport, **Draft** for tests, fewer effects |
| A button shows an error | Press Ctrl+Z. Open the text `WW_Errors` in the Text Editor |

**Reporting a problem:** open an issue on [GitHub](https://github.com/nytsjared/resonance-toolkit/issues). Say which Blender version, which character and which button, and add the text from `WW_Errors`.

## Credits and licence

Free software under the GPL, version 3 or later. The add-on contains no game textures, models or animations.

This is a fan project. It is not affiliated with or endorsed by Kuro Games.
