"""
G-NOME Port — Test Renderer
============================
Renders Mission 1-1 "Renegade Mercs" geometry from the original G-NOME files.

Configuration: gnome.ini (next to this file)
    [game]
    data_dir = G:\\path\\to\\G-NOME

Usage:
  ppython main.py            — terrain + units (default)
  ppython main.py terrain    — terrain only  (slot 005)
  ppython main.py units      — units only    (slots 010 019 020)
  ppython main.py unit010    — Union_Sentry only
  ppython main.py unit019    — Merc_Sentry only
  ppython main.py unit020    — Merc_TacDef only

Controls:
  WASD          — fly forward / backward / strafe
  Q / E         — fly down / up
  RMB + drag    — look around
  Scroll        — adjust fly speed
  Z             — toggle wireframe
  X             — toggle lighting (lit ↔ flat-unlit)
  ESC           — quit

Confirmed by full decompile comparison (RENDER.R32 + RWL20.DLL):
  - CTM math is correct (RwTransformPoint formula verified against LMatrix4f.xform)
  - All stream word-advance counts verified against dispatch table (DAT_10037050)
  - TransformBegin/End push-pop semantics verified against FUN_1001bdb0/FUN_1001bdd0
  - Vertex (op59): 3 raw words (x,y,z)
  - VertexExt (op60): 7 words (x,y,z,0x12,u,v,0x14) — positions used, UVs skipped
    (game uses texture projection, not per-vertex UV — confirmed by user)

Placement status:
  All geometry is in TILE-LOCAL space (±6 RW units).  The level script (slot 071)
  drives a stack-machine VM in RTLIB32.DLL that places tile instances at world
  coordinates (tile_x*12, 0, tile_z*12).  Until that VM is ported, all terrain
  tiles overlap at the origin and unit models have no world position.
  Geometry is correct; placement requires the script VM.
"""

import sys

from panda3d.core import loadPrcFileData
loadPrcFileData('', """
    window-title  G-NOME Port
    win-size      900 600
    sync-video    #f
    show-frame-rate-meter #t
""")

from direct.showbase.ShowBase import ShowBase
from panda3d.core import AntialiasAttrib, RenderModeAttrib
from direct.gui.OnscreenText import OnscreenText
from panda3d.core import TextNode

from gnome.config   import get_game_dir
from gnome.resource import ResourceManager
from gnome.scene    import SceneLoader, setup_lighting
from gnome.camera   import FreeFlyCamera

# ---------------------------------------------------------------------------
SLOT_TERRAIN = 5
SLOT_UNITS   = [10, 19, 20]

_mode = sys.argv[1].lower() if len(sys.argv) > 1 else 'all'
MODE_MAP = {
    'all':     ([SLOT_TERRAIN] + SLOT_UNITS,  'Terrain + Units'),
    'terrain': ([SLOT_TERRAIN],               'Terrain (slot 005)'),
    'units':   (SLOT_UNITS,                   'Units (010/019/020)'),
    'unit010': ([10],                          'Union_Sentry (010)'),
    'unit019': ([19],                          'Merc_Sentry (019)'),
    'unit020': ([20],                          'Merc_TacDef (020)'),
}
if _mode not in MODE_MAP:
    print('Unknown mode %r  |  valid: %s' % (_mode, ' '.join(sorted(MODE_MAP))))
    sys.exit(1)

SLOTS, MODE_LABEL = MODE_MAP[_mode]


class GNomeApp(ShowBase):
    def __init__(self):
        ShowBase.__init__(self)
        self.render.setAntialias(AntialiasAttrib.MAuto)

        # ------------------------------------------------------------------
        # Resource + scene
        # ------------------------------------------------------------------
        try:
            game_dir = get_game_dir()
        except FileNotFoundError as e:
            print('[main] FATAL — %s' % e)
            sys.exit(1)
        print('[main] Game data: %s' % game_dir)
        print('[main] Mode: %s  Slots: %s' % (MODE_LABEL, SLOTS))

        try:
            rm = ResourceManager(game_dir)
        except Exception as e:
            print('[main] FATAL — %s' % e)
            sys.exit(1)

        sky = (0.53, 0.68, 0.90, 1.0) if SLOT_TERRAIN in SLOTS else (0.08, 0.08, 0.12, 1.0)
        SceneLoader.make_sky(self, sky_colour=sky)

        loader_obj = SceneLoader(rm)
        self._scene_root, bounds = loader_obj.load_mission(SLOTS, self.render)

        nc = sum(1 for _ in self._scene_root.findAllMatches('**'))
        print('[main] Scene graph: %d nodes' % nc)

        # ------------------------------------------------------------------
        # Lighting
        # ------------------------------------------------------------------
        setup_lighting(self.render)
        self._lit = True

        # ------------------------------------------------------------------
        # Camera
        # ------------------------------------------------------------------
        scene_center = scene_radius = None
        if bounds is not None:
            scene_center, scene_radius = bounds
        self._cam_ctl = FreeFlyCamera(self,
                                      scene_center=scene_center,
                                      scene_radius=scene_radius)

        # ------------------------------------------------------------------
        # Render-mode toggles
        # ------------------------------------------------------------------
        self._wireframe = False
        self.accept('z', self._toggle_wireframe)
        self.accept('x', self._toggle_lighting)

        # ------------------------------------------------------------------
        # HUD
        # ------------------------------------------------------------------
        self._status_label = OnscreenText(
            text='', style=1,
            fg=(0.4, 1.0, 0.4, 1), scale=0.038,
            pos=(-1.28, -0.92),
            align=TextNode.ALeft,
            shadow=(0, 0, 0, 0.9),
            parent=self.aspect2d,
        )
        self._build_static_hud(scene_center, scene_radius)
        self._update_status()

    # ------------------------------------------------------------------
    def _toggle_wireframe(self):
        self._wireframe = not self._wireframe
        if self._wireframe:
            self.render.setRenderModeWireframe()
        else:
            self.render.setRenderModeFilled()
        self._update_status()

    def _toggle_lighting(self):
        self._lit = not self._lit
        if self._lit:
            setup_lighting(self.render)
        else:
            self.render.clearLight()
        self._update_status()

    def _update_status(self):
        wf  = '[WIRE]' if self._wireframe else '[fill]'
        lit = '[lit]'  if self._lit       else '[FLAT]'
        self._status_label.setText('Z=%s  X=%s' % (wf, lit))

    # ------------------------------------------------------------------
    def _build_static_hud(self, center, radius):
        lines = [
            'G-NOME Port  —  M1-1  [%s]' % MODE_LABEL,
            'WASD=fly  Q/E=up-dn  RMB=look  Scroll=speed  Z=wire  X=light  ESC=quit',
        ]
        if center is not None:
            lines.append('Scene  cx=%.1f cy=%.1f cz=%.1f  r=%.1f'
                         % (center.x, center.y, center.z, radius))
        if SLOT_TERRAIN in SLOTS:
            lines.append('Terrain: tile-local coords — world placement requires script VM')
        for i, t in enumerate(lines):
            OnscreenText(text=t, style=1,
                         fg=(1, 1, 0.2, 1), scale=0.034,
                         pos=(0.0, 0.95 - i * 0.05),
                         align=TextNode.ACenter,
                         shadow=(0, 0, 0, 0.8),
                         parent=self.aspect2d)


if __name__ == '__main__':
    GNomeApp().run()
