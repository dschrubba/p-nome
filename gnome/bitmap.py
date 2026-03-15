"""
gnome.bitmap
============
Decodes G-NOME bitmap resources (type 0x01 in NNN sibling files and
inline in opcode-61 MODL streams) into raw 8-bit indexed pixel data.

All G-NOME bitmaps are exactly 128 pixels wide and a multiple of 128
pixels tall (typically 128, occasionally 256 for multi-slab textures).
The game uses the first 128-row slab (slab 0) for model texturing.

In-file bitmap header (24 bytes at the resource base or inline offset):
  0x00  uint32  row stride / width  (always 128)
  0x04  uint32  height              (multiple of 128)
  0x08  uint32  flags
              bit 0x80 = RLE compressed (set) vs LZW compressed (clear)
              bit 0x40 = stored top-to-bottom (set) / bottom-to-top (clear)
  0x0C..0x17  unknown / padding
  0x18  ...   pixel data

Palette: G-NOME uses 8-bit paletted pixels throughout. The base palette
is loaded from G-NOME.BIN at the offset specified in header[0x168/0x16C].
See resource.py ResourceManager.load_palette().

Compression:
  RLE — custom row-encoded format with a row-offset table at the start.
  LZW — outer 2-byte chunk headers (same 3-bit tag scheme as documented
        in GNOME_Analysis_V4.md) with inner LZW sub-blocks per chunk.

Ported from the verified extraction script gnome_extract_textured_v5.py.
"""

import struct
from typing import Dict, List, Optional, Tuple

from panda3d.core import Texture

# Canonical bitmap dimensions
BITMAP_WIDTH  = 128
SLAB_HEIGHT   = 128
ALIGNED_WIDTH = (BITMAP_WIDTH + 3) & ~3   # = 128 (already aligned)

# Windows system-colour palette entries (indices 0-9 and 246-255)
_WIN_SYS = {
    0:  (0,   0,   0),   1:  (128, 0,   0),   2:  (0,   128, 0),
    3:  (128, 128, 0),   4:  (0,   0,   128),  5:  (128, 0,   128),
    6:  (0,   128, 128), 7:  (192, 192, 192),  8:  (192, 220, 192),
    9:  (166, 202, 240),
    246:(255, 251, 240), 247:(160, 160, 164), 248:(128, 128, 128),
    249:(255, 0,   0),   250:(0,   255, 0),   251:(255, 255, 0),
    252:(0,   0,   255), 253:(255, 0,   255), 254:(0,   255, 255),
    255:(255, 255, 255),
}

# Default greyscale fallback palette
DEFAULT_PALETTE = [(k, k, k) for k in range(256)]
for _i, _rgb in _WIN_SYS.items():
    DEFAULT_PALETTE[_i] = _rgb


# ---------------------------------------------------------------------------
# RLE decompressor  (flag bit 0x80 set)
# Ported from _decompress_rle in gnome_extract_textured_v5.py.
# The pixel stream begins with a height*2 byte row-offset table.
# ---------------------------------------------------------------------------
def _decompress_rle(pix: bytes, width: int, height: int) -> bytearray:
    aligned = (width + 3) & ~3
    out     = bytearray(aligned * height)
    op      = 0
    pos     = height * 2          # skip the row-offset table
    dlen    = len(pix)

    while pos < dlen and op < len(out):
        ctrl = pix[pos]; pos += 1
        if ctrl == 0x00:
            op += aligned - width
            if pos < dlen and pix[pos] == 0x00:
                break
        elif ctrl < 0x80:
            if pos >= dlen:
                break
            val = pix[pos]; pos += 1
            end = min(op + ctrl, len(out))
            out[op:end] = bytes([val]) * (end - op)
            op += ctrl
        else:
            n = pix[pos] if ctrl == 0xFF else (ctrl ^ 0xFF)
            if ctrl == 0xFF:
                pos += 1
            src = pix[pos: min(pos + n, dlen)]
            end = min(op + len(src), len(out))
            out[op:end] = src[:end - op]
            pos += n
            op  += n
    return out


# ---------------------------------------------------------------------------
# LZW sub-block decoder (used by the three dictionary modes)
# Ported from _lzw_sub in gnome_extract_textured_v5.py.
# ---------------------------------------------------------------------------
def _lzw_sub(data: bytes, window_bits: int, out: bytearray, out_limit: int):
    sentinel  = (1 << window_bits) - 1
    max_code  = (1 << window_bits) - 2
    table: Dict[int, bytes] = {}
    nxt = 256
    bits = nbits = pos = 0

    def read_code():
        nonlocal bits, nbits, pos
        while nbits < window_bits:
            if pos >= len(data):
                return -1
            bits = (bits << 8) | data[pos]; pos += 1; nbits += 8
        nbits -= window_bits
        return (bits >> nbits) & ((1 << window_bits) - 1)

    def get_str(code):
        return bytes([code]) if code < 256 else table[code]

    code = read_code()
    if code < 0 or code == sentinel:
        return
    entry = bytes([code & 0xFF])
    if len(out) < out_limit:
        out.extend(entry)
    prev = code

    while len(out) < out_limit:
        code = read_code()
        if code < 0 or code == sentinel:
            break
        if code < 256:
            entry = bytes([code])
        elif code in table:
            entry = table[code]
        elif code == nxt:
            prev_s = get_str(prev); entry = prev_s + bytes([prev_s[0]])
        else:
            break
        avail = out_limit - len(out)
        out.extend(entry[:avail])
        if nxt <= max_code:
            table[nxt] = get_str(prev) + bytes([entry[0]]); nxt += 1
        prev = code


# ---------------------------------------------------------------------------
# LZW outer-chunk decompressor  (flag bit 0x80 clear)
# Outer chunks use the 2-byte tag headers from GNOME_Analysis_V4.md §9.
# Each dictionary-mode chunk contains inner LZW sub-blocks.
# Ported from _decompress_lzw in gnome_extract_textured_v5.py.
# ---------------------------------------------------------------------------
def _decompress_lzw(pixel_data: bytes, width: int, height: int) -> bytes:
    aligned   = (width + 3) & ~3
    total_out = aligned * height
    out  = bytearray()
    pos  = 0
    dlen = len(pixel_data)

    while pos < dlen and len(out) < total_out:
        if pos + 2 > dlen:
            break
        ctrl  = struct.unpack_from('<H', pixel_data, pos)[0]; pos += 2
        btype = ctrl & 0xE000
        count = ctrl & 0x1FFF
        if btype == 0xE000 or count == 0 or pos + count > dlen:
            break
        block = pixel_data[pos: pos + count]; pos += count

        if btype == 0x0000:
            avail = total_out - len(out)
            out.extend(block[:avail])
        else:
            wbits = 10 if btype == 0x4000 else (11 if btype == 0x6000 else 12)
            bp    = 0
            blen  = len(block)
            while bp < blen and len(out) < total_out:
                if bp + 2 > blen:
                    break
                sub_n = struct.unpack_from('<H', block, bp)[0]; bp += 2
                if bp + sub_n > blen:
                    break
                _lzw_sub(block[bp: bp + sub_n], wbits, out, total_out)
                bp += sub_n

    if len(out) < total_out:
        out.extend(b'\x00' * (total_out - len(out)))
    return bytes(out[:total_out])


# ---------------------------------------------------------------------------
# Public: decode raw bitmap
# ---------------------------------------------------------------------------
def decode_raw_bitmap(data: bytes, base: int = 0) -> Optional[dict]:
    """
    Parse the 24-byte in-file bitmap header at data[base] and decompress
    the pixel data.

    Returns a dict:
      {'width': 128, 'height': N, 'pixels': bytes (8-bit indexed),
       'vflip': bool}
    or None on failure.

    Pixel data is always 8-bit paletted.  Use raw_to_texture() to convert
    to a Panda3D Texture with an actual palette.
    """
    if base + 24 > len(data):
        return None

    raw_width, height, flags = struct.unpack_from('<III', data, base)

    if raw_width != BITMAP_WIDTH or height == 0 or (height % SLAB_HEIGHT) != 0:
        return None

    pixel_data = data[base + 24:]
    is_rle     = bool(flags & 0x80)
    no_vflip   = bool(flags & 0x40)

    try:
        pixels = (_decompress_rle(pixel_data, raw_width, height)
                  if is_rle
                  else _decompress_lzw(pixel_data, raw_width, height))
    except Exception:
        pixels = bytearray(ALIGNED_WIDTH * height)

    return {
        'width':  raw_width,
        'height': height,
        'vflip':  not no_vflip,    # True → stored bottom-to-top
        'pixels': bytes(pixels),
    }


# ---------------------------------------------------------------------------
# Public: convert raw bitmap dict + palette → Panda3D Texture
# ---------------------------------------------------------------------------
def raw_to_texture(raw: dict,
                   palette: Optional[List[Tuple[int, int, int]]] = None,
                   slab: int = 0) -> Optional[Texture]:
    """
    Convert a raw bitmap dict (from decode_raw_bitmap) into a Panda3D Texture.

    palette : list of 256 (R, G, B) tuples.  Defaults to DEFAULT_PALETTE.
    slab    : which 128-row slab to use (0 = primary/visible, default).
    """
    if raw is None:
        return None

    if palette is None:
        palette = DEFAULT_PALETTE

    width   = raw['width']
    height  = raw['height']
    pixels  = raw['pixels']
    vflip   = raw['vflip']
    aligned = (width + 3) & ~3

    num_slabs = height // SLAB_HEIGHT
    slab      = max(0, min(slab, num_slabs - 1))

    # Row iteration: vflip=True → stored bottom-to-top, so slab 0 visually
    # is at the END of the pixel buffer; we iterate rows in reverse to get
    # correct top-to-bottom output.
    if vflip:
        pix_base = height - (slab + 1) * SLAB_HEIGHT
        rows = range(pix_base + SLAB_HEIGHT - 1, pix_base - 1, -1)
    else:
        pix_base = slab * SLAB_HEIGHT
        rows = range(pix_base, pix_base + SLAB_HEIGHT)

    rgba = bytearray(width * SLAB_HEIGHT * 4)
    for row_idx, r in enumerate(rows):
        row_src = r * aligned
        row_dst = row_idx * width * 4
        for col in range(width):
            idx = pixels[row_src + col]
            rgb = palette[idx]
            o   = row_dst + col * 4
            rgba[o]     = rgb[0]
            rgba[o + 1] = rgb[1]
            rgba[o + 2] = rgb[2]
            rgba[o + 3] = 255

    tex = Texture()
    tex.setup2dTexture(width, SLAB_HEIGHT, Texture.TUnsignedByte, Texture.FRgba8)
    tex.modifyRamImage().setData(bytes(rgba))
    return tex


# ---------------------------------------------------------------------------
# Convenience: decode + convert in one call
# ---------------------------------------------------------------------------
def decode_bitmap(data: bytes, base: int = 0,
                  palette: Optional[List[Tuple[int, int, int]]] = None
                  ) -> Optional[Texture]:
    """
    Convenience wrapper: decode raw bitmap at data[base] and return a
    Panda3D Texture using the given palette (or DEFAULT_PALETTE).
    """
    raw = decode_raw_bitmap(data, base)
    return raw_to_texture(raw, palette)
