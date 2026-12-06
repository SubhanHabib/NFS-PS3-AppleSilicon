from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from vmx_lanes import lower  # noqa: E402

PRELUDE = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
struct ppu_context { uint64_t cr; uint8_t vr[8][16]; };
static inline uint32_t ppu_vbswap32(uint32_t x) { return __builtin_bswap32(x); }
static inline void ppu_vldf4(const void* v, float o[4]) {
    for (int i = 0; i < 4; i++) { uint32_t b; memcpy(&b, (const uint8_t*)v + i*4, 4); b = ppu_vbswap32(b); memcpy(&o[i], &b, 4); } }
static inline void ppu_vstf4(void* v, const float in[4]) {
    for (int i = 0; i < 4; i++) { uint32_t b; memcpy(&b, &in[i], 4); b = ppu_vbswap32(b); memcpy((uint8_t*)v + i*4, &b, 4); } }
"""


def lanes(data, w, signed):
    out = [int.from_bytes(data[i:i + w], "big", signed=signed) for i in range(0, 16, w)]
    return out


def pack(values, w):
    return b"".join((v & ((1 << 8 * w) - 1)).to_bytes(w, "big") for v in values)


def clamp(v, w, signed):
    lo, hi = (-(1 << (8 * w - 1)), (1 << (8 * w - 1)) - 1) if signed else (0, (1 << 8 * w) - 1)
    return min(max(v, lo), hi)


def reference(mn, a, b, c):
    base = mn.rstrip(".")
    width = {"b": 1, "h": 2, "w": 4}
    if base[:4] in ("vadd", "vsub") and base.endswith("s"):
        w, s = width[base[5]], base[4] == "s"
        op = (lambda x, y: x + y) if base[1:4] == "add" else (lambda x, y: x - y)
        return pack([clamp(op(x, y), w, s) for x, y in zip(lanes(a, w, s), lanes(b, w, s))], w)
    if base.startswith("vavg"):
        w, s = width[base[5]], base[4] == "s"
        return pack([(x + y + 1) >> 1 for x, y in zip(lanes(a, w, s), lanes(b, w, s))], w)
    if base.startswith("vmul"):
        w, s, odd = width[base[6]], base[5] == "s", base[4] == "o"
        xs, ys = lanes(a, w, s), lanes(b, w, s)
        return pack([xs[i] * ys[i] for i in range(odd, 16 // w, 2)], 2 * w)
    if base.startswith("vpk"):
        w, s, out_s, sat = width[base[4]], base[3] == "s", base[5] == "s", base[6] == "s"
        values = lanes(a, w, s) + lanes(b, w, s)
        return pack([clamp(v, w // 2, out_s) if sat else v for v in values], w // 2)
    if base == "vsum2sws":
        x, y = lanes(a, 4, True), lanes(b, 4, True)
        return pack([0, clamp(x[0] + x[1] + y[1], 4, True), 0, clamp(x[2] + x[3] + y[3], 4, True)], 4)
    if base.startswith("vmsum"):
        kind = base[5:7]
        w = 1 if kind[1] == "b" else 2
        a_s = kind[0] in "ms"
        b_s = kind[0] == "s"
        sat = base[-1] == "s"
        xs, ys = lanes(a, w, a_s), lanes(b, w, b_s)
        acc_signed = not (sat and kind[0] == "u")
        acc = lanes(c, 4, acc_signed)
        per = 4 // w
        out = []
        for j in range(4):
            total = acc[j] + sum(xs[j * per + h] * ys[j * per + h] for h in range(per))
            out.append(clamp(total, 4, acc_signed) if sat else total)
        return pack(out, 4)
    if base == "vmladduhm":
        return pack([x * y + z for x, y, z in zip(lanes(a, 2, False), lanes(b, 2, False), lanes(c, 2, False))], 2)
    if base in ("vmhaddshs", "vmhraddshs"):
        r = 0x4000 if base == "vmhraddshs" else 0
        return pack([clamp(((x * y + r) >> 15) + z, 2, True)
                     for x, y, z in zip(lanes(a, 2, True), lanes(b, 2, True), lanes(c, 2, True))], 2)
    if base in ("vcmpequb", "vcmpequh"):
        w = width[base[-1]]
        return pack([-1 if x == y else 0 for x, y in zip(lanes(a, w, False), lanes(b, w, False))], w)
    raise KeyError(mn)


OPS3 = ["vaddubs", "vadduhs", "vadduws", "vaddsbs", "vaddshs", "vaddsws",
        "vsububs", "vsubuhs", "vsubuws", "vsubsbs", "vsubshs", "vsubsws",
        "vavgub", "vavguh", "vavguw", "vavgsb", "vavgsh", "vavgsw",
        "vmuleub", "vmuloub", "vmulesb", "vmulosb", "vmuleuh", "vmulouh", "vmulesh", "vmulosh",
        "vpkuhum", "vpkuhus", "vpkshus", "vpkshss", "vpkuwum", "vpkuwus", "vpkswus",
        "vsum2sws", "vcmpequb", "vcmpequh", "vcmpequh."]
OPS4 = ["vmsumubm", "vmsummbm", "vmsumuhs", "vmsumshm", "vmsumshs",
        "vmladduhm", "vmhaddshs", "vmhraddshs"]


def vector(rng):
    # Mix extremes with random bytes so saturation and sign paths both run.
    pool = [0x00, 0x01, 0x7F, 0x80, 0xFF, 0xFE]
    return bytes(rng.choice(pool) if rng.random() < 0.3 else rng.randrange(256) for _ in range(16))


class VmxLanesTests(unittest.TestCase):
    def test_lowerings_match_big_endian_reference(self):
        rng = random.Random(7)
        cases = []
        for mn in OPS3 + OPS4:
            for trial in range(24):
                a, b, c = vector(rng), vector(rng), vector(rng)
                if trial == 0:
                    b = a  # all-equal path for the compares
                cases.append((mn, a, b, c))
        body = []
        for index, (mn, a, b, c) in enumerate(cases):
            ops = ["v3", "v0", "v1"] + (["v2"] if mn in OPS4 else [])
            code = lower(mn, ops)
            self.assertIsNotNone(code, mn)
            init = "".join(f"memcpy(ctx->vr[{r}], \"{''.join(f'\\x{x:02x}' for x in v)}\", 16); "
                           for r, v in enumerate((a, b, c)))
            body.append(f"{{ {init}ctx->cr=0; {code} print({index}, ctx); }}")
        source = PRELUDE + r"""
static void print(int index, ppu_context* ctx) {
    printf("%d ", index);
    for (int i = 0; i < 16; i++) printf("%02x", ctx->vr[3][i]);
    printf(" %llx\n", (unsigned long long)ctx->cr);
}
int main() { ppu_context c; ppu_context* ctx = &c;
""" + "\n".join(body) + "\nreturn 0; }\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lanes.cpp"
            path.write_text(source)
            binary = Path(tmp) / "lanes"
            subprocess.run(["c++", "-std=c++20", "-O0", path, "-o", binary], check=True)
            lines = subprocess.run([binary], check=True, capture_output=True, text=True).stdout.splitlines()
        for line in lines:
            index, result, cr = line.split()
            mn, a, b, c = cases[int(index)]
            with self.subTest(mn=mn, a=a.hex(), b=b.hex(), c=c.hex()):
                self.assertEqual(result, reference(mn, a, b, c).hex())
                if mn == "vcmpequh.":
                    expect = 8 if a == b else (2 if all(x != y for x, y in zip(lanes(a, 2, False), lanes(b, 2, False))) else 0)
                    self.assertEqual(int(cr, 16), expect << 4)
        self.assertEqual(len(lines), len(cases))

    def test_destination_may_alias_a_source(self):
        code = lower("vmsumshm", ["v0", "v0", "v1", "v0"])
        self.assertIn("memcpy(&ctx->vr[0], o, 16)", code)
        self.assertTrue(code.rindex("memcpy(&ctx->vr[0]") > code.rindex("acc+="))

    def test_ops_left_to_the_sdk_or_later_passes(self):
        for mn, ops in [("vadduwm", ["v1", "v2", "v3"]), ("vsrb", ["v1", "v2", "v3"]),
                        ("vmsumuhm", ["v1", "v2", "v3", "v4"]), ("stvlx", ["v1", "r2", "r3"]),
                        ("vperm", ["v1", "v2", "v3", "v4"]), ("vpkpx", ["v1", "v2", "v3"])]:
            self.assertIsNone(lower(mn, ops), mn)


if __name__ == "__main__":
    unittest.main()
