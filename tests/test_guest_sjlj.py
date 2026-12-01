from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HEADER = r"""
#pragma once
#include <stdint.h>
#include <string.h>
struct ppu_context { uint64_t gpr[32]; double fpr[32]; uint64_t lr, ctr, cr, xer; uint8_t vr[32][16]; };
extern uint8_t vm_base[];
static inline uint64_t vm_read64(uint64_t ea) { uint64_t v; memcpy(&v, vm_base + (uint32_t)ea, 8); return v; }
static inline void vm_write64(uint64_t ea, uint64_t v) { memcpy(vm_base + (uint32_t)ea, &v, 8); }
static inline uint64_t ppc_rldicr(uint64_t v, int, int) { return v & ~0xFull; }
extern void (*g_trampoline_fn)(void*);
extern int g_after_throw;
#define DRAIN_TRAMPOLINE(ctx) while (g_trampoline_fn) { void (*f)(void*) = g_trampoline_fn; g_trampoline_fn = 0; f(ctx); }
void t_func_00001000(ppu_context* ctx);
void t_func_00001100(ppu_context* ctx);
void t_func_00001200(ppu_context* ctx);
void t_func_00002000(ppu_context* ctx);
void t_func_00003000(ppu_context* ctx);
void t_func_00004000(ppu_context* ctx);
"""

# Shaped like the lifter's output for the PS3 libc pair, glue, a thrower and two protected callers.
LIFTED = r"""#include "ppu_recomp.h"
#include "ppu_recomp.h"
void t_func_00001000(ppu_context* ctx) {
        ctx->gpr[3] = ctx->gpr[3] + (int64_t)(0xF);
        ctx->gpr[3] = ppc_rldicr(ctx->gpr[3], 0, 59);
        vm_write64(ctx->gpr[3] + 0x0, ctx->gpr[1]);
        vm_write64(ctx->gpr[3] + 0x18, ctx->gpr[14]);
        vm_write64(ctx->gpr[3] + 0x20, ctx->gpr[15]);
        ctx->gpr[0] = ctx->lr;
        vm_write64(ctx->gpr[3] + 0xA8, ctx->gpr[0]);
        ctx->gpr[3] = (int64_t)(int32_t)(0);
        return;
}
void t_func_00001100(ppu_context* ctx) {
        ctx->gpr[3] = ctx->gpr[3] + (int64_t)(0xF);
        ctx->gpr[3] = ppc_rldicr(ctx->gpr[3], 0, 59);
        ctx->gpr[1] = vm_read64(ctx->gpr[3] + 0x0);
        ctx->gpr[14] = vm_read64(ctx->gpr[3] + 0x18);
        ctx->gpr[15] = vm_read64(ctx->gpr[3] + 0x20);
        ctx->gpr[0] = vm_read64(ctx->gpr[3] + 0xA8);
        ctx->lr = ctx->gpr[0];
        ctx->gpr[3] = ctx->gpr[4] ? ctx->gpr[4] : 1;
        return;
}
void t_func_00001200(ppu_context* ctx) {
        vm_write64(ctx->gpr[1] + 0x28, ctx->gpr[2]);
        ctx->gpr[2] = ctx->gpr[2] + (int64_t)(int32_t)((uint32_t)0x1 << 16);
        ctx->gpr[2] = ctx->gpr[2] + (int64_t)(-408);
        { g_trampoline_fn = (void(*)(void*))t_func_00001000; return; }
}
void t_func_00002000(ppu_context* ctx) {
        ctx->gpr[1] = ctx->gpr[1] - 0x80;
        ctx->gpr[14] = 0xDEAD;
        ctx->gpr[15] = 0xBEEF;
        ctx->gpr[3] = vm_read64(0x100);
        ctx->gpr[4] = vm_read64(0x108);
        ctx->lr = 0x00002010; t_func_00001100(ctx); DRAIN_TRAMPOLINE(ctx);
        g_after_throw++;
        ctx->gpr[1] = ctx->gpr[1] + 0x80;
        return;
}
void t_func_00003000(ppu_context* ctx) {
        ctx->gpr[1] = ctx->gpr[1] - 0x100;
        ctx->gpr[3] = ctx->gpr[1] + 0x70;
        vm_write64(0x100, ctx->gpr[3]);
        ctx->lr = 0x00003010; t_func_00001000(ctx); DRAIN_TRAMPOLINE(ctx);
        if ((uint32_t)ctx->gpr[3] != 0) goto loc_00003020;
        ctx->lr = 0x00003018; t_func_00002000(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[3] = 0;
loc_00003020:
        ctx->gpr[1] = ctx->gpr[1] + 0x100;
        return;
}
void t_func_00004000(ppu_context* ctx) {
        ctx->gpr[1] = ctx->gpr[1] - 0x200;
        ctx->gpr[3] = ctx->gpr[1] + 0x90;
        vm_write64(0x100, ctx->gpr[3]);
        ctx->lr = 0x00004010; t_func_00001200(ctx); DRAIN_TRAMPOLINE(ctx);
        if ((uint32_t)ctx->gpr[3] != 0) goto loc_00004030;
        ctx->lr = 0x00004018; t_func_00003000(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[5] = ctx->gpr[3];
        ctx->gpr[3] = ctx->gpr[1] + 0x90;
        vm_write64(0x100, ctx->gpr[3]);
        ctx->lr = 0x00004020; t_func_00002000(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[3] = 0;
loc_00004030:
        ctx->gpr[1] = ctx->gpr[1] + 0x200;
        return;
}
"""

MAIN = r"""
#include <stdio.h>
#include "ppu_recomp.h"
uint8_t vm_base[0x10000];
void (*g_trampoline_fn)(void*);
int g_after_throw;
static uint64_t s_icall = 5;
extern "C" uint64_t ppu_icall_state_get(void) { return s_icall; }
extern "C" void ppu_icall_state_set(uint64_t state) { s_icall = state; }
extern "C" void nfs_guest_longjmp(uint32_t buf, uint32_t r1, void* frame);
static int run(void (*fn)(ppu_context*), uint64_t val, ppu_context& c)
{
    c.gpr[1] = 0x8000; c.gpr[14] = 14; c.gpr[15] = 15;
    vm_write64(0x108, val);
    fn(&c);
    DRAIN_TRAMPOLINE(&c);
    return c.gpr[1] == 0x8000 && c.gpr[14] == 14 && c.gpr[15] == 15 && s_icall == 5;
}
int main()
{
    ppu_context c = {};
    for (int round = 0; round < 3; round++) {
        /* direct setjmp; the thrower's frame is skipped */
        if (!run(t_func_00003000, 7, c) || c.gpr[3] != 7) return 10 + round;
        /* longjmp(buf, 0) gives 1 */
        if (!run(t_func_00003000, 0, c) || c.gpr[3] != 1) return 20 + round;
    }
    /* setjmp through glue, nested: the inner protected call throws to the inner buffer,
     * then the outer frame throws to the outer one after the inner record was popped */
    if (!run(t_func_00004000, 9, c) || c.gpr[3] != 9 || c.gpr[5] != 9) return 30;
    if (g_after_throw) return 40;
    /* no live setjmp for this buffer: the guest longjmp returns as before */
    s_icall = 5;
    nfs_guest_longjmp(0x1234, 0x8000, __builtin_frame_address(0));
    printf("ok\n");
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "darwin", "uses the host compiler")
class GuestSetjmpTests(unittest.TestCase):
    def test_longjmp_resumes_lifted_setjmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "lifted").mkdir()
            (work / "lifted/ppu_recomp.h").write_text(HEADER)
            source = work / "lifted/ppu_recomp_000.cpp"
            source.write_text(LIFTED)
            out = subprocess.run([sys.executable, ROOT / "tools/spin_hints.py", work / "out", source],
                                 check=True, capture_output=True, text=True).stdout
            copy = work / "out/ppu_recomp_000.cpp"
            self.assertEqual(out, str(copy))
            text = copy.read_text()
            self.assertEqual(text.count("NFS_GUEST_SETJMP(ctx, "), 2)
            self.assertIn("static void t_func_00001100__guest(", text)
            self.assertNotIn('#include "ppu_recomp.h"', text)
            (work / "main.cpp").write_text(MAIN)
            exe = work / "sjlj"
            subprocess.run(["c++", "-std=c++17", "-O2", "-I", work / "lifted", copy, ROOT / "apple/GuestSjlj.cpp",
                            work / "main.cpp", "-o", exe], check=True)
            run = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout, "ok\n")
            self.assertIn("no live setjmp", run.stderr)


if __name__ == "__main__":
    unittest.main()
