#!/usr/bin/env python3
"""
apply_draw_surface.py

Fix A: @@try_hook@@ / @@try_unhook@@ builtins (vm_builtins.c)
Fix B: drawSurface aceita surface slots (d3d9_renderer)

    python3 apply_draw_surface.py --dry-run
    python3 apply_draw_surface.py --diff
    python3 apply_draw_surface.py
"""
import re, sys, shutil, difflib
from pathlib import Path

CPP    = Path("d3d9_renderer.cpp")
HDR    = Path("d3d9_renderer.h")
VMB    = Path("../vm_builtins.c")
DRY    = "--dry-run" in sys.argv
SHOW   = "--diff" in sys.argv


def backup(p):
    b = p.with_suffix(p.suffix + ".bak2")   # .bak2 so we don't clobber the previous .bak
    if not b.exists():
        if not DRY: shutil.copy2(p, b)
        print(f"  Backup: {b}")
    else:
        print(f"  Backup exists: {b}")


def show_diff(name, old, new):
    if not SHOW: return
    sys.stdout.writelines(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f"{name}.bak2", tofile=name, n=3))
    print()


def find_close(src, open_pos):
    d = 0
    i = open_pos
    while i < len(src):
        c = src[i]
        if c == '{': d += 1
        elif c == '}':
            d -= 1
            if d == 0: return i
        i += 1
    return None


def replace_function(src, sig_regex, new_body):
    m = re.search(sig_regex, src)
    if not m: raise RuntimeError(f"Function not found: {sig_regex[:80]}")
    open_pos = m.end() - 1
    if src[open_pos] != '{': raise RuntimeError("Signature did not end with '{'")
    close = find_close(src, open_pos)
    if close is None: raise RuntimeError("Unbalanced braces")
    return src[:m.start()] + new_body + src[close+1:]


# ============================================================
# Fix A: vm_builtins.c
# ============================================================

TRY_HOOK_FUNCS = '''
static RValue builtin_try_hook(VMContext* ctx, MAYBE_UNUSED RValue* args, MAYBE_UNUSED int32_t argCount) {
    (void)ctx;
    return RValue_makeReal(0.0);
}
static RValue builtin_try_unhook(VMContext* ctx, MAYBE_UNUSED RValue* args, MAYBE_UNUSED int32_t argCount) {
    (void)ctx;
    return RValue_makeReal(0.0);
}
'''


def edit_vmb(src):
    if "builtin_try_hook" in src:
        print("  try_hook already present. Skipping.")
        return src

    # Insert function definitions after builtin_surface_reset_target
    m = re.search(
        r'static\s+RValue\s+builtin_surface_reset_target\s*\(\s*VMContext\s*\*\s*ctx\s*,\s*MAYBE_UNUSED\s+RValue\s*\*\s*args\s*,\s*MAYBE_UNUSED\s+int32_t\s+argCount\s*\)\s*\{',
        src)
    if not m: raise RuntimeError("builtin_surface_reset_target not found")
    close = find_close(src, m.end() - 1)
    src = src[:close+1] + TRY_HOOK_FUNCS + src[close+1:]
    print("  Inserted builtin_try_hook/unhook.")

    # Register them
    anchor = 'VM_registerBuiltin(ctx, "surface_copy_part", builtin_surface_copy_part);'
    if anchor not in src: raise RuntimeError("surface_copy_part registration not found")
    reg = (anchor
           + '\n    VM_registerBuiltin(ctx, "@@try_hook@@", builtin_try_hook);'
           + '\n    VM_registerBuiltin(ctx, "@@try_unhook@@", builtin_try_unhook);')
    src = src.replace(anchor, reg, 1)
    print("  Registered @@try_hook@@ / @@try_unhook@@.")
    return src


# ============================================================
# Fix B: d3d9_renderer.h + .cpp
# ============================================================

def edit_header(src):
    if "pendingSurfaceSlot" in src:
        print("  Header already patched. Skipping.")
        return src
    m = re.search(r'(int32_t\s+currentTextureIndex\s*;)', src)
    if not m: raise RuntimeError("currentTextureIndex field not found in header")
    add = m.group(1) + '\n    int32_t pendingSurfaceSlot;   // -1 when currentTextureIndex is a data.win page or app surface'
    src = src[:m.start()] + add + src[m.end():]
    print("  Header: added pendingSurfaceSlot field.")
    return src


# Patch 1: guard → source resolution
PATCH1_OLD = '''    if (surfaceID != APPLICATION_SURFACE_ID || !dr->appSurfaceTexture) {
        static int logged = 0;
        d3d9DiagLimited(&logged, 128, "D3D9: draw_surface unsupported id=%d src=%d,%d %dx%d", surfaceID, srcLeft, srcTop, srcWidth, srcHeight);
        return;
    }

    if (dr->renderingToApplicationSurface) {'''

PATCH1_NEW = '''    IDirect3DTexture9* srcTexture = NULL;
    int32_t srcFullW = 0, srcFullH = 0, srcAllocW = 0, srcAllocH = 0;
    bool isAppSurface = false;

    if (surfaceID == APPLICATION_SURFACE_ID) {
        if (!dr->appSurfaceTexture) {
            static int logged = 0;
            d3d9DiagLimited(&logged, 128, "D3D9: draw_surface unsupported id=%d (app surface missing)", surfaceID);
            return;
        }
        isAppSurface = true;
        srcTexture = (IDirect3DTexture9*)dr->appSurfaceTexture;
        srcFullW = dr->appSurfaceW;
        srcFullH = dr->appSurfaceH;
        srcAllocW = dr->appSurfaceAllocW;
        srcAllocH = dr->appSurfaceAllocH;
    } else if (surfaceID >= 0 && surfaceID < D3D9_MAX_SURFACES && dr->surfaceSlots[surfaceID].inUse) {
        srcTexture = (IDirect3DTexture9*)dr->surfaceSlots[surfaceID].texture;
        srcFullW = dr->surfaceSlots[surfaceID].w;
        srcFullH = dr->surfaceSlots[surfaceID].h;
        srcAllocW = dr->surfaceSlots[surfaceID].w;
        srcAllocH = dr->surfaceSlots[surfaceID].h;
    } else {
        static int logged = 0;
        d3d9DiagLimited(&logged, 128, "D3D9: draw_surface unsupported id=%d src=%d,%d %dx%d", surfaceID, srcLeft, srcTop, srcWidth, srcHeight);
        return;
    }

    if (isAppSurface && dr->renderingToApplicationSurface) {'''


# Patch 2: after present block → use srcTexture, set pendingSurfaceSlot
PATCH2_OLD = '''    resolveApplicationSurface(dr);
    if (srcWidth < 0 || srcHeight < 0) {
        srcLeft = 0;
        srcTop = 0;
        srcWidth = dr->appSurfaceW;
        srcHeight = dr->appSurfaceH;
    }
    if (srcWidth <= 0 || srcHeight <= 0) return;

    flushBatch(dr);
    IDirect3DDevice9* dev = Dev(dr);
    dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->appSurfaceTexture);
    dr->currentTextureIndex = -2;

    float texW = (float)dr->appSurfaceAllocW;
    float texH = (float)dr->appSurfaceAllocH;'''

PATCH2_NEW = '''    if (isAppSurface) resolveApplicationSurface(dr);
    if (srcWidth < 0 || srcHeight < 0) {
        srcLeft = 0;
        srcTop = 0;
        srcWidth = srcFullW;
        srcHeight = srcFullH;
    }
    if (srcWidth <= 0 || srcHeight <= 0) return;

    flushBatch(dr);
    IDirect3DDevice9* dev = Dev(dr);
    dev->SetTexture(0, (IDirect3DBaseTexture9*)srcTexture);
    dr->currentTextureIndex = isAppSurface ? -2 : -3;
    dr->pendingSurfaceSlot = isAppSurface ? -1 : surfaceID;

    float texW = (float)srcAllocW;
    float texH = (float)srcAllocH;'''


# Patch 3: flushBatch handles -2 / -3
PATCH3_OLD = '''    // Bind texture
    if (dr->currentTextureIndex >= 0 && (uint32_t)dr->currentTextureIndex < dr->textureCount) {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->textures[dr->currentTextureIndex]);
    } else {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->whiteTexture);
    }'''

PATCH3_NEW = '''    // Bind texture
    if (dr->currentTextureIndex >= 0 && (uint32_t)dr->currentTextureIndex < dr->textureCount) {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->textures[dr->currentTextureIndex]);
    } else if (dr->currentTextureIndex == -2 && dr->appSurfaceTexture) {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->appSurfaceTexture);
    } else if (dr->currentTextureIndex == -3
               && dr->pendingSurfaceSlot >= 0
               && dr->pendingSurfaceSlot < D3D9_MAX_SURFACES
               && dr->surfaceSlots[dr->pendingSurfaceSlot].inUse) {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->surfaceSlots[dr->pendingSurfaceSlot].texture);
    } else {
        dev->SetTexture(0, (IDirect3DBaseTexture9*)dr->whiteTexture);
    }'''


# Patch 4: ensureTexture clears pendingSurfaceSlot
PATCH4_OLD = '''static void ensureTexture(D3D9Renderer* dr, int32_t textureIndex) {
    if (dr->currentTextureIndex != textureIndex) {
        flushBatch(dr);
        dr->currentTextureIndex = textureIndex;
    }
}'''

PATCH4_NEW = '''static void ensureTexture(D3D9Renderer* dr, int32_t textureIndex) {
    if (dr->currentTextureIndex != textureIndex) {
        flushBatch(dr);
        dr->currentTextureIndex = textureIndex;
        dr->pendingSurfaceSlot = -1;
    }
}'''


def edit_cpp(src):
    if "dr->pendingSurfaceSlot = isAppSurface" in src:
        print("  CPP draw_surface already patched. Skipping.")
        return src

    # 1. Init in d3d9Init
    anchor = 'dr->surfaceSlots[i].inUse   = false;'
    if anchor not in src:
        raise RuntimeError("surfaceSlots init not found - run apply_surface_create.py first")
    # Find the closing brace of that for loop (next "}" after anchor)
    idx = src.index(anchor)
    close = src.index("}", idx)
    insert_after = close + 1
    src = src[:insert_after] + '\n    dr->pendingSurfaceSlot = -1;' + src[insert_after:]
    print("  Init: added dr->pendingSurfaceSlot = -1")

    # 2. Apply string patches
    for name, old, new in [
        ("flushBatch",      PATCH3_OLD, PATCH3_NEW),
        ("ensureTexture",   PATCH4_OLD, PATCH4_NEW),
        ("drawSurface #1",  PATCH1_OLD, PATCH1_NEW),
        ("drawSurface #2",  PATCH2_OLD, PATCH2_NEW),
    ]:
        if old not in src:
            raise RuntimeError(f"{name}: anchor not found")
        src = src.replace(old, new, 1)
        print(f"  Patched {name}")

    return src


# ============================================================
# Main
# ============================================================

def main():
    for p in (CPP, HDR, VMB):
        if not p.exists():
            print(f"Missing: {p}. Run from src/xbox360-xdk/")
            sys.exit(1)

    if DRY: print("=== DRY RUN ===\n")

    print("[1/3] d3d9_renderer.h")
    backup(HDR)
    h_old = HDR.read_text()
    try: h_new = edit_header(h_old)
    except RuntimeError as e: print(f"ERROR: {e}"); sys.exit(2)
    show_diff(str(HDR), h_old, h_new)

    print("\n[2/3] d3d9_renderer.cpp")
    backup(CPP)
    c_old = CPP.read_text()
    try: c_new = edit_cpp(c_old)
    except RuntimeError as e: print(f"ERROR: {e}"); sys.exit(2)
    show_diff(str(CPP), c_old, c_new)

    print("\n[3/3] ../vm_builtins.c")
    backup(VMB)
    v_old = VMB.read_text()
    try: v_new = edit_vmb(v_old)
    except RuntimeError as e: print(f"ERROR: {e}"); sys.exit(2)
    show_diff(str(VMB), v_old, v_new)

    if not DRY:
        HDR.write_text(h_new)
        CPP.write_text(c_new)
        VMB.write_text(v_new)
        print("\n✓ Files written.")
    else:
        print("\n(dry run)")

    print("\nNext: rebuild, boot room 76, look for:")
    print("  D3D9: surface_create 96x250 -> 0")
    print("  GML: draw_surface id=0 x=... (NO 'unsupported')")
    print("  D3D9: surface_free slot=0")
    print("  NO 'Unknown function @@try_hook@@'")
    print()
    print("Revert: cp *.bak2 <original>")

if __name__ == "__main__":
    main()
