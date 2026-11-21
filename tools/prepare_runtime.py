"""Prepare local changes against the pinned SDK in the platform build directory."""
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path


def replace_one(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError(f"SDK sources differ at {anchor!r}")
    return source.replace(anchor, replacement)


def prepare(sdk, out):
    out.mkdir(exist_ok=True)
    args_patch = Path(__file__).parent / "patches/ppu-process-args.patch"
    loader = subprocess.check_output(["patch", "-s", "-o", "-", sdk / "runtime/ppu/ppu_loader.cpp", args_patch], text=True)
    anchor = '#include "ppu_recomp.h"'
    loader = replace_one(loader, anchor, anchor + """
extern const func_entry *nfs_selected_table;
extern uint64_t nfs_selected_count;
#define function_table nfs_selected_table
#define function_table_count nfs_selected_count
""")
    loader_path = out / "ppu_loader.cpp"
    if not loader_path.exists() or loader_path.read_text() != loader:
        loader_path.write_text(loader)
    for name, relative, *patches in [
        ("cellAudio.c", "libs/audio/cellAudio.c", "audio-port-clock.patch"),
        ("cellSaveData.c", "libs/system/cellSaveData.c", "savedata-stat-end.patch"),
        ("nfs_spu_dma.h", "runtime/spu/spu_dma.h", "spu-dma-poll.patch"),
        ("cellGame.c", "libs/system/cellGame.c", "hdd-game-data.patch"),
        ("cellNetCtl.c", "libs/network/cellNetCtl.c", "netctl-log-level.patch"),
        ("main.cpp", "templates/project/main.cpp", "runner-fifo-wakeup.patch"),
        ("sys_memory.c", "runtime/syscalls/sys_memory.c", "memory-containers.patch"),
        ("lv2_register.c", "runtime/syscalls/lv2_register.c", "spu-group-members.patch"),
        ("rsx_draw_engine.h", "libs/video/rsx_draw_engine.h", "rsx-volume-interface.patch"),
        ("rsx_draw_engine.c", "libs/video/rsx_draw_engine.c", "rsx-volume-engine.patch", "rsx-scanout-timing.patch", "rsx-sampled-textures.patch"),
        ("rsx_fp_decompiler.c", "libs/video/rsx_fp_decompiler.c", "rsx-volume-shader.patch"),
        ("rsx_metal_backend.m", "libs/video/rsx_metal_backend.m", "rsx-volume-metal.patch", "metal-ordered-scanout.patch", "metal-surface-views.patch", "metal-stencil-view.patch", "metal-temporal.patch", "metal-shader-cache.patch"),
        ("rsx_dispatch.c", "libs/video/rsx_dispatch.c", "rsx-multisample-surface.patch"),
        ("cellGcmSys.c", "libs/video/cellGcmSys.c", "gcm-flip-ring.patch", "gcm-explicit-address.patch",
         "gcm-default-fragments.patch", "gcm-memory-transfer.patch", "gcm-ordered-scanout.patch", "gcm-live-offset-tables.patch", "gcm-deferred-scanout.patch"),
        ("ppu_sysprx.cpp", "runtime/ppu/ppu_sysprx.cpp", "gcm-reserve-callback.patch"),
        ("cellVdec.c", "libs/codec/cellVdec.c", "vdec-native-mpeg.patch"),
    ]:
        with tempfile.TemporaryDirectory(dir=out) as stage:
            source = Path(stage) / name
            shutil.copyfile(sdk / relative, source)
            for patch in patches:
                patch_path = Path(__file__).parent / "patches" / patch
                subprocess.run(["patch", "-s", source, patch_path], check=True)
            patched = source.read_bytes()
        dest = out / name
        if not dest.exists() or dest.read_bytes() != patched:
            dest.write_bytes(patched)
    # CellPadCapabilityInfo has 32 words. CellPadData's 64-word limit
    # describes another structure and would overwrite the caller's frame.
    for name, old, new in [
        ("cellPad.h", "u32 info[CELL_PAD_MAX_CODES];", "u32 info[32];"),
        ("cellPad.c", "i < CELL_PAD_MAX_CODES; i++)\n        vm_write32(info_ea",
         "i < sizeof(info->info) / sizeof(info->info[0]); i++)\n        vm_write32(info_ea"),
    ]:
        text = replace_one((sdk / "libs/input" / name).read_text(), old, new)
        dest = out / name
        if not dest.exists() or dest.read_text() != text:
            dest.write_text(text)
    for relative, signature, change in [
        ("runtime/ppu/ppu_fs.cpp", "static void host_path(char* out, size_t cap, const char* guest)",
         "if (nfs_writable_path(guest, out, cap)) return;"),
        ("runtime/syscalls/sys_fs.c", "void sys_fs_translate_path(const char* ps3_path, char* host_path, int host_path_size)",
         "if (nfs_writable_path(ps3_path, host_path, host_path_size)) return;"),
        ("libs/filesystem/cellFs.c", "static int translate_path(const char* ps3_path, char* host_buf, size_t buf_size)",
         "if (nfs_writable_path(ps3_path, host_buf, buf_size)) return 0;"),
        ("runtime/spu/spu_channels.c", "static int spu_smc_microstep(spu_context* ctx)", None),
    ]:
        src = sdk / relative
        text = src.read_text()
        if change:
            anchor = signature + "\n{"
            text = replace_one(text, anchor, '#include "WritableMounts.h"\n' + anchor + "\n    " + change)
        else:
            text = replace_one(text, '#include "spu_dma.h"', '#include "nfs_spu_dma.h"')
            # The guest observes elapsed decrementer ticks. Darwin's continuous
            # raw clock advances through sleep and avoids a wall-clock conversion
            # on each SPU channel poll. SDK checkpoint timestamps use POSIX time.
            text = replace_one(text, """    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
#if defined(__APPLE__)
    { extern volatile int64_t g_ss_clock_off_ns;   /* sys_timer.c: save states (dec_base_ns is saved) */
      return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec + (uint64_t)g_ss_clock_off_ns; }
#else""", """#if defined(__APPLE__)
    extern volatile int64_t g_ss_clock_off_ns;
    extern int g_ss_on;
    if (g_ss_on) return clock_gettime_nsec_np(CLOCK_MONOTONIC) + (uint64_t)g_ss_clock_off_ns;
    return clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);""")
            # stop+4 is a lifted entry. Let the indirect dispatcher resolve its
            # currently resident image, including images uploaded by another SPU job.
            start_recv = text.index("                uint32_t next = cont;")
            end_recv = text.index("                g_spu_trampoline_fn = spu_indirect_branch;", start_recv)
            text = text[:start_recv] + "                ctx->pc = cont;\n" + text[end_recv:]
            # The reference fork also has a small instruction executor for
            # self-modifying SPU overlays. Treat misses just like the full fallback.
            anchor = "    if (!fn && !ctx->policy_mode && ctx->pc >= SPU_JM2_KERNEL_BASE) {"
            text = replace_one(text, anchor, """
    if (!fn) {
        extern spu_fn spu_plug_lookup(spu_context *ctx, uint32_t pc);
        fn = spu_plug_lookup(ctx, ctx->pc);
    }
""" + anchor)
            start_fallback = text.index("        /* SPU_INTERP_UNLIFTED=1:")
            end_fallback = text.index("        spu_halt(ctx);",start_fallback)
            text = text[:start_fallback] + "        spu_interp_run(ctx, ctx->pc);\n" + text[end_fallback:]
            start = text.index(signature)
            end = text.index("\n}\n", start) + len("\n}")
            text = replace_one(text, text[start:end], signature + "\n{\n    spu_interp_run(ctx, ctx->pc);\n    return 1;\n}")
        dest = out / src.name
        if not dest.exists() or dest.read_text() != text:
            dest.write_text(text)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
