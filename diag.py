#!/usr/bin/env python
"""
G-NOME MODL Diagnostic Tool
============================
Scans slot files for MODL blocks and prints geometry statistics.
Run with ppython so the gnome package is importable:

  cd G:\Panda3D\G-NOME
  "C:\Panda3D-1.10.16-x64\python\ppython.exe" diag.py

No Panda3D window opens — all output goes to the console.
"""

import os, struct, sys

# ---------------------------------------------------------------------------
# Minimal MODL parser (no Panda3D dependency) for diagnostic output
# ---------------------------------------------------------------------------
MODL_TAG = b'MODL'

OPCODE_ARGS = {
    6:0, 7:0, 8:3, 13:1, 15:1, 16:0, 17:0, 20:0, 21:0, 22:1,
    23:0, 24:0, 25:1, 26:0, 27:0, 28:1, 29:-1, 35:4, 44:3, 45:1,
    46:-1, 50:1, 51:0, 52:16, 53:0, 54:0, 57:3, 59:3, 60:7, 61:-1,
}
OPNAMES = {
    6:'ClumpBegin', 7:'ClumpEnd', 8:'SetColor', 13:'SetGeomSample',
    15:'SetHints', 16:'IdentityCTM', 20:'JointBegin', 21:'JointEnd',
    22:'SetLightSamp', 23:'MatBegin', 24:'MatEnd', 25:'SetMatModes',
    26:'ModelBegin', 27:'ModelEnd', 28:'SetOpacity', 29:'Polygon',
    35:'Quad', 44:'SetSurface', 45:'SetTag', 46:'ReadTexture',
    50:'SetTexModes', 51:'NOP', 52:'TransformCTM', 53:'TransBegin',
    54:'TransEnd', 57:'Triangle', 59:'Vertex', 60:'VertexExt', 61:'TexLoad',
}

def _f(raw, off):
    return struct.unpack_from('<f', raw, off)[0]

def analyse_modl(data, base, verbose=False):
    """
    Parse one MODL block starting at byte `base` (the MODL FourCC).
    Returns a dict of stats.
    """
    if base + 8 > len(data):
        return None

    num_sub = struct.unpack_from('<I', data, base + 4)[0]

    stats = {
        'num_subclumps': num_sub,
        'clumps': 0,
        'vertices': 0,
        'faces': 0,
        'ctms': 0,
        'xmin': float('inf'), 'xmax': float('-inf'),
        'ymin': float('inf'), 'ymax': float('-inf'),
        'zmin': float('inf'), 'zmax': float('-inf'),
        'opcodes_seen': set(),
        'stream_words': 0,
        'stopped_at': None,
    }

    # Current CTM (column-major 16 floats >> stored flat)
    ctm = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    ctm_stack = []

    def rw_transform(x, y, z):
        return (
            ctm[0]*x + ctm[4]*y + ctm[8]*z  + ctm[12],
            ctm[1]*x + ctm[5]*y + ctm[9]*z  + ctm[13],
            ctm[2]*x + ctm[6]*y + ctm[10]*z + ctm[14],
        )

    i = base + 8   # start of bytecode stream (byte offset)
    end = len(data)
    word_count = 0

    while i + 4 <= end:
        op = struct.unpack_from('<I', data, i)[0]
        if op < 1 or op > 62:
            stats['stopped_at'] = 'invalid_op_%d_at_0x%X' % (op, i - base)
            break
        if op == 27:   # ModelEnd
            i += 4; word_count += 1
            break

        nargs = OPCODE_ARGS.get(op)
        if nargs is None:
            stats['stopped_at'] = 'unknown_op_%d' % op
            break

        stats['opcodes_seen'].add(op)

        if nargs == 0:
            if   op == 53: ctm_stack.append(list(ctm))
            elif op == 54: ctm = ctm_stack.pop() if ctm_stack else [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            elif op == 6:  stats['clumps'] += 1
            elif op == 16: ctm = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            i += 4; word_count += 1

        elif nargs == -1:
            i += 4; word_count += 1
            if op == 46:   # ReadTexture [wc][path_words...]
                if i + 4 > end: break
                wc = struct.unpack_from('<I', data, i)[0]
                if verbose and wc > 0 and i + 4 + wc*4 <= end:
                    raw_str = data[i+4 : i+4+wc*4]
                    nul = raw_str.find(b'\x00')
                    ps = raw_str[:nul].decode('ascii','replace') if nul>=0 else raw_str.decode('ascii','replace')
                    print('      ReadTexture: %s' % ps.strip())
                i += 4 + wc * 4; word_count += 1 + wc

            elif op == 61: # TextureFileLoad [byte_cnt][dat_off][...]
                if i + 4 > end: break
                bc = struct.unpack_from('<I', data, i)[0]
                wc = bc >> 2
                i += 4 + wc * 4; word_count += 1 + wc

            elif op == 29: # Polygon [nsides][v0...vN-1]
                if i + 4 > end: break
                ns = struct.unpack_from('<I', data, i)[0]
                if ns < 3 or ns > 64: break
                stats['faces'] += ns - 2
                i += 4 + ns * 4; word_count += 1 + ns

        else:
            ap = i + 4
            if ap + nargs * 4 > end: break

            if op == 52:   # TransformCTM — 16 floats REPLACE current CTM
                ctm = list(struct.unpack_from('<16f', data, ap))
                stats['ctms'] += 1
                if verbose:
                    tx,ty,tz = ctm[12], ctm[13], ctm[14]
                    print('      CTM translation: (%.2f, %.2f, %.2f)' % (tx,ty,tz))

            elif op == 59: # Vertex [x,y,z]
                lx = _f(data, ap)
                ly = _f(data, ap+4)
                lz = _f(data, ap+8)
                wx,wy,wz = rw_transform(lx,ly,lz)
                stats['vertices'] += 1
                stats['xmin'] = min(stats['xmin'], wx)
                stats['xmax'] = max(stats['xmax'], wx)
                stats['ymin'] = min(stats['ymin'], wy)
                stats['ymax'] = max(stats['ymax'], wy)
                stats['zmin'] = min(stats['zmin'], wz)
                stats['zmax'] = max(stats['zmax'], wz)

            elif op == 60: # VertexExt [x,y,z,18,u,v,20]
                lx = _f(data, ap)
                ly = _f(data, ap+4)
                lz = _f(data, ap+8)
                wx,wy,wz = rw_transform(lx,ly,lz)
                stats['vertices'] += 1
                stats['xmin'] = min(stats['xmin'], wx)
                stats['xmax'] = max(stats['xmax'], wx)
                stats['ymin'] = min(stats['ymin'], wy)
                stats['ymax'] = max(stats['ymax'], wy)
                stats['zmin'] = min(stats['zmin'], wz)
                stats['zmax'] = max(stats['zmax'], wz)

            elif op == 57: # Triangle
                stats['faces'] += 1

            elif op == 35: # Quad
                stats['faces'] += 2

            i += 4 + nargs * 4
            word_count += 1 + nargs

    stats['stream_words'] = word_count
    return stats


MAX_UNIT_BLOCKS = 10

def scan_slot(slot_path, slot_num, verbose_first=False):
    """Scan one NNN file and print stats for every MODL block found."""
    print('\n=== Slot %03d: %s ===' % (slot_num, os.path.basename(slot_path)))
    if not os.path.exists(slot_path):
        print('  NOT FOUND')
        return

    data = open(slot_path, 'rb').read()
    print('  File size: %s bytes (%.1f KB)' % ('{:,}'.format(len(data)), len(data)/1024))

    # Scan at 4-byte boundaries (matches extraction script)
    modl_offsets = []
    for off in range(0, len(data) - 4, 4):
        if data[off:off+4] == MODL_TAG:
            modl_offsets.append(off)

    print('  MODL blocks found: %d' % len(modl_offsets))
    if not modl_offsets:
        return

    total_verts = 0
    total_faces = 0
    non_empty   = 0

    for k, off in enumerate(modl_offsets):
        verbose = verbose_first and k == 0
        if verbose:
            print('  --- Block 0 detailed trace ---')
        stats = analyse_modl(data, off, verbose=verbose)
        if stats is None:
            continue

        has_geo = stats['vertices'] > 0 and stats['faces'] > 0
        if has_geo:
            non_empty += 1
            total_verts += stats['vertices']
            total_faces += stats['faces']

        # Print summary for first few and any with geometry
        if k < 5 or has_geo:
            xr = '%.1f..%.1f' % (stats['xmin'], stats['xmax']) if stats['vertices'] else 'n/a'
            yr = '%.1f..%.1f' % (stats['ymin'], stats['ymax']) if stats['vertices'] else 'n/a'
            zr = '%.1f..%.1f' % (stats['zmin'], stats['zmax']) if stats['vertices'] else 'n/a'
            stop = (' STOPPED:%s' % stats['stopped_at']) if stats['stopped_at'] else ''
            print('  [%3d] off=0x%06X  sub=%d  verts=%4d  faces=%4d  '
                  'ctms=%3d  x=%s  y=%s  z=%s%s'
                  % (k, off,
                     stats['num_subclumps'],
                     stats['vertices'], stats['faces'],
                     stats['ctms'], xr, yr, zr, stop))

    print('  Non-empty blocks: %d / %d' % (non_empty, len(modl_offsets)))
    print('  Total vertices: %s' % '{:,}'.format(total_verts))
    print('  Total faces:    %s' % '{:,}'.format(total_faces))

    # Show what LOD/dedup filtering would keep
    import hashlib
    n = len(modl_offsets)
    if n <= MAX_UNIT_BLOCKS:
        print('  LOD filter: unit model >> render block[0] only (skip %d lower LODs)' % (n - 1))
    else:
        seen = {}
        kept = []
        skipped = []
        for k, off in enumerate(modl_offsets):
            end = modl_offsets[k+1] if k+1 < n else len(data)
            digest = hashlib.md5(data[off:end]).hexdigest()
            if digest not in seen:
                seen[digest] = k
                kept.append(k)
            else:
                skipped.append(k)
        print('  Content-hash dedup: keep %d / %d blocks (skip %d exact duplicates)'
              % (len(kept), n, len(skipped)))
        print('  Keep block indices: %s' % kept)
        if skipped:
            print('  Skip block indices: %s' % skipped)


def main():
    # Read data_dir from gnome.ini
    import configparser
    ini = configparser.ConfigParser()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    ini_path = os.path.join(script_dir, 'gnome.ini')
    if not os.path.exists(ini_path):
        print('ERROR: gnome.ini not found next to diag.py')
        sys.exit(1)
    ini.read(ini_path)
    game_dir = ini.get('game', 'data_dir').strip()
    print('Game data directory: %s' % game_dir)

    # Mission 1-1 slots
    SLOTS = [5, 10, 19, 20]

    for slot in SLOTS:
        path = os.path.join(game_dir, 'G-NOME.%03d' % slot)
        scan_slot(path, slot, verbose_first=True)

    print('\nDone.')

if __name__ == '__main__':
    main()
