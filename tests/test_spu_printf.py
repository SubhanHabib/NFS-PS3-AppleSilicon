from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/SpuPrintf.c"
SDK = Path(os.environ.get("PS3RECOMP_DIR", ""))
SPU_HEADERS = SDK / "runtime/spu"

# Stands in for the runtime's event hook and plays the SPU side of spu_printf
# the way Shift's job binaries do: arguments stored as quadwords from r4 at
# sp - 0x100, that address in the outbound mailbox, then the event word.
HARNESS = r'''
#include "spu_context.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int fallback_calls;
static int fallback(spu_context *ctx, uint32_t value) { (void)ctx; (void)value; ++fallback_calls; return 7; }
int (*g_spu_user_event_hook)(spu_context *, uint32_t) = fallback;
void nfs_spu_printf_install(void);
size_t nfs_spu_printf_format(const spu_context *ctx, uint32_t args, char *out);
static spu_context *ctx;
static void put32(uint32_t lsa, uint32_t v) { ctx->ls[lsa] = v >> 24; ctx->ls[lsa+1] = v >> 16; ctx->ls[lsa+2] = v >> 8; ctx->ls[lsa+3] = v; }
static void put64(uint32_t lsa, uint64_t v) { put32(lsa, (uint32_t)(v >> 32)); put32(lsa + 4, (uint32_t)v); }
#define CHECK(x) do { if (!(x)) { printf("FAIL %d %s\n", __LINE__, #x); return 1; } } while (0)
enum { ARGS = 0x2F00, FMT = 0x3000 };
static void arg32(int reg, uint32_t v) { put32(ARGS + 0x10 * (reg - 4), v); }
int main(void) {
    ctx = calloc(1, sizeof *ctx);
    ctx->ls = ctx->ls_store;
    ctx->image_id = 7;
    nfs_spu_printf_install();
    nfs_spu_printf_install();   /* once only: the fallback is the runtime's hook */

    const char *fmt = "Assert!! %s line %d val=%08x big=%llx f=%.2f [%5.1s]|%*d%%\n";
    memcpy(ctx->ls + FMT, fmt, strlen(fmt) + 1);
    memcpy(ctx->ls + 0x3100, "out of mem", 11);
    memcpy(ctx->ls + 0x3120, "abc", 4);
    arg32(4, FMT);
    arg32(5, 0x3100);
    arg32(6, 42);
    arg32(7, 0xDEADBEEF);
    put64(ARGS + 0x10 * 4, 0x1122334455667788ull);   /* r8 */
    double d = 1.5; uint64_t bits; memcpy(&bits, &d, 8);
    put64(ARGS + 0x10 * 5, bits);                     /* r9 */
    arg32(10, 0x3120);
    arg32(11, 4);
    arg32(12, 7);
    const char *want = "Assert!! out of mem line 42 val=deadbeef big=1122334455667788 f=1.50 [    a]|   7%\n";
    char text[512];
    size_t len = nfs_spu_printf_format(ctx, ARGS, text);
    if (strcmp(text, want)) { printf("got  %s\nwant %s\n", text, want); return 1; }
    CHECK(len == strlen(want));

    /* The SPU sends: served here, both reads answered, nothing for the runtime. */
    spu_channel_write(&ctx->ch_out_mbox, ARGS);
    CHECK(g_spu_user_event_hook(ctx, 0x01000000u) == 1);
    CHECK(ctx->ch_out_mbox.count == 0 && ctx->ch_in_mbox.count == 2);
    CHECK(spu_channel_read(&ctx->ch_in_mbox) == 0);
    CHECK(spu_channel_read(&ctx->ch_in_mbox) == len);
    CHECK(fallback_calls == 0);

    /* Thread groups, other ports and junk go to the runtime untouched. */
    ctx->spu_group_id = 1;
    spu_channel_write(&ctx->ch_out_mbox, ARGS);
    CHECK(g_spu_user_event_hook(ctx, 0x01000000u) == 7 && fallback_calls == 1);
    ctx->spu_group_id = 0;
    CHECK(g_spu_user_event_hook(ctx, 0x02000000u) == 7 && fallback_calls == 2);
    spu_channel_read(&ctx->ch_out_mbox);
    spu_channel_write(&ctx->ch_out_mbox, ARGS + 4);   /* not a quadword */
    CHECK(g_spu_user_event_hook(ctx, 0x01000000u) == 7 && fallback_calls == 3);
    spu_channel_read(&ctx->ch_out_mbox);
    put32(ARGS, 0x3F000);                              /* format is not text */
    spu_channel_write(&ctx->ch_out_mbox, ARGS);
    CHECK(g_spu_user_event_hook(ctx, 0x01000000u) == 7 && fallback_calls == 4);
    CHECK(ctx->ch_out_mbox.count == 1 && ctx->ch_in_mbox.count == 0);
    return 0;
}
'''


class SpuPrintfTests(unittest.TestCase):
    def test_built_into_the_app(self):
        self.assertIn("apple/SpuPrintf.c", (ROOT / "CMakeLists.txt").read_text())
        self.assertIn("nfs_spu_printf_install();", (ROOT / "apple/JobQueue.c").read_text())

    @unittest.skipUnless((SPU_HEADERS / "spu_context.h").exists(), "PS3RECOMP_DIR not set")
    def test_serves_a_job_printf(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(HARNESS)
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-I", SPU_HEADERS,
                            SOURCE, harness, "-o", binary], check=True)
            run = subprocess.run([binary], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("[spu-printf] img=7", run.stderr)
            self.assertIn("Assert!! out of mem line 42", run.stderr)


if __name__ == "__main__":
    unittest.main()
