"""Scalar PPU lifting checked against PowerISA reference results.

The SDK's own conformance suite covers the integer ALU. This one covers what
it leaves out: floating point (fused multiply-add, conversions, compares,
single rounding), FP loads and stores, byte-reversed and sign-extending loads,
multiple-word moves, reservations and condition-register moves. Every case is
lifted with the same translate hook the game build uses (lift_ppu.lower_override),
compiled with clang together with apple/PpuMemory.h as the game build does, run,
and compared with a Python model of the instruction.

Needs PS3RECOMP_DIR pointing at the SDK (tools/ppu_lifter.py, tools/ppu_disasm.py).
"""
from fractions import Fraction
import math
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

M64 = (1 << 64) - 1


# ---------------------------------------------------------------- encoders
def x_form(op, rt, ra, rb, xo, rc=0):
    return (op << 26) | (rt << 21) | (ra << 16) | (rb << 11) | (xo << 1) | rc


def a_form(op, frt, fra, frb, frc, xo, rc=0):
    return (op << 26) | (frt << 21) | (fra << 16) | (frb << 11) | (frc << 6) | (xo << 1) | rc


def d_form(op, rt, ra, imm):
    return (op << 26) | (rt << 21) | (ra << 16) | (imm & 0xFFFF)


def ds_form(op, rt, ra, imm, xo):
    return (op << 26) | (rt << 21) | (ra << 16) | (imm & 0xFFFC) | xo


def md_form(rs, ra, sh, mbe, xo):
    return (30 << 26) | (rs << 21) | (ra << 16) | ((sh & 31) << 11) | ((mbe & 31) << 6) | \
        ((mbe >> 5) << 5) | (xo << 2) | ((sh >> 5) << 1)


def mds_form(rs, ra, rb, mbe, xo):
    return (30 << 26) | (rs << 21) | (ra << 16) | (rb << 11) | ((mbe & 31) << 6) | \
        ((mbe >> 5) << 5) | (xo << 1)


# ---------------------------------------------------------------- FP model
def bits(d):
    return struct.unpack("<Q", struct.pack("<d", d))[0]


def dbl(b):
    return struct.unpack("<d", struct.pack("<Q", b & M64))[0]


def f32bits_to_dbl(w):
    return struct.unpack("<f", struct.pack("<I", w))[0]


DEFAULT_QNAN = 0x7FF8000000000000


def quiet(b):
    return b | 0x0008000000000000


def is_nan(b):
    return (b >> 52) & 0x7FF == 0x7FF and b & 0xFFFFFFFFFFFFF


def round_frac(x, mant_bits, emin):
    """Round an exact rational to nearest-even in a binary format, with subnormals."""
    if x == 0:
        return 0.0
    sign = -1 if x < 0 else 1
    a = abs(x)
    e = a.numerator.bit_length() - a.denominator.bit_length()
    if Fraction(2) ** e > a:
        e -= 1
    q = Fraction(2) ** (max(e, emin) - mant_bits)
    n = a / q
    fl = math.floor(n)
    rem = n - fl
    if rem > Fraction(1, 2) or (rem == Fraction(1, 2) and fl % 2):
        fl += 1
    r = fl * q
    limit = Fraction(2) ** (2 - emin)  # 2^(emax+1), emax = 1 - emin
    if r >= limit:
        return sign * math.inf
    return sign * float(r)


def r64(x):
    return round_frac(x, 52, -1022)


def r32(x):
    return round_frac(x, 23, -126)


def fma_ref(a, c, b, neg_b, neg_res, single):
    """Bits of frD for fmadd/fmsub/fnmadd/fnmsub (and single forms)."""
    ab, cb, bb = bits(a), bits(c), bits(b)
    for v in (ab, bb, cb):  # PowerISA NaN priority: FRA, FRB, FRC
        if is_nan(v):
            return ("nan", quiet(v)) if single else quiet(v)
    if neg_b:
        b = -b
    if math.isinf(a) or math.isinf(c) or math.isinf(b):
        prod = a * c if not ((a == 0 and math.isinf(c)) or (c == 0 and math.isinf(a))) else math.nan
        r = prod + b
        if r != r:
            return DEFAULT_QNAN
        return bits(-r if neg_res else r)
    exact = Fraction(a) * Fraction(c) + Fraction(b)
    if exact == 0:
        prod_neg = (math.copysign(1, a) * math.copysign(1, c)) < 0
        b_neg = math.copysign(1, b) < 0
        prod_zero = a == 0 or c == 0
        r = -0.0 if (prod_zero and b == 0 and prod_neg and b_neg) else 0.0
    else:
        r = r32(exact) if single else r64(exact)
    if neg_res:
        r = -r
    return bits(r)


def f2i(v, rnd, lo, hi):
    if v != v:
        return lo
    if math.isinf(v):
        return hi if v > 0 else lo
    r = round(Fraction(v)) if rnd else math.trunc(Fraction(v))
    return max(lo, min(hi, r))


def cr_field(a, b):
    if a != a or b != b:
        return 1
    return 8 if a < b else 4 if a > b else 2


# ---------------------------------------------------------------- cases
def make_cases():
    rng = random.Random(1234)
    cases = []

    def add(name, word, gpr=None, fpr=None, cr=0, xer=0, mem=None,
            exp_gpr=None, exp_fpr=None, exp_cr=None, exp_xer_ca=None, exp_mem=None, nan_only=()):
        cases.append(dict(name=name, word=word, gpr=gpr or {}, fpr=fpr or {}, cr=cr, xer=xer,
                          mem=mem or {}, exp_gpr=exp_gpr or {}, exp_fpr=exp_fpr or {},
                          exp_cr=exp_cr, exp_xer_ca=exp_xer_ca, exp_mem=exp_mem or {},
                          nan_only=set(nan_only)))

    singles = [1.0, -1.0, 0.5, 3.0, 1e-3, -2.75, 1e10, 1.1754943508222875e-38, 3.4e38, -0.0, 0.0,
               1.401298464324817e-45, 0.1, 1 / 3, math.inf, -math.inf, math.nan]
    singles = [float(struct.unpack("<f", struct.pack("<f", v))[0]) if math.isfinite(v) else v for v in singles]
    pool = singles + [float(struct.unpack("<f", struct.pack("<f", rng.uniform(-100, 100)))[0]) for _ in range(12)]

    fmadds = {"fmadd": (29, 0, 0), "fmsub": (28, 1, 0), "fnmadd": (31, 0, 1), "fnmsub": (30, 1, 1)}
    for mn, (xo, nb, nr) in fmadds.items():
        for single in (False, True):
            op = 59 if single else 63
            name = mn + ("s" if single else "")
            trials = [(rng.choice(pool), rng.choice(pool), rng.choice(pool)) for _ in range(40)]
            trials += [(1.0, 1.0, -1.0), (-0.0, 1.0, -0.0), (0.0, -1.0, 0.0), (math.inf, 0.0, 1.0),
                       (1 + 2 ** -23, 1 - 2 ** -23, -1.0), (3.0, 1 / 3, -1.0),
                       (dbl(0x7FF0000000000123), 1.0, 2.0), (1.0, 2.0, dbl(0xFFF4000000000001))]
            if not single:
                trials += [(rng.uniform(-1e6, 1e6), rng.uniform(-1e6, 1e6), rng.uniform(-1e12, 1e12)) for _ in range(20)]
            for a, c, b in trials:
                ref = fma_ref(a, c, b, nb, nr, single)
                nan_only = ()
                if isinstance(ref, tuple):
                    ref, nan_only = ref[1], (1,)
                add(f"{name} {a!r} {c!r} {b!r}", a_form(op, 1, 2, 3, 4, xo),
                    fpr={2: bits(a), 4: bits(c), 3: bits(b)}, exp_fpr={1: ref}, nan_only=nan_only)

    # Single-precision arithmetic rounding from double inputs.
    for _ in range(30):
        a, b = rng.uniform(-1e3, 1e3), rng.uniform(-1e3, 1e3)
        add(f"fadds {a!r} {b!r}", a_form(59, 1, 2, 3, 0, 21), fpr={2: bits(a), 3: bits(b)},
            exp_fpr={1: bits(r32(Fraction(a) + Fraction(b)))})
        add(f"fmuls {a!r} {b!r}", a_form(59, 1, 2, 0, 4, 25), fpr={2: bits(a), 4: bits(b)},
            exp_fpr={1: bits(r32(Fraction(a) * Fraction(b)))})
        add(f"fdivs {a!r} {b!r}", a_form(59, 1, 2, 3, 0, 18), fpr={2: bits(a), 3: bits(b)},
            exp_fpr={1: bits(r32(Fraction(a) / Fraction(b)))})
        add(f"fsubs {a!r} {b!r}", a_form(59, 1, 2, 3, 0, 20), fpr={2: bits(a), 3: bits(b)},
            exp_fpr={1: bits(r32(Fraction(a) - Fraction(b)))})
    for a, b in [(math.inf, -math.inf), (0.0, 0.0), (-0.0, 0.0), (-0.0, -0.0)]:
        r = a + b
        add(f"fadd {a!r} {b!r}", a_form(63, 1, 2, 3, 0, 21), fpr={2: bits(a), 3: bits(b)},
            exp_fpr={1: DEFAULT_QNAN if r != r else bits(r)})
    add("fdiv 0/0", a_form(63, 1, 2, 3, 0, 18), fpr={2: bits(0.0), 3: bits(0.0)}, exp_fpr={1: DEFAULT_QNAN})
    add("fmul 0*inf", a_form(63, 1, 2, 0, 4, 25), fpr={2: bits(0.0), 4: bits(math.inf)}, exp_fpr={1: DEFAULT_QNAN})

    # frsp: round-to-single of doubles, including overflow and subnormal results.
    for v in [1 + 2 ** -24, 1 + 3 * 2 ** -25, 3.5e38, -3.5e38, 1e-40, -1e-45, 7e-46, 0.1, -0.0,
              rng.uniform(-1, 1), rng.uniform(-1e30, 1e30), math.inf]:
        add(f"frsp {v!r}", x_form(63, 1, 0, 3, 12), fpr={3: bits(v)},
            exp_fpr={1: bits(r32(Fraction(v)) if math.isfinite(v) and v != 0 else v)})

    # fctiw/fctiwz/fctid/fctidz: saturation, NaN, ties to even.
    conv = [0.5, 1.5, 2.5, -0.5, -1.5, -2.5, 2147483647.4, 2147483647.6, -2147483648.6, 3e9, -3e9,
            1e19, -1e19, 9.3e18, math.nan, math.inf, -math.inf, -0.0, 123.999, -123.999, 4503599627370497.0]
    for v in conv:
        for name, xo, rnd, wide in (("fctiw", 14, True, False), ("fctiwz", 15, False, False),
                                    ("fctid", 814, True, True), ("fctidz", 815, False, True)):
            lo, hi = (-(1 << 63), (1 << 63) - 1) if wide else (-(1 << 31), (1 << 31) - 1)
            r = f2i(v, rnd, lo, hi) & (M64 if wide else 0xFFFFFFFF)
            add(f"{name} {v!r}", x_form(63, 1, 0, 3, xo), fpr={3: bits(v)},
                exp_fpr={1: r} if wide else {}, exp_mem={},
                exp_gpr={}, nan_only=())
            cases[-1]["low32"] = None if wide else r
    for v in [0, 1, -1, (1 << 53) + 1, -(1 << 62) - 3, (1 << 63) - 1]:
        add(f"fcfid {v}", x_form(63, 1, 0, 3, 846), fpr={3: v & M64}, exp_fpr={1: bits(r64(Fraction(v)))})

    # fsel / fcmpu / fneg / fabs.
    for a in [1.0, 0.0, -0.0, -1.0, math.nan, math.inf, -math.inf]:
        add(f"fsel {a!r}", a_form(63, 1, 2, 3, 4, 23), fpr={2: bits(a), 4: bits(10.0), 3: bits(20.0)},
            exp_fpr={1: bits(10.0 if a >= 0 else 20.0)})
        for b in [1.0, -0.0, 0.0, math.nan]:
            add(f"fcmpu cr3 {a!r} {b!r}", x_form(63, 3 << 2, 2, 3, 0), fpr={2: bits(a), 3: bits(b)},
                cr=0x12345678, exp_cr=(0xF << 16, cr_field(a, b) << 16))
    for v in [1.5, -1.5, -0.0, dbl(0x7FF4000000000001)]:
        add(f"fneg {v!r}", x_form(63, 1, 0, 3, 40), fpr={3: bits(v)}, exp_fpr={1: bits(v) ^ (1 << 63)})
        add(f"fabs {v!r}", x_form(63, 1, 0, 3, 264), fpr={3: bits(v)}, exp_fpr={1: bits(v) & ~(1 << 63) & M64})
        add(f"fnabs {v!r}", x_form(63, 1, 0, 3, 136), fpr={3: bits(v)}, exp_fpr={1: bits(v) | (1 << 63)})
        add(f"fmr {v!r}", x_form(63, 1, 0, 3, 72), fpr={3: bits(v)}, exp_fpr={1: bits(v)})

    # FP loads and stores. lfs widens exactly (SNaN stays signalling); stfs of a
    # single-representable value is exact; stfiwx stores the low word.
    for w in [0x3F800000, 0x00000001, 0x80400000, 0x7F800000, 0x7FC00001, 0x7F800001, 0xFFBFFFFF, 0x12345678]:
        f = f32bits_to_dbl(w)
        if is_nan(bits(f)) or (w >> 23) & 0xFF == 0xFF and w & 0x7FFFFF:
            frac = w & 0x7FFFFF
            want = ((w >> 31) << 63) | (0x7FF << 52) | (frac << 29)
        else:
            want = bits(f)
        add(f"lfs {w:#010x}", d_form(48, 1, 3, 8), gpr={3: 0x1000}, mem={0x1008: w.to_bytes(4, "big")},
            exp_fpr={1: want})
        add(f"stfs {w:#010x}", d_form(52, 1, 3, 8), gpr={3: 0x1000}, fpr={1: want},
            exp_mem={0x1008: w.to_bytes(4, "big")})
    # stfs of a double that is not single-representable truncates (Book I 4.6.3).
    for v in [1 + 2 ** -24 + 2 ** -40, 0.1, -(2 ** -130) * 1.75]:
        b = bits(v)
        exp = (b >> 52) & 0x7FF
        if exp > 896:
            word = ((b >> 32) & 0xC0000000) | ((b >> 29) & 0x3FFFFFFF)
        else:
            sign, frac = b >> 63, (1 << 52) | (b & ((1 << 52) - 1))
            word = (sign << 31) | ((frac >> (29 + 897 - exp)) & 0x7FFFFF)
        add(f"stfs trunc {v!r}", d_form(52, 1, 3, 8), gpr={3: 0x1000}, fpr={1: b},
            exp_mem={0x1008: word.to_bytes(4, "big")})
    add("stfiwx", x_form(31, 1, 3, 4, 983), gpr={3: 0x1000, 4: 0x20}, fpr={1: 0xDEADBEEF01234567},
        exp_mem={0x1020: bytes.fromhex("01234567")})
    add("lfd/stfd roundtrip SNaN", d_form(50, 1, 3, 8), gpr={3: 0x1000},
        mem={0x1008: bytes.fromhex("7FF0000000000001")}, exp_fpr={1: 0x7FF0000000000001})
    add("lfsu", d_form(49, 1, 3, 8), gpr={3: 0x1000}, mem={0x1008: bytes.fromhex("40490FDB")},
        exp_fpr={1: bits(f32bits_to_dbl(0x40490FDB))}, exp_gpr={3: 0x1008})
    add("lfsx", x_form(31, 1, 3, 4, 535), gpr={3: 0x1000, 4: 0x10}, mem={0x1010: bytes.fromhex("C0000000")},
        exp_fpr={1: bits(-2.0)})
    add("stfsx", x_form(31, 1, 3, 4, 663), gpr={3: 0x1000, 4: 0x10}, fpr={1: bits(-2.0)},
        exp_mem={0x1010: bytes.fromhex("C0000000")})

    # Integer loads and stores.
    add("lhbrx", x_form(31, 5, 3, 4, 790), gpr={3: 0x1000, 4: 2, 5: M64}, mem={0x1002: b"\x12\x34"},
        exp_gpr={5: 0x3412})
    add("lwbrx", x_form(31, 5, 3, 4, 534), gpr={3: 0x1000, 4: 4, 5: M64}, mem={0x1004: b"\x81\x02\x03\x04"},
        exp_gpr={5: 0x04030281})
    add("ldbrx", x_form(31, 5, 3, 4, 532), gpr={3: 0x1000, 4: 8}, mem={0x1008: bytes(range(1, 9))},
        exp_gpr={5: 0x0807060504030201})
    add("sthbrx", x_form(31, 5, 3, 4, 918), gpr={3: 0x1000, 4: 2, 5: 0xFFFF1234}, exp_mem={0x1002: b"\x34\x12"})
    add("stwbrx", x_form(31, 5, 3, 4, 662), gpr={3: 0x1000, 4: 4, 5: 0xAABBCCDD11223344},
        exp_mem={0x1004: b"\x44\x33\x22\x11"})
    add("stdbrx", x_form(31, 5, 3, 4, 660), gpr={3: 0x1000, 4: 8, 5: 0x0102030405060708},
        exp_mem={0x1008: bytes(range(8, 0, -1))})
    add("lhbrx ra=0", x_form(31, 5, 0, 4, 790), gpr={0: 0x500, 4: 0x1002}, mem={0x1002: b"\xAB\xCD"},
        exp_gpr={5: 0xCDAB})
    add("lha", d_form(42, 5, 3, 8), gpr={3: 0x1000}, mem={0x1008: b"\x80\x01"}, exp_gpr={5: 0xFFFFFFFFFFFF8001})
    add("lhau", d_form(43, 5, 3, 8), gpr={3: 0x1000}, mem={0x1008: b"\x80\x01"},
        exp_gpr={5: 0xFFFFFFFFFFFF8001, 3: 0x1008})
    add("lhax", x_form(31, 5, 3, 4, 343), gpr={3: 0x1000, 4: 6}, mem={0x1006: b"\xFF\xFE"}, exp_gpr={5: M64 - 1})
    add("lwa", ds_form(58, 5, 3, 8, 2), gpr={3: 0x1000}, mem={0x1008: b"\x80\x00\x00\x00"},
        exp_gpr={5: 0xFFFFFFFF80000000})
    add("lwax", x_form(31, 5, 3, 4, 341), gpr={3: 0x1000, 4: 4}, mem={0x1004: b"\xFF\xFF\xFF\xF0"},
        exp_gpr={5: M64 - 15})
    add("lwaux", x_form(31, 5, 3, 4, 373), gpr={3: 0x1000, 4: 4}, mem={0x1004: b"\xFF\xFF\xFF\xF0"},
        exp_gpr={5: M64 - 15, 3: 0x1004})
    add("ld", ds_form(58, 5, 3, -8, 0), gpr={3: 0x1010}, mem={0x1008: bytes.fromhex("0123456789ABCDEF")},
        exp_gpr={5: 0x0123456789ABCDEF})
    add("ldu", ds_form(58, 5, 3, 8, 1), gpr={3: 0x1000}, mem={0x1008: bytes.fromhex("0123456789ABCDEF")},
        exp_gpr={5: 0x0123456789ABCDEF, 3: 0x1008})
    add("stdu", ds_form(62, 5, 1, -16, 1), gpr={1: 0x2000, 5: 0x1122334455667788},
        exp_gpr={1: 0x1FF0}, exp_mem={0x1FF0: bytes.fromhex("1122334455667788")})
    add("lbzux", x_form(31, 5, 3, 4, 119), gpr={3: 0x1000, 4: 3}, mem={0x1003: b"\x99"},
        exp_gpr={5: 0x99, 3: 0x1003})
    add("lmw r28", d_form(46, 28, 3, 8), gpr={3: 0x1000, 28: M64, 31: M64},
        mem={0x1008: bytes.fromhex("80000001000000020000000300000004")},
        exp_gpr={28: 0x80000001, 29: 2, 30: 3, 31: 4})
    add("stmw r29", d_form(47, 29, 3, 8), gpr={3: 0x1000, 29: 0xAAAAAAAA00000001, 30: 2, 31: 0xFFFFFFFF},
        exp_mem={0x1008: bytes.fromhex("0000000100000002FFFFFFFF")})
    add("lswi 7 bytes", x_form(31, 5, 3, 7, 597), gpr={3: 0x1000, 5: M64, 6: M64},
        mem={0x1000: bytes.fromhex("01020304050607")}, exp_gpr={5: 0x01020304, 6: 0x05060700})
    add("stswi 6 bytes", x_form(31, 5, 3, 6, 725), gpr={3: 0x1000, 5: 0x11223344, 6: 0x55667788},
        exp_mem={0x1000: bytes.fromhex("112233445566")})
    add("dcbz", x_form(31, 0, 3, 4, 1014), gpr={3: 0x1000, 4: 0x85},
        mem={0x1000: b"\xEE" * 0x100}, exp_mem={0x1000: b"\xEE" * 0x80, 0x1080: b"\x00" * 0x80})

    # Reservations.
    add("lwarx+stwcx ok", [x_form(31, 5, 3, 4, 20), x_form(31, 6, 3, 4, 150, 1)],
        gpr={3: 0x1000, 4: 0x10, 6: 0x77}, mem={0x1010: b"\x00\x00\x00\x05"},
        exp_gpr={5: 5}, exp_mem={0x1010: b"\x00\x00\x00\x77"}, exp_cr=(0xE << 28, 2 << 28))
    add("stwcx no reservation", x_form(31, 6, 3, 4, 150, 1), gpr={3: 0x1000, 4: 0x10, 6: 0x77},
        mem={0x1010: b"\x00\x00\x00\x05"}, exp_mem={0x1010: b"\x00\x00\x00\x05"}, exp_cr=(0xE << 28, 0))
    add("ldarx+stdcx ok", [x_form(31, 5, 3, 4, 84), x_form(31, 6, 3, 4, 214, 1)],
        gpr={3: 0x1000, 4: 0x10, 6: 0x0102030405060708}, mem={0x1010: bytes(8)},
        exp_gpr={5: 0}, exp_mem={0x1010: bytes(range(1, 9))}, exp_cr=(0xE << 28, 2 << 28))

    # Condition-register moves.
    for cr in (0x12345678, 0x9ABCDEF0, 0x0F0F0F0F):
        for bt, ba, bb in [(1, 2, 3), (31, 0, 17), (4, 4, 4)]:
            for name, xo, fn in (("crxor", 193, lambda p, q: p ^ q), ("cror", 449, lambda p, q: p | q),
                                 ("crand", 257, lambda p, q: p & q), ("crandc", 129, lambda p, q: p & (1 - q)),
                                 ("creqv", 289, lambda p, q: 1 - (p ^ q)), ("crnor", 33, lambda p, q: 1 - (p | q)),
                                 ("crnand", 225, lambda p, q: 1 - (p & q)), ("crorc", 417, lambda p, q: p | (1 - q))):
                p, q = (cr >> (31 - ba)) & 1, (cr >> (31 - bb)) & 1
                want = (cr & ~(1 << (31 - bt))) | (fn(p, q) << (31 - bt))
                add(f"{name} {bt},{ba},{bb} cr={cr:#x}", x_form(19, bt, ba, bb, xo), cr=cr,
                    exp_cr=(0xFFFFFFFF, want))
        add(f"mcrf cr1,cr5 cr={cr:#x}", (19 << 26) | (1 << 23) | (5 << 18), cr=cr,
            exp_cr=(0xFFFFFFFF, (cr & ~0x0F000000) | (((cr >> 8) & 0xF) << 24)))
        add(f"mfcr cr={cr:#x}", x_form(31, 5, 0, 0, 19), gpr={5: M64}, cr=cr, exp_gpr={5: cr})
        for fxm in (0x80, 0x08, 0x01, 0xFF, 0x5A):
            mask = 0
            for i in range(8):
                if fxm & (0x80 >> i):
                    mask |= 0xF << (28 - 4 * i)
            word = x_form(31, 5, 0, 0, 144) | (fxm << 12)
            add(f"mtcrf {fxm:#x} cr={cr:#x}", word, gpr={5: 0xFFFFFFFF00000000 | (~cr & 0xFFFFFFFF)}, cr=cr,
                exp_cr=(0xFFFFFFFF, (cr & ~mask) | (~cr & mask & 0xFFFFFFFF)))
        if True:
            add(f"mtocrf 0x08 cr={cr:#x}", x_form(31, 5, 0, 0, 144) | (1 << 20) | (0x08 << 12),
                gpr={5: ~cr & 0xFFFFFFFF}, cr=cr, exp_cr=(0x0000F000, ~cr & 0x0000F000))
            add(f"mfocrf 0x20 cr={cr:#x}", x_form(31, 5, 0, 0, 19) | (1 << 20) | (0x20 << 12),
                gpr={5: 0}, cr=cr, exp_gpr={5: (0x00F00000, cr)})  # other fields undefined
    add("mcrxr cr2", x_form(31, 2 << 2, 0, 0, 512), xer=0xE0000000, cr=0,
        exp_cr=(0xFFFFFFFF, 0xE << 20), exp_xer_ca=0)

    # 64-bit shifts and rotates by register.
    for _ in range(40):
        v = rng.getrandbits(64)
        n = rng.choice([0, 1, 31, 32, 33, 63, 64, 65, 127, rng.randrange(128)])
        sv = v - (1 << 64) if v >> 63 else v
        if n < 64:
            res, ca = (sv >> n) & M64, int(sv < 0 and (v & ((1 << n) - 1)) != 0)
        else:
            res, ca = (M64 if sv < 0 else 0), int(sv < 0)
        add(f"srad {v:#x} {n}", x_form(31, 5, 3, 4, 794), gpr={5: v, 4: n | (rng.getrandbits(8) << 8)},
            exp_gpr={3: res}, exp_xer_ca=ca)
        r = n & 63
        rot = ((v << r) | (v >> (64 - r))) & M64 if r else v
        mb = rng.randrange(64)
        add(f"rldcl mb={mb} {v:#x} {n}", mds_form(5, 3, 4, mb, 8), gpr={5: v, 4: n},
            exp_gpr={3: rot & (M64 >> mb)})
        me = rng.randrange(64)
        add(f"rldcr me={me} {v:#x} {n}", mds_form(5, 3, 4, me, 9), gpr={5: v, 4: n},
            exp_gpr={3: rot & ((M64 << (63 - me)) & M64)})
    for v in (0x8000000000000001, 0x123456789ABCDEF0):
        for sh, mb in ((4, 10), (0, 0), (63, 1), (32, 0), (8, 60)):
            rot = ((v << sh) | (v >> (64 - sh))) & M64 if sh else v
            me = 63 - sh
            mask = (M64 >> mb) & ((M64 << (63 - me)) & M64) if mb <= me else (M64 >> mb) | ((M64 << (63 - me)) & M64)
            add(f"rldic {sh},{mb} {v:#x}", md_form(5, 3, sh, mb, 2), gpr={5: v}, exp_gpr={3: rot & mask})

    # 64-bit high multiplies and divides.
    for _ in range(12):
        a, b = rng.getrandbits(64), rng.getrandbits(64)
        sa = a - (1 << 64) if a >> 63 else a
        sb = b - (1 << 64) if b >> 63 else b
        add(f"mulhd {a:#x} {b:#x}", x_form(31, 5, 3, 4, 73), gpr={3: a, 4: b}, exp_gpr={5: ((sa * sb) >> 64) & M64})
        add(f"mulhdu {a:#x} {b:#x}", x_form(31, 5, 3, 4, 9), gpr={3: a, 4: b}, exp_gpr={5: (a * b) >> 64})
        add(f"divd {a:#x} {b:#x}", x_form(31, 5, 3, 4, 489), gpr={3: a, 4: b},
            exp_gpr={5: int(Fraction(sa, sb)) & M64})
        add(f"divdu {a:#x} {b:#x}", x_form(31, 5, 3, 4, 457), gpr={3: a, 4: b}, exp_gpr={5: a // b})
        add(f"mulld {a:#x} {b:#x}", x_form(31, 5, 3, 4, 233), gpr={3: a, 4: b}, exp_gpr={5: (a * b) & M64})
    add("divd min/-1", x_form(31, 5, 3, 4, 489), gpr={3: 1 << 63, 4: M64})
    add("divd x/0", x_form(31, 5, 3, 4, 489), gpr={3: 5, 4: 0})
    add("divdu x/0", x_form(31, 5, 3, 4, 457), gpr={3: 5, 4: 0})
    add("cntlzd 0", x_form(31, 5, 3, 0, 58), gpr={5: 0}, exp_gpr={3: 64})
    add("cntlzd", x_form(31, 5, 3, 0, 58), gpr={5: 0x0000100000000000}, exp_gpr={3: 19})
    add("cntlzw upper ignored", x_form(31, 5, 3, 0, 26), gpr={5: 0xFFFFFFFF00000000}, exp_gpr={3: 32})
    add("popcntb", x_form(31, 5, 3, 0, 122), gpr={5: 0xFF0103070F1F3F7F}, exp_gpr={3: 0x0801020304050607})
    # Rc=1 on a 32-bit op compares the full 64-bit result in 64-bit mode.
    add("extsw. negative", x_form(31, 5, 3, 0, 986, 1), gpr={5: 0x80000000}, exp_gpr={3: 0xFFFFFFFF80000000},
        exp_cr=(0xE << 28, 8 << 28))
    add("rlwinm. wrap mask upper bits", (21 << 26) | (5 << 21) | (3 << 16) | (31 << 6) | 1,
        gpr={5: 0x80000001}, exp_gpr={3: rlwinm64(0x80000001, 0, 31, 0)}, exp_cr=(0xE << 28, 8 << 28))
    add("rlwinm wrap mask", (21 << 26) | (5 << 21) | (3 << 16) | (4 << 11) | (28 << 6) | (3 << 1),
        gpr={5: 0x12345678}, exp_gpr={3: rlwinm64(0x12345678, 4, 28, 3)})
    add("rlwnm. wrap mask", (23 << 26) | (5 << 21) | (3 << 16) | (4 << 11) | (28 << 6) | (3 << 1) | 1,
        gpr={5: 0xF2345678, 4: 0xFFFFFFE4}, exp_gpr={3: rlwinm64(0xF2345678, 4, 28, 3)},
        exp_cr=(0xE << 28, 4 << 28))
    add("rlwimi wrap mask", (20 << 26) | (5 << 21) | (3 << 16) | (4 << 11) | (28 << 6) | (3 << 1),
        gpr={5: 0x12345678, 3: 0xAAAAAAAA55555555},
        exp_gpr={3: rlwinm64(0x12345678, 4, 28, 3) | 0x05555550})
    add("rlwinm no wrap keeps zero upper", (21 << 26) | (5 << 21) | (3 << 16) | (4 << 11) | (0 << 6) | (27 << 1),
        gpr={5: 0xFFFFFFFF12345678}, exp_gpr={3: 0x23456780})
    return cases


def rlwinm64(rs, sh, mb, me):
    v = rs & 0xFFFFFFFF
    r32_ = ((v << sh) | (v >> (32 - sh))) & 0xFFFFFFFF if sh else v
    r = (r32_ << 32) | r32_
    mb, me = mb + 32, me + 32
    if mb <= me:
        mask = (M64 >> mb) & ((M64 << (63 - me)) & M64)
    else:
        mask = (M64 >> mb) | ((M64 << (63 - me)) & M64)
    return r & mask


# ---------------------------------------------------------------- driver
DRIVER = r"""
static uint8_t g_mem[0x10000];
extern "C" {
uint8_t* vm_base = g_mem;
// PpuMemory.h goes straight to g_mem below these limits and calls the stubs above them.
uint64_t g_ppu_ld_lim = sizeof(g_mem), g_ppu_ld32_lim = sizeof(g_mem);
uint64_t g_ppu_vst_lim2 = sizeof(g_mem) - 0x1000, g_ppu_st32_lim2 = sizeof(g_mem) - 0x1000;
unsigned char s_coh_bitmap[sizeof(g_mem) >> 10];
#define OFF(a) ((uint32_t)(a) & 0xFFFFu)
uint8_t  vm_read8 (uint64_t a) { return g_mem[OFF(a)]; }
uint16_t vm_read16(uint64_t a) { uint16_t v; memcpy(&v, g_mem + OFF(a), 2); return __builtin_bswap16(v); }
uint32_t vm_read32(uint64_t a) { uint32_t v; memcpy(&v, g_mem + OFF(a), 4); return __builtin_bswap32(v); }
uint64_t vm_read64(uint64_t a) { uint64_t v; memcpy(&v, g_mem + OFF(a), 8); return __builtin_bswap64(v); }
void vm_write8 (uint64_t a, uint8_t  v) { g_mem[OFF(a)] = v; }
void vm_write16(uint64_t a, uint16_t v) { v = __builtin_bswap16(v); memcpy(g_mem + OFF(a), &v, 2); }
void vm_write32(uint64_t a, uint32_t v) { v = __builtin_bswap32(v); memcpy(g_mem + OFF(a), &v, 4); }
void vm_write64(uint64_t a, uint64_t v) { v = __builtin_bswap64(v); memcpy(g_mem + OFF(a), &v, 8); }
int ppu_stwcx32(uint64_t a, uint32_t e, uint32_t v) { if (vm_read32(a) != e) return 0; vm_write32(a, v); return 1; }
int ppu_stdcx64(uint64_t a, uint64_t e, uint64_t v) { if (vm_read64(a) != e) return 0; vm_write64(a, v); return 1; }
uint64_t ppu_timebase_now(void) { return 0; }
void lv2_syscall(ppu_context* ctx) { (void)ctx; }
void ps3_indirect_call(ppu_context* ctx) { (void)ctx; }
void ps3_hle_call(unsigned int nid, ppu_context* ctx) { (void)nid; (void)ctx; }
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = 0;
const func_entry function_table[] = {{0, 0, 0}};
const uint64_t function_table_count = 0;
}
#include "PpuMemory.h"
PpuStoreObserver g_ppu_store_observer{};
static ppu_context g_ctx;
static void put(const uint8_t* p, uint32_t a, int n) { memcpy(g_mem + a, p, n); }
static void dump(int i, int nregs, const int* regs, int nf, const int* fregs, int nm, const uint32_t* addrs, const int* lens) {
    ppu_context* ctx = &g_ctx;
    printf("C %d %08X %08X\n", i, ctx->cr, ctx->xer);
    for (int k = 0; k < nregs; k++) printf("G %d %d %016llX\n", i, regs[k], (unsigned long long)ctx->gpr[regs[k]]);
    for (int k = 0; k < nf; k++) { uint64_t b; memcpy(&b, &ctx->fpr[fregs[k]], 8); printf("F %d %d %016llX\n", i, fregs[k], (unsigned long long)b); }
    for (int k = 0; k < nm; k++) { printf("M %d %X ", i, addrs[k]); for (int j = 0; j < lens[k]; j++) printf("%02X", g_mem[addrs[k] + j]); printf("\n"); }
}
"""


def emit(cases, lifter, dummy, ppu_disasm):
    out = ["int main(void) {", "  ppu_context* ctx = &g_ctx;", "  fesetround(FE_TONEAREST);"]
    skipped = {}
    for i, c in enumerate(cases):
        words = c["word"] if isinstance(c["word"], list) else [c["word"]]
        body = []
        for k, w in enumerate(words):
            insn = ppu_disasm.decode(w, 0x10000 + 4 * k)
            text = lifter._translate(insn, dummy)
            if "TODO" in text:
                skipped[i] = f"{insn.mnemonic} {insn.operands}: not lifted ({text.strip()})"
            body.append(f"    {text}  /* {insn.mnemonic} {insn.operands} */")
        if i in skipped:
            continue
        out.append(f"  {{ /* {i}: {c['name']} */")
        out.append("    memset(ctx, 0, sizeof(*ctx)); memset(g_mem, 0, sizeof(g_mem));")
        out.append(f"    ctx->cr = 0x{c['cr']:08X}u; ctx->xer = 0x{c['xer']:08X}u;")
        for r, v in c["gpr"].items():
            out.append(f"    ctx->gpr[{r}] = 0x{v & M64:016X}ULL;")
        for r, b in c["fpr"].items():
            out.append(f"    {{ uint64_t b = 0x{b & M64:016X}ULL; memcpy(&ctx->fpr[{r}], &b, 8); }}")
        for a, blob in c["mem"].items():
            out.append(f"    {{ static const uint8_t m[] = {{{', '.join(str(x) for x in blob)}}}; put(m, 0x{a:X}, {len(blob)}); }}")
        out.extend(body)
        regs = sorted(c["exp_gpr"]) or [0]
        fregs = sorted(c["exp_fpr"]) or ([1] if "low32" in c else [0])
        maddrs = sorted(c["exp_mem"])
        out.append(f"    {{ static const int r[] = {{{', '.join(map(str, regs))}}}; static const int f[] = {{{', '.join(map(str, fregs))}}};")
        out.append(f"      static const uint32_t a[] = {{{', '.join(hex(a) for a in maddrs) or '0'}}};"
                   f" static const int n[] = {{{', '.join(str(len(c['exp_mem'][a])) for a in maddrs) or '0'}}};")
        out.append(f"      dump({i}, {len(regs)}, r, {len(fregs)}, f, {len(maddrs)}, a, n); }}")
        out.append("  }")
    out.append("  return 0;\n}")
    return "\n".join(out), skipped


def compare(cases, output, skipped):
    got = {}
    for line in output.splitlines():
        p = line.split()
        if not p:
            continue
        i = int(p[1])
        d = got.setdefault(i, {"G": {}, "F": {}, "M": {}})
        if p[0] == "C":
            d["cr"], d["xer"] = int(p[2], 16), int(p[3], 16)
        elif p[0] == "G":
            d["G"][int(p[2])] = int(p[3], 16)
        elif p[0] == "F":
            d["F"][int(p[2])] = int(p[3], 16)
        elif p[0] == "M":
            d["M"][int(p[2], 16)] = bytes.fromhex(p[3]) if len(p) > 3 else b""
    fails = []
    for i, c in enumerate(cases):
        if i in skipped:
            fails.append(f"{c['name']}: {skipped[i]}")
            continue
        d = got.get(i)
        if d is None:
            fails.append(f"{c['name']}: no output (crashed?)")
            continue
        for r, v in c["exp_gpr"].items():
            mask, v = v if isinstance(v, tuple) else (M64, v)
            if d["G"][r] & mask != v & mask:
                fails.append(f"{c['name']}: r{r} = {d['G'][r]:#018x}, want {v & mask:#018x} under {mask:#x}")
        for r, v in c["exp_fpr"].items():
            g = d["F"][r]
            if r in c["nan_only"]:
                if not is_nan(g):
                    fails.append(f"{c['name']}: f{r} = {g:#018x}, want a NaN")
            elif g != v & M64:
                fails.append(f"{c['name']}: f{r} = {g:#018x} ({dbl(g)!r}), want {v & M64:#018x} ({dbl(v)!r})")
        if c.get("low32") is not None:
            g = d["F"][1] & 0xFFFFFFFF
            if g != c["low32"]:
                fails.append(f"{c['name']}: f1 low word = {g:#010x}, want {c['low32']:#010x}")
        for a, blob in c["exp_mem"].items():
            if d["M"][a] != blob:
                fails.append(f"{c['name']}: mem[{a:#x}] = {d['M'][a].hex()}, want {blob.hex()}")
        if c["exp_cr"] is not None:
            mask, want = c["exp_cr"]
            if d["cr"] & mask != want & mask:
                fails.append(f"{c['name']}: cr = {d['cr']:#010x}, want {want & mask:#010x} under {mask:#010x}")
        if c["exp_xer_ca"] is not None and (d["xer"] >> 29) & 1 != c["exp_xer_ca"]:
            fails.append(f"{c['name']}: XER[CA] = {(d['xer'] >> 29) & 1}, want {c['exp_xer_ca']}")
    return fails


def run(sdk):
    sys.path[:0] = [str(sdk / "tools"), str(ROOT / "tools")]
    import ppu_disasm
    import ppu_lifter
    from lift_ppu import lower_override

    sdk_translate = ppu_lifter.PPULifter._translate_op

    def translate(self, insn, func):  # the hook tools/lift_ppu.py installs
        text = lower_override(insn.mnemonic, ppu_lifter._parse_operands(insn.operands))
        return sdk_translate(self, insn, func) if text is None else text

    ppu_lifter.PPULifter._translate_op = translate
    lifter = ppu_lifter.PPULifter()
    dummy = ppu_lifter.LiftedFunction(name="t", start_addr=0, end_addr=0x10000)
    cases = make_cases()
    main, skipped = emit(cases, lifter, dummy, ppu_disasm)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "ppu_recomp.h").write_text(ppu_lifter.HEADER_PREAMBLE + ppu_lifter.FENCE_PREAMBLE)
        src = "\n".join(lifter._preamble_lines()) + "\n#include <fenv.h>\n" + DRIVER + main
        (tmp / "t.cpp").write_text(src)
        build = subprocess.run(["clang++", "-std=c++17", "-O1", "-w", "-ffp-contract=off", "-I", str(tmp),
                                "-I", str(ROOT / "apple"), "-I", str(sdk / "runtime/ppu"),
                                tmp / "t.cpp", "-o", tmp / "t"], capture_output=True, text=True)
        if build.returncode:
            raise RuntimeError(build.stderr[-4000:])
        out = subprocess.run([tmp / "t"], capture_output=True, text=True, timeout=60)
    return cases, compare(cases, out.stdout, skipped)


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR") and shutil.which("clang++"), "set PS3RECOMP_DIR")
class ScalarLiftTests(unittest.TestCase):
    def test_scalar_ops_match_powerisa(self):
        cases, fails = run(Path(os.environ["PS3RECOMP_DIR"]))
        self.assertFalse(fails, f"{len(fails)} of {len(cases)} cases differ:\n" + "\n".join(fails))


if __name__ == "__main__":
    cases, fails = run(Path(os.environ["PS3RECOMP_DIR"]))
    print("\n".join(fails))
    print(f"{len(cases) - len(fails)}/{len(cases)} ok")
