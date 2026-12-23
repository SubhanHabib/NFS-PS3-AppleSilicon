"""Small per-title rewrites of lifted PPU code, applied by spin_hints.py on the build copies.

Each fix replaces one exact piece of lifted text. The function names carry the title's prefix
and guest address, so a fix only ever matches the title it was written for.

Shift (BLES00682), shift_func_0034BE88: the driver set-up reads "Disable_Multi-thread_Animations"
from Vehicles/_Data/VehicleGlobals.xml (0 on the disc) and, when it is off, runs the driver's
animation on its own PPU thread ("DriverAnimations"). On the host that thread's pose is wrong, so
the cockpit camera, which follows the driver's head bone, sits at road level with the driver's
arm floating in front of it. Treating the switch as set runs the driver animation in line and the
cockpit view is right. NFS_DRIVER_ANIM_THREAD=1 at run time keeps the game's own value (for
finding the real fault in the threaded path).

Most Wanted 2012 (BLES01660), mostwanted_func_000700D0: the skinning job set-up reads three bone
blocks (0x60 bytes each, at r5 + 0x4A0) and uses each one whose enable byte (+0x54) is set. Some
blocks are enabled while their 4x4 matrix holds NaN or huge values, and the stretched polygons
cover the screen with dark streaks. Blocks whose matrix has a NaN or a value beyond 1e5 are turned
off. NFS_BONE_CLAMP=0 at run time keeps the game's data.
"""

FIXES = [
    (b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n',
     b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n'
     b'        if (!getenv("NFS_DRIVER_ANIM_THREAD")) ctx->gpr[3] = 1; /* tools/title_fixes.py */\n'),
    (b'void mostwanted_func_000700D0(ppu_context* ctx) {\n',
     b'void mostwanted_func_000700D0(ppu_context* ctx) {\n'
     b'        { static int on = -1; /* tools/title_fixes.py: NFS_BONE_CLAMP */\n'
     b'          if (on < 0) { const char* e = getenv("NFS_BONE_CLAMP"); on = !e || *e != \'0\'; }\n'
     b'          for (uint32_t b = 0, q = (uint32_t)ctx->gpr[5] + 0x4A0; on && b < 3; b++, q += 0x60) {\n'
     b'              if (!vm_read8(q + 0x54)) continue;\n'
     b'              int junk = 0;\n'
     b'              for (uint32_t i = 0; i < 0x40; i += 4) {\n'
     b'                  uint32_t u = vm_read32(q + i); float f; __builtin_memcpy(&f, &u, 4);\n'
     b'                  if (f != f || f > 1e5f || f < -1e5f) junk = 1;\n'
     b'              }\n'
     b'              if (junk) vm_write8(q + 0x54, 0);\n'
     b'          } }\n'),
    # Rivals (BLES01894) trace, only with NFS_RIVALS_TRACE=1: participant vehicle set (00781BEC),
    # replication unpack (00781FB0), stream-control focus (007B847C) and the streaming focus callback
    # (007B7B64: camera manager views). For the event start car hand-over (streaming follows the old car).
    (b'void rivals_func_00781BEC(ppu_context* ctx) {\n',
     b'void rivals_func_00781BEC(ppu_context* ctx) {\n        nfs_rv_log_setveh(ctx); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00781FB0(ppu_context* ctx) {\n',
     b'void rivals_func_00781FB0(ppu_context* ctx) {\n        nfs_rv_log_call(ctx, "unpack"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_007B847C(ppu_context* ctx) {\n',
     b'void rivals_func_007B847C(ppu_context* ctx) {\n        nfs_rv_log_call(ctx, "streamfocus"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_007B7B64(ppu_context* ctx) {\n',
     b'void rivals_func_007B7B64(ppu_context* ctx) {\n        nfs_rv_log_focus(ctx); /* tools/title_fixes.py */\n',
     'rv'),
    # Rivals race start (car stuck at 0 mph), same switch: the shared named state machine's change request
    # (00927FBC: r3 machine, r4 new state) and state entry (00928104), so the log shows which launcher state
    # a race stops in (ServerRaceGameModeImmediateLauncherEntity: WaitingForParticipants, WaitingForAiSpawnState,
    # WaitingForAiAliveState, Countdown, LateJoin). 009915F8 is that launcher's WaitingForAiAliveState update.
    (b'void rivals_func_00927FBC(ppu_context* ctx) {\n',
     b'void rivals_func_00927FBC(ppu_context* ctx) {\n        nfs_rv_log_state(ctx, "req"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00928104(ppu_context* ctx) {\n',
     b'void rivals_func_00928104(ppu_context* ctx) {\n        nfs_rv_log_state(ctx, "enter"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009915F8(ppu_context* ctx) {\n',
     b'void rivals_func_009915F8(ppu_context* ctx) {\n        nfs_rv_log_aialive(ctx); /* tools/title_fixes.py */\n',
     'rv'),
    # Rivals 0 mph, same switch: 009B95B0/009B96C8 read the car's ServerRaceVehicleLockdownComponent (typeinfo
    # 0x19FC600, found through the entity's component table) and set r27 = locked (component byte +0xC0 != 0)
    # at 0x009B9868. Log the component and its flag bytes when they change, so a run shows if the lock is
    # ever released after the countdown.
    (b'loc_009B9870:\n',
     b'loc_009B9870:\n        nfs_rv_log_lock(ctx); /* tools/title_fixes.py */\n',
     'rv'),
    # The lock check above never ran in a race (23 Dec iPad), so watch both lockdown components instead:
    # remember each ServerRaceVehicleLockdownComponent from its ctor (009CD444, r3) and the car's
    # ClientRaceVehicleLockdownComponent where 007235D8 caches it (loc_007237A4, r11), then the per-frame
    # focus hook dumps bytes 0x80..0xFF of each whenever they change.
    (b'void rivals_func_009CD444(ppu_context* ctx) {\n',
     b'void rivals_func_009CD444(ppu_context* ctx) {\n        nfs_rv_lk_add(nfs_rv_lk_srv, (uint32_t)ctx->gpr[3]); /* tools/title_fixes.py */\n',
     'rv'),
    (b'loc_007237A4:\n',
     b'loc_007237A4:\n        nfs_rv_lk_add(nfs_rv_lk_cli, (uint32_t)ctx->gpr[11]); /* tools/title_fixes.py */\n',
     'rv'),
    # Rivals event-start car hand-over, same switch. 0x150D5C8 and 0x14BBF40 are the vtables of the
    # creator classes of ServerRaceVehicleSpawnEntity and ClientRaceVehicleSpawnEntity (slot 1 builds the
    # entity, slots 6/7 are the creator's destructors). The entities themselves use vtables 0x150D460
    # (server, 0x148 bytes) and 0x14BBE50 (client, 0xF0 bytes); these hooks log the creators, constructor,
    # destructors and every method the entities override, so a run shows whether the car hand-over runs.
    (b'void rivals_func_010EB9C8(ppu_context* ctx) {\n',
     b'void rivals_func_010EB9C8(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 0, "srv-create"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D39A8(ppu_context* ctx) {\n',
     b'void rivals_func_009D39A8(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 1, "srv-ctor"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3970(ppu_context* ctx) {\n',
     b'void rivals_func_009D3970(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 2, "srv-dtor"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3DE0(ppu_context* ctx) {\n',
     b'void rivals_func_009D3DE0(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 3, "srv-v4"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3D04(ppu_context* ctx) {\n',
     b'void rivals_func_009D3D04(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 4, "srv-v5"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3B60(ppu_context* ctx) {\n',
     b'void rivals_func_009D3B60(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 5, "srv-v27"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3CD8(ppu_context* ctx) {\n',
     b'void rivals_func_009D3CD8(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 6, "srv-v29"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D41D8(ppu_context* ctx) {\n',
     b'void rivals_func_009D41D8(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 7, "srv-v37"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_009D3F00(ppu_context* ctx) {\n',
     b'void rivals_func_009D3F00(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 8, "srv-v55"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00FCC7A0(ppu_context* ctx) {\n',
     b'void rivals_func_00FCC7A0(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 9, "cli-create"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_0069F8D8(ppu_context* ctx) {\n',
     b'void rivals_func_0069F8D8(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 10, "cli-dtor"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAA508(ppu_context* ctx) {\n',
     b'void rivals_func_00EAA508(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 11, "cli-v8"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAD1E0(ppu_context* ctx) {\n',
     b'void rivals_func_00EAD1E0(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 12, "cli-v9"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAD144(ppu_context* ctx) {\n',
     b'void rivals_func_00EAD144(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 13, "cli-v26"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAD57C(ppu_context* ctx) {\n',
     b'void rivals_func_00EAD57C(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 14, "cli-v38"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00FCC738(ppu_context* ctx) {\n',
     b'void rivals_func_00FCC738(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 15, "cli-v39"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAB3CC(ppu_context* ctx) {\n',
     b'void rivals_func_00EAB3CC(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 16, "cli-v45"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00EAD4A0(ppu_context* ctx) {\n',
     b'void rivals_func_00EAD4A0(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 17, "cli-v52"); /* tools/title_fixes.py */\n',
     'rv'),
    (b'void rivals_func_00FCC714(ppu_context* ctx) {\n',
     b'void rivals_func_00FCC714(ppu_context* ctx) {\n        nfs_rv_log_fn(ctx, 18, "cli-v53"); /* tools/title_fixes.py */\n',
     'rv'),
]

DECL = b'#include <stdlib.h>\n'

DECLS = {
    'rv': b'''#include <stdio.h>
#include <string.h>
static int nfs_rv_on(void) { static int on = -1; if (on < 0) { const char* e = getenv("NFS_RIVALS_TRACE"); on = e && *e && *e != '0'; } return on; }
static float nfs_rv_f(uint32_t a) { uint32_t u = vm_read32(a); float f; memcpy(&f, &u, 4); return f; }
__attribute__((weak)) uint32_t nfs_rv_lk_srv[4], nfs_rv_lk_cli[4];
static void nfs_rv_lk_add(uint32_t* a, uint32_t c) {
    if (!nfs_rv_on() || !c) return;
    for (int i = 0; i < 4; i++) { if (a[i] == c) return; if (!a[i]) { a[i] = c; return; } }
    a[3] = c;
}
static void nfs_rv_log_lkdump(void) {
    static uint32_t last[8]; static unsigned n; ++n;
    for (int s = 0; s < 2; s++) for (int i = 0; i < 4; i++) {
        uint32_t c = (s ? nfs_rv_lk_cli : nfs_rv_lk_srv)[i], h = 0;
        if (!c) continue;
        for (uint32_t o = 0x80; o < 0x100; o += 4) h = h * 31u + vm_read32(c + o);
        if (h == last[s * 4 + i] && n % 1800 != 1) continue;
        last[s * 4 + i] = h;
        fprintf(stderr, "[rvtrace] lk %s%d #%u comp=%08x vt=%08x 80:", s ? "cli" : "srv", i, n, c, vm_read32(c));
        for (uint32_t o = 0x80; o < 0x100; o += 4) fprintf(stderr, "%s%08x", (o & 0xF) ? "" : " ", vm_read32(c + o));
        fprintf(stderr, "\\n");
    }
}
static void nfs_rv_log_setveh(ppu_context* ctx) {
    if (!nfs_rv_on()) return;
    uint32_t p = (uint32_t)ctx->gpr[3], o = vm_read32(p + 0x108);
    fprintf(stderr, "[rvtrace] setveh p=%08x h=%08x old=%08x owner=%08x/%08x lr=%08x\\n", p, (uint32_t)ctx->gpr[4],
            vm_read32(p + 0x10C), o, o ? vm_read32(o) : 0, (uint32_t)ctx->lr);
}
static void nfs_rv_log_call(ppu_context* ctx, const char* what) {
    if (!nfs_rv_on()) return;
    static unsigned n[2]; unsigned* k = &n[what[0] == 'u'];
    if (++*k > 40 && *k % 600) return;
    fprintf(stderr, "[rvtrace] %s #%u r3=%08x r4=%08x r5=%08x lr=%08x\\n", what, *k, (uint32_t)ctx->gpr[3],
            (uint32_t)ctx->gpr[4], (uint32_t)ctx->gpr[5], (uint32_t)ctx->lr);
}
static void nfs_rv_log_focus(ppu_context* ctx) {
    if (!nfs_rv_on()) return;
    nfs_rv_log_lkdump();
    static unsigned n; static uint32_t last;
    uint32_t cb = (uint32_t)ctx->gpr[3], g = vm_read32(0x019765D0);
    if (!g) return;
    uint32_t arr = vm_read32(g + 4), cnt = vm_read32(g + 8);
    uint32_t v0 = cnt ? vm_read32(arr) : 0, cam = v0 ? vm_read32(v0 + 0x108) : 0;
    if (cam == last && (++n % 300)) return;
    last = cam;
    fprintf(stderr, "[rvtrace] focus #%u cb=%08x ovr=%u/%u views=%u", n, cb, vm_read8(cb + 0x95), vm_read8(cb + 0x96), cnt);
    for (uint32_t i = 0; i < cnt && i < 4; i++) {
        uint32_t v = vm_read32(arr + 4 * i), c = v ? vm_read32(v + 0x108) : 0;
        if (!v) continue;
        fprintf(stderr, " | v%u %08x cam %08x vt %08x t %.1f %.1f %.1f st %08x %08x %08x", i, v, c, c ? vm_read32(c) : 0,
                c ? nfs_rv_f(c + 0x40) : 0.f, c ? nfs_rv_f(c + 0x44) : 0.f, c ? nfs_rv_f(c + 0x48) : 0.f,
                vm_read32(v + 0xFC), vm_read32(v + 0x100), vm_read32(v + 0x104));
    }
    fprintf(stderr, "\\n");
}
static const char* nfs_rv_name(uint32_t st, char* buf) {
    uint32_t a = st ? vm_read32(st + 0x54) : 0, i = 0;
    if (a < 0x10000 || a >= 0x018AA000) { snprintf(buf, 12, "%08x", a); return buf; }
    for (; i < 47; i++) { char c = (char)vm_read8(a + i); if (c < 32 || c > 126) break; buf[i] = c; }
    buf[i] = 0; return buf;
}
static void nfs_rv_log_state(ppu_context* ctx, const char* what) {
    if (!nfs_rv_on()) return;
    static unsigned n;
    if (++n > 600 && n % 200) return;
    char a[48], b[48]; uint32_t sm = (uint32_t)ctx->gpr[3], st = (uint32_t)ctx->gpr[4];
    fprintf(stderr, "[rvtrace] state %s #%u sm=%08x %s -> %s (%08x) lr=%08x\\n", what, n, sm,
            nfs_rv_name(vm_read32(sm), a), nfs_rv_name(st, b), st, (uint32_t)ctx->lr);
}
static void nfs_rv_log_aialive(ppu_context* ctx) {
    if (!nfs_rv_on()) return;
    static unsigned n;
    if (++n % 120 != 1) return;
    uint32_t t = (uint32_t)ctx->gpr[3];
    uint64_t u0 = ((uint64_t)vm_read32(t + 0x1F0) << 32) | vm_read32(t + 0x1F4);
    uint64_t u1 = ((uint64_t)vm_read32(t + 0x1F8) << 32) | vm_read32(t + 0x1FC);
    double d0, d1; memcpy(&d0, &u0, 8); memcpy(&d1, &u1, 8);
    fprintf(stderr, "[rvtrace] aialive #%u this=%08x start=%.2f timeout=%.2f force=%u list=%08x/%08x\\n", n, t, d0, d1,
            vm_read8(t + 0x205), vm_read32(t + 0x17C), vm_read32(t + 0x180));
}
static void nfs_rv_log_fn(ppu_context* ctx, int i, const char* what) {
    if (!nfs_rv_on()) return;
    static unsigned n[32];
    if (++n[i] > 20 && n[i] % 300) return;
    fprintf(stderr, "[rvtrace] fn %s #%u r3=%08x r4=%08x r5=%08x lr=%08x\\n", what, n[i], (uint32_t)ctx->gpr[3],
            (uint32_t)ctx->gpr[4], (uint32_t)ctx->gpr[5], (uint32_t)ctx->lr);
}
static void nfs_rv_log_lock(ppu_context* ctx) {
    if (!nfs_rv_on()) return;
    static unsigned n; static uint32_t last_c, last_k = 0xFFFFFFFFu;
    uint32_t c = (uint32_t)ctx->gpr[10], k = (uint32_t)ctx->gpr[27];
    uint32_t f = c ? (vm_read8(c + 0xC0) << 24 | vm_read8(c + 0xC2) << 16 | vm_read8(c + 0xC8) << 8 | vm_read8(c + 0xD0)) : 0;
    if (++n % 600 != 1 && c == last_c && (k ^ f) == last_k) return;
    last_c = c; last_k = k ^ f;
    fprintf(stderr, "[rvtrace] lock #%u comp=%08x locked=%u flags C0/C2/C8/D0=%08x CA=%u D2=%u B8=%08x\\n", n, c, k, f,
            c ? vm_read8(c + 0xCA) : 0, c ? vm_read8(c + 0xD2) : 0, c ? vm_read32(c + 0xB8) : 0);
}
''',
}


def apply(data):
    """Return (new data, number of fixes applied, extra declarations for them)."""
    count, extra = 0, b''
    for fix in FIXES:
        old, new = fix[0], fix[1]
        if data.count(old) == 1:
            data = data.replace(old, new)
            count += 1
            if len(fix) > 2 and DECLS[fix[2]] not in extra:
                extra += DECLS[fix[2]]
    return data, count, extra
