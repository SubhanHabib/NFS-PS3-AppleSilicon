"""Scalar PPU instructions the SDK lifter lowers wrongly or not at all.

lower(mnemonic, operands) returns C for one instruction, or None to keep the
SDK lifter's lowering. tools/lift_ppu.py tries it before vmx_lanes.lower.
tests/test_ppu_scalar.py checks every case here against PowerISA results.

- lfs/stfs and their indexed and update forms move bits the way the PPU does
  (Book I 4.6.2, 4.6.3). The SDK converts through a host float, which quiets
  signalling NaNs and rounds instead of truncating, so a 32-bit value that
  passes through a float register can come back with bit 22 set.
- D-form FP loads and stores and lmw/stmw read r0 when rA is 0; rA = 0 means
  the literal 0 there.
- Byte-reversed stores went straight to host memory, past the null-page and
  SPU reservation checks every other store makes; stdbrx was not decoded.
- lwaux, lswi/stswi/lswx/stswx, mcrxr, popcntb and td were not lifted.
- rlwinm, rlwnm and rlwimi with a wrapping mask (MB > ME) set the upper word
  to the rotated word; the SDK leaves it zero (or keeps rA's), which also
  turns a negative rlwinm. result into a positive one in CR0.

The helpers nfs_ppu::single_bits and nfs_ppu::stfs_word are in
apple/PpuMemory.h, which every lifted PPU source includes.
"""
import re

_DISP = re.compile(r"(-?0x[0-9A-Fa-f]+|-?\d+)\(r(\d+)\)$")


def _reg(token):
    return int(token[1:])


def _disp(token):
    match = _DISP.match(token)
    return (match.group(1), int(match.group(2))) if match else (None, None)


def _dea(disp, base):
    # Same text as the SDK's D-form address, so its stack-slot scans still match.
    return f"0 + {disp}" if base == 0 else f"ctx->gpr[{base}] + {disp}"


def _xea(ra, rb):
    return f"ctx->gpr[{rb}]" if ra == 0 else f"(ctx->gpr[{ra}] + ctx->gpr[{rb}])"


def _single(mn, ops):
    reg = _reg(ops[0])
    if mn.startswith("lfs"):
        def body(ea):
            return f"uint64_t b = nfs_ppu::single_bits(vm_read32({ea})); memcpy(&ctx->fpr[{reg}], &b, 8);"
    else:
        def body(ea):
            # vm_write32(<ea>, ...) keeps the SDK's text, so its stack-slot scans still match.
            return f"uint64_t b; memcpy(&b, &ctx->fpr[{reg}], 8); vm_write32({ea}, nfs_ppu::stfs_word(b));"
    if mn in ("lfs", "stfs"):
        disp, base = _disp(ops[1])
        return None if disp is None else f"{{ {body(_dea(disp, base))} }}"
    if mn in ("lfsu", "stfsu"):
        disp, base = _disp(ops[1])
        if disp is None:
            return None
        return f"{{ uint64_t ea = ctx->gpr[{base}] + {disp}; {body('ea')} ctx->gpr[{base}] = ea; }}"
    ra, rb = _reg(ops[1]), _reg(ops[2])
    if mn.endswith("ux"):
        return f"{{ uint64_t ea = ctx->gpr[{ra}] + ctx->gpr[{rb}]; {body('ea')} ctx->gpr[{ra}] = ea; }}"
    return f"{{ {body(_xea(ra, rb))} }}"


# CR0 from the 64-bit result, same text as the SDK's record forms.
_CR0 = ("{{ int64_t _r = (int64_t)ctx->gpr[{ra}]; uint32_t _c = (_r < 0) ? 8u : (_r > 0) ? 4u : 2u; "
        "_c |= (uint32_t)((ctx->xer >> 31) & 1u); ctx->cr = (ctx->cr & 0x0FFFFFFFu) | (_c << 28); }}")


def _rotate_wrap(mn, ops):
    """rlwinm/rlwnm/rlwimi when MB > ME: the 64-bit mask covers the upper word."""
    ra, rs = _reg(ops[0]), _reg(ops[1])
    mb, me = int(ops[3], 0), int(ops[4], 0)
    if mb <= me:
        return None
    mask = ((0xFFFFFFFF >> mb) | (0xFFFFFFFF << (31 - me))) & 0xFFFFFFFF
    shift = f"(int)(ctx->gpr[{_reg(ops[2])}] & 31)" if mn.startswith("rlwnm") else str(int(ops[2], 0) & 31)
    rot = f"uint32_t x = (uint32_t)ctx->gpr[{rs}]; int sh = {shift}; uint32_t r = sh ? (x << sh) | (x >> (32 - sh)) : x;"
    if mn.startswith("rlwimi"):
        low = f"(r & 0x{mask:08X}u) | ((uint32_t)ctx->gpr[{ra}] & 0x{~mask & 0xFFFFFFFF:08X}u)"
    else:
        low = f"r & 0x{mask:08X}u"
    text = f"{{ {rot} ctx->gpr[{ra}] = ((uint64_t)r << 32) | ({low}); }}"
    return text + (" " + _CR0.format(ra=ra) if mn.endswith(".") else "")


def _string_load(rt, ea, count):
    """lswi with a constant byte count: bytes fill the low words of rt, rt+1, ..."""
    lines, reg = [f"uint64_t ea = {ea};"], rt
    for start in range(0, count, 4):
        parts = [f"((uint64_t)vm_read8(ea + {start + k}) << {24 - 8 * k})"
                 for k in range(min(4, count - start))]
        lines.append(f"ctx->gpr[{reg}] = {' | '.join(parts)};")
        reg = (reg + 1) & 31
    return "{ " + " ".join(lines) + " }"


def _string_store(rs, ea, count):
    lines, reg = [f"uint64_t ea = {ea};"], rs
    for start in range(0, count, 4):
        for k in range(min(4, count - start)):
            lines.append(f"vm_write8(ea + {start + k}, (uint8_t)(ctx->gpr[{reg}] >> {24 - 8 * k}));")
        reg = (reg + 1) & 31
    return "{ " + " ".join(lines) + " }"


def lower(mn, ops):
    """Return C for one instruction, or None to keep the SDK lifter's lowering."""
    if mn in ("lfs", "lfsu", "lfsx", "lfsux", "stfs", "stfsu", "stfsx", "stfsux"):
        return _single(mn, ops)

    if mn in ("rlwinm", "rlwinm.", "rlwnm", "rlwnm.", "rlwimi", "rlwimi."):
        return _rotate_wrap(mn, ops)

    if mn in ("lfd", "stfd", "lmw", "stmw"):
        disp, base = _disp(ops[1])
        if base != 0:
            return None  # the SDK lowering is right when rA is a register
        reg = _reg(ops[0])
        if mn == "lfd":
            return f"{{ uint64_t tmp = vm_read64(0 + {disp}); memcpy(&ctx->fpr[{reg}], &tmp, 8); }}"
        if mn == "stfd":
            return f"{{ uint64_t tmp; memcpy(&tmp, &ctx->fpr[{reg}], 8); vm_write64(0 + {disp}, tmp); }}"
        words = range(reg, 32)
        if mn == "lmw":
            return "{ " + " ".join(f"ctx->gpr[{r}] = vm_read32(0 + {disp} + {4 * (r - reg)});" for r in words) + " }"
        return "{ " + " ".join(f"vm_write32(0 + {disp} + {4 * (r - reg)}, (uint32_t)ctx->gpr[{r}]);" for r in words) + " }"

    # Byte-reversed stores: the reversed value goes through the normal store path.
    stores = {"sthbrx": ("16", "uint16_t"), "stwbrx": ("32", "uint32_t"), "op31_x660": ("64", "uint64_t")}
    if mn in stores:  # op31_x660 is stdbrx
        bits, kind = stores[mn]
        rs, ra, rb = (_reg(op) for op in ops)
        return f"vm_write{bits}({_xea(ra, rb)}, __builtin_bswap{bits}(({kind})ctx->gpr[{rs}]));"

    if mn == "lwaux":
        rt, ra, rb = (_reg(op) for op in ops)
        return (f"{{ uint64_t ea = ctx->gpr[{ra}] + ctx->gpr[{rb}]; "
                f"ctx->gpr[{rt}] = (int64_t)(int32_t)vm_read32(ea); ctx->gpr[{ra}] = ea; }}")

    if mn in ("lswi", "stswi"):
        reg, ra, count = _reg(ops[0]), _reg(ops[1]), int(ops[2], 0) or 32
        ea = "0" if ra == 0 else f"ctx->gpr[{ra}]"
        return (_string_load if mn == "lswi" else _string_store)(reg, ea, count)

    if mn in ("op31_x533", "op31_x661"):  # lswx, stswx: byte count in XER[57:63]
        reg, ra, rb = (_reg(op) for op in ops)
        if mn == "op31_x533":
            step = "if (!(k & 3)) { r = (r + 1) & 31; ctx->gpr[r] = 0; } " \
                   "ctx->gpr[r] |= (uint64_t)vm_read8(ea + k) << (24 - 8 * (k & 3));"
        else:
            step = "if (k && !(k & 3)) r = (r + 1) & 31; " \
                   "vm_write8(ea + k, (uint8_t)(ctx->gpr[r] >> (24 - 8 * (k & 3))));"
        start = f"{reg - 1} & 31" if mn == "op31_x533" else str(reg)
        return (f"{{ uint64_t ea = {_xea(ra, rb)}; uint32_t n = ctx->xer & 0x7Fu, r = {start}; "
                f"for (uint32_t k = 0; k < n; k++) {{ {step} }} }}")

    if mn == "op31_x512":  # mcrxr: CR[BF] = XER[SO,OV,CA,0]; those bits clear
        shift = 28 - 4 * (_reg(ops[0]) >> 2)
        return (f"{{ uint32_t f = (uint32_t)(ctx->xer >> 28) & 0xEu; "
                f"ctx->cr = (ctx->cr & ~(0xFu << {shift})) | (f << {shift}); ctx->xer &= ~0xF0000000u; }}")

    if mn == "op31_x122":  # popcntb rA, rS: the decoder lists rS first
        rs, ra = _reg(ops[0]), _reg(ops[1])
        return (f"{{ uint64_t x = ctx->gpr[{rs}]; x -= (x >> 1) & 0x5555555555555555ULL; "
                f"x = (x & 0x3333333333333333ULL) + ((x >> 2) & 0x3333333333333333ULL); "
                f"ctx->gpr[{ra}] = (x + (x >> 4)) & 0x0F0F0F0F0F0F0F0FULL; }}")

    if mn == "op31_x68":  # td: the SDK ignores tw, twi and tdi the same way
        return f"/* trap: td {', '.join(ops)} - ignored */;"
    return None
