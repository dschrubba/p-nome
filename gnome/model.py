"""
gnome.model
===========
Parses MODL bytecode streams and builds Panda3D NodePaths.

Key findings from decompile analysis (RENDER.R32, RWL20.DLL):

  FUN_10003432 (RENDER.R32) — the actual bytecode dispatch engine:
    - Reads opcode = stream[pos] - 1  (opcodes are 1-based in stream)
    - Dispatches through a 36-byte-stride table at DAT_10037050
    - Arg types in dispatch table: 1=raw value, 7=ptr(no advance),
      9=ptr-or-null, 0xd=16-float matrix (via RwSetMatrixElements), etc.

  TransformCTM (opcode 52) — dispatch arg type 0xd:
    - Reads 16 floats from stream via RwSetMatrixElements into scratch matrix
    - Calls RwTransformCTM(scratch_matrix)
    - RwTransformCTM copies scratch matrix INTO the current CTM (REPLACE, not multiply)
    - Confirmed: FUN_100490e0 is a plain memcpy, not matrix multiply
    - Our LMatrix4f construction is correct (column-major stream → row-major Panda3D)

  RwVertex (opcode 59):
    - Calls FUN_1001bdc0() to get current CTM
    - Calls RwTransformPoint(pos, ctm) which applies column-major multiply
    - Result: world_x = m[0]*lx + m[4]*ly + m[8]*lz + m[12]  etc.

  RwVertexExt (opcode 60) — stream layout [x][y][z][18][u][v][20]:
    - param_1,2,3 = x,y,z POSITION (not normals — the format doc was wrong)
    - param_4 = pointer to [18, u, v] in stream → UV = param_4[0], param_4[1]
      Wait: *param_4=18, param_4[1]=u, param_4[2]=v?
      No — from RWL20: RwSetClumpVertexUV(clump, vtx, *param_4, param_4[1])
      = u=*param_4, v=param_4[1]. And the dispatch type 0x12/0x13 handling
      means param_4 points PAST the 18 constant, directly at u.
      Cross-confirmed by extraction script: u=args[4], v=args[5].
    - param_5 = pointer to normal block (optional, may be null)
    - CONFIRMED from extraction script comment and RWL20 decompile:
        words[ap+0..2] = x,y,z   words[ap+4] = u   words[ap+5] = v
        (words[ap+3]=18=0x12, words[ap+6]=20=0x14 are block-length markers)

  UV coordinates:
    - User confirmed: the game uses TEXTURE PROJECTION, not per-vertex UVs.
    - UV fields in VertexExt are present in the stream but not used for
      standard UV mapping by the game renderer.
    - We do NOT apply UVs (pure geometry rendering).

  TransformBegin/End (opcodes 53/54):
    - Push/pop the global CTM stack. CTM is GLOBAL (not per-clump).
    - The extraction script confirms: current_ctm is global state.

  Coordinate system:
    - RenderWare 2 is column-major, right-handed, Y-up.
    - Our LMatrix4f construction matches this (verified by math).
    - Panda3D is Z-up; caller applies scene_root.setP(90) for conversion.
"""

import struct
from typing import Dict, Optional

from panda3d.core import (
    GeomVertexFormat, GeomVertexData, GeomVertexWriter,
    Geom, GeomTriangles, GeomNode,
    NodePath, PandaNode,
    LMatrix4f, LVector4f,
)

# ---------------------------------------------------------------------------
# Opcode constants (1-based in stream, stored as-is here for readability)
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
OP_TEXTURE_LOAD     = 61

# Fixed word counts consumed per opcode (including opcode word itself = +1 applied by caller)
# Variable-length ops are handled inline.
_FIXED_WORDS = {
    OP_CLUMP_BEGIN:      1,   # opcode only
    OP_CLUMP_END:        1,
    OP_SET_COLOR:        4,   # opcode + 3 floats
    OP_SET_GEOM_SAMPLE:  2,
    OP_SET_HINTS:        2,
    OP_IDENTITY_CTM:     1,
    OP_JOINT_BEGIN:      1,
    OP_JOINT_END:        1,
    OP_SET_LIGHT_SAMPLE: 2,
    OP_MAT_BEGIN:        1,
    OP_MAT_END:          1,
    OP_SET_MAT_MODES:    2,
    OP_MODEL_BEGIN:      1,
    OP_MODEL_END:        1,
    OP_SET_OPACITY:      2,
    OP_QUAD:             5,   # opcode + 4 indices
    OP_SET_SURFACE:      4,
    OP_SET_TAG:          2,
    OP_SET_TEX_MODES:    2,
    OP_NOP:              1,
    OP_TRANSFORM_CTM:    17,  # opcode + 16 floats
    OP_TRANSFORM_BEGIN:  1,
    OP_TRANSFORM_END:    1,
    OP_TRIANGLE:         4,   # opcode + 3 indices
    OP_VERTEX:           4,   # opcode + 3 floats (x, y, z)
    OP_VERTEX_EXT:       8,   # opcode + 7 words [x,y,z,18,u,v,20]
}


def _f(w):
    """Reinterpret a uint32 word as an IEEE-754 float."""
    return struct.unpack('<f', struct.pack('<I', w))[0]


# ---------------------------------------------------------------------------
# Per-clump geometry accumulator
# ---------------------------------------------------------------------------
class _ClumpState:
    def __init__(self):
        self.vertices = []   # list of (x, y, z) — already CTM-transformed
        self.faces    = []   # list of [v0, v1, v2]  (0-based)
        self.color    = (1.0, 1.0, 1.0)
        self.opacity  = 1.0
        self.tex_name = None  # str — from opcode 46 (atlas key), unused for now


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------
class ModlParser:
    """
    Parse a raw MODL blob (bytes starting with the 'MODL' FourCC) into a
    Panda3D NodePath containing one GeomNode per clump.

    atlas: UPPERCASE_FILENAME -> Texture (currently unused; user confirmed
           the game uses texture projection, not per-vertex UVs).
    """

    def parse(self, data, name='model', atlas=None):
        # type: (bytes, str, object) -> NodePath
        if len(data) < 8:
            return NodePath(PandaNode(name))

        # Locate MODL FourCC.  The resource may have been loaded starting at
        # the FourCC (type 0x07 from Key-0) or may carry a 4-byte MODEL_3D
        # pointer-patch prefix (type 0x0B).
        start = 0
        if data[0:4] != b'MODL':
            idx = data.find(b'MODL', 0, 64)
            if idx < 0:
                return NodePath(PandaNode(name))
            start = idx

        # MODL layout: [FourCC(4)][num_subclumps(4)][bytecode...]
        word_count = (len(data) - start - 8) // 4
        if word_count <= 0:
            return NodePath(PandaNode(name))
        words = list(struct.unpack_from('<%dI' % word_count, data, start + 8))
        return self._interpret(words, name)

    # ------------------------------------------------------------------
    def _interpret(self, words, name):
        # type: (list, str) -> NodePath
        root        = NodePath(PandaNode(name))
        n           = len(words)
        pos         = 0

        # Global CTM state (mirrors the RW2 CTM stack — NOT per-clump)
        current_ctm = LMatrix4f.identMat()
        ctm_stack   = []

        clump_stack  = []
        current      = None   # type: Optional[_ClumpState]
        clump_index  = 0

        while pos < n:
            op   = words[pos]
            pos += 1  # advance past opcode

            if op == OP_MODEL_END:
                break

            # ----------------------------------------------------------
            # Variable-length: Polygon (N-gon fan triangulation)
            # ----------------------------------------------------------
            if op == OP_POLYGON:
                if pos >= n:
                    break
                nsides  = words[pos]; pos += 1
                if nsides < 3 or pos + nsides > n:
                    break
                idxs  = [words[pos + k] for k in range(nsides)]
                pos  += nsides
                if current is not None:
                    for k in range(1, nsides - 1):
                        current.faces.append([idxs[0]-1, idxs[k]-1, idxs[k+1]-1])
                continue

            # ----------------------------------------------------------
            # Variable-length: ReadTexture (opcode 46)
            # Dev-time path only; texture projection is used by game.
            # ----------------------------------------------------------
            if op == OP_READ_TEXTURE:
                if pos >= n:
                    break
                wc  = words[pos]; pos += 1
                if wc > 0:
                    if pos + wc > n:
                        break
                    raw = bytearray()
                    for _ in range(wc):
                        raw += struct.pack('<I', words[pos]); pos += 1
                    nul = raw.find(0)
                    ps  = (raw[:nul] if nul >= 0 else raw).decode('latin-1', errors='replace')
                    # Strip dev path to filename; store for future use
                    fname = ps.replace('/', '\\').split('\\')[-1].upper().strip('\x00')
                    if current is not None and fname:
                        current.tex_name = fname
                continue

            # ----------------------------------------------------------
            # Variable-length: TextureFileLoad (opcode 61)
            # Inline bitmap in MODL stream — skip payload for now.
            # ----------------------------------------------------------
            if op == OP_TEXTURE_LOAD:
                if pos >= n:
                    break
                byte_count = words[pos]; pos += 1
                word_count = (byte_count >> 2) if byte_count else 0
                pos += word_count
                continue

            # ----------------------------------------------------------
            # Fixed-length opcodes
            # ----------------------------------------------------------
            # Guard: opcodes outside 1..62 are not RW2 opcodes — stop.
            # This mirrors the extraction script's safety check:
            #   if opcode < 1 or opcode > 62: break
            if op < 1 or op > 62:
                break

            total = _FIXED_WORDS.get(op)
            if total is None:
                # Known valid opcode range but not in our dispatch table.
                # Skip safely with 0 extra words.
                continue

            extra = total - 1   # words AFTER the opcode
            if pos + extra > n:
                break
            args  = words[pos: pos + extra]
            pos  += extra

            # -- dispatch -----------------------------------------------
            if op == OP_MODEL_BEGIN:
                pass

            elif op == OP_CLUMP_BEGIN:
                c = _ClumpState()
                clump_stack.append(c)
                current = c

            elif op == OP_CLUMP_END:
                if clump_stack:
                    finished = clump_stack.pop()
                    np = self._build_geom(finished, '%s_c%d' % (name, clump_index))
                    clump_index += 1
                    if np is not None:
                        np.reparentTo(root)
                current = clump_stack[-1] if clump_stack else None

            elif op == OP_TRANSFORM_BEGIN:
                # Push global CTM
                ctm_stack.append(LMatrix4f(current_ctm))

            elif op == OP_TRANSFORM_END:
                # Pop global CTM
                if ctm_stack:
                    current_ctm = ctm_stack.pop()

            elif op == OP_TRANSFORM_CTM:
                # 16 floats in stream → REPLACE current CTM.
                # Stream is column-major (RW2); LMatrix4f constructor is
                # row-major, but placing column-major data row-by-row gives
                # the transpose, which makes xform() compute the correct
                # column-major multiply:
                #   result.x = fa[0]*x + fa[4]*y + fa[8]*z  + fa[12]  ✓
                fa = [_f(a) for a in args]
                current_ctm = LMatrix4f(
                    fa[0],  fa[1],  fa[2],  fa[3],
                    fa[4],  fa[5],  fa[6],  fa[7],
                    fa[8],  fa[9],  fa[10], fa[11],
                    fa[12], fa[13], fa[14], fa[15],
                )

            elif op == OP_IDENTITY_CTM:
                current_ctm = LMatrix4f.identMat()

            elif op == OP_VERTEX:
                # [x, y, z] local-space; apply global CTM for world position
                if current is not None:
                    pt  = LVector4f(_f(args[0]), _f(args[1]), _f(args[2]), 1.0)
                    pt2 = current_ctm.xform(pt)
                    current.vertices.append((pt2.x, pt2.y, pt2.z))

            elif op == OP_VERTEX_EXT:
                # [x][y][z][18][u][v][20]
                # args[0,1,2] = position  (confirmed from RWL20 + extraction script)
                # args[3]     = 18 (0x12, block-length marker — skip)
                # args[4,5]   = u, v  (game uses projection, not per-vertex UV)
                # args[6]     = 20 (0x14, block-length marker — skip)
                if current is not None:
                    pt  = LVector4f(_f(args[0]), _f(args[1]), _f(args[2]), 1.0)
                    pt2 = current_ctm.xform(pt)
                    current.vertices.append((pt2.x, pt2.y, pt2.z))

            elif op == OP_TRIANGLE:
                if current is not None:
                    current.faces.append([args[0]-1, args[1]-1, args[2]-1])

            elif op == OP_QUAD:
                if current is not None:
                    v0,v1,v2,v3 = args[0]-1, args[1]-1, args[2]-1, args[3]-1
                    current.faces.append([v0, v1, v2])
                    current.faces.append([v0, v2, v3])

            elif op == OP_SET_COLOR:
                if current is not None:
                    current.color = (_f(args[0]), _f(args[1]), _f(args[2]))

            elif op == OP_SET_OPACITY:
                if current is not None:
                    current.opacity = _f(args[0])

            # All other fixed opcodes are material/hint metadata — no-op.

        return root

    # ------------------------------------------------------------------
    def _build_geom(self, clump, name):
        # type: (_ClumpState, str) -> Optional[NodePath]
        verts = clump.vertices
        faces = clump.faces
        if not verts or not faces:
            return None

        nv  = len(verts)
        fmt = GeomVertexFormat.getV3()
        vdata = GeomVertexData(name, fmt, Geom.UHStatic)
        vdata.setNumRows(nv)
        v_wr = GeomVertexWriter(vdata, 'vertex')
        for x, y, z in verts:
            v_wr.addData3(x, y, z)

        tris = GeomTriangles(Geom.UHStatic)
        for face in faces:
            v0, v1, v2 = face
            if 0 <= v0 < nv and 0 <= v1 < nv and 0 <= v2 < nv:
                tris.addVertices(v0, v1, v2)
        if tris.getNumVertices() == 0:
            return None
        tris.closePrimitive()

        geom  = Geom(vdata)
        geom.addPrimitive(tris)
        gnode = GeomNode(name)
        gnode.addGeom(geom)
        np = NodePath(gnode)
        r, g, b = clump.color
        np.setColor(r, g, b, clump.opacity)
        return np
