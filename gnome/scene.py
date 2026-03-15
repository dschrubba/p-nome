"""
gnome.scene
===========
Loads a G-NOME mission's assets and places them in the Panda3D scene graph.

Texture pipeline (from RENDER.R32 FUN_10003f0b decompile):
  1. Load 256-colour palette from G-NOME.BIN preloaded section at startup.
  2. For each MODL at resource index N, load the companion blob at N+1
     and call build_atlas(blob, palette) → UPPERCASE_FILENAME → Texture.
  3. Pass that atlas to ModlParser.parse() so opcode-46 filenames resolve.
  4. Opcode-61 inline bitmaps are decoded during MODL stream parsing using
     the same palette; ModlParser handles this internally.
"""

from __future__ import annotations
from typing import Dict, List, Set, Optional, Tuple

from panda3d.core import (
    NodePath, PandaNode,
    AmbientLight, DirectionalLight, LVector3f,
)

from .resource import ResourceManager, TYPE_MODL, TYPE_OB3D
from .textures import build_atlas
from .model    import ModlParser


class SceneLoader:
    """
    Instantiate with a ResourceManager, then call load_mission().
    """

    def __init__(self, resource_manager):
        # type: (ResourceManager) -> None
        self._rm      = resource_manager
        # Load the shared 256-colour palette once at startup
        self._palette = resource_manager.load_palette()
        self._parser  = ModlParser(
            palette        = self._palette,
            res_tex_loader = self._load_noop,
        )
        print('[scene] Palette loaded (%d entries)' % len(self._palette))

    @staticmethod
    def _load_noop(res_id):
        return None

    # ------------------------------------------------------------------
    # Atlas builder: loads resource N+1 and decodes inline bitmaps.
    # ------------------------------------------------------------------
    def _build_atlas_for(self, modl_rid):
        # type: (int) -> Dict[str, object]
        tex_rid = modl_rid + 1
        try:
            rec = self._rm.record(tex_rid)
        except Exception:
            return {}
        rtype, slot, offset, size = rec
        if size == 0 or rtype == 0:
            return {}
        try:
            data  = self._rm.load(tex_rid)
            atlas = build_atlas(data, self._palette)
            return atlas
        except Exception as e:
            print('[scene] atlas build failed for rid %d: %s' % (tex_rid, e))
            return {}

    # ------------------------------------------------------------------
    # Mission loading
    # ------------------------------------------------------------------
    def load_mission(self, slots, parent):
        # type: (List[int], NodePath) -> NodePath
        """
        Load all MODL/OB3D resources from the given data-file slots and
        attach them to *parent*.
        """
        slot_set   = set(slots)
        root       = parent.attachNewNode('mission_root')
        modl_rids  = self._rm.find_by_type(TYPE_MODL, TYPE_OB3D)
        modl_count = 0
        tex_hit    = 0
        tex_miss   = 0

        for rid, rtype, slot, offset, size in modl_rids:
            if slot not in slot_set:
                continue
            try:
                data  = self._rm.load(rid)
                atlas = self._build_atlas_for(rid)
                np    = self._parser.parse(
                    data,
                    name='res_%05d' % rid,
                    atlas=atlas,
                )
                np.reparentTo(root)
                modl_count += 1

                # Count textured vs untextured geometry nodes
                for child in np.findAllMatches('**'):
                    if child.hasTexture():
                        tex_hit += 1
                    else:
                        tex_miss += 1

            except Exception as e:
                print('[scene] skip res %d (slot %d): %s' % (rid, slot, e))

        print('[scene] Loaded %d models from slots %s  '
              '(textured: %d  untextured: %d)'
              % (modl_count, slots, tex_hit, tex_miss))
        return root

    # ------------------------------------------------------------------
    # Sky
    # ------------------------------------------------------------------
    @staticmethod
    def make_sky(base, sky_colour=(0.4, 0.6, 0.9, 1.0)):
        base.win.setClearColor(sky_colour)


# ---------------------------------------------------------------------------
# Lighting
# ---------------------------------------------------------------------------
def setup_lighting(render):
    ambient = AmbientLight('ambient')
    ambient.setColor((0.45, 0.45, 0.50, 1))
    render.setLight(render.attachNewNode(ambient))

    sun = DirectionalLight('sun')
    sun.setDirection(LVector3f(-0.5, -0.8, -1.0))
    sun.setColor((1.0, 0.95, 0.85, 1))
    render.setLight(render.attachNewNode(sun))
