# From game to first render

This page takes you from nothing installed to one finished picture. It uses three programs:

| Program | What it does |
|---|---|
| **Resonance Toolkit: Studio** | takes characters out of your own copy of the game |
| **Resonance Toolkit** (the add-on) | brings them into Blender with their shaders |
| **Blender 5.3** | where you pose, animate and render |

You need:

- Windows 10 or 11, and an installed copy of Wuthering Waves
- 16 GB of memory and several GB of free disk space
- an internet connection the first time you start the Studio

**Download these first:**

| Download | Which file |
|---|---|
| [Blender 5.3](https://www.blender.org/download/) | the Windows installer |
| [.NET 10 Desktop Runtime](https://dotnet.microsoft.com/download/dotnet/10.0) | "Desktop Runtime", x64. The Studio needs it to start |
| [UEFormat 0.10.0](https://github.com/h4lfheart/UEFormat/releases/tag/v10) | `ueformat-blender.zip` |
| [Resonance Toolkit](https://github.com/nytsjared/resonance-toolkit/releases) | the add-on zip |
| [Resonance Toolkit: Studio](https://github.com/nytsjared/resonance-toolkit-studio/releases) | the Studio zip |

## 1. Install

1. Install Blender and the .NET 10 Desktop Runtime.
2. Install **UEFormat** in Blender: Edit ▸ Preferences ▸ Get Extensions ▸ the arrow at the top right ▸ Install from Disk. Don't unzip it.
3. Install the **Resonance Toolkit** zip the same way.
4. Unzip **Resonance Toolkit: Studio** into its own folder.

## 2. Take a character out of the game

1. Start `FModel.exe` in the Studio's folder. It finds the game by itself in most cases. If it doesn't, pick the game's folder yourself. The Studio opens on its own; wait until the loading ring is gone.
2. Open **Characters**. The first time, the list takes a few minutes to build.
3. Click a character. At the bottom right, **Export into** shows where the files go. To change it, press the folder button beside it and choose a drive with enough space. Keep the path short, for example `D:\WuWa\Exports`: with a very long path, Windows can't open some map files.
4. Under **Export options**, tick **All animations** if you want to use the game's animations. It is off at first, because it takes several minutes. Then press **Export**, and wait until **Queue** at the top right says "empty".
5. Open **Essentials ▸ Shader assets and tables**. The Studio finds the add-on by itself, so install the add-on first. Don't change the ticks, and press **Export**. You do this once, and again after a game update. If no parts are shown, press **Change…** and choose `shader_assets.json` in the add-on's `data` folder. It is usually `%APPDATA%\Blender Foundation\Blender\5.3\extensions\user_default\ww_setup\data`.

![The Characters page: choose a character, check the export options at the bottom right, then press Export](images/ST-1.png)

## 3. Bring it into Blender

1. In the 3D view, press **N** and open the **RK WuWa** tab.
2. Under **Get Started**, press **Choose Export Folder** and pick the same `Exports` folder that the Studio shows at **Export into**.
3. Press **Add Model** and type the character's name.
4. Press **Run Setup** and wait for the line under the button. It often lists many warnings, even 50 or more. That is normal: if the character looks right, you can ignore them.

![The Import panel with the Get Started box](images/B-1.png)

## 4. Render

1. Add a camera with **Shift+A ▸ Camera**. If your file already had one, Run Setup kept it.
2. Turn the view until you like it, then press **Ctrl+Alt+Numpad 0** to move the camera there.
3. Press **F12** to render. Save the picture with **Image ▸ Save As**.

![A finished character, rendered in Blender](images/R1.png)

## If something fails

- **In the Studio:** see [Troubleshooting](https://github.com/nytsjared/resonance-toolkit-studio/blob/main/GUIDE.md#troubleshooting) in its guide.
- **In Blender:** see [When something goes wrong](addon.md#15-when-something-goes-wrong).

## Where to go next

- [The add-on guide](addon.md): posing, animations, effects, maps, bikes and mechs.
- [The shader guide](shader.md): light, colours, outlines and materials.
- [The Studio guide](https://github.com/nytsjared/resonance-toolkit-studio/blob/main/GUIDE.md): everything about exporting.

This is a fan project. It is not affiliated with or endorsed by Kuro Games. It contains no game files.
