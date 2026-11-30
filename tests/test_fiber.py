from pathlib import Path
import hashlib
import os
import re
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/Fiber.c"
SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

# Stands in for the runtime: guest memory, the HLE tables and the thread entry
# trampoline. The "guest" fiber entries are C functions picked by ctx->cia and
# make their calls through the registered handlers, as lifted code would.
HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ppu_context.h"
typedef void (*ctx_fn)(ppu_context *);
static uint8_t memory[0x10000];
uint8_t *vm_base = memory;
static ctx_fn table[8]; static const char *names[8]; static int count;
static void *plain; static int registered;
void ps3_hle_register_ctx(uint32_t nid, const char *name, ctx_fn fn) {
    printf("%08X %s\n", nid, name); names[count] = name; table[count++] = fn;
}
void ps3_hle_register(uint32_t nid, const char *name, void *handler) { printf("%08X %s\n", nid, name); plain = handler; }
void ppu_resv_register(ppu_context *ctx) { (void)ctx; ++registered; }
static uint64_t hle(const char *name, ppu_context *ctx, uint64_t a, uint64_t b, uint64_t c) {
    for (int i = 0; i < count; ++i)
        if (!strcmp(names[i], name)) { ctx->gpr[3] = a; ctx->gpr[4] = b; ctx->gpr[5] = c; table[i](ctx); return ctx->gpr[3]; }
    abort();
}
static uint32_t be32(uint32_t ea) { return (uint32_t)memory[ea] << 24 | memory[ea+1] << 16 | memory[ea+2] << 8 | memory[ea+3]; }
static volatile int a_steps, b_steps, c_ran;
static uint64_t a_arg, a_sp, a_tid, a_self, a_from, a_toc;

/* Fiber A: hands back with 7, switches to B, hands back with 9, returns. */
static void fiber_a(ppu_context *ctx) {
    a_arg = ctx->gpr[3]; a_sp = ctx->gpr[1]; a_tid = ctx->thread_id; a_toc = ctx->gpr[2];
    a_self = hle("cellFiberPpuContextSelf", ctx, 0, 0, 0);
    a_steps = 1; hle("cellFiberPpuContextReturnToThread", ctx, 7, 0, 0);
    a_steps = 2; hle("cellFiberPpuContextSwitch", ctx, 0x2000, 0x600, 0);
    a_from = be32(0x600);
    a_steps = 3; hle("cellFiberPpuContextReturnToThread", ctx, 9, 0, 0);
    a_steps = 4;
}
/* Fiber B: hands back with 3, then switches to A and is never resumed. */
static void fiber_b(ppu_context *ctx) {
    b_steps = 1; hle("cellFiberPpuContextReturnToThread", ctx, 3, 0, 0);
    b_steps = 2; hle("cellFiberPpuContextSwitch", ctx, 0x1000, 0x610, 0);
    b_steps = 3;  /* finalized while switched away: never gets here */
}
static void fiber_c(ppu_context *ctx) { (void)ctx; c_ran = 1; }
static void trampoline(ppu_context *ctx) {
    if (ctx->cia == 0x100) fiber_a(ctx);
    else if (ctx->cia == 0x200) fiber_b(ctx);
    else fiber_c(ctx);
}
void (*g_ppu_thread_entry_trampoline)(ppu_context *) = trampoline;

#define CHECK(x) do { if (!(x)) { printf("FAIL %d %s\n", __LINE__, #x); return 1; } } while (0)
static uint64_t init(ppu_context *t, uint32_t ea, uint32_t entry, uint32_t arg) {
    t->gpr[6] = 0x8000; t->gpr[7] = 0x4000; t->gpr[8] = 0;
    return hle("cellFiberPpuContextInitialize", t, ea, entry, arg);
}
static uint64_t run(ppu_context *t, uint32_t ea) { t->gpr[6] = 0; return hle("cellFiberPpuContextRun", t, ea, 0x500, 0x504); }
int main(void) {
    const uint64_t perm = 0xFFFFFFFF80760009ull, stat = 0xFFFFFFFF8076000Full, inval = 0xFFFFFFFF80760002ull;
    ppu_context t; ppu_context_init(&t);
    t.thread_id = 4; t.gpr[2] = 0x170D5D8; t.gpr[13] = 0x7000;
    CHECK(((uint64_t (*)(void))plain)() == 0);
    CHECK(init(&t, 0x1000, 0x100, 0x55) == 0);
    CHECK(init(&t, 0x2000, 0x200, 0) == 0);
    t.gpr[6] = 0x8000; t.gpr[7] = 0x4000;
    CHECK(hle("cellFiberPpuContextInitialize", &t, 0x1008, 0x100, 0) == 0xFFFFFFFF80760010ull);
    CHECK(hle("cellFiberPpuContextSelf", &t, 0, 0, 0) == 0);
    CHECK(hle("cellFiberPpuContextSwitch", &t, 0x1000, 0, 0) == perm);
    CHECK(hle("cellFiberPpuContextReturnToThread", &t, 0, 0, 0) == perm);

    CHECK(run(&t, 0x1000) == 0 && be32(0x500) == 7 && be32(0x504) == 0x1000 && a_steps == 1);
    CHECK(a_arg == 0x55 && a_self == 0x1000 && a_tid == 4 && a_toc == 0x170D5D8);
    CHECK(a_sp >= 0x8000 && a_sp < 0xC000 && (a_sp & 15) == 0);
    CHECK(run(&t, 0x2000) == 0 && be32(0x500) == 3 && be32(0x504) == 0x2000 && b_steps == 1);
    CHECK(run(&t, 0x1000) == 0 && b_steps == 2);   /* A -> B, B -> A */
    CHECK(be32(0x500) == 9 && be32(0x504) == 0x1000 && a_from == 0x2000 && a_steps == 3);
    t.thread_id = 5;
    CHECK(run(&t, 0x1000) == 0 && be32(0x500) == 0 && be32(0x504) == 0x1000 && a_steps == 4);
    CHECK(run(&t, 0x1000) == stat);
    CHECK(hle("cellFiberPpuContextFinalize", &t, 0x2000, 0, 0) == 0 && b_steps == 2);
    CHECK(hle("cellFiberPpuContextFinalize", &t, 0x1000, 0, 0) == 0);
    CHECK(run(&t, 0x2000) == inval);
    CHECK(init(&t, 0x3000, 0x300, 0) == 0 && run(&t, 0x3000) == 0 && c_ran);
    CHECK(hle("cellFiberPpuContextFinalize", &t, 0x3000, 0, 0) == 0 && registered == 2);
    return 0;
}
'''


def nid(name):
    return struct.unpack("<I", hashlib.sha1(name.encode() + SUFFIX).digest()[:4])[0]


class FiberTests(unittest.TestCase):
    def test_nids_match_their_names(self):
        rows = re.findall(r'\{0x([0-9A-F]{8})u, "([^"]+)", (\w+)\}', SOURCE.read_text())
        rows += re.findall(r'ps3_hle_register\(0x([0-9A-F]{8})u, "([^"]+)", (\w+)\)', SOURCE.read_text())
        self.assertEqual(len(rows), 7)
        for value, name, _ in rows:
            self.assertEqual(int(value, 16), nid(name), name)

    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for fiber tests")
    def test_fibers_take_turns(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(HARNESS)
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-I", sdk / "runtime/ppu",
                            SOURCE, harness, "-o", binary], check=True)
            run = subprocess.run([binary], capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("[Fiber] fiber 0x00001000: entry 0x00000100", run.stderr)


if __name__ == "__main__":
    unittest.main()
