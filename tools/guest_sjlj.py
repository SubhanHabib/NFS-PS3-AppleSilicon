"""Make the guest's setjmp/longjmp work in lifted PPU code (apple/GuestSjlj.cpp).

Lifted functions are host functions, so the guest longjmp restores the guest registers and then
returns to its own host caller instead of resuming at the setjmp. Lua's error path (luaD_throw)
then keeps running the failed call with the restored stack pointer and corrupts memory.

Each direct call to the guest setjmp becomes NFS_GUEST_SETJMP, which also takes a host _setjmp in
the frame of the lifted caller. The guest longjmp gets a wrapper which, after the guest body has
restored the registers, jumps back to that host frame. Used by spin_hints.py on the build copies.
"""
import re

# The PS3 libc pair: align the buffer to 16 bytes, then save or load r1 first.
DEFINITION = re.compile(
    rb'^void (\w+)\(ppu_context\* ctx\) \{\n'
    rb'[ \t]*ctx->gpr\[3\] = ctx->gpr\[3\] \+ \(int64_t\)\(0xF\);\n'
    rb'[ \t]*ctx->gpr\[3\] = ppc_rldicr\(ctx->gpr\[3\], 0, 59\);\n'
    rb'[ \t]*(vm_write64\(ctx->gpr\[3\] \+ 0x0, ctx->gpr\[1\]\)|ctx->gpr\[1\] = vm_read64\(ctx->gpr\[3\] \+ 0x0\));\n', re.M)
MARK = b'ctx->gpr[3] = ppc_rldicr(ctx->gpr[3], 0, 59);'
SAVE = b'vm_write64'


# Linker glue: save the TOC, switch to the callee's, then branch. Calls through it reach the setjmp too.
GLUE = re.compile(
    rb'^void (\w+)\(ppu_context\* ctx\) \{\n'
    rb'(?:[ \t]*(?:vm_write64\(ctx->gpr\[1\] \+ 0x28, ctx->gpr\[2\]\)|ctx->gpr\[2\] = ctx->gpr\[2\] \+ [^;\n]*);\n){0,4}'
    rb'[ \t]*\{ g_trampoline_fn = \(void\(\*\)\(void\*\)\)(\w+); return; \}\n', re.M)


def find(data):
    """Return (setjmp names, longjmp names, {glue function: branch target}) defined in one lifted file."""
    setjmps, longjmps, glue = set(), set(), {}
    if b'g_trampoline_fn = (void(*)(void*))' in data:
        glue = {m.group(1): m.group(2) for m in GLUE.finditer(data)}
    if MARK not in data:
        return setjmps, longjmps, glue
    for m in DEFINITION.finditer(data):
        end = data.find(b'\n}\n', m.end())
        body = data[m.end():end]
        if m.group(2).startswith(SAVE):
            # It must save the link register and return 0.
            if b'ctx->gpr[0] = ctx->lr;' in body and body.rstrip().endswith(b'ctx->gpr[3] = (int64_t)(int32_t)(0);\n        return;'):
                setjmps.add(m.group(1))
        elif b'ctx->lr = ctx->gpr[0];' in body:
            longjmps.add(m.group(1))
    return setjmps, longjmps, glue


def setjmp_callees(setjmps, glue):
    """The setjmp and every glue function which only branches to it."""
    names = set(setjmps)
    while True:
        more = {stub for stub, target in glue.items() if target in names} - names
        if not more:
            return names
        names |= more


def _alternatives(names):
    return b'|'.join(re.escape(n) for n in sorted(names))


def rewrite(data, setjmps, longjmps):
    """Return (new data, number of setjmp call sites, number of longjmps wrapped).

    setjmps are the call targets which reach the guest setjmp (setjmp_callees). A call through glue
    still sets up the host frame here; the setjmp body then runs from DRAIN_TRAMPOLINE."""
    sites = wrapped = 0
    if setjmps:
        call = re.compile(rb'(ctx->lr = 0x[0-9A-Fa-f]+; )(' + _alternatives(setjmps) + rb')\(ctx\);')
        data, sites = call.subn(rb'\1NFS_GUEST_SETJMP(ctx, \2);', data)
    for name in sorted(longjmps):
        head = b'void ' + name + b'(ppu_context* ctx) {\n'
        start = data.find(head)
        if start < 0 or (start and data[start - 1:start] != b'\n'):
            continue
        end = data.find(b'\n}\n', start) + 3
        body = data[start:end].replace(head, b'static void ' + name + b'__guest(ppu_context* ctx) {\n', 1)
        # Never inlined: its frame must be below the setjmp caller's, which it compares against.
        wrapper = (b'__attribute__((noinline)) void ' + name + b'(ppu_context* ctx) {\n'
                   b'    /* Guest longjmp (tools/guest_sjlj.py): the guest body restores the registers, then the\n'
                   b'     * host frame of the matching setjmp resumes. Returns only when none is live. */\n'
                   b'    const uint32_t buf = (uint32_t)ctx->gpr[3];\n'
                   b'    ' + name + b'__guest(ctx);\n'
                   b'    nfs_guest_longjmp(buf, (uint32_t)ctx->gpr[1], __builtin_frame_address(0));\n'
                   b'}\n')
        data = data[:start] + body + wrapper + data[end:]
        wrapped += 1
    return data, sites, wrapped
