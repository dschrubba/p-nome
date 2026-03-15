"""
gnome.textures
==============
Builds a filename → Texture atlas from a G-NOME texture-data resource blob.

Background (from RENDER.R32 decompile FUN_10003f0b / FUN_10003e81):
  Each MODL at resource index N has a companion texture-data blob at N+1.
  That blob is a sequence of records, each containing:
    [0x3D marker : uint32]        = CHUNK_TAG
    [byte_count  : uint32]        = bytes from this field to end of record
    [dat_off     : uint32]        = byte offset from path-string start to bitmap header
    [path_string : bytes]         = null-terminated dev-time path
    [bitmap_data : bytes]         = 24-byte header + pixel data

  Only the filename component (last backslash-delimited segment, uppercased)
  is used as the cache key — matching the lstrcmpiA logic in FUN_10003fcb.
  The source path such as \\7thlevel\\gnome\\src\\data\\bitmaps\\FOO.BMP
  is a development artefact and never resolved from disk.

  Mirrored exactly from gnome_extract_textured_v5.py (_scan_chunks).
"""

import struct
from typing import Dict, Optional, List, Tuple

from panda3d.core import Texture

from .bitmap import decode_bitmap

CHUNK_TAG = 0x0000003D      # opcode 61 / 0x3D used as record marker


def build_atlas(data, palette):
    # type: (bytes, List[Tuple[int,int,int]]) -> Dict[str, Texture]
    """
    Scan a texture-data blob for CHUNK_TAG records and decode each bitmap.

    Returns a dict mapping UPPERCASE_FILENAME → Panda3D Texture.

    Parameters
    ----------
    data    : raw bytes of the texture-data resource (resource_id + 1)
    palette : 256-entry palette list [(R,G,B), ...] from ResourceManager
    """
    atlas = {}
    dlen  = len(data)
    pos   = 0

    while pos + 12 <= dlen:
        # Scan forward 4 bytes at a time until we find the CHUNK_TAG marker
        if struct.unpack_from('<I', data, pos)[0] != CHUNK_TAG:
            pos += 4
            continue

        byte_count = struct.unpack_from('<I', data, pos + 4)[0]
        dat_off    = struct.unpack_from('<I', data, pos + 8)[0]

        if byte_count == 0 or byte_count > 0x10000000:
            pos += 4
            continue

        # Path string starts 12 bytes after the marker (after marker+byte_count+dat_off)
        path_start = pos + 12
        if path_start >= dlen:
            pos += 4
            continue

        # Find null terminator for path string
        nul = data.find(b'\x00', path_start)
        if nul < 0 or nul > path_start + 512:
            nul = path_start
        path_str = data[path_start:nul].decode('ascii', errors='replace')
        filename = path_str.replace('\\', '/').split('/')[-1].upper()

        if not filename:
            pos += 4 + max(byte_count, 4)
            continue

        # Bitmap header starts at path_start + dat_off
        bmp_base = path_start + dat_off
        if bmp_base + 24 <= dlen and filename not in atlas:
            tex = decode_bitmap(data, bmp_base, palette)
            if tex is not None:
                atlas[filename] = tex

        pos += 4 + max(byte_count, 4)

    return atlas


def decode_inline_bitmap(words, pos, n, palette):
    # type: (list, int, int, List[Tuple[int,int,int]]) -> Tuple[str, Optional[Texture], int]
    """
    Decode an opcode-61 inline texture record from the MODL word stream.

    The record begins at words[pos] (opcode already consumed) with layout:
      words[pos+0]  byte_count       — total bytes from this word to end of record
      words[pos+1]  dat_off          — byte offset from path-string start to bitmap
      words[pos+2…] path bytes + bitmap bytes

    Confirmed from FUN_10003e81 in RENDER.R32:
      param_1[0] = byte_count,  advance word counter by byte_count>>2
      param_1[1] = dat_off,     path starts at param_1+2

    Returns (filename_upper, texture_or_None, words_consumed).
    words_consumed covers byte_count and all following record words.
    """
    if pos + 2 > n:
        return ('', None, 0)

    byte_count = words[pos]
    dat_off    = words[pos + 1]
    word_count = byte_count >> 2

    if byte_count == 0:
        return ('', None, 1)

    # Reconstruct record bytes: from byte_count word through end of record
    rec_words  = min(word_count, n - pos)
    rec_bytes  = b''.join(struct.pack('<I', words[pos + k])
                          for k in range(rec_words))

    # Path string starts at offset 8 within rec_bytes
    # (after byte_count(4) + dat_off(4))
    path_start = 8
    nul        = rec_bytes.find(b'\x00', path_start)
    if nul < 0:
        nul = path_start
    path_str  = rec_bytes[path_start:nul].decode('ascii', errors='replace')
    filename  = path_str.replace('\\', '/').split('/')[-1].upper()

    tex = None
    bmp_base = path_start + dat_off
    if filename and bmp_base + 24 <= len(rec_bytes):
        tex = decode_bitmap(rec_bytes, bmp_base, palette)

    return (filename, tex, word_count)
