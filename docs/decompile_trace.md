# G-NOME Decompile Trace — Scene Construction

Traced from RENDER.R32, RWL20.DLL, RTLIB32.DLL (Ghidra decompiles).  
Cross-referenced with gnome_extract_textured_v5.py.

---

## 1. Entry Points

| Function | What it does | Port status |
|---|---|---|
| `RtLibInit` (RENDER.R32) | Registers render-load proc `FUN_1000486c`, copy proc `FUN_100048a7`, free proc `FUN_10004a13` into the resource system | Not needed — we read raw bytes directly via ResourceManager |
| `RtStartup` (RTLIB32) | Top-level engine init; calls RtLibInit, opens G-NOME.BIN, loads all Key sections | `ResourceManager.__init__` |
| `RtService` (RTLIB32) | Per-frame pump — runs game logic, calls RENDER.R32 draw | Not needed for test |
| `RtFree` (RTLIB32) | Cleanup | `ResourceManager.close()` |

---

## 2. Resource Loading Chain

| Function | What it does | Port status |
|---|---|---|
| `ResOpenFile` (RTLIB32) | Opens G-NOME.BIN, validates 424-byte header (magic 0x4C37, version 2), loads Key-0/3/4, preloads segment data, lazily opens .NNN siblings | `ResourceManager.__init__`, `_parse_header`, `_load_key0`, `_load_preload_block` |
| `FUN_10044d1b` (RTLIB32) | Looks up a 10-byte resource record from Key-0 by ID: `chunk_ptr[(id/6500)] + (id%6500)*10` | `ResourceManager.record()` |
| `ResLoadResource` (RTLIB32) | Dispatches on record type: preloaded (0x0D–0x16) → RAM; type 0x01 → bitmap path; others → malloc+mmioRead | `ResourceManager.load()` |
| `FUN_10046267` (RTLIB32) | Loads Key-3 (86×8-byte lookup table) | Not needed for test |
| `FUN_1004636d` (RTLIB32) | Iterates all Key-0 records; lazily opens each .NNN sibling file on first encounter | `ResourceManager._open_slot()` |

---

## 3. Model Parsing

| Function | What it does | Port status |
|---|---|---|
| `FUN_100043f0` (RENDER.R32) | FourCC dispatch: `MODL` (0x4C444F4D) → bytecode parser; `OB3D` (0x4433424F) → composite object; `GRND` (0x444E5247) → terrain; `MPTR`/`OPTR` → pointer types | `ModlParser.parse()` handles MODL; OB3D/GRND not yet ported |
| `FUN_10003988` (RENDER.R32) | Calls `FUN_10003432` to execute MODL bytecode stream, returns RW clump handle | `ModlParser._interpret()` |
| `FUN_10003432` (RENDER.R32) | Main bytecode dispatch loop: reads 36-byte-stride dispatch table at `DAT_10037050`, executes opcode functions | `ModlParser._interpret()` — our opcode switch |
| `RwVertex` (RWL20) | Signature: `RwVertex(float x, float y, float z)`. Calls `FUN_1001bdc0()` to get current CTM, then `RwTransformPoint(&pos, ctm)` to transform position into model space | `OP_VERTEX` handler + `_ClumpState.add_vertex()` |
| `RwVertexExt` (RWL20) | Signature: `RwVertexExt(float x, float y, float z, uint* uv_ptr, float* normal_ptr)`. Same CTM transform as RwVertex. UV = `uv_ptr[0]`, `uv_ptr[1]`. Normal optional | `OP_VERTEX_EXT` handler — args[0..2]=position, args[4..5]=UV |
| `RwTransformPoint` (RWL20) | Transforms a point by the current CTM (column-major 4×4): `result.x = m[0]*x + m[4]*y + m[8]*z + m[12]` (etc.) | Implemented as `LMatrix4f.xform(pt)` with row-major storage of same coefficients — mathematically equivalent ✓ |
| `FUN_1001bdc0` (RWL20) | Gets the current top-of-CTM-stack matrix pointer | `_ClumpState.ctm` (current CTM after TransformBegin/End stack operations) |
| `RwTransformCTM` (opcode 52) | Sets current CTM to given 16-float matrix; does NOT multiply — replaces | `OP_TRANSFORM_CTM` handler: `current.ctm = LMatrix4f(fa[0..15])` |
| `RwSetClumpVertexUV` (RWL20) | Called from `RwVertexExt` with `uv_ptr[0]` and `uv_ptr[1]` as U and V | Handled: `u = _f(args[4])`, `v = _f(args[5])` |

---

## 4. Texture Loading

| Function | What it does | Port status |
|---|---|---|
| `FUN_10003fcb` (RENDER.R32) | Opcode-46 (ReadTexture) handler: strips dev-time path to filename, looks in texture name cache. On miss, calls `FUN_10003f0b` to load inline textures | `OP_READ_TEXTURE` handler — strips path to uppercase filename, looks up in `atlas` dict |
| `FUN_10003f0b` (RENDER.R32) | Loads `resource_id + 1` from NNN file; iterates 0x3D-tagged records; calls `FUN_10003e81` per record | `SceneLoader._build_atlas_for(rid)` → `build_atlas(data, palette)` |
| `FUN_10003e81` (RENDER.R32) | Record handler: `[byte_count][dat_off][path_bytes][bitmap_data]`. Advances stream by `byte_count >> 2` words. Calls `FUN_100039cf` | `textures.build_atlas()` — record parsing loop |
| `FUN_100039cf` (RENDER.R32) | Bitmap loader: strips path to filename (back-scan to last `\`), checks cache, calls `ResExpandBitmapRec` at `path_ptr + dat_off` | `bitmap.decode_raw_bitmap()` + palette application |
| `FUN_10003e81` (opcode-61 path) | Opcode-61 inline bitmap: `[byte_count][dat_off][path+bitmap embedded in MODL stream]` | `textures.decode_inline_bitmap()` called from `OP_TEXTURE_LOAD` handler |
| `RwReadTexture` (RWL20, via GetProcAddress) | RenderWare's texture loading API — not called directly by opcode handlers; the RENDER.R32 `INLINE_*` functions bypass it | Not needed — we handle texture loading ourselves |

---

## 5. Scene/World Construction — THE PLACEMENT GAP

**This is why all models currently render at the origin.**

| Function | What it does | Port status |
|---|---|---|
| `FUN_100056bd` (RENDER.R32) | **Spawn a game entity**: allocates entity struct, copies model's own CTM via `FUN_10004fd4`, then sets world position+orientation via `FUN_10004e10`+`FUN_10004f3a` | ❌ Not yet ported |
| `FUN_10004fd4` (RENDER.R32) | Reads the RW clump matrix into entity struct offset 0x30–0x50 (3×3 rotation) | ❌ Not yet ported |
| `FUN_10004e10` (RENDER.R32) | Writes entity struct rotation (offsets 0x30/0x3C/0x48 = look/right/up vectors) into RW CTM rows 0,1,2 | ❌ Not yet ported |
| `FUN_10004f3a` (RENDER.R32) | Writes entity struct position (offsets 0x0C/0x10/0x14 = x,y,z) into RW CTM row 3 (translation) | ❌ Not yet ported |
| `FUN_10003330` (RTLIB32) | Custom stack-machine script interpreter — executes level script bytecode from slot 071 | ❌ Not yet ported (complex VM) |
| `FUN_10003fad` (RTLIB32) | Script opcode 0x0D: spawns a game entity from script context, using resource ID and position values from the script stack | ❌ Not yet ported |
| `FUN_1000a5f0` (RTLIB32) | Processes placement record: `[unused][resource_id at +2][model_ref at +6][extra at +10]`. Calls `FUN_10009d70` or `FUN_1001182d` to instantiate | ❌ Not yet ported |
| `RwAddClumpToScene` (RWL20) | Adds an RW clump to the active scene for rendering | Implicit: `np.reparentTo(root)` |

### Entity struct layout (from FUN_10004e10 / FUN_10004f3a offsets)
```
GameObj struct (allocated by FUN_100056bd):
  offset 0x0C  float  world_x
  offset 0x10  float  world_y
  offset 0x14  float  world_z
  offset 0x30  float[3]  look_vector  (RW CTM row 2 = forward)
  offset 0x3C  float[3]  right_vector (RW CTM row 0 = X-axis)
  offset 0x48  float[3]  up_vector    (RW CTM row 1 = Y-axis)
  offset 0x98  ptr        RW clump handle
```

### World placement source
World positions come from the **level script** in the data-file slot listed as  
"custom scripting language" in the L2A docs (e.g. slot 071 for Mission 1-1).  
These scripts are executed by the RTLIB32 stack machine (`FUN_10003330`).  
Until the script VM is ported, all MODLs render at the local-space origin.

---

## 6. Coordinate System

| System | X | Y | Z | Handedness |
|---|---|---|---|---|
| RenderWare 2 | Right | **Up** | Toward viewer | Right-handed |
| GLB / glTF | Right | **Up** | Toward viewer | Right-handed |
| Panda3D | Right | Forward (into scene) | **Up** | Right-handed |

**Conversion**: Apply `scene_root.setP(90)` in Panda3D.  
This rotation maps: `(rw_x, rw_y, rw_z) → panda (rw_x, -rw_z, rw_y)`  
i.e. RW's Y-up becomes Panda's Z-up, RW's -Z-forward becomes Panda's +Y-forward.

Confirmed by:
- `RwTransformPoint` formula matching extraction script's `rw_transform()` (both Y-up)  
- Extraction script outputs Y-up GLB without any axis conversion  
- `RwSetCameraLookAt` / `RwSetCameraPosition` in RWL20 use Y as vertical

---

## 7. Palette

| Location | Content |
|---|---|
| `G-NOME.BIN` header offset `0x168` | Palette data byte offset |
| `G-NOME.BIN` header offset `0x16C` | Palette data byte size (944 = 236 × 4 RGBX entries) |
| Indices 0–9, 246–255 | Windows system colours (hardcoded in RENDER.R32) |
| Indices 10–245 | Game-specific 236 colours from the BIN palette section |

Confirmed from `load_texture_dict()` in gnome_extract_textured_v5.py and cross-referenced with the BIN header hex values in GNOME_Analysis_V4.md.
