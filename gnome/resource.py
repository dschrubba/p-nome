"""
gnome.resource
==============
Reads G-NOME.BIN and the sibling .NNN data files.

Architecture mirrors the original RTLIB32.DLL ResOpenFile / ResLoadResource
logic as documented in GNOME_Analysis_V4.md.

Key facts:
  - G-NOME.BIN holds a 424-byte header + Key-0 (master resource index).
  - Key-0 has 9,508 x 10-byte records: type(1) | slot(1) | offset(4) | size(4)
  - Resources with type 0x0D-0x16 live in a preloaded RAM block inside .BIN.
  - All other types are read from the matching G-NOME.NNN sibling file.
  - Slots map directly to file extensions: slot 0 -> .000, slot 5 -> .005, etc.
"""

import os
import struct

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
HEADER_SIZE       = 0x1A8          # 424 bytes
MAGIC             = 0x4C37
FORMAT_VERSION    = 2
KEY0_ENTRY_SIZE   = 10             # bytes per resource record
KEY0_CHUNK_SIZE   = 6500           # entries per chunk

PRELOADED_MIN     = 0x0D
PRELOADED_MAX     = 0x16

# Resource type tags (the ones we actually use)
TYPE_BITMAP       = 0x01
TYPE_MODL         = 0x07           # per analysis V4 section 7 / GNOME_Analysis
TYPE_OB3D         = 0x09


class ResourceError(Exception):
    pass


# ---------------------------------------------------------------------------
# ResourceManager
# ---------------------------------------------------------------------------
class ResourceManager:
    """
    Opens G-NOME.BIN, validates the header, loads Key-0, preloads the RAM
    segments, and lazily opens sibling .NNN files on first access.

    Usage::

        rm = ResourceManager(r"G:\\Reverse Engineering\\G-Nome\\G-NOME")
        data = rm.load(resource_id)
    """

    def __init__(self, game_dir: str):
        self.game_dir  = game_dir
        self._slots    = {}          # slot_index -> open file object
        self._key0     = []          # flat list of (type, slot, offset, size)
        self._preload  = None        # bytearray holding the preloaded block

        bin_path = os.path.join(game_dir, "G-NOME.BIN")
        if not os.path.isfile(bin_path):
            raise ResourceError(f"G-NOME.BIN not found in: {game_dir}")

        self._bin = open(bin_path, "rb")
        self._parse_header()
        self._load_key0()
        self._load_preload_block()

        print(f"[ResourceManager] Loaded {len(self._key0)} resource records.")

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------
    def _parse_header(self):
        raw = self._bin.read(HEADER_SIZE)
        if len(raw) != HEADER_SIZE:
            raise ResourceError("G-NOME.BIN too short to contain full header.")

        magic   = struct.unpack_from("<H", raw, 0x00)[0]
        version = struct.unpack_from("<H", raw, 0x56)[0]

        if magic != MAGIC:
            raise ResourceError(
                f"Bad magic: expected 0x{MAGIC:04X}, got 0x{magic:04X}")
        if version != FORMAT_VERSION:
            raise ResourceError(
                f"Unsupported format version {version} (expected {FORMAT_VERSION})")

        # Key-0 location
        self._key0_offset = struct.unpack_from("<I", raw, 0x0138)[0]
        self._key0_size   = struct.unpack_from("<I", raw, 0x013C)[0]
        if self._key0_size == 0:
            raise ResourceError("Key-0 size is 0 — invalid archive.")

        # Preloaded block
        self._preload_offset = struct.unpack_from("<I", raw, 0x0160)[0]
        self._preload_size   = struct.unpack_from("<I", raw, 0x0164)[0]

        # Preloaded segment boundaries (11 entries, cumulative)
        num_segs = struct.unpack_from("<I", raw, 0x011C)[0]
        self._seg_boundaries = []
        for i in range(num_segs):
            v = struct.unpack_from("<I", raw, 0x005C + i * 4)[0]
            self._seg_boundaries.append(v)

    # ------------------------------------------------------------------
    # Key-0 index
    # ------------------------------------------------------------------
    def _load_key0(self):
        self._bin.seek(self._key0_offset)
        raw = self._bin.read(self._key0_size)
        count = self._key0_size // KEY0_ENTRY_SIZE
        self._key0 = []
        for i in range(count):
            base = i * KEY0_ENTRY_SIZE
            rec_type   = raw[base + 0]
            rec_slot   = raw[base + 1]
            rec_offset = struct.unpack_from("<I", raw, base + 2)[0]
            rec_size   = struct.unpack_from("<I", raw, base + 6)[0]
            self._key0.append((rec_type, rec_slot, rec_offset, rec_size))

    # ------------------------------------------------------------------
    # Preloaded block
    # ------------------------------------------------------------------
    def _load_preload_block(self):
        if self._preload_size == 0:
            self._preload = bytearray()
            return
        self._bin.seek(self._preload_offset)
        self._preload = bytearray(self._bin.read(self._preload_size))

    # ------------------------------------------------------------------
    # Sibling file access
    # ------------------------------------------------------------------
    def _open_slot(self, slot: int):
        if slot in self._slots:
            return self._slots[slot]
        path = os.path.join(self.game_dir, f"G-NOME.{slot:03d}")
        if not os.path.isfile(path):
            raise ResourceError(f"Sibling file not found: {path}")
        fh = open(path, "rb")
        self._slots[slot] = fh
        return fh

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def record(self, resource_id: int):
        """Return the raw (type, slot, offset, size) record for a resource."""
        if resource_id < 0 or resource_id >= len(self._key0):
            raise ResourceError(f"Resource ID {resource_id} out of range.")
        return self._key0[resource_id]

    def load(self, resource_id: int) -> bytes:
        """
        Load and return the raw bytes for the given resource ID.
        Preloaded types are returned from RAM; others are read from disk.
        """
        rec_type, slot, offset, size = self.record(resource_id)

        # Preloaded block (types 0x0D – 0x16)
        if PRELOADED_MIN <= rec_type <= PRELOADED_MAX:
            return bytes(self._preload[offset: offset + size])

        # On-disk resource
        fh = self._open_slot(slot)
        fh.seek(offset)
        data = fh.read(size)
        if len(data) != size:
            raise ResourceError(
                f"Short read for resource {resource_id}: "
                f"expected {size}, got {len(data)} bytes.")
        return data

    def find_by_type(self, *type_codes) -> list:
        """Return list of (resource_id, type, slot, offset, size) for matching types."""
        results = []
        for rid, (t, s, o, sz) in enumerate(self._key0):
            if t in type_codes:
                results.append((rid, t, s, o, sz))
        return results

    # ------------------------------------------------------------------
    # Palette
    # ------------------------------------------------------------------
    def load_palette(self):
        """
        Load the game palette from G-NOME.BIN.

        The palette offset and byte-size are stored at header[0x168/0x16C].
        These are extra-section D in the header — confirmed as the 236-entry
        RGBX game palette by gnome_extract_textured_v5.py (load_texture_dict).

        Returns a list of 256 (R, G, B) tuples.  Windows system colours
        fill indices 0-9 and 246-255; game-specific colours occupy 10-245.
        """
        WIN_SYS = {
             0: (  0,   0,   0),   1: (128,   0,   0),
             2: (  0, 128,   0),   3: (128, 128,   0),
             4: (  0,   0, 128),   5: (128,   0, 128),
             6: (  0, 128, 128),   7: (192, 192, 192),
             8: (192, 220, 192),   9: (166, 202, 240),
           246: (255, 251, 240), 247: (160, 160, 164),
           248: (128, 128, 128), 249: (255,   0,   0),
           250: (  0, 255,   0), 251: (255, 255,   0),
           252: (  0,   0, 255), 253: (255,   0, 255),
           254: (  0, 255, 255), 255: (255, 255, 255),
        }
        palette = [(0, 0, 0)] * 256
        for idx, rgb in WIN_SYS.items():
            palette[idx] = rgb

        self._bin.seek(0)
        raw_hdr = self._bin.read(0x1A8)
        if len(raw_hdr) < 0x170:
            return palette

        pal_off = struct.unpack_from('<I', raw_hdr, 0x168)[0]
        pal_sz  = struct.unpack_from('<I', raw_hdr, 0x16C)[0]
        if not pal_off or pal_off + pal_sz > 0x7FFFFFFF:
            return palette

        self._bin.seek(pal_off)
        raw_pal = self._bin.read(pal_sz)
        n_entries = min(pal_sz // 4, 236)        # at most 236 game entries (10-245)
        for i in range(n_entries):
            if (i * 4 + 3) >= len(raw_pal):
                break
            r = raw_pal[i * 4 + 0]
            g = raw_pal[i * 4 + 1]
            b = raw_pal[i * 4 + 2]
            palette[10 + i] = (r, g, b)

        return palette

    def close(self):
        self._bin.close()
        for fh in self._slots.values():
            fh.close()
        self._slots.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
