# Changelog

## 1.0.1

- **Updates:** the add-on can look for a new version and install it. The buttons are in the new **Updates** panel and in the Preferences. A daily check is possible, but off at first.
- **Model library:** its buttons are now called **Check Model Library** and **Update Library**. The shelf shows the new models by itself after an update; you don't have to press its Refresh any more.
- **Moved export folder:** when you move or rename the folder and choose it again, older scenes find their pictures there.
- **Messages** say what to do in Resonance Toolkit: Studio, not in FModel.
- **Map import:** a mineral material no longer stops the import with "substring not found". A material that can't be set up is skipped and reported, and the rest of the map is imported.
- **Map brightness:** interiors such as Order of the Deep were far too bright, with white floors, pillars and walls. Import the map again after the update; a new export isn't needed.
- **Map Effects:** floating dust shows as small specks, not as white squares. It doesn't move yet.
- **Map sky:** clouds, moon, stars and sky reflections that were missing from every export are now part of **Essentials ▸ Shader assets and tables**. Export it once more after the update.
- **Map panel:** the list updates by itself after an export, and it says what to do when it is empty. A folder in **File** gets a clear message.
- **Import Effects:** clips with many particle effects import much faster, and the progress bar keeps moving.
- **Physics for monsters, NPCs, weapons and hats:** **Bake Physics** now works on them too. It uses the game's settings where the game has them. For the other models it estimates them from the bones, and the panel says so.
- **Bake Physics, Body Mesh collision:** after a fast move, some hair and cloth stayed stuck beside a collar or a skirt edge. It now goes back to its place.
- **Physics panel:** it now says when the export has no physics files, instead of hiding.
- **Rig:** posing both sides together works now (X-Axis Mirror and Paste Flipped). Before, the other arm or leg moved the opposite way. This needs a new rig: press **Remove Rig**, then **Generate Rig**. Poses that you keyed on the right side of an old rig don't fit the new one.
- **Rig for monsters and NPCs:** **Generate Rig** now also works on monsters and NPCs with a human body, such as Satoris. For the others, the Rig panel says that they can't have one.
- **Monsters:** Satoris' face is no longer red.
- **Attack effects:** effects that the game keeps in the tables of a game mode or of a character's second form are found too.

## 1.0.0

The first public release.

- Import of characters, monsters, NPCs, weapons, bikes and mechs from Resonance Toolkit: Studio exports.
- Shaders for characters, effects and scenes, included in the add-on.
- Looks, buffs, damaged clothes and wet look.
- Game animations with faces and effects, a Rigify rig, face sliders, hair and cloth baking.
- Map import (Beta).
