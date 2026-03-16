"""
gnome/tilemap.py
================
Decodes the G-NOME.BIN preloaded segment (types 0x14/0x15) to extract
terrain tile placement for a mission slot.

Confirmed layout (binary-verified against G-NOME.BIN):

  Type 0x14  — map row record
    Byte layout: 38-byte header  +  array of uint32 resource IDs
    header[2]  (offset  8): col_count
    header[7]  (offset 28): terrain slot index (5 = terrain_desert)
    array[k]:  resource IDs; type 0x12 entries are boundary markers (skip);
               type 0x15 entries are tile instances

  Type 0x15  — tile instance (40 bytes = 10 × uint32)
    [0] offset  0: constant tag 0x73 — not a rid
    [1] offset  4: 0x8059 — sprite-sheet base ptr (2D renderer; not used for 3D)
    [2] offset  8: v2 — variant selector (selects MODL block):
          0x8092–0x80A4 step 2 (10 values)  → flat ground blocks 24–32
          0x8060 / 0x806C / 0x8079 / 0x8085 → cliff edge blocks 0–3
    [3] offset 12: 0x10 = 16 (sprite tile pixel size)
    [4] offset 16: x_px  — pixel x on background bitmap
    [5] offset 20: y_px  — pixel y on background bitmap

  World position derivation
  ─────────────────────────
  Each type 0x14 row for a given terrain slot may contain tiles at DIFFERENT
  y_px values (confirmed: row 460 has tiles at y_px 140, 160, 180, 200).
  So we collect every type 0x15 tile from every type 0x14 row, tag each with
  (y_px, x_px, rid) and sort globally:

    sort key: (y_px, x_px, rid)

  This correctly groups tiles by their map row (y_px) and orders columns
  within each row (x_px ascending, then rid ascending for ties within the
  same x_px group — consecutive rids in the same x_px group encode column
  order).

  Unique y_px values → sorted → row_idx 0, 1, 2, ...
  Sequential position within each y_px group → col_idx 0, 1, 2, ...

    world_x = col_idx × TILE_RW   (TILE_RW = 12.0 RW units)
    world_z = row_idx × TILE_RW

  Verified result for M1-1 (terrain_desert, terrain_slot=5):
    84 tiles total:
      row 0 (y_px=140, world_z= 0):  21 tiles  (1 cliff + 20 flat)
      row 1 (y_px=160, world_z=12):  31 tiles  (1 cliff + 30 flat)
      row 2 (y_px=180, world_z=24):  31 tiles  (1 cliff + 30 flat)
      row 3 (y_px=200, world_z=36):   1 tile   (cliff only)
"""

from __future__ import annotations
import struct
from typing import Dict, List, Optional, Tuple

# RW2 units per tile (each MODL spans ±6 → width = 12)
TILE_RW = 12.0

# v2 field constants (offset 8 in the 40-byte type 0x15 struct)
V2_FLAT_BASE  = 0x8092
V2_FLAT_STEP  = 0x0002
V2_FLAT_COUNT = 10

# Direct v2 → cliff block offset
V2_CLIFF_MAP = {
    0x8060: 0,
    0x806C: 1,
    0x8079: 2,
    0x8085: 3,
}

FLAT_GROUND_BLOCK_BASE = 24   # MODL blocks 24–32 are the 9 flat-ground variants
CLIFF_BLOCK_BASE       = 0    # MODL blocks  0– 3 are the cliff/edge variants


# ─────────────────────────────────────────────────────────────────────────────
class TilePlacement:
    """One resolved tile instance: world position + MODL block index."""
    __slots__ = ('world_x', 'world_z', 'block_idx', 'v2', 'row', 'col')

    def __init__(self, world_x: float, world_z: float,
                 block_idx: int, v2: int, row: int, col: int):
        self.world_x   = world_x
        self.world_z   = world_z
        self.block_idx = block_idx
        self.v2        = v2
        self.row       = row
        self.col       = col

    def __repr__(self):
        return (f'TilePlacement(row={self.row} col={self.col} '
                f'wx={self.world_x:.0f} wz={self.world_z:.0f} '
                f'block={self.block_idx} v2=0x{self.v2:04X})')


# ─────────────────────────────────────────────────────────────────────────────
class TileMapDecoder:
    """
    Reads the preloaded segment of G-NOME.BIN to extract tile placements.

    Usage:
        decoder = TileMapDecoder(bin_path)
        tiles   = decoder.decode_terrain(terrain_slot=5)
    """

    def __init__(self, bin_path: str):
        with open(bin_path, 'rb') as f:
            self._data = f.read()
        self._records     = self._read_key0()
        self._preload_base = 0x19E45   # confirmed from GNOME_Analysis_V4.md

    # ── Key-0 reader ─────────────────────────────────────────────────────────
    def _read_key0(self) -> Dict[int, dict]:
        data = self._data
        key0_off  = struct.unpack_from('<I', data, 0x0138)[0]
        key0_size = struct.unpack_from('<I', data, 0x013C)[0]
        recs: Dict[int, dict] = {}
        for i in range(key0_size // 10):
            b = key0_off + i * 10
            recs[i] = {
                'type':   data[b],
                'slot':   data[b + 1],
                'offset': struct.unpack_from('<I', data, b + 2)[0],
                'size':   struct.unpack_from('<I', data, b + 6)[0],
            }
        return recs

    def _preloaded(self, rid: int) -> Optional[bytes]:
        r = self._records.get(rid)
        if r is None:
            return None
        if not (0x0D <= r['type'] <= 0x16):
            return None
        off = self._preload_base + r['offset']
        return self._data[off : off + r['size']]

    # ── Public API ────────────────────────────────────────────────────────────
    def decode_terrain(self, terrain_slot: int = 5) -> List[TilePlacement]:
        """
        Return all tile placements for the given terrain slot.

        Algorithm:
          1. Collect every type 0x15 tile from every type 0x14 row whose
             header[7] == terrain_slot.  Tag each with (y_px, x_px, rid, v2).
          2. Sort by (y_px, x_px, rid) — this gives the correct column order
             within each pixel-row group.
          3. Group by y_px.  Unique y_px values, sorted ascending, become
             row_idx 0, 1, 2, …
          4. Within each group, assign col_idx 0, 1, 2, … sequentially.
          5. world_x = col_idx × TILE_RW,  world_z = row_idx × TILE_RW.
        """
        raw = self._collect_tiles(terrain_slot)
        if not raw:
            return []

        # Sort: primary y_px (map row), secondary x_px (batch group),
        #       tertiary rid (column within batch — rids are consecutive per batch)
        raw.sort()

        # Group by y_px
        rows_by_y: dict = {}
        for entry in raw:
            y_px = entry[0]
            if y_px not in rows_by_y:
                rows_by_y[y_px] = []
            rows_by_y[y_px].append(entry)

        y_sorted = sorted(rows_by_y.keys())

        placements: List[TilePlacement] = []
        for row_idx, y_px in enumerate(y_sorted):
            for col_idx, (_, x_px, rid, v2) in enumerate(rows_by_y[y_px]):
                block = self._v2_to_block(v2)
                if block < 0:
                    continue
                placements.append(TilePlacement(
                    world_x   = col_idx * TILE_RW,
                    world_z   = row_idx * TILE_RW,
                    block_idx = block,
                    v2        = v2,
                    row       = row_idx,
                    col       = col_idx,
                ))

        return placements

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _collect_tiles(self, terrain_slot: int):
        """
        Walk all type 0x14 rows for terrain_slot.
        Return list of (y_px, x_px, rid, v2) for every type 0x15 entry found.
        """
        tiles = []
        for rid, r in self._records.items():
            if r['type'] != 0x14 or r['size'] < 42:
                continue
            d = self._preloaded(rid)
            if d is None or len(d) < 42:
                continue
            hdr = struct.unpack_from('<10I', d)
            if hdr[7] != terrain_slot:
                continue
            col_count = hdr[2]
            if col_count == 0 or col_count > 200:
                continue
            if len(d) < 38 + col_count * 4:
                continue
            arr = struct.unpack_from(f'<{col_count}I', d, 38)
            for entry_rid in arr:
                if entry_rid == 0:
                    continue
                er = self._records.get(entry_rid)
                if er is None or er['type'] != 0x15:
                    continue   # type 0x12 boundary markers are skipped here
                ed = self._preloaded(entry_rid)
                if ed is None or len(ed) < 24:
                    continue
                # Field offsets (verified against binary):
                #   v2   = offset  8 (uint32 [2])
                #   x_px = offset 16 (uint32 [4])
                #   y_px = offset 20 (uint32 [5])
                v2   = struct.unpack_from('<I', ed,  8)[0]
                x_px = struct.unpack_from('<I', ed, 16)[0]
                y_px = struct.unpack_from('<I', ed, 20)[0]
                tiles.append((y_px, x_px, entry_rid, v2))
        return tiles

    @staticmethod
    def _v2_to_block(v2: int) -> int:
        """
        Map a type 0x15 v2 value to a MODL block index (0-based).
        Returns -1 for unrecognised values.

        Flat ground (scene 251, v2 in 0x8092..0x80A4 step 2):
          idx   = (v2 - 0x8092) / 2         → 0..9
          block = 24 + (idx % 9)             → blocks 24–32

        Cliff edge (scene 500):
          0x8060 → block 0,  0x806C → block 1
          0x8079 → block 2,  0x8085 → block 3
        """
        if V2_FLAT_BASE <= v2 <= V2_FLAT_BASE + V2_FLAT_STEP * (V2_FLAT_COUNT - 1):
            if (v2 - V2_FLAT_BASE) % V2_FLAT_STEP == 0:
                idx = (v2 - V2_FLAT_BASE) // V2_FLAT_STEP
                return FLAT_GROUND_BLOCK_BASE + (idx % 9)
        if v2 in V2_CLIFF_MAP:
            return CLIFF_BLOCK_BASE + V2_CLIFF_MAP[v2]
        return -1
