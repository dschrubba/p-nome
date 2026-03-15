"""
gnome.model
===========
Parses MODL bytecode streams (resource type 0x07) and builds Panda3D NodePaths.

Bytecode is a flat stream of little-endian uint32 words.
Opcode arg counts from GNOME_ModelFormat.md §4.1.

Key corrections (from gnome_extract_textured_v5.py + RENDER.R32 decompile):

  Opcode 60 (RwVertexExt):
    Stream layout: [x][y][z][18][u][v][20]
    words[ap+0..2] = x,y,z position  (NOT normals)
    words[ap+4]    = u  (float)
    words[ap+5]    = v  (float)
    Confirmed from RENDER.R32 dispatch table comment in extraction script.

  Opcode 46 (ReadTexture):
    Carries a dev-time source path. Only the uppercase filename is used
    as a key into the per-MODL atlas built from resource_id+1.

  Opcode 61 (TextureFileLoad):
    Bitmap is embedded inline in the MODL word stream (NOT a resource ID).
    Layout after opcode word:
      [byte_count][dat_off][path_bytes...][bitmap_header+pixels]
    Confirmed from FUN_10003e81 in RENDER.R32 and extraction script.
"""

import struct
from typing import Dict, Optional, List, Tuple

from panda3d.core import (
    GeomVertexFormat, GeomVertexData, GeomVertexWriter,
    Geom, GeomTriangles, GeomNode,
    NodePath, PandaNode,
    LMatrix4f, LVector4f,
    Texture,
)

from .textures import decode_inline_bitmap

# ---------------------------------------------------------------------------
# Opcode constants
# ---------------------------------------------------------------------------
OP_CLUMP_BEGIN      = 6
OP_CLUMP_END        = 7
OP_SET_COLOR        = 8
OP_SET_GEOM_SAMPLE  = 13
OP_SET_HINTS        = 15
OP_IDENTITY_CTM     = 16
OP_JOINT_BEGIN      = 20
OP_JOINT_END        = 21
OP_SET_LIGHT_SAMPLE = 22
OP_MAT_BEGIN        = 23
OP_MAT_END          = 24
OP_SET_MAT_MODES    = 25
OP_MODEL_BEGIN      = 26
OP_MODEL_END        = 27
OP_SET_OPACITY      = 28
OP_POLYGON          = 29
OP_QUAD             = 35
OP_SET_SURFACE      = 44
OP_SET_TAG          = 45
OP_READ_TEXTURE     = 46
OP_SET_TEX_MODES    = 50
OP_NOP              = 51
OP_TRANSFORM_CTM    = 52
OP_TRANSFORM_BEGIN  = 53
OP_TRANSFORM_END    = 54
OP_TRIANGLE         = 57
OP_VERTEX           = 59
OP_VERTEX_EXT       = 60
OP_TEXTURE_LOAD     = 61     # variable-length; inline bitmap payload

_FIXED_ARGS = {
    OP_CLUMP_BEGIN:      0,
    OP_CLUMP_END:        0,
    OP_SET_COLOR:        3,
    OP_SET_GEOM_SAMPLE:  1,
    OP_SET_HINTS:        1,
    OP_IDENTITY_CTM:     0,
    OP_JOINT_BEGIN:      0,
    OP_JOINT_END:        0,
    OP_SET_LIGHT_SAMPLE: 1,
    OP_MAT_BEGIN:        0,
    OP_MAT_END:          0,
    OP_SET_MAT_MODES:    1,
    OP_MODEL_BEGIN:      0,
    OP_MODEL_END:        0,
    OP_SET_OPACITY:      1,
    OP_QUAD:             4,
    OP_SET_SURFACE:      3,
    OP_SET_TAG:          1,
    OP_SET_TEX_MODES:    1,
    OP_NOP:              0,
    OP_TRANSFORM_CTM:    16,
    OP_TRANSFORM_BEGIN:  0,
    OP_TRANSFORM_END:    0,
    OP_TRIANGLE:         3,
    OP_VERTEX:           3,
    OP_VERTEX_EXT:       7,
    # OP_READ_TEXTURE and OP_TEXTURE_LOAD are variable-length, handled below
}


def _f(w):
    """Reinterpret a uint32 word as an IEEE 754 float."""
    return struct.unpack('<f', struct.pack('<I', w))[0]


def _path_to_filename(path_str):
    """Strip a dev-time path to just the uppercase filename."""
    return path_str.replace('/', '\\').split('\\')[-1].upper().strip('\x00')


# ---------------------------------------------------------------------------
# Per-clump geometry accumulator
# ---------------------------------------------------------------------------
class _ClumpState:
    def __init__(self):
        self.vertices     = []    # list of (x, y, z) — CTM already applied
        self.uvs          = []    # list of (u, v)
        self.faces        = []    # list of [v0, v1, v2] (0-based)
        self.ctm          = LMatrix4f.identMat()
        self.color        = (1.0, 1.0, 1.0)
        self.opacity      = 1.0
        self.tex_filename = None  # str  — from opcode 46 (atlas key)
        self.tex_inline   = None  # Texture — decoded from opcode 61

    def add_vertex(self, x, y, z, u=0.0, v=0.0):
        pt  = LVector4f(x, y, z, 1.0)
        pt2 = self.ctm.xform(pt)
        self.vertices.append((pt2.x, pt2.y, pt2.z))
        self.uvs.append((u, v))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
class ModlParser:
    """
    Parses a MODL resource blob into a Panda3D NodePath.

    Parameters
    ----------
    palette         : 256-entry [(R,G,B)] list for decoding opcode-61 bitmaps
    res_tex_loader  : callable(res_id) -> Optional[Texture]  (fallback)
    """

    def __init__(self, palette=None, res_tex_loader=None):
        self._palette        = palette or [(i, i, i) for i in range(256)]
        self._res_tex_loader = res_tex_loader or (lambda r: None)

    # ------------------------------------------------------------------
    def parse(self, data, name='model', atlas=None):
        # type: (bytes, str, Optional[Dict[str, Texture]]) -> NodePath
        """
        Parse a raw MODL resource blob.

        atlas — UPPERCASE_FILENAME → Texture for textures stored in the
                companion texture-data resource (resource_id + 1).
        """
        if atlas is None:
            atlas = {}
        if len(data) < 8:
            return NodePath(PandaNode(name))

        # Locate MODL FourCC (may be offset by MODEL_3D pointer patch)
        tag = struct.unpack_from('<I', data, 0)[0]
        if tag != 0x4C444F4D:   # 'MODL'
            found = -1
            for off in range(0, min(64, len(data) - 3)):
                if data[off:off + 4] == b'MODL':
                    found = off
                    break
            if found < 0:
                return NodePath(PandaNode(name))
            data = data[found:]

        words = list(struct.unpack_from('<%dI' % ((len(data) - 8) // 4),
                                        data, 8))
        return self._interpret(words, name, atlas)

    # ------------------------------------------------------------------
    def _interpret(self, words, name, atlas):
        # type: (list, str, Dict[str, Texture]) -> NodePath
        root        = NodePath(PandaNode(name))
        n           = len(words)
        pos         = 0
        clump_stack = []
        current     = None
        ctm_stack   = []
        clump_index = 0

        while pos < n:
            op   = words[pos]
            pos += 1

            if op == OP_MODEL_END:
                break

            # ----------------------------------------------------------------
            # Variable-length: Polygon (N-gon)
            # ----------------------------------------------------------------
            if op == OP_POLYGON:
                if pos >= n: break
                nsides  = words[pos]; pos += 1
                if nsides < 3 or nsides > 64 or pos + nsides > n:
                    break
                verts   = [words[pos + i] for i in range(nsides)]
                pos    += nsides
                if current is not None:
                    for i in range(1, nsides - 1):
                        current.faces.append([verts[0] - 1,
                                              verts[i] - 1,
                                              verts[i + 1] - 1])
                continue

            # ----------------------------------------------------------------
            # Variable-length: ReadTexture (opcode 46)
            # Path is a dev-time build path. Only the filename portion is
            # used as the atlas lookup key — identical to lstrcmpiA logic in
            # FUN_10003fcb (RENDER.R32).
            # ----------------------------------------------------------------
            if op == OP_READ_TEXTURE:
                if pos >= n: break
                wc   = words[pos]; pos += 1
                if wc > 0:
                    if pos + wc > n: break
                    raw = bytearray()
                    for _ in range(wc):
                        raw += struct.pack('<I', words[pos])
                        pos += 1
                    nul      = raw.find(0)
                    path_str = (raw[:nul] if nul >= 0 else raw).decode(
                                    'latin-1', errors='replace')
                    if current is not None:
                        current.tex_filename = _path_to_filename(path_str)
                continue

            # ----------------------------------------------------------------
            # Variable-length: TextureFileLoad (opcode 61)
            # Bitmap is EMBEDDED IN THE MODL STREAM.  Layout:
            #   [byte_count][dat_off][path_bytes...][bitmap_header+pixels]
            # Confirmed from FUN_10003e81 in RENDER.R32 + extraction script.
            # ----------------------------------------------------------------
            if op == OP_TEXTURE_LOAD:
                fname, tex, wc = decode_inline_bitmap(
                    words, pos, n, self._palette)
                pos += wc
                if current is not None:
                    if fname:
                        current.tex_filename = fname
                    if tex is not None:
                        current.tex_inline = tex
                continue

            # ----------------------------------------------------------------
            # Fixed-arg opcodes
            # ----------------------------------------------------------------
            nargs = _FIXED_ARGS.get(op)
            if nargs is None:
                continue   # unknown — safe skip

            if pos + nargs > n:
                break
            args  = words[pos: pos + nargs]
            pos  += nargs

            # --- dispatch ---
            if op == OP_MODEL_BEGIN:
                pass

            elif op == OP_CLUMP_BEGIN:
                c = _ClumpState()
                clump_stack.append(c)
                current = c

            elif op == OP_CLUMP_END:
                if clump_stack:
                    finished = clump_stack.pop()
                    np = self._build_geom_node(
                        finished, '%s_c%d' % (name, clump_index), atlas)
                    clump_index += 1
                    if np is not None:
                        np.reparentTo(root)
                current = clump_stack[-1] if clump_stack else None

            elif op == OP_TRANSFORM_BEGIN:
                ctm_stack.append(
                    LMatrix4f(current.ctm) if current
                    else LMatrix4f.identMat())

            elif op == OP_TRANSFORM_END:
                if ctm_stack:
                    m = ctm_stack.pop()
                    if current:
                        current.ctm = m

            elif op == OP_TRANSFORM_CTM:
                fa = [_f(a) for a in args]
                current.ctm = LMatrix4f(
                    fa[0],  fa[1],  fa[2],  fa[3],
                    fa[4],  fa[5],  fa[6],  fa[7],
                    fa[8],  fa[9],  fa[10], fa[11],
                    fa[12], fa[13], fa[14], fa[15],
                ) if current else LMatrix4f.identMat()

            elif op == OP_IDENTITY_CTM:
                if current:
                    current.ctm = LMatrix4f.identMat()

            elif op == OP_VERTEX:
                # [x][y][z]  — position, apply CTM
                if current:
                    current.add_vertex(_f(args[0]), _f(args[1]), _f(args[2]))

            elif op == OP_VERTEX_EXT:
                # [x][y][z][18][u][v][20]
                # args[0,1,2] = position  (confirmed from RENDER.R32 dispatch)
                # args[4,5]   = UV coords
                if current:
                    current.add_vertex(
                        _f(args[0]), _f(args[1]), _f(args[2]),
                        _f(args[4]), _f(args[5]),
                    )

            elif op == OP_TRIANGLE:
                if current:
                    current.faces.append([args[0]-1, args[1]-1, args[2]-1])

            elif op == OP_QUAD:
                if current:
                    v0,v1,v2,v3 = args[0]-1,args[1]-1,args[2]-1,args[3]-1
                    current.faces.append([v0, v1, v2])
                    current.faces.append([v0, v2, v3])

            elif op == OP_SET_COLOR:
                if current:
                    current.color = (_f(args[0]), _f(args[1]), _f(args[2]))

            elif op == OP_SET_OPACITY:
                if current:
                    current.opacity = _f(args[0])

            # All remaining fixed opcodes are surface/hint metadata — no-op.

        return root

    # ------------------------------------------------------------------
    def _build_geom_node(self, clump, name, atlas):
        # type: (_ClumpState, str, Dict[str, Texture]) -> Optional[NodePath]
        verts = clump.vertices
        faces = clump.faces
        if not verts or not faces:
            return None

        uvs = clump.uvs
        nv  = len(verts)

        fmt   = GeomVertexFormat.getV3n3t2()
        vdata = GeomVertexData(name, fmt, Geom.UHStatic)
        vdata.setNumRows(nv)

        v_wr = GeomVertexWriter(vdata, 'vertex')
        n_wr = GeomVertexWriter(vdata, 'normal')
        t_wr = GeomVertexWriter(vdata, 'texcoord')

        for i in range(nv):
            x, y, z = verts[i]
            v_wr.addData3(x, y, z)
            n_wr.addData3(0.0, 0.0, 1.0)   # placeholder; no normals in stream
            u, v = uvs[i] if i < len(uvs) else (0.0, 0.0)
            t_wr.addData2(u, v)

        tris = GeomTriangles(Geom.UHStatic)
        for face in faces:
            v0, v1, v2 = face
            if 0 <= v0 < nv and 0 <= v1 < nv and 0 <= v2 < nv:
                tris.addVertices(v0, v1, v2)
        tris.closePrimitive()

        geom  = Geom(vdata)
        geom.addPrimitive(tris)
        gnode = GeomNode(name)
        gnode.addGeom(geom)
        np = NodePath(gnode)

        # Colour
        r, g, b = clump.color
        np.setColor(r, g, b, clump.opacity)

        # Texture: opcode-46 atlas lookup, then opcode-61 inline, then fallback
        tex = None
        if clump.tex_filename:
            tex = atlas.get(clump.tex_filename)
        if tex is None and clump.tex_inline is not None:
            tex = clump.tex_inline
        if tex is not None:
            np.setTexture(tex)

        return np
