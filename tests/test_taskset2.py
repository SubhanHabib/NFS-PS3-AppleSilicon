from pathlib import Path
import hashlib
import os
import re
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/Taskset2.c"
SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

# Stands in for the runtime: guest memory, the HLE table and the original
# taskset calls. CreateTask enables task 5; the test then clears it as a task
# exit would.
HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t (*fn)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
static uint8_t memory[0x10000];
uint8_t *vm_base = memory;
static fn table[16]; static const char *names[16]; static int count;
static uint64_t seen_args; static uint32_t seen_argument, seen_contention, shutdowns, joins;
void ps3_hle_register(uint32_t nid, const char *name, void *handler) {
    printf("%08X %s\n", nid, name); names[count] = name; table[count++] = (fn)handler;
}
int32_t cellSpursCreateTaskset(void *spurs, void *taskset, uint64_t args, const uint8_t *p, uint32_t c) {
    (void)p; seen_args = args; seen_contention = c;
    memory[(uintptr_t)taskset + 0x1890] = 0x19;
    return (uintptr_t)spurs == 0x100 ? 0 : 0x80410701;
}
int32_t cellSpursShutdownTaskset(void *t) { (void)t; ++shutdowns; return 0; }
int32_t cellSpursJoinTaskset(void *t) { (void)t; ++joins; return 0; }
int32_t cellSpursCreateTask(void *ts, void *id, void *elf, void *ctx, uint32_t size, uint32_t lsp, uint32_t arg) {
    (void)elf; (void)ctx; (void)size; (void)lsp; seen_argument = arg;
    memory[(uintptr_t)ts + 0x30] |= 0x04;  /* task 5 */
    memory[(uintptr_t)id + 3] = 5;
    return 0;
}
static fn call(const char *name) { for (int i = 0; i < count; ++i) if (!strcmp(names[i], name)) return table[i]; abort(); }
static uint32_t be32(uint32_t ea) { return (uint32_t)memory[ea] << 24 | memory[ea+1] << 16 | memory[ea+2] << 8 | memory[ea+3]; }
#define CHECK(x) do { if (!(x)) { printf("FAIL %d %s\n", __LINE__, #x); return 1; } } while (0)
int main(void) {
    const uint64_t busy = 0xFFFFFFFF8041090Aull;
    CHECK(call("_cellSpursTasksetAttribute2Initialize")(0x200, 2, 0,0,0,0,0,0) == 0);
    CHECK(be32(0x200) == 2 && memory[0x210] == 1 && memory[0x217] == 1 && be32(0x218) == 8);
    CHECK(call("_cellSpursTasksetAttribute2Initialize")(0x204, 2, 0,0,0,0,0,0) == 0xFFFFFFFF80410910ull);
    memory[0x20F] = 0x42;  /* args low byte */
    memset(memory + 0x1000 + 0x2000, 0xAB, 16);  /* past the original layout */
    CHECK(call("cellSpursCreateTaskset2")(0x100, 0x1000, 0x200, 0,0,0,0,0) == 0);
    CHECK(seen_args == 0x42 && be32(0x1000 + 0x1890) == 0x2900 && memory[0x3000] == 0);
    CHECK(call("cellSpursCreateTask2")(0x1000, 0x400, 0x8000, 0x500, 0, 0,0,0) == 0);
    CHECK(seen_argument == 0x500 && be32(0x400) == 5);
    CHECK(call("cellSpursTryJoinTask2")(0x1000, 5, 0x410, 0,0,0,0,0) == busy);
    memory[0x1030] = 0;  /* the task exits */
    memory[0x410] = 0xFF;
    CHECK(call("cellSpursTryJoinTask2")(0x1000, 5, 0x410, 0,0,0,0,0) == 0 && be32(0x410) == 0);
    CHECK(call("cellSpursJoinTask2")(0x1000, 5, 0, 0,0,0,0,0) == 0);
    memory[0x1030] = 0x04;  /* never exits: the join gives up after NFS_JOIN_TASK2_MS */
    CHECK(call("cellSpursJoinTask2")(0x1000, 5, 0x410, 0,0,0,0,0) == 0);
    CHECK(call("cellSpursDestroyTaskset2")(0x1000, 0,0,0,0,0,0,0) == 0 && shutdowns == 1 && joins == 1);
    CHECK(call("cellSpursTaskExitCodeInitialize")(0x600, 0,0,0,0,0,0,0) == 0);

    /* A taskset made from an attribute keeps its argument (Shift's port 16). */
    fn init = call("_cellSpursTasksetAttributeInitialize"), create = call("cellSpursCreateTasksetWithAttribute");
    memset(memory + 0x980, 2, 8);
    memset(memory + 0x700, 0xEE, 0x200);
    CHECK(init(0x700, 1, 0x330000, 0x0000001001944800ull, 0x980, 4, 0,0) == 0);
    CHECK(be32(0x700) == 1 && be32(0x704) == 0x330000 && be32(0x708) == 0x10 && be32(0x70C) == 0x01944800);
    CHECK(memory[0x710] == 2 && memory[0x717] == 2 && be32(0x718) == 4 && be32(0x720) == 0x1900);
    CHECK(be32(0x724) == 0 && memory[0x8FF] == 0);
    CHECK(create(0x100, 0x5000, 0x700, 0,0,0,0,0) == 0);
    CHECK(seen_args == 0x0000001001944800ull && seen_contention == 4 && memory[0x5000 + 0x70] == 0);
    CHECK(create(0x100, 0x5040, 0x700, 0,0,0,0,0) == 0xFFFFFFFF80410910ull);
    memory[0x980] = 16;
    CHECK(init(0x700, 1, 0, 0, 0x980, 4, 0,0) == 0xFFFFFFFF80410902ull);
    return 0;
}
'''


def nid(name):
    return struct.unpack("<I", hashlib.sha1(name.encode() + SUFFIX).digest()[:4])[0]


class Taskset2Tests(unittest.TestCase):
    def test_nids_match_their_names(self):
        rows = re.findall(r'\{0x([0-9A-F]{8})u, "([^"]+)", (\w+)\}', SOURCE.read_text())
        self.assertEqual(len(rows), 9)
        for value, name, _ in rows:
            self.assertEqual(int(value, 16), nid(name), name)

    def test_maps_onto_the_original_taskset(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(HARNESS)
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", SOURCE, harness, "-o", binary], check=True)
            run = subprocess.run([binary], capture_output=True, text=True,
                                 env={**os.environ, "NFS_JOIN_TASK2_MS": "5"})
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("still running after 5 ms", run.stderr)


if __name__ == "__main__":
    unittest.main()
