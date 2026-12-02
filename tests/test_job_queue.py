from pathlib import Path
import hashlib
import re
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/JobQueue.c"
SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

# Stands in for the runtime: guest memory, the HLE table and the job runner.
# The runner knows one job binary, at 0x8000.
HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t (*fn)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
static uint8_t memory[0x10000];
uint8_t *vm_base = memory;
static fn table[32]; static const char *names[32]; static int count;
static uint32_t runs, seen_size, seen_job, seen_desc;
void ps3_hle_register(uint32_t nid, const char *name, void *handler) {
    printf("%08X %s\n", nid, name); names[count] = name; table[count++] = (fn)handler;
}
int spu_workload_dispatch_job(const uint8_t *image, uint32_t size, uint32_t job, uint32_t desc) {
    if (image != memory + 0x8000) return 0;
    ++runs; seen_size = size; seen_job = job; seen_desc = desc;
    memory[0x9000] += 1;   /* the job's output */
    return 1;
}
static int printf_installs;
void nfs_spu_printf_install(void) { ++printf_installs; }
static fn call(const char *name) { for (int i = 0; i < count; ++i) if (!strcmp(names[i], name)) return table[i]; abort(); }
static uint32_t be32(uint32_t ea) { return (uint32_t)memory[ea] << 24 | memory[ea+1] << 16 | memory[ea+2] << 8 | memory[ea+3]; }
static void job(uint32_t ea, uint32_t binary, uint16_t quads) {
    memset(memory + ea, 0, 128);
    memory[ea+5] = binary >> 16; memory[ea+6] = binary >> 8; memory[ea+7] = binary | 1;  /* low bits are flags */
    memory[ea+8] = quads >> 8; memory[ea+9] = quads;
}
#define CHECK(x) do { if (!(x)) { printf("FAIL %d %s\n", __LINE__, #x); return 1; } } while (0)
int main(void) {
    const uint64_t null_pointer = 0xFFFFFFFF80410A11ull;
    CHECK(count == 16);
    CHECK(call("cellSpursJobQueueAttributeSetMaxGrab")(0x100, 4, 0,0,0,0,0,0) == 0);
    CHECK(call("_cellSpursCreateJobQueue")(2, 0x270001, 0x200, 0x1000, 0x100, 0,0,0) == 0);
    CHECK(printf_installs == 1);   /* SPU printf is served once a queue exists */
    CHECK(call("_cellSpursCreateJobQueue")(2, 0x270001, 0x200, 0, 0x100, 0,0,0) == null_pointer);
    CHECK(call("cellSpursJobQueueOpen")(0x1000, 0x300, 0,0,0,0,0,0) == 0 && be32(0x300) == 1);
    CHECK(call("cellSpursJobQueueOpen")(0x1000, 0x304, 0,0,0,0,0,0) == 0 && be32(0x304) == 2);
    memset(memory + 0x400, 0xEE, 4);
    CHECK(call("cellSpursJobQueueSemaphoreInitialize")(0x400, 0x1000, 0,0,0,0,0,0) == 0 && be32(0x400) == 0);

    job(0x2000, 0x8000, 0xA62);
    job(0x2080, 0x8000, 0xA62);
    CHECK(call("_cellSpursJobQueuePushBody")(0x1000, 1, 0x2000, 128, 0x400, 1, 0,0) == 0);
    CHECK(runs == 1 && seen_size == 0xA620 && seen_job == 0x2000 && seen_desc == 128 && memory[0x9000] == 1);
    CHECK(call("_cellSpursJobQueuePushBody")(0x1000, 1, 0x2080, 128, 0x400, 1, 0,0) == 0 && runs == 2);
    CHECK(call("_cellSpursJobQueuePushFlush")(0x1000, 1, 1, 0,0,0,0,0) == 0);
    CHECK(be32(0x400) == 2);
    CHECK(call("cellSpursJobQueueSemaphoreAcquire")(0x400, 2, 0,0,0,0,0,0) == 0 && be32(0x400) == 0);

    /* PushJobBody carries a tag before the semaphore. */
    CHECK(call("_cellSpursJobQueuePushJobBody")(0x1000, 1, 0x2000, 256, 7, 0x400, 1, 0) == 0);
    CHECK(runs == 3 && seen_desc == 256 && be32(0x400) == 1);
    CHECK(call("_cellSpursJobQueuePushSync")(0x1000, 1, 0xFF, 1, 0,0,0,0) == 0);

    /* A job with no native code still counts, so the acquire does not hang. */
    job(0x2100, 0xA000, 0x10);
    CHECK(call("_cellSpursJobQueuePushBody")(0x1000, 1, 0x2100, 128, 0x400, 1, 0,0) == 0 && runs == 3);
    CHECK(be32(0x400) == 2);
    /* Asking for more than were pushed returns at once and is reported. */
    CHECK(call("cellSpursJobQueueSemaphoreAcquire")(0x400, 5, 0,0,0,0,0,0) == 0 && be32(0x400) == 0);
    /* No semaphore: the job still runs. */
    CHECK(call("_cellSpursJobQueuePushBody")(0x1000, 1, 0x2000, 128, 0, 1, 0,0) == 0 && runs == 4);
    CHECK(call("_cellSpursJobQueuePushBody")(0x1000, 1, 0, 128, 0x400, 1, 0,0) == null_pointer);

    memset(memory + 0x500, 0xEE, 4);
    CHECK(call("cellSpursJobQueueClose")(0x1000, 1, 0,0,0,0,0,0) == 0);
    CHECK(call("cellSpursShutdownJobQueue")(0x1000, 0,0,0,0,0,0,0) == 0);
    CHECK(call("cellSpursJoinJobQueue")(0x1000, 0x500, 0,0,0,0,0,0) == 0 && be32(0x500) == 0);
    return 0;
}
'''


def nid(name):
    return struct.unpack("<I", hashlib.sha1(name.encode() + SUFFIX).digest()[:4])[0]


class JobQueueTests(unittest.TestCase):
    def test_nids_match_their_names(self):
        rows = re.findall(r'\{0x([0-9A-F]{8})u, "([^"]+)", (\w+)\}', SOURCE.read_text())
        self.assertEqual(len(rows), 16)
        for value, name, _ in rows:
            self.assertEqual(int(value, 16), nid(name), name)

    def test_jobs_run_when_pushed(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(HARNESS)
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", SOURCE, harness, "-o", binary], check=True)
            run = subprocess.run([binary], capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("job 0x00002100 (binary 0x0000A000, 256 bytes) has no native code", run.stderr)
            self.assertIn("semaphore 0x00000400: acquired 5, only 2 jobs pushed", run.stderr)
            self.assertEqual(run.stderr.count("has no native code"), 1)


if __name__ == "__main__":
    unittest.main()
