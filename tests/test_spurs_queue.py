from pathlib import Path
import hashlib
import re
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/SpursQueue.c"
SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

# Stands in for the runtime (guest memory, the HLE table, the line locks) and
# for the SPU side, which pushes the way Shift's task code does: store the push
# index inverted, write the element, then store the next index.
HARNESS = r'''
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
typedef uint64_t (*fn)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
static uint8_t memory[0x10000];
uint8_t *vm_base = memory;
static fn table[8]; static const char *names[8]; static int count;
static pthread_mutex_t line = PTHREAD_MUTEX_INITIALIZER;
void spu_lockline_lock_ea(uint32_t ea) { (void)ea; pthread_mutex_lock(&line); }
void spu_lockline_unlock_ea(uint32_t ea) { (void)ea; pthread_mutex_unlock(&line); }
void ps3_hle_register(uint32_t nid, const char *name, void *handler) {
    printf("%08X %s\n", nid, name); names[count] = name; table[count++] = (fn)handler;
}
static fn call(const char *name) { for (int i = 0; i < count; ++i) if (!strcmp(names[i], name)) return table[i]; abort(); }
static uint32_t be32(uint32_t ea) { return (uint32_t)memory[ea] << 24 | memory[ea+1] << 16 | memory[ea+2] << 8 | memory[ea+3]; }
static void put32(uint32_t ea, uint32_t v) { memory[ea] = v >> 24; memory[ea+1] = v >> 16; memory[ea+2] = v >> 8; memory[ea+3] = v; }
enum { Q = 0x1000, BUF = 0x1080, OUT = 0x2000, SIZE = 16, DEPTH = 4 };
static uint32_t pushed;
static void spu_push(uint32_t tag) {
    pthread_mutex_lock(&line);
    put32(Q + 4, ~pushed);                       /* push in progress */
    pthread_mutex_unlock(&line);
    for (int i = 0; i < SIZE; i += 4) put32(BUF + (pushed % DEPTH) * SIZE + i, tag + i);
    pthread_mutex_lock(&line);
    pushed = (pushed + 1) % (2 * DEPTH);
    put32(Q + 4, pushed);
    pthread_mutex_unlock(&line);
}
static void *late_push(void *arg) {
    (void)arg;
    struct timespec t = {0, 20000000};
    nanosleep(&t, NULL);
    spu_push(0x500);
    return NULL;
}
#define CHECK(x) do { if (!(x)) { printf("FAIL %d %s\n", __LINE__, #x); return 1; } } while (0)
int main(void) {
    const uint64_t again = 0xFFFFFFFF80410901ull, align = 0xFFFFFFFF80410910ull;
    fn init = call("_cellSpursQueueInitialize"), pop = call("cellSpursQueuePopBody");
    fn size = call("cellSpursQueueSize");
    memset(memory + Q, 0xEE, 0x80);
    CHECK(init(0, 0x3000, Q + 8, BUF, SIZE, DEPTH, 1, 0) == align);
    CHECK(init(0, 0x3000, Q, BUF, SIZE, DEPTH, 1, 0) == 0);
    /* The layout the SPU push reads. */
    CHECK(be32(Q) == 0 && be32(Q + 4) == 0 && be32(Q + 8) == SIZE && be32(Q + 0xC) == DEPTH);
    CHECK(be32(Q + 0x10) == 0 && be32(Q + 0x14) == BUF && be32(Q + 0x18) == 0xFFFFFFFFu && be32(Q + 0x1C) == 1);
    CHECK(be32(Q + 0x20) == 0 && be32(Q + 0x7C) == 0);

    CHECK(pop(Q, OUT, 0, 0, 0,0,0,0) == again);  /* empty */
    put32(Q + 4, ~0u);                            /* a push that has not landed yet */
    CHECK(pop(Q, OUT, 0, 0, 0,0,0,0) == again);
    put32(Q + 4, 0);

    spu_push(0x100);
    spu_push(0x200);
    CHECK(size(Q, OUT, 0,0,0,0,0,0) == 0 && be32(OUT) == 2);
    CHECK(pop(Q, OUT, 1, 0, 0,0,0,0) == 0 && be32(OUT) == 0x100 && be32(Q) == 0);   /* peek */
    CHECK(pop(Q, OUT, 0, 1, 0,0,0,0) == 0 && be32(OUT) == 0x100 && be32(OUT + 12) == 0x10C && be32(Q) == 1);
    CHECK(pop(Q, OUT, 0, 1, 0,0,0,0) == 0 && be32(OUT) == 0x200 && be32(Q) == 2);

    /* Around the ring: indexes run modulo 2 * depth. */
    for (uint32_t i = 0; i < 9; ++i) {
        spu_push(0x1000 + i * 0x100);
        CHECK(pop(Q, OUT, 0, 1, 0,0,0,0) == 0 && be32(OUT) == 0x1000 + i * 0x100);
    }
    CHECK(be32(Q) == 3 && be32(Q + 4) == 3);

    /* A blocking pop waits for the SPU. */
    pthread_t t;
    pthread_create(&t, NULL, late_push, NULL);
    CHECK(pop(Q, OUT, 0, 1, 0,0,0,0) == 0 && be32(OUT) == 0x500);
    pthread_join(t, NULL);
    CHECK(call("cellSpursQueueDetachLv2EventQueue")(Q, 0,0,0,0,0,0,0) == 0);
    return 0;
}
'''


def nid(name):
    return struct.unpack("<I", hashlib.sha1(name.encode() + SUFFIX).digest()[:4])[0]


class SpursQueueTests(unittest.TestCase):
    def test_nids_match_their_names(self):
        rows = re.findall(r'\{0x([0-9A-F]{8})u, "([^"]+)", \(void \*\)(\w+)\}', SOURCE.read_text())
        self.assertEqual(len(rows), 4)
        for value, name, _ in rows:
            self.assertEqual(int(value, 16), nid(name), name)

    def test_built_into_the_app(self):
        self.assertIn("apple/SpursQueue.c", (ROOT / "CMakeLists.txt").read_text())

    def test_pops_what_the_spu_pushed(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(HARNESS)
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-D_DARWIN_C_SOURCE",
                            "-Wall", "-Werror", SOURCE, harness, "-o", binary], check=True)
            run = subprocess.run([binary], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
