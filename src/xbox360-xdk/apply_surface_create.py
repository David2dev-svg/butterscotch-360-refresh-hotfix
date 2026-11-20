#!/usr/bin/env python3
"""
apply_surface_create.py  (v2)

Robust header detection for all common struct declaration styles.

    python3 apply_surface_create.py --dry-run
    python3 apply_surface_create.py
    python3 apply_surface_create.py --diff
"""
import re
import sys
import shutil
import difflib
from pathlib import Path

CPP = Path("d3d9_renderer.cpp")
HDR = Path("d3d9_renderer.h")
DRY_RUN = "--dry-run" in sys.argv
SHOW_DIFF = "--diff" in sys.argv


# =============== Helpers ===============

def backup(path):
    bak = path.with_suffix(path.suffix + ".bak")
    if not bak.exists():
        if not DRY_RUN:
            shutil.copy2(path, bak)
        print(f"  Backup: {bak}")
    else:
        print(f"  Backup exists (kept): {bak}")


def find_enclosing_struct_by_field(src, field_name):
    """Find `{` of struct containing `field_name` as a member declaration.
    Returns (open_brace_pos, close_brace_pos) or None."""
    m = re.search(r'\b' + re.escape(field_name) + r'\s*;', src)
    if not m:
        return None
    field_pos = m.start()
    # walk back to nearest `{`
    open_pos = -1
    depth = 0
    i = field_pos
    while i >= 0:
        c = src[i]
        if c == '}':
            depth += 1
        elif c == '{':
            if depth == 0:
                open_pos = i
                break
            depth -= 1
        i -= 1
    if open_pos < 0:
        return None
    # walk forward to matching `}`
    depth = 0
    i = open_pos
    while i < len(src):
        c = src[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return (open_pos, i)
        i += 1
    return None


def find_struct_body(src, struct_name):
    """Try all common forms; fall back to field-hint detection."""
    # Form A: `struct D3D9Renderer {`
    m = re.search(r'\bstruct\s+' + re.escape(struct_name) + r'\s*\{', src)
    if m:
        open_pos = m.end() - 1
        close = _find_close(src, open_pos)
        if close is not None:
            return (open_pos, close)
    # Form B: `typedef struct D3D9Renderer {`
    m = re.search(r'\btypedef\s+struct\s+' + re.escape(struct_name) + r'\s*\{', src)
    if m:
        open_pos = m.end() - 1
        close = _find_close(src, open_pos)
        if close is not None:
            return (open_pos, close)
    # Form C: `typedef struct { ... } D3D9Renderer;`
    m = re.search(r'\}\s*' + re.escape(struct_name) + r'\s*;', src)
    if m:
        close_pos = m.start()
        open_pos = _find_open(src, close_pos)
        if open_pos is not None:
            return (open_pos, close_pos)
    # Form D: field-hint fallback
    r = find_enclosing_struct_by_field(src, "renderingToApplicationSurface")
    if r:
        return r
    return None


def _find_close(src, open_pos):
    depth = 0
    i = open_pos
    while i < len(src):
        c = src[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _find_open(src, close_pos):
    depth = 0
    i = close_pos
    while i >= 0:
        c = src[i]
        if c == '}':
            depth += 1
        elif c == '{':
            depth -= 1
            if depth == 0:
                return i
        i -= 1
    return None


def find_function_range(src, signature_regex):
    m = re.search(signature_regex, src)
    if not m:
        return None
    open_pos = m.end() - 1
    if src[open_pos] != '{':
        return None
    close = _find_close(src, open_pos)
    if close is None:
        return None
    return (m.start(), close + 1)


def replace_function(src, name, signature_regex, new_text):
    rng = find_function_range(src, signature_regex)
    if not rng:
        raise RuntimeError(f"Could not locate function body for {name}")
    return src[:rng[0]] + new_text + src[rng[1]:]


def show_diff(name, old, new):
    if not SHOW_DIFF:
        return
    sys.stdout.writelines(difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"{name}.bak", tofile=name, n=3))
    print()


# =============== Header edits ===============

HEADER_TYPEDEF = '''// ===[ surface_create support ]===
#ifndef D3D9_MAX_SURFACES
#define D3D9_MAX_SURFACES 16
#endif

typedef struct {
    void*   texture;   // IDirect3DTexture9*
    void*   level;     // IDirect3DSurface9*
    int32_t w;
    int32_t h;
    bool    inUse;
} D3D9SurfaceSlot;

'''


def edit_header(src):
    if "D3D9SurfaceSlot" in src:
        print("  Header already patched. Skipping.")
        return src

    body = find_struct_body(src, "D3D9Renderer")
    if not body:
        idx = src.find("D3D9Renderer")
        snippet = ""
        if idx >= 0:
            s = max(0, idx - 400)
            e = min(len(src), idx + 400)
            snippet = src[s:e]
        raise RuntimeError(
            "Could not find struct body for D3D9Renderer.\n"
            "Please share this context so we can adjust:\n"
            "-----8<-----\n" + snippet + "\n-----8<-----")

    body_start, body_end = body

    # 1. Insert typedef block BEFORE the struct declaration.
    # Find the declaration start by scanning backward for 'typedef' or 'struct' on the same line.
    line_start = src.rfind('\n', 0, body_start) + 1
    line_before = src[line_start:body_start]
    m_typedef = re.search(r'\btypedef\b', line_before)
    if m_typedef:
        decl_start = line_start + m_typedef.start()
    else:
        m_struct = re.search(r'\bstruct\b', line_before)
        if m_struct:
            decl_start = line_start + m_struct.start()
        else:
            decl_start = body_start  # fallback

    src = src[:decl_start] + HEADER_TYPEDEF + src[decl_start:]
    body_start += len(HEADER_TYPEDEF)
    body_end += len(HEADER_TYPEDEF)

    # 2. Insert the surfaceSlots field inside the struct.
    field_line = '\n    D3D9SurfaceSlot surfaceSlots[D3D9_MAX_SURFACES];'
    m = re.search(r'\bbool\s+renderingToApplicationSurface\s*;', src[body_start:body_end])
    if m:
        insert_pos = body_start + m.end()
    else:
        insert_pos = body_end  # just before closing `}`
    src = src[:insert_pos] + field_line + src[insert_pos:]

    print("  Header patched.")
    return src


# =============== CPP replacements ===============

NEW_CREATE_SURFACE = '''static int32_t d3d9CreateSurface(Renderer* renderer, int32_t width, int32_t height) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    IDirect3DDevice9* dev = Dev(dr);

    if (width <= 0 || height <= 0) {
        Butterscotch_xdkDiagTrace("D3D9: surface_create invalid size %dx%d", width, height);
        return -1;
    }

    int32_t slot = -1;
    for (int32_t i = 0; i < D3D9_MAX_SURFACES; i++) {
        if (!dr->surfaceSlots[i].inUse) { slot = i; break; }
    }
    if (slot < 0) {
        Butterscotch_xdkDiagTrace("D3D9: surface_create exhausted slots (%d)", D3D9_MAX_SURFACES);
        return -1;
    }

    flushBatch(dr);

    IDirect3DTexture9* tex = NULL;
    HRESULT hr = dev->CreateTexture(
        (UINT)width, (UINT)height, 1,
        D3DUSAGE_RENDERTARGET,
        D3DFMT_A8R8G8B8,
        D3DPOOL_DEFAULT,
        &tex, NULL);
    if (FAILED(hr) || !tex) {
        Butterscotch_xdkDiagTrace("D3D9: surface_create CreateTexture %dx%d failed hr=0x%08X",
                                  width, height, (unsigned)hr);
        return -1;
    }

    IDirect3DSurface9* level = NULL;
    hr = tex->GetSurfaceLevel(0, &level);
    if (FAILED(hr) || !level) {
        Butterscotch_xdkDiagTrace("D3D9: surface_create GetSurfaceLevel failed hr=0x%08X", (unsigned)hr);
        tex->Release();
        return -1;
    }

    dr->surfaceSlots[slot].texture = tex;
    dr->surfaceSlots[slot].level   = level;
    dr->surfaceSlots[slot].w       = width;
    dr->surfaceSlots[slot].h       = height;
    dr->surfaceSlots[slot].inUse   = true;

    Butterscotch_xdkDiagTrace("D3D9: surface_create %dx%d -> %d", width, height, slot);
    return slot;
}'''

NEW_EXISTS = '''static bool d3d9SurfaceExists(Renderer* renderer, int32_t surfaceID) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    if (surfaceID == APPLICATION_SURFACE_ID) return true;
    if (surfaceID < 0 || surfaceID >= D3D9_MAX_SURFACES) return false;
    return dr->surfaceSlots[surfaceID].inUse;
}'''

NEW_SET_RT = '''static bool d3d9SetRenderTarget(Renderer* renderer, int32_t surfaceID) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    IDirect3DDevice9* dev = Dev(dr);
    static int logged = 0;

    if (surfaceID == APPLICATION_SURFACE_ID) {
        if (!dr->appSurfaceLevel) return false;
        flushBatch(dr);
        HRESULT hr = dev->SetRenderTarget(0, (IDirect3DSurface9*)dr->appSurfaceLevel);
        if (FAILED(hr)) {
            d3d9DiagLimited(&logged, 64, "D3D9: SetRenderTarget(app_surface) failed hr=0x%08X", (unsigned)hr);
            return false;
        }
        D3DVIEWPORT9 vp;
        vp.X = 0; vp.Y = 0;
        vp.Width = (DWORD)dr->appSurfaceW;
        vp.Height = (DWORD)dr->appSurfaceH;
        vp.MinZ = 0.0f; vp.MaxZ = 1.0f;
        dev->SetViewport(&vp);
        dev->SetRenderState(D3DRS_SCISSORTESTENABLE, FALSE);
        dr->renderingToApplicationSurface = true;
        dr->appSurfaceResolved = false;
        setApplicationSurfaceTransform(dr);
        return true;
    }

    if (surfaceID >= 0 && surfaceID < D3D9_MAX_SURFACES && dr->surfaceSlots[surfaceID].inUse) {
        flushBatch(dr);
        HRESULT hr = dev->SetRenderTarget(0, (IDirect3DSurface9*)dr->surfaceSlots[surfaceID].level);
        if (FAILED(hr)) {
            d3d9DiagLimited(&logged, 64, "D3D9: SetRenderTarget(surface %d) failed hr=0x%08X", surfaceID, (unsigned)hr);
            return false;
        }
        D3DVIEWPORT9 vp;
        vp.X = 0; vp.Y = 0;
        vp.Width = (DWORD)dr->surfaceSlots[surfaceID].w;
        vp.Height = (DWORD)dr->surfaceSlots[surfaceID].h;
        vp.MinZ = 0.0f; vp.MaxZ = 1.0f;
        dev->SetViewport(&vp);
        dev->SetRenderState(D3DRS_SCISSORTESTENABLE, FALSE);
        dr->renderingToApplicationSurface = false;
        setGameTargetTransform(dr);
        return true;
    }

    d3d9DiagLimited(&logged, 64, "D3D9: surface_set_target unsupported id=%d", surfaceID);
    return false;
}'''

NEW_GET_W = '''static float d3d9GetSurfaceWidth(Renderer* renderer, int32_t surfaceID) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    if (surfaceID == APPLICATION_SURFACE_ID) return (float)dr->appSurfaceW;
    if (surfaceID >= 0 && surfaceID < D3D9_MAX_SURFACES && dr->surfaceSlots[surfaceID].inUse)
        return (float)dr->surfaceSlots[surfaceID].w;
    return 0.0f;
}'''

NEW_GET_H = '''static float d3d9GetSurfaceHeight(Renderer* renderer, int32_t surfaceID) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    if (surfaceID == APPLICATION_SURFACE_ID) return (float)dr->appSurfaceH;
    if (surfaceID >= 0 && surfaceID < D3D9_MAX_SURFACES && dr->surfaceSlots[surfaceID].inUse)
        return (float)dr->surfaceSlots[surfaceID].h;
    return 0.0f;
}'''

NEW_FREE = '''static void d3d9SurfaceFree(Renderer* renderer, int32_t surfaceID) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;
    if (surfaceID < 0 || surfaceID >= D3D9_MAX_SURFACES) return;
    if (!dr->surfaceSlots[surfaceID].inUse) return;

    flushBatch(dr);

    if (dr->surfaceSlots[surfaceID].level) {
        ((IDirect3DSurface9*)dr->surfaceSlots[surfaceID].level)->Release();
        dr->surfaceSlots[surfaceID].level = NULL;
    }
    if (dr->surfaceSlots[surfaceID].texture) {
        ((IDirect3DTexture9*)dr->surfaceSlots[surfaceID].texture)->Release();
        dr->surfaceSlots[surfaceID].texture = NULL;
    }
    dr->surfaceSlots[surfaceID].w = 0;
    dr->surfaceSlots[surfaceID].h = 0;
    dr->surfaceSlots[surfaceID].inUse = false;

    Butterscotch_xdkDiagTrace("D3D9: surface_free slot=%d", surfaceID);
}'''

NEW_RESIZE = '''static void d3d9SurfaceResize(Renderer* renderer, int32_t surfaceID, int32_t width, int32_t height) {
    D3D9Renderer* dr = (D3D9Renderer*)renderer;

    if (surfaceID == APPLICATION_SURFACE_ID || (renderer->runner && surfaceID == renderer->runner->applicationSurfaceId)) {
        Butterscotch_xdkDiagTrace("D3D9: application_surface resize requested %dx%d old=%dx%d room=%d",
                                  width, height, dr->appSurfaceW, dr->appSurfaceH,
                                  renderer->runner ? renderer->runner->currentRoomIndex : -1);
        if (width > 0 && height > 0 && (width != dr->appSurfaceW || height != dr->appSurfaceH)) {
            releaseApplicationSurface(dr);
        }
        return;
    }

    if (surfaceID >= 0 && surfaceID < D3D9_MAX_SURFACES && dr->surfaceSlots[surfaceID].inUse) {
        if (width > 0 && height > 0 &&
            (width != dr->surfaceSlots[surfaceID].w || height != dr->surfaceSlots[surfaceID].h)) {
            d3d9SurfaceFree(renderer, surfaceID);
            d3d9CreateSurface(renderer, width, height);
        }
    }
}'''


def edit_cpp(src):
    if "surfaceSlots[slot].inUse = true;" in src:
        print("  CPP already patched. Skipping.")
        return src
    if "D3D9_MAX_SURFACES" in src:
        print("  WARNING: D3D9_MAX_SURFACES already in CPP but create/free not present.")
        print("  Possible partial state. Aborting to avoid damage.")
        sys.exit(1)

    # Forward declaration needed by d3d9SurfaceResize -> d3d9SurfaceFree
    if "static void d3d9SurfaceFree(Renderer* renderer, int32_t surfaceID);" not in src:
        anchor = re.search(
            r'(static\s+bool\s+d3d9SetRenderTarget\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*;)',
            src)
        if not anchor:
            raise RuntimeError("Could not find forward decl anchor (d3d9SetRenderTarget prototype)")
        src = (src[:anchor.end()]
               + "\nstatic void d3d9SurfaceFree(Renderer* renderer, int32_t surfaceID);"
               + src[anchor.end():])
        print("  Added forward decl for d3d9SurfaceFree.")

    repl = [
        ("d3d9CreateSurface",
         r'static\s+int32_t\s+d3d9CreateSurface\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+width\s*,\s*int32_t\s+height\s*\)\s*\{',
         NEW_CREATE_SURFACE),
        ("d3d9SurfaceExists",
         r'static\s+bool\s+d3d9SurfaceExists\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*\{',
         NEW_EXISTS),
        ("d3d9SetRenderTarget",
         r'static\s+bool\s+d3d9SetRenderTarget\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*\{',
         NEW_SET_RT),
        ("d3d9GetSurfaceWidth",
         r'static\s+float\s+d3d9GetSurfaceWidth\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*\{',
         NEW_GET_W),
        ("d3d9GetSurfaceHeight",
         r'static\s+float\s+d3d9GetSurfaceHeight\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*\{',
         NEW_GET_H),
        ("d3d9SurfaceFree",
         r'static\s+void\s+d3d9SurfaceFree\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*\)\s*\{',
         NEW_FREE),
        ("d3d9SurfaceResize",
         r'static\s+void\s+d3d9SurfaceResize\s*\(\s*Renderer\s*\*\s*renderer\s*,\s*int32_t\s+surfaceID\s*,\s*int32_t\s+width\s*,\s*int32_t\s+height\s*\)\s*\{',
         NEW_RESIZE),
    ]
    for name, sig, body in repl:
        print(f"  Replacing {name}...")
        src = replace_function(src, name, sig, body)

    print("  Adding surface slot init in d3d9Init...")
    anchor = re.search(r'(dr->vertexData\s*=\s*\(uint8_t\*\)malloc\([^;]*\)\s*;)', src)
    if not anchor:
        raise RuntimeError("Could not find dr->vertexData malloc in d3d9Init")
    init_block = anchor.group(1) + '''

    // Init surface_create slots
    for (int i = 0; i < D3D9_MAX_SURFACES; i++) {
        dr->surfaceSlots[i].texture = NULL;
        dr->surfaceSlots[i].level   = NULL;
        dr->surfaceSlots[i].w       = 0;
        dr->surfaceSlots[i].h       = 0;
        dr->surfaceSlots[i].inUse   = false;
    }'''
    src = src[:anchor.start()] + init_block + src[anchor.end():]
    return src


# =============== Main ===============

def main():
    if not CPP.exists() or not HDR.exists():
        print(f"Run from src/xbox360-xdk/. Missing: "
              f"{'CPP ' if not CPP.exists() else ''}"
              f"{'HDR' if not HDR.exists() else ''}")
        sys.exit(1)

    if DRY_RUN:
        print("=== DRY RUN (no files will be written) ===\n")

    print("[1/2] Header")
    backup(HDR)
    hdr_old = HDR.read_text()
    try:
        hdr_new = edit_header(hdr_old)
    except RuntimeError as e:
        print()
        print("ERROR:", e)
        sys.exit(2)
    show_diff(str(HDR), hdr_old, hdr_new)

    print("\n[2/2] CPP")
    backup(CPP)
    cpp_old = CPP.read_text()
    try:
        cpp_new = edit_cpp(cpp_old)
    except RuntimeError as e:
        print()
        print("ERROR:", e)
        sys.exit(2)
    show_diff(str(CPP), cpp_old, cpp_new)

    if not DRY_RUN:
        HDR.write_text(hdr_new)
        CPP.write_text(cpp_new)
        print("\n✓ Files written.")
    else:
        print("\n(dry run - no files written)")

    print()
    print("Next: build, boot to room 76, look for:")
    print("  D3D9: surface_create 75x50 -> 0")
    print("  GML: surface_set_target(0) -> 1")
    print("  D3D9: surface_free slot=0")
    print()
    print("If the visual is still broken, sprite_create_from_surface needs a second patch.")
    print()
    print("To revert:")
    print(f"  cp {HDR}.bak {HDR}")
    print(f"  cp {CPP}.bak {CPP}")


if __name__ == "__main__":
    main()
