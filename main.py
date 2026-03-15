"""
G-NOME Port — Test Program
==========================
Loads Mission 1-1 "Renegade Mercs" from the original G-NOME game files
and renders it in an 800x600 Panda3D window with a free-fly camera.

Game data path is read from gnome.ini (next to this file):
    [game]
    data_dir = G:\\path\\to\\G-NOME

Usage:
  "C:\\Panda3D-1.10.16-x64\\python\\ppython.exe" main.py

Controls:
  WASD        — fly forward / backward / strafe
  Q / E       — fly down / up
  RMB + drag  — look around
  Scroll      — adjust flight speed
  ESC         — quit
"""

import sys

# Panda3D window configuration — must happen before ShowBase import
from panda3d.core import loadPrcFileData
loadPrcFileData("", """
    window-title  G-NOME Port (Test)
    win-size      800 600
    sync-video    #f
    show-frame-rate-meter #t
""")

from direct.showbase.ShowBase import ShowBase
from panda3d.core import AntialiasAttrib
from direct.gui.OnscreenText import OnscreenText
from panda3d.core import TextNode

from gnome.config   import get_game_dir
from gnome.resource import ResourceManager
from gnome.scene    import SceneLoader, setup_lighting
from gnome.camera   import FreeFlyCamera

# Mission slot numbers for Mission 1-1 "Renegade Mercs"
# Source: G-Nome 97R_L2A_2026-03-02.txt
MISSION_SLOTS = [5, 10, 19, 20]


class GNomeApp(ShowBase):
    def __init__(self):
        ShowBase.__init__(self)

        self.render.setAntialias(AntialiasAttrib.MAuto)

        # Resolve game data directory from gnome.ini
        try:
            game_dir = get_game_dir()
        except FileNotFoundError as e:
            print("[main] FATAL — %s" % e)
            sys.exit(1)

        print("[main] Game data: %s" % game_dir)

        # Open resource system
        try:
            self._rm = ResourceManager(game_dir)
        except Exception as e:
            print("[main] FATAL — could not open G-NOME.BIN: %s" % e)
            sys.exit(1)

        # Sky colour (desert biome)
        SceneLoader.make_sky(self, sky_colour=(0.45, 0.60, 0.85, 1.0))

        # Load mission geometry
        scene_loader = SceneLoader(self._rm)
        scene_root   = scene_loader.load_mission(MISSION_SLOTS, self.render)

        node_count = sum(1 for _ in scene_root.findAllMatches("**"))
        print("[main] Scene graph: %d nodes" % node_count)

        # Lighting
        setup_lighting(self.render)

        # Free-fly camera
        self._camera_ctl = FreeFlyCamera(self)

        # HUD
        self._setup_hud()

    def _setup_hud(self):
        lines = [
            "G-NOME Port  —  Mission 1-1: Renegade Mercs",
            "WASD = fly   Q/E = up/down   RMB = look   Scroll = speed   ESC = quit",
        ]
        for i, txt in enumerate(lines):
            OnscreenText(
                text=txt, style=1,
                fg=(1, 1, 0.2, 1), scale=0.04,
                pos=(0.0, 0.95 - i * 0.06),
                align=TextNode.ACenter,
                shadow=(0, 0, 0, 0.8),
                parent=self.aspect2d,
            )


if __name__ == "__main__":
    app = GNomeApp()
    app.run()
