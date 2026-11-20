#!/usr/bin/env python3
"""
apply_try_hook.py

Intercepts @@try_hook@@ / @@try_unhook@@ directly in vm.c's handleCall,
BEFORE the funcCallCache / builtinMap lookup. These pseudo-functions are
emitted by GMS 2.3+ for try { ... } catch(e) { ... }.

    python3 apply_try_hook.py --dry-run
    python3 apply_try_hook.py --diff
    python3 apply_try_hook.py
"""
import sys
import shutil
import difflib
from pathlib import Path

VM = Path("../vm.c")     # adjust if your vm.c lives elsewhere
DRY = "--dry-run" in sys.argv
SHOW = "--diff" in sys.argv

ANCHOR = "    require(ctx->dataWin->func.functionCount > funcIndex);"

INTERCEPT = """
    // GMS 2.3+ try/catch pseudo-functions. Intercept before funcCallCache /
    // builtinMap lookup so this is robust against registration timing.
    {
        const char* _earlyName = ctx->dataWin->func.functions[funcIndex].name;
        if (_earlyName != nullptr &&
            (strcmp(_earlyName, "@@try_hook@@") == 0 ||
             strcmp(_earlyName, "@@try_unhook@@") == 0)) {
            for (int32_t _i = 0; _i < argCount; _i++) {
                RValue _v = stackPop(ctx);
                RValue_free(&_v);
            }
            stackPush(ctx, RValue_makeReal(0.0));
            return;
        }
    }
"""


def main():
    if not VM.exists():
        print(f"Missing: {VM}. Run from src/xbox360-xdk/")
        sys.exit(1)

    src = VM.read_text()

    if '"@@try_hook@@"' in src:
        print("vm.c already patched. Nothing to do.")
        return

    if ANCHOR not in src:
        print("ERROR: anchor not found in vm.c:")
        print(f"  {ANCHOR!r}")
        print("Send the first ~30 lines of handleCall and I'll adjust.")
        sys.exit(2)

    new_src = src.replace(ANCHOR, ANCHOR + INTERCEPT, 1)
    print(f"Insertion point: {src.count(ANCHOR)} occurrence of anchor (patched 1)")

    if SHOW or DRY:
        diff = difflib.unified_diff(
            src.splitlines(keepends=True),
            new_src.splitlines(keepends=True),
            fromfile="vm.c.bak3", tofile="vm.c", n=4)
        sys.stdout.writelines(diff)
        print()

    if DRY:
        print("(dry run - no files written)")
        return

    bak = VM.with_suffix(VM.suffix + ".bak3")
    if not bak.exists():
        shutil.copy2(VM, bak)
        print(f"Backup: {bak}")
    else:
        print(f"Backup exists: {bak}")

    VM.write_text(new_src)
    print("✓ vm.c written.")
    print()
    print("Next: make, boot room 76, look for:")
    print("  NO 'Unknown function \"@@try_hook@@\"'")
    print("  NO 'Unknown function \"@@try_unhook@@\"'")
    print()
    print("Revert: cp ../vm.c.bak3 ../vm.c")


if __name__ == "__main__":
    main()
