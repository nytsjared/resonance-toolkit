<p align="center"><img src="docs/thumbnail.png" alt="Resonance Toolkit: the same character as a grey wireframe and with the finished shader"></p>

# Resonance Toolkit

**A free Blender add-on for Wuthering Waves characters.** It imports them from your own copy of the game, builds shaders that follow the game's look, and gives you rigs, animations, effects and lighting to work with in EEVEE.

It is a fan project. It is not affiliated with or endorsed by Kuro Games.

## What it does

- **Characters, monsters, NPCs and weapons** with one button: materials, outlines, face shadows, eyes, hair and glass.
- **Light and colours you control:** light direction, day and night moods, wet look, Blender lamps, and a World file for maps.
- **Looks and buffs:** skins, second forms, damaged clothes, and glowing states from the game.
- **Animation:** the game's own clips with their faces and effects, or a Rigify rig for your own poses. Hair and cloth can be baked.
- **Bikes and mechs** with their paints, parts and presets.
- **Maps (Beta):** a piece of the game's world with its light and weather.

![a game animation with its effects](guides/images/R4.png)

![a mech with its own parts and paint colours](guides/images/R8.png)

## What you need

| | |
|---|---|
| Blender | **5.3**, with EEVEE. Cycles support is limited |
| System | Windows 10 or 11, 16 GB of memory, a graphics card with 8 GB of memory is comfortable |
| Game | an installed copy of Wuthering Waves |
| Export app | [Resonance Toolkit: Studio](https://github.com/nytsjared/resonance-toolkit-studio) |
| Blender extension | [UEFormat 0.10.0](https://github.com/h4lfheart/UEFormat/releases/tag/v10) by h4lfheart |

## Install

1. Download `resonance_toolkit-1.0.1.zip` from [Releases](https://github.com/nytsjared/resonance-toolkit/releases). Don't unzip it.
2. In Blender: Edit ▸ Preferences ▸ Get Extensions ▸ the arrow at the top right ▸ **Install from Disk**. Install UEFormat the same way.
3. Follow [From game to first render](guides/start.md).

The shader files are inside the add-on. Use the zip from Releases, not GitHub's green **Code** button.

## Guides

- [From game to first render](guides/start.md): the shortest way to a finished picture
- [The add-on](guides/addon.md): every panel, step by step
- [The shader](guides/shader.md): light, colours, outlines, materials
- [The Studio](https://github.com/nytsjared/resonance-toolkit-studio/blob/main/GUIDE.md): exporting from the game

## Known limits

- Some effects are not finished. They appear in flat magenta, and you can hide them.
- Game animations play on the imported skeleton, not on the generated rig.
- Maps are a beta feature: some surfaces look wrong, and large areas need a lot of memory.
- After a game update, some exports can fail until the Studio is updated. See [COMPATIBILITY.md](COMPATIBILITY.md).

## Problems and questions

Open an [issue](https://github.com/nytsjared/resonance-toolkit/issues). Say which Blender version, which character and which button, and add the text `WW_Errors` from Blender's Text Editor. Please don't upload game files.

## Use of AI

Most of the programming in this project was done by Claude, an AI model by Anthropic, under my direction. I made the decisions and checked the results in Blender against the game.

## Credits

- [UEFormat](https://github.com/h4lfheart/UEFormat) by h4lfheart, which reads the model and animation files.
- [FModel](https://github.com/4sval/FModel) by 4sval and its contributors, and the Wuthering Waves fork by EMIL, on which the Studio is built.

## Licence

[GPL-3.0-or-later](LICENSE). See also [THIRD_PARTY.md](addon/THIRD_PARTY.md).

The add-on contains no game textures, models or animations. Wuthering Waves and its characters belong to their owners.
