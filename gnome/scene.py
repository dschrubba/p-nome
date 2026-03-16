"""
gnome.scene
===========
Loads G-NOME mission geometry into the Panda3D scene graph.

Two rendering paths
───────────────────
1. TERRAIN (slot 005):
   Uses TileMapDecoder to read the preloaded segment of G-NOME.BIN and
   reconstruct the tile placement grid.  Each tile instance is placed at
   (col × 12, 0, row × 12) in RW2 space before the Y→Z conversion.
   The correct MODL variant is selected per tile via the v2 field.

   Confirmed binary layout (G-NOME.BIN preloaded types 0x14/0x15):
     Type 0x14 row:  header[7]=terrain_slot, array of type-0x15 rids
     Type 0x15 tile: v2 field selects MODL variant, y_px encodes row order
     Flat ground:    v2 0x8092-0x80A4 → MODL blocks 24-32 (scene 251)
     Cliff edge:     v2 0x8060/6C/79/85 → MODL blocks 0-3   (scene 500)

2. UNIT MODELS (slots 010/019/020):
   Block[0] (highest LOD) only; placed at world origin.

Coordinate system:
  RW2 is Y-up right-handed.  Panda3D is Z-up right-handed.
  Conversion: scene_root.setP(90)
  Effect: (rw_x, rw_y, rw_z) → panda (rw_x, -rw_z, rw_y)
"""

from __future__ import annotations
import hashlib
import os
import struct
from typing import Dict, List, Optional, Tuple

from panda3d.core import (
    NodePath, PandaNode, Point3,
    AmbientLight, DirectionalLight, LVector3f,
)

from .resource import ResourceManager
from .model    import ModlParser
from .tilemap  import TileMapDecoder

MODL_TAG = b'MODL'
MAX_UNIT_BLOCKS = 10   # slots with ≤ this many MODL blocks → LOD-only

INF = float('inf')


# ─────────────────────────────────────────────────────────────────────────────
# Lightweight bytecode pre-scanner (used for bounds-hash dedup of unit models)
# ─────────────────────────────────────────────────────────────────────────────
_QUICK_ARGS = {
    6:0, 7:0, 8:3, 13:1, 15:1, 16:0, 20:0, 21:0, 22:1,
    23:0, 24:0, 25:1, 26:0, 27:0, 28:1, 35:4, 44:3, 45:1,
    50:1, 51:0, 52:16, 53:0, 54:0, 57:3, 59:3, 60:7,
}


def _f(raw, i):
    return struct.unpack_from('<f', raw, i)[0]


def _quick_bounds(data, base):
    xmin = ymin = zmin = INF
    xmax = ymax = zmax = -INF
    v_count = f_count = 0
    ctm = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    ctm_stack = []
    end = len(data)
    i = base + 8
    while i + 4 <= end:
        op = struct.unpack_from('<I', data, i)[0]
        if op < 1 or op > 62 or op == 27:
            break
        if op == 46:
            i += 4
            if i + 4 > end: break
            wc = struct.unpack_from('<I', data, i)[0]
            i += 4 + wc * 4; continue
        if op == 61:
            i += 4
            if i + 4 > end: break
            bc = struct.unpack_from('<I', data, i)[0]
            i += 4 + (bc >> 2) * 4; continue
        if op == 29:
            i += 4
            if i + 4 > end: break
            ns = struct.unpack_from('<I', data, i)[0]
            if ns < 3 or ns > 64: break
            f_count += ns - 2; i += 4 + ns * 4; continue
        nargs = _QUICK_ARGS.get(op)
        if nargs is None: i += 4; continue
        ap = i + 4
        if ap + nargs * 4 > end: break
        if op == 53: ctm_stack.append(list(ctm))
        elif op == 54: ctm = ctm_stack.pop() if ctm_stack else [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        elif op == 16: ctm = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        elif op == 52: ctm = list(struct.unpack_from('<16f', data, ap))
        elif op in (59, 60):
            lx, ly, lz = _f(data,ap), _f(data,ap+4), _f(data,ap+8)
            wx = ctm[0]*lx+ctm[4]*ly+ctm[8]*lz+ctm[12]
            wy = ctm[1]*lx+ctm[5]*ly+ctm[9]*lz+ctm[13]
            wz = ctm[2]*lx+ctm[6]*ly+ctm[10]*lz+ctm[14]
            if wx < xmin: xmin = wx
            if wx > xmax: xmax = wx
            if wy < ymin: ymin = wy
            if wy > ymax: ymax = wy
            if wz < zmin: zmin = wz
            if wz > zmax: zmax = wz
            v_count += 1
        elif op == 57: f_count += 1
        elif op == 35: f_count += 2
        i += 4 + nargs * 4
    if xmin == INF:
        return (v_count, f_count, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return (v_count, f_count, xmin, xmax, ymin, ymax, zmin, zmax)


def _bounds_key(v, f, xmin, xmax, ymin, ymax, zmin, zmax):
    return (v, f,
            round((xmin+xmax)/2), round((ymin+ymax)/2), round((zmin+zmax)/2),
            round(xmax-xmin),     round(ymax-ymin),     round(zmax-zmin))


# ─────────────────────────────────────────────────────────────────────────────
class SceneLoader:

    def __init__(self, resource_manager):
        self._rm     = resource_manager
        self._parser = ModlParser()

    # ── Slot file I/O ─────────────────────────────────────────────────────────
    def _read_slot_file(self, slot):
        path = os.path.join(self._rm.game_dir, 'G-NOME.%03d' % slot)
        if not os.path.isfile(path):
            print('[scene] Slot file not found: %s' % path)
            return None
        with open(path, 'rb') as f:
            return f.read()

    def _scan_modl_offsets(self, data):
        offsets = []
        for off in range(0, len(data) - 4, 4):
            if data[off:off+4] == MODL_TAG:
                offsets.append(off)
        return offsets

    # ── Unit model: dedup + select block 0 ───────────────────────────────────
    def _select_unit_blocks(self, data, offsets):
        """For unit slots: take only block[0] (highest LOD)."""
        if not offsets:
            return []
        return [(offsets[0], data[offsets[0]:])]

    # ── Terrain: build indexed block list ────────────────────────────────────
    def _build_terrain_block_list(self, data, offsets):
        """
        Returns list of (block_index, file_offset, blob_bytes).
        block_index = position in the sorted MODL list (0-based).
        """
        blocks = []
        for k, off in enumerate(offsets):
            end  = offsets[k+1] if k+1 < len(offsets) else len(data)
            blob = data[off:end]
            blocks.append((k, off, blob))
        return blocks

    # ── Main loader ───────────────────────────────────────────────────────────
    def load_mission(self, slots, parent):
        """
        Parse slots and attach geometry.  Terrain slots use TileMapDecoder
        for world-space placement; unit slots render at world origin.

        Returns (scene_root, (Point3 center, float radius)) or (root, None).
        """
        root = parent.attachNewNode('mission_root')
        root.setP(90)          # RW2 Y-up → Panda3D Z-up
        root.setTwoSided(True)

        bin_path = os.path.join(self._rm.game_dir, 'G-NOME.BIN')

        total_tiles    = 0
        total_units    = 0

        for slot in slots:
            data = self._read_slot_file(slot)
            if data is None:
                continue
            offsets = self._scan_modl_offsets(data)
            if not offsets:
                print('[scene] Slot %03d: no MODL blocks' % slot)
                continue

            n_blocks = len(offsets)

            if n_blocks <= MAX_UNIT_BLOCKS:
                # ── Unit model ─────────────────────────────────────────────
                selected = self._select_unit_blocks(data, offsets)
                for off, blob in selected:
                    try:
                        np = self._parser.parse(blob, 'unit%03d' % slot)
                        if any(True for _ in np.findAllMatches('**/+GeomNode')):
                            np.reparentTo(root)
                            total_units += 1
                    except Exception as e:
                        print('[scene] unit parse error slot %d: %s' % (slot, e))
                print('[scene] Slot %03d (unit): block[0] rendered' % slot)

            else:
                # ── Terrain: tilemap placement ─────────────────────────────
                blocks = self._build_terrain_block_list(data, offsets)

                # Pre-parse all blocks into NodePaths (cached by block_index)
                block_nodes = {}
                for block_idx, off, blob in blocks:
                    try:
                        np = self._parser.parse(blob, 's%03d_b%d' % (slot, block_idx))
                        has_geom = any(True for _ in np.findAllMatches('**/+GeomNode'))
                        block_nodes[block_idx] = np if has_geom else None
                    except Exception as e:
                        print('[scene] parse error slot %d block %d: %s' % (slot, block_idx, e))
                        block_nodes[block_idx] = None

                # Decode tilemap and place instances
                try:
                    decoder = TileMapDecoder(bin_path)
                    tile_list = decoder.decode_terrain(terrain_slot=slot)
                except Exception as e:
                    print('[scene] TileMapDecoder error: %s' % e)
                    tile_list = []

                if tile_list:
                    for tile in tile_list:
                        template = block_nodes.get(tile.block_idx)
                        if template is None:
                            continue
                        # copyTo attaches a deep copy of template's subgraph
                        # to root and returns the new root NodePath.
                        tile_np = template.copyTo(root)
                        tile_np.setName('tile_r%d_c%d' % (tile.row, tile.col))
                        # Position is in root's local frame; root.setP(90)
                        # maps (world_x, 0, world_z) → correct RW2 world pos.
                        tile_np.setPos(tile.world_x, 0.0, tile.world_z)
                        total_tiles += 1
                    # Release the floating template NodePaths (no longer needed)
                    for np in block_nodes.values():
                        if np is not None:
                            np.removeNode()
                    block_nodes.clear()
                    print('[scene] Slot %03d (terrain): %d tiles placed from %d blocks'
                          % (slot, total_tiles, len(offsets)))
                else:
                    # Fallback: render deduplicated unique shapes at origin
                    print('[scene] Slot %03d: tilemap empty, falling back to dedup render' % slot)
                    seen_hash   = {}
                    seen_bounds = {}
                    rendered    = 0
                    for block_idx, off, blob in blocks:
                        digest = hashlib.md5(blob).hexdigest()
                        if digest in seen_hash:
                            continue
                        seen_hash[digest] = block_idx
                        v, f, *rest = _quick_bounds(data, off)
                        if v == 0 and f == 0:
                            pass
                        else:
                            bkey = _bounds_key(v, f, *rest)
                            if bkey in seen_bounds:
                                continue
                            seen_bounds[bkey] = block_idx
                        np = block_nodes.get(block_idx)
                        if np is not None:
                            np.reparentTo(root)
                            rendered += 1
                    print('[scene] Slot %03d: %d blocks rendered (dedup fallback)' % (slot, rendered))

        print('[scene] Total: %d tiles  %d units' % (total_tiles, total_units))

        bounds = root.getTightBounds()
        if bounds is not None:
            bmin, bmax = bounds
            cx = (bmin.x + bmax.x) * 0.5
            cy = (bmin.y + bmax.y) * 0.5
            cz = (bmin.z + bmax.z) * 0.5
            dx = bmax.x - bmin.x
            dy = bmax.y - bmin.y
            dz = bmax.z - bmin.z
            radius = (dx*dx + dy*dy + dz*dz) ** 0.5 * 0.5
            print('[scene] Bounds: (%.1f %.1f %.1f)→(%.1f %.1f %.1f)  r=%.1f'
                  % (bmin.x, bmin.y, bmin.z, bmax.x, bmax.y, bmax.z, radius))
            return root, (Point3(cx, cy, cz), radius)

        print('[scene] No renderable geometry')
        return root, None

    @staticmethod
    def make_sky(base, sky_colour=(0.4, 0.6, 0.9, 1.0)):
        base.win.setClearColor(sky_colour)


# ─────────────────────────────────────────────────────────────────────────────
def setup_lighting(render):
    ambient = AmbientLight('ambient')
    ambient.setColor((0.55, 0.55, 0.60, 1))
    render.setLight(render.attachNewNode(ambient))

    sun = DirectionalLight('sun')
    sun.setDirection(LVector3f(-1.0, -0.8, -1.2))
    sun.setColor((1.0, 0.95, 0.85, 1))
    render.setLight(render.attachNewNode(sun))

    fill = DirectionalLight('fill')
    fill.setDirection(LVector3f(1.0, 0.5, -0.5))
    fill.setColor((0.3, 0.35, 0.45, 1))
    render.setLight(render.attachNewNode(fill))
