# A51-Explorer

A desktop tool that helps you analyze Area 51 on PS2. Load two builds of the game and compare them side by side to see what was added, cut or changed.

![Comparing one map between a prototype and the release](screenshots/maps.png)

With it you can:

- Look through the game's textures, sounds, models, maps and other files
- See what exists in only one build, what changed and what is identical
- Find every difference on a map, marked with red arrows
- Play sounds from both builds and save them as WAV

No game files are included. You need your own extracted copies of the discs. The tool only reads them and never changes them.

## Screenshots

**Maps**: step through every difference. A solid arrow means only in this build, a hollow one means missing here.

![One difference on a map, highlighted on both sides](screenshots/map-difference.png)

**Textures**

![A force field texture that differs between two builds](screenshots/textures.png)

**Models**

![A reception desk with end posts in one build and without them in the other](screenshots/models.png)

**Audio**

![The same voice line at a different volume in each build](screenshots/audio.png)

## Setup

1. Install Python 3 (tested with 3.15 on Windows 11).
2. In this folder, run `python -m pip install -r requirements.txt`.
3. Start `Start A51-Explorer.bat`, or run `python explorer.py`.

## Adding your builds

1. Extract each disc image to its own folder. The folder should hold `SYSTEM.CNF`, and `.DFS` files there or in subfolders.
2. Click **Add build folder…** and pick it. If several builds sit in one folder, pick that folder to add them all.
3. Choose a build for A and one for B, then click **Compare these two**.

Each build is named after its folder. **Edit** beside a build renames it, changes its folder or removes it from the list. The list is saved in `builds.json` next to the tool, and your game files stay where they are.

The first time you compare a build, the tool reads the whole disc, which takes about a minute. The result is kept in `cache` and is redone if the files change.

## Controls

- **Space**: flip between A and B
- **Maps**: drag to look, W A S D to fly, Q / E down / up, Shift for speed
- **Models**: drag to orbit, right-drag to pan, wheel to zoom

## Limits

- Tested with three prototypes and the European release. Other PS2 builds may work, but have not been tried.
- PS2 movies (`.PSS`) are compared but not played.
- `FACETEST.AUDIOPKG` uses an older audio format that is not decoded.

## Credits

The file formats were worked out with help from the published Area 51 source code at [ProjectDreamland/area51](https://github.com/ProjectDreamland/area51).

This is an unofficial fan project, not connected to the makers or owners of Area 51.

## License

The tool's code is under the [MIT License](LICENSE). It does not cover Area 51 itself or the game content shown in the screenshots.
