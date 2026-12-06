"""Big-endian lowering for VMX lane ops the SDK lifter gets wrong or skips.

ctx->vr[] holds each vector as its big-endian memory image: halfword lane i
is bytes [2i, 2i+1] and word lane j is bytes [4j .. 4j+3]. The SDK lifter
reads some multi-byte lanes through host int16_t*/int32_t* pointers, which
byte-reverses them (vmsumshm, vmulouh and the packs among them), and emits
others as TODO comments. lift_ppu.py asks this module first for every
instruction; None means keep the SDK lowering.
"""

_WIDTH = {"b": 1, "h": 2, "w": 4}


def _v(op):
    return int(op[1:])


def _lane(src, var, w, signed, index="i"):
    """C that loads lane `index` (width w) of byte array `src` into int64_t var."""
    load = f"uint32_t u_{var}=0; for(int k=0;k<{w};k++) u_{var}=(u_{var}<<8)|{src}[{index}*{w}+k]; "
    if signed:
        return load + f"int64_t {var}=(int64_t)(int{8 * w}_t)u_{var}; "
    return load + f"int64_t {var}=(int64_t)u_{var}; "


def _store(dst, var, w, index="i"):
    return f"for(int k=0;k<{w};k++) {dst}[{index}*{w}+k]=(uint8_t)((uint64_t){var}>>(8*({w}-1-k))); "


def _clamp(var, lo, hi):
    return f"if({var}<{lo}LL) {var}={lo}LL; if({var}>{hi}LL) {var}={hi}LL; "


def _range(w, signed):
    bits = 8 * w
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def _head(*names):
    return "{ " + "".join(f"const uint8_t* {n}=(const uint8_t*)&ctx->vr[{v}]; " for n, v in names) + "uint8_t o[16]; "


def _tail(vd):
    return f"memcpy(&ctx->vr[{vd}], o, 16); }}"


def _elementwise(vd, va, vb, w, signed, expr, sat=False):
    body = _head(("a", va), ("b", vb)) + f"for(int i=0;i<{16 // w};i++){{ "
    body += _lane("a", "x", w, signed) + _lane("b", "y", w, signed)
    body += f"int64_t r=({expr}); "
    if sat:
        body += _clamp("r", *_range(w, signed))
    return body + _store("o", "r", w) + "} " + _tail(vd)


def _pack(vd, va, vb, w, signed, out_signed, sat):
    """Narrow lanes of width w from vA then vB to width w/2."""
    n = 16 // w
    h = w // 2
    body = _head(("a", va), ("b", vb)) + f"for(int i=0;i<{2 * n};i++){{ const uint8_t* s=i<{n}?a:b; int j=i%{n}; "
    body += _lane("s", "x", w, signed, "j")
    if sat:
        body += _clamp("x", *_range(h, out_signed))
    return body + _store("o", "x", h) + "} " + _tail(vd)


def _mul_half(vd, va, vb, w, signed, odd):
    """vmule*/vmulo*: even or odd lanes of width w to products of width 2w."""
    body = _head(("a", va), ("b", vb)) + f"for(int i=0;i<{8 // w};i++){{ int l=2*i+{1 if odd else 0}; "
    body += _lane("a", "x", w, signed, "l") + _lane("b", "y", w, signed, "l")
    body += "int64_t r=x*y; "
    return body + _store("o", "r", 2 * w) + "} " + _tail(vd)


def _msum(vd, va, vb, vc, w, a_signed, b_signed, sat):
    """vmsum*: each word of vC plus the products of the lanes in that word."""
    per = 4 // w
    body = _head(("a", va), ("b", vb), ("c", vc)) + "for(int j=0;j<4;j++){ "
    body += _lane("c", "acc", 4, sat != "u", "j")
    body += f"for(int h=0;h<{per};h++){{ int l=j*{per}+h; "
    body += _lane("a", "x", w, a_signed, "l") + _lane("b", "y", w, b_signed, "l")
    body += "acc+=x*y; } "
    if sat == "s":
        body += _clamp("acc", -(1 << 31), (1 << 31) - 1)
    elif sat == "u":
        body += _clamp("acc", 0, (1 << 32) - 1)
    return body + _store("o", "acc", 4, "j") + "} " + _tail(vd)


def _halfword3(vd, va, vb, vc, expr, sat):
    body = _head(("a", va), ("b", vb), ("c", vc)) + "for(int i=0;i<8;i++){ "
    signed = sat
    body += _lane("a", "x", 2, signed) + _lane("b", "y", 2, signed) + _lane("c", "z", 2, signed)
    body += f"int64_t r=({expr}); "
    if sat:
        body += _clamp("r", -32768, 32767)
    return body + _store("o", "r", 2) + "} " + _tail(vd)


def _compare_equal(mn, vd, va, vb, w):
    n = 16 // w
    body = _head(("a", va), ("b", vb)) + f"int t=0; for(int i=0;i<{n};i++){{ int eq=1; "
    body += f"for(int k=0;k<{w};k++) eq&=(a[i*{w}+k]==b[i*{w}+k]); t+=eq; "
    body += f"for(int k=0;k<{w};k++) o[i*{w}+k]=eq?0xFFu:0u; }} memcpy(&ctx->vr[{vd}], o, 16); "
    if mn.endswith("."):
        body += f"uint32_t c6=(t=={n}?8u:0u)|(t==0?2u:0u); ctx->cr=(ctx->cr & ~(0xFu<<4))|(c6<<4); "
    return body + "}"


# lower_vectors.py turns the lifter's TODO placeholders for these into VectorOps.h calls.
LOWERED_LATER = {"vslb", "vsrb", "vsrab", "vrlb", "vslh", "vsrh", "vsrah", "vrlh", "vpkswss",
                 "stvlx", "stvlxl", "stvrx", "stvrxl", "vmsumuhm"}


def lower(mn, ops):
    """Return C for one instruction, or None to keep the SDK lifter's lowering."""
    base = mn.rstrip(".")
    if base in LOWERED_LATER:
        return None
    if base in ("vcmpequb", "vcmpequh"):
        return _compare_equal(mn, _v(ops[0]), _v(ops[1]), _v(ops[2]), _WIDTH[base[-1]])

    if base in ("vexptefp", "vlogefp"):
        vd, vb = _v(ops[0]), _v(ops[-1])
        fn = "exp2f" if base == "vexptefp" else "log2f"
        return (f"{{ float b[4],d[4]; ppu_vldf4(&ctx->vr[{vb}],b); "
                f"for(int i=0;i<4;i++) d[i]=__builtin_{fn}(b[i]); ppu_vstf4(&ctx->vr[{vd}],d); }}")

    if len(ops) == 3 and all(op.startswith("v") for op in ops):
        vd, va, vb = (_v(op) for op in ops)
        # Saturating add / subtract: vadd{u,s}{b,h,w}s, vsub{u,s}{b,h,w}s.
        if base[:4] in ("vadd", "vsub") and len(base) == 7 and base[-1] == "s" and base[4] in "us":
            w, signed = _WIDTH[base[5]], base[4] == "s"
            return _elementwise(vd, va, vb, w, signed, "x+y" if base[1:4] == "add" else "x-y", sat=True)
        # Average (rounds up): vavg{u,s}{b,h,w}.
        if base[:4] == "vavg" and len(base) == 6:
            return _elementwise(vd, va, vb, _WIDTH[base[5]], base[4] == "s", "(x+y+1)>>1")
        # Multiply even / odd lanes: vmul{e,o}{u,s}{b,h}.
        if base[:4] == "vmul" and len(base) == 7 and base[4] in "eo" and base[5] in "us":
            return _mul_half(vd, va, vb, _WIDTH[base[6]], base[5] == "s", base[4] == "o")
        # Packs: vpk{u,s}{h,w}{u,s}{s,m}.
        if base[:3] == "vpk" and len(base) == 7 and base[3] in "us" and base[5] in "us":
            w = _WIDTH[base[4]]
            return _pack(vd, va, vb, w, base[3] == "s", base[5] == "s", base[6] == "s")
        if base == "vsum2sws":
            body = _head(("a", va), ("b", vb)) + "memset(o,0,16); for(int j=0;j<2;j++){ "
            body += _lane("a", "x0", 4, True, "(2*j)") + _lane("a", "x1", 4, True, "(2*j+1)")
            body += _lane("b", "y", 4, True, "(2*j+1)") + "int64_t r=x0+x1+y; "
            body += _clamp("r", -(1 << 31), (1 << 31) - 1) + _store("o", "r", 4, "(2*j+1)") + "} "
            return body + _tail(vd)

    if len(ops) == 4 and all(op.startswith("v") for op in ops):
        vd, va, vb, vc = (_v(op) for op in ops)
        msum = {
            "vmsumubm": (1, False, False, None), "vmsummbm": (1, True, False, None),
            "vmsumuhs": (2, False, False, "u"),
            "vmsumshm": (2, True, True, None), "vmsumshs": (2, True, True, "s"),
        }
        if base in msum:
            w, a_signed, b_signed, sat = msum[base]
            return _msum(vd, va, vb, vc, w, a_signed, b_signed, sat)
        if base == "vmladduhm":
            return _halfword3(vd, va, vb, vc, "(x*y+z)&0xFFFF", sat=False)
        if base == "vmhaddshs":
            return _halfword3(vd, va, vb, vc, "((x*y)>>15)+z", sat=True)
        if base == "vmhraddshs":
            return _halfword3(vd, va, vb, vc, "((x*y+0x4000)>>15)+z", sat=True)
    return None
