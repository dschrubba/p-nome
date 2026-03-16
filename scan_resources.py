"""
scan_resources.py — G-NOME placement data finder
=================================================
Run with plain python (no Panda3D needed):

  cd G:\Panda3D\G-NOME
  python scan_resources.py

Scans the Key-0 index, then:
1. Lists resource types per slot
2. Scans every slot for all FourCC tags (MODL, GRND, OB3D, FRME, etc.)
3. Fully hex-dumps all GRND resources found (these contain the tile map)
4. Dumps non-MODL/BITMAP resources in the mission slots
"""

import os, struct, sys
from collections import Counter, defaultdict
import configparser

script_dir = os.path.dirname(os.path.abspath(__file__))
ini = configparser.ConfigParser()
ini.read(os.path.join(script_dir, 'gnome.ini'))
game_dir = ini.get('game', 'data_dir').strip()
bin_path  = os.path.join(game_dir, 'G-NOME.BIN')

# ── Key-0 ──────────────────────────────────────────────────────────────
with open(bin_path, 'rb') as f:
    hdr = f.read(0x200)
key0_off  = struct.unpack_from('<I', hdr, 0x0138)[0]
key0_size = struct.unpack_from('<I', hdr, 0x013C)[0]
with open(bin_path, 'rb') as f:
    f.seek(key0_off)
    raw = f.read(key0_size)

n = key0_size // 10
records = []
for i in range(n):
    b = i * 10
    records.append({
        'rid':    i,
        'type':   raw[b],
        'slot':   raw[b+1],
        'offset': struct.unpack_from('<I', raw, b+2)[0],
        'size':   struct.unpack_from('<I', raw, b+6)[0],
    })

print(f"Key-0: {n} records total\n")

# ── Per-slot type summary ───────────────────────────────────────────────
slot_types = defaultdict(Counter)
for r in records:
    if r['size'] > 0:
        slot_types[r['slot']][r['type']] += 1

print("Resource types per slot:")
for slot in sorted(slot_types):
    parts = '  '.join(f"0x{t:02X}×{c}" for t, c in sorted(slot_types[slot].items()))
    print(f"  Slot {slot:03d}:  {parts}")

# ── Load slot files ─────────────────────────────────────────────────────
def load_slot(s):
    p = os.path.join(game_dir, f'G-NOME.{s:03d}')
    if os.path.exists(p):
        with open(p, 'rb') as f: return f.read()
    return None

# ── FourCC scanner ──────────────────────────────────────────────────────
FOURCCS = {
    b'MODL': 'MODL',
    b'GRND': 'GRND',
    b'OB3D': 'OB3D',
    b'FRME': 'FRME',
    b'MPRT': 'MPRT',
    b'OPRT': 'OPRT',
}

def hexdump(data, max_bytes=256, indent='    '):
    out = []
    for i in range(0, min(len(data), max_bytes), 16):
        chunk = data[i:i+16]
        h = ' '.join(f'{b:02X}' for b in chunk)
        a = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        out.append(f"{indent}{i:04X}: {h:<47}  |{a}|")
    if len(data) > max_bytes:
        out.append(f"{indent}... ({len(data)-max_bytes} more bytes)")
    return '\n'.join(out)

# ── Mission 1-1 slots ───────────────────────────────────────────────────
MISSION_SLOTS = [5, 10, 19, 20, 71]

print("\n" + "="*72)
print("FOURCC SCAN FOR MISSION 1-1 SLOTS")
print("="*72)

for slot_num in MISSION_SLOTS:
    data = load_slot(slot_num)
    if data is None:
        print(f"\nSlot {slot_num:03d}: NOT FOUND")
        continue

    print(f"\n── Slot {slot_num:03d} ({len(data):,} bytes) ──────────────────────────────────")

    # Scan at 4-byte boundaries
    found = defaultdict(list)
    for off in range(0, len(data) - 4, 4):
        tag = data[off:off+4]
        if tag in FOURCCS:
            found[FOURCCS[tag]].append(off)

    for tag_name, offsets in sorted(found.items()):
        print(f"  {tag_name}: {len(offsets)} occurrences at "
              f"{['0x%06X'%o for o in offsets[:8]]}{'...' if len(offsets)>8 else ''}")

    # Fully dump GRND blocks
    for off in found.get('GRND', []):
        # Find end: next FOURCC or 4KB limit
        end = off + 4
        while end < len(data) - 4:
            if data[end:end+4] in FOURCCS:
                break
            end += 4
        blob = data[off:end]
        print(f"\n  GRND at 0x{off:06X}  ({len(blob)} bytes):")
        print(hexdump(blob, max_bytes=512))

# ── Non-MODL/BITMAP Key-0 records for mission slots ────────────────────
SKIP_TYPES = {0x01, 0x07}

print("\n" + "="*72)
print("NON-MODL/BITMAP KEY-0 RECORDS FOR MISSION 1-1 SLOTS")
print("="*72)

slot_data_cache = {}
for slot_num in MISSION_SLOTS:
    recs = [r for r in records
            if r['slot'] == slot_num
            and r['size'] > 0
            and r['type'] not in SKIP_TYPES]
    if not recs:
        print(f"\nSlot {slot_num:03d}: no interesting records")
        continue

    print(f"\n── Slot {slot_num:03d}: {len(recs)} non-MODL/BITMAP records ────")

    if slot_num not in slot_data_cache:
        slot_data_cache[slot_num] = load_slot(slot_num)
    data = slot_data_cache[slot_num]

    for r in recs:
        off, sz, tp = r['offset'], r['size'], r['type']
        chunk = data[off:off+sz] if data else b''
        # Try to identify FourCC at start
        tag = chunk[:4].decode('latin-1', errors='replace') if len(chunk)>=4 else '????'
        print(f"\n  rid={r['rid']:5d}  type=0x{tp:02X}  off=0x{off:06X}  "
              f"size={sz:6d}  tag='{tag}'")
        print(hexdump(chunk, max_bytes=128 if sz > 128 else sz))

print("\nDone.")
