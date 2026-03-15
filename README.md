# P-Nome
## Panda3D port of G-NOME
Port of **[G-NOME](https://en.wikipedia.org/wiki/G-Nome)** for **[Panda 3D](https://www.panda3d.org/)**. This project is purely intended as a proof-of-concept. It is meant to provide visual progress on reverse-engineering efforts. Main target is *understanding*, *extraction* and *conversion* of G-NOME game assets.

Thanks a lot to *Void* for providing G-NOME data format specifications.

## Prerequisites

- Panda3D 1.10.16 SDK
- Original G-NOME game files

## Run

```
git clone https://github.com/dschrubba/p-nome.git
cd G:\Panda3D\G-NOME
"C:\Path\To\Panda3D-1.10.16-x64\ppython.exe" main.py
```

## Controls

| Key | Action |
|-----|--------|
| W/S | Fly forward / backward |
| A/D | Strafe left / right |
| Q/E | Fly down / up |
| RMB + drag | Look around |
| Scroll wheel | Adjust fly speed |
| ESC | Quit |

## Project Structure

```
main.py          >> Panda3D app
gnome/
  __init__.py    >> Package marker
  resource.py    >> G-NOME.BIN parser + NNN file loader
  bitmap.py      >> Bitmap resource decoder → Panda3D Texture
  model.py       >> MODL bytecode interpreter → Panda3D NodePath
  scene.py       >> Mission assembler (loads all MODLs for given slots)
  camera.py      >> Free-fly WASD + mouse-look camera
```

## What is loaded (Mission 1-1 "Renegade Mercs")

| Slot | Content |
|------|---------|
| 005  | Desert terrain |
| 010  | Union Sentry mech |
| 019  | Merc Sentry mech |
| 020  | Merc TacDef mech |

## Known limitations (test program)

- Loading models and textures is broken
- no game logic, AI, physics, or scripting
- skybox is a solid colour (sky blue) — procedural sky pending
- texture path resolution (ReadTexture opcode 46) is incomplete;
  textures loaded by resource ID (opcode 61) work if the corresponding
  bitmap resource is in the same slot
- palette-indexed (8bpp) bitmaps render as greyscale until palette extraction
  is implemented
