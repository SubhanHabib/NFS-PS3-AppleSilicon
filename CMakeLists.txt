cmake_minimum_required(VERSION 3.25)
project(NFSLauncher VERSION 0.1.0 LANGUAGES C CXX OBJC OBJCXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_OBJCXX_STANDARD 20)
set(CMAKE_C_STANDARD 17)
if(NOT APPLE OR NOT EXISTS "${PRIVATE_BUILD}/port-import/disc_import.c")
    message(FATAL_ERROR "Supply -DPRIVATE_BUILD pointing to a private directory prepared with prepare_port.py.")
endif()
set(PS3RECOMP_DIR "${INFAMOUS_FORK}/ps3recomp")
set(template "${PS3RECOMP_DIR}/templates/project")
set(RECOMP_DIR "${PRIVATE_BUILD}/ppu" CACHE PATH "" FORCE)
set(SPU_DIR "${PRIVATE_BUILD}/title-spu" CACHE PATH "" FORCE)
set(PS3RECOMP_MAC_SDL3 ON CACHE BOOL "")
set(CMAKE_MACOSX_BUNDLE OFF)
# Build 89 test: profile-guided optimisation, as in inFAMOUS (PORT_PGO: +12% PPU and +5% SPU on the iPad there).
#   GEN: a training build. apple/PgoDump.c writes Documents/nfs-pgo-<pid>.profraw on the device every 30 s.
#   USE: optimise with NFS_PGO_PROFILE (llvm-profdata merge of those files). Titles left out of NFS_PGO_TITLES
#        build without it, so code that no training run reached is not treated as cold.
set(NFS_PGO "OFF" CACHE STRING "Profile-guided optimisation: OFF, GEN or USE")
set(NFS_PGO_PROFILE "" CACHE FILEPATH "Merged .profdata for NFS_PGO=USE")
set(NFS_PGO_TITLES "" CACHE STRING "Titles (title.txt names) whose lifted code uses the profile; empty means all")
if(NFS_PGO STREQUAL "GEN")
    add_compile_options(-fprofile-generate "SHELL:-mllvm -disable-vp=true")
    add_link_options(-fprofile-generate)
elseif(NFS_PGO STREQUAL "USE")
    if(NOT EXISTS "${NFS_PGO_PROFILE}")
        message(FATAL_ERROR "NFS_PGO=USE needs NFS_PGO_PROFILE=<file.profdata>")
    endif()
    add_compile_options("-fprofile-use=${NFS_PGO_PROFILE}" -Wno-profile-instr-unprofiled
        -Wno-profile-instr-out-of-date -Wno-profile-instr-missing -Wno-backend-plugin)
elseif(NOT NFS_PGO STREQUAL "OFF")
    message(FATAL_ERROR "NFS_PGO must be OFF, GEN or USE")
endif()
# Apple TV (tvOS) test builds: -DCMAKE_SYSTEM_NAME=tvOS. The ps3recomp runtime only knows iOS, so it is
# configured as iOS (SDL3, UIKit, no command-line tools); the SDK and compiler target stay tvOS.
# NFS_TVOS_SHELL: the app shell to build instead of apple/Mobile.mm (a tvOS-patched copy).
# NFS_LIFTED_OBJECTS: a folder of already-built lifted PPU/SPU objects (.o) to link instead of compiling
# the lifted sources (for example an iOS build's objects with the platform rewritten).
set(nfs_tvos OFF)
if(CMAKE_SYSTEM_NAME STREQUAL "tvOS")
    set(nfs_tvos ON)
    set(CMAKE_SYSTEM_NAME iOS)
endif()
set(NFS_TVOS_SHELL "" CACHE FILEPATH "tvOS only: app shell source used instead of apple/Mobile.mm")
set(NFS_LIFTED_OBJECTS "" CACHE PATH "Prebuilt lifted PPU/SPU objects to link instead of the lifted sources")
add_subdirectory("${template}" runner EXCLUDE_FROM_ALL)
if(nfs_tvos)
    set(CMAKE_SYSTEM_NAME tvOS)
endif()
find_package(Python3 REQUIRED COMPONENTS Interpreter)
set(port_runtime "${CMAKE_CURRENT_BINARY_DIR}/port-runtime")
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/prepare_runtime.py"
    "${PS3RECOMP_DIR}" "${port_runtime}" COMMAND_ERROR_IS_FATAL ANY)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS tools/prepare_runtime.py tools/patches/hdd-game-data.patch tools/patches/game-long-paths.patch tools/patches/mmapper-map-memory.patch tools/patches/memory-containers.patch tools/patches/spu-group-members.patch tools/patches/ppu-process-args.patch tools/patches/vdec-native-mpeg.patch tools/patches/gcm-flip-ring.patch tools/patches/gcm-explicit-address.patch tools/patches/gcm-default-fragments.patch tools/patches/gcm-memory-transfer.patch tools/patches/gcm-reserve-callback.patch tools/patches/rsx-multisample-surface.patch
    tools/patches/rsx-sampled-textures.patch tools/patches/metal-stencil-view.patch tools/patches/metal-temporal.patch tools/patches/metal-shader-cache.patch
    tools/patches/audio-port-clock.patch tools/patches/audio-receiver-qos.patch tools/patches/rsx-volume-engine.patch tools/patches/rsx-scanout-timing.patch
    tools/patches/gcm-live-offset-tables.patch tools/patches/gcm-deferred-scanout.patch tools/patches/netctl-log-level.patch tools/patches/runner-fifo-wakeup.patch tools/patches/runner-background-park.patch tools/patches/gcm-ordered-scanout.patch tools/patches/metal-ordered-scanout.patch tools/patches/metal-surface-views.patch tools/patches/rsx-volume-interface.patch
    tools/patches/rsx-volume-metal.patch tools/patches/rsx-volume-shader.patch tools/patches/savedata-stat-end.patch tools/patches/spu-dma-poll.patch
    tools/patches/rsx-live-render-scale.patch tools/patches/metal-live-upscaler.patch tools/patches/gcm-flip-pace.patch tools/patches/metal-frame-pace.patch tools/patches/audio-producer-stats.patch tools/patches/audio-receiver-stats.patch tools/patches/audio-event-index.patch tools/patches/audio-event-index-receive.patch tools/patches/spurs-task-claim.patch tools/patches/spu-task-claim.patch
    tools/patches/audio-receiver-wait.patch tools/patches/spu-thread-qos.patch tools/patches/ppu-thread-qos.patch
    tools/patches/spu-dma-stack-guard.patch tools/patches/ppu-stack-guard.patch tools/patches/gcm-io-remap.patch tools/patches/gcm-local-before-init.patch tools/patches/gcm-flip-watch.patch
    tools/patches/gcm-stall-backtrace.patch tools/patches/metal-gpu-errors.patch tools/patches/gcm-call-guard.patch tools/patches/gcm-inline-width.patch
    tools/patches/spurs-jobchain-resume.patch tools/patches/spu-thread-image-match.patch tools/patches/spurs-chain-done-task-queues.patch tools/patches/spurs-guard-kick.patch tools/patches/rsx-surface-recycle.patch tools/patches/rsx-main-target-writeback.patch tools/patches/rsx-trace-arm.patch tools/patches/rsx-y16x16-float-remap.patch tools/patches/spurs-joblist.patch tools/patches/spu-job-fingerprint-cache.patch tools/patches/spurs-job-staging.patch tools/patches/spurs-job-batch.patch tools/patches/spurs-job-mfc-release.patch tools/patches/spu-task-mfc-release.patch
    tools/patches/msgdialog-drawing-events.patch tools/patches/hle-trace-filter.patch
    tools/patches/ovis-table-size.patch tools/patches/rsx-shadow-units.patch tools/patches/rsx-fp16-reinterp.patch tools/patches/rsx-fp16-reinterp-interface.patch
    tools/patches/metal-fp16-reinterp.patch tools/patches/rsx-fp-pack-ops.patch tools/patches/rsx-main-rt-writeback-wide.patch tools/patches/gcm-rt-writeback-hooks.patch)
foreach(rel IN ITEMS templates/project/main.cpp libs/audio/cellAudio.c runtime/syscalls/sys_event.c libs/network/cellNetCtl.c libs/system/cellGame.c libs/input/cellPad.c libs/system/cellSaveData.c libs/video/cellGcmSys.c libs/video/rsx_dispatch.c libs/video/rsx_texture_layout.c
    libs/video/rsx_draw_engine.c libs/video/rsx_fp_decompiler.c libs/video/rsx_metal_backend.m runtime/syscalls/sys_memory.c libs/codec/cellVdec.c runtime/syscalls/lv2_register.c runtime/syscalls/sys_ppu_thread.c runtime/spu/spu_channels.c runtime/syscalls/sys_fs.c libs/filesystem/cellFs.c runtime/ppu/ppu_sysprx.cpp runtime/ppu/ppu_fs.cpp runtime/ppu/ppu_loader.cpp libs/spurs/cellSpurs.c runtime/spu/spu_workload.c runtime/spu/spurs_job.c runtime/spu/spu_drain.c
    libs/system/cellMsgDialog.c runtime/ppu/ppu_hle.cpp libs/misc/cellOvis.c)
    get_filename_component(name "${rel}" NAME)
    get_filename_component(subdir "${rel}" DIRECTORY)
    if(subdir STREQUAL "runtime/ppu" OR subdir STREQUAL "templates/project")
        set(owner MyGameRecomp)
    else()
        set(owner ps3recomp_runtime)
    endif()
    get_target_property(srcs ${owner} SOURCES)
    list(FILTER srcs EXCLUDE REGEX "(^|/)${name}$")
    set_property(TARGET ${owner} PROPERTY SOURCES "${srcs}")
    target_sources(${owner} PRIVATE "${port_runtime}/${name}")
    set_source_files_properties("${port_runtime}/${name}" TARGET_DIRECTORY ${owner} PROPERTIES
        INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/${subdir};${CMAKE_CURRENT_SOURCE_DIR}/apple")
endforeach()
set_source_files_properties("${port_runtime}/rsx_metal_backend.m" TARGET_DIRECTORY ps3recomp_runtime PROPERTIES
    COMPILE_OPTIONS "-fobjc-arc" LANGUAGE OBJC)
get_target_property(runtime_sources ps3recomp_runtime SOURCES)
list(FILTER runtime_sources EXCLUDE REGEX "/spu_interp[.]c$")
set_property(TARGET ps3recomp_runtime PROPERTY SOURCES "${runtime_sources}")
if(NOT EXISTS "${NFS_VIDEO_PREFIX}/lib/libavcodec.a")
    message(FATAL_ERROR "Supply -DNFS_VIDEO_PREFIX pointing to the target library build from tools/build_video_deps.py.")
endif()
target_sources(ps3recomp_runtime PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/apple/GameData.c" "${CMAKE_CURRENT_SOURCE_DIR}/apple/NativeSpu.c" "${CMAKE_CURRENT_SOURCE_DIR}/apple/StackGuard.c" "${CMAKE_CURRENT_SOURCE_DIR}/apple/MpegVideo.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/apple/RsxVolume.c" "${CMAKE_CURRENT_SOURCE_DIR}/apple/FrameTiming.m" "${CMAKE_CURRENT_SOURCE_DIR}/apple/FramePace.m" "${CMAKE_CURRENT_SOURCE_DIR}/apple/TemporalUpscaler.m")
if(NFS_PGO STREQUAL "GEN")
    # In the app itself: nothing calls PgoDump.c, so the linker would drop it from a static library.
    target_sources(MyGameRecomp PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/apple/PgoDump.c")
endif()
set_source_files_properties(apple/FrameTiming.m apple/FramePace.m apple/TemporalUpscaler.m TARGET_DIRECTORY ps3recomp_runtime PROPERTIES COMPILE_OPTIONS "-fobjc-arc" LANGUAGE OBJC)
set_source_files_properties(apple/RsxVolume.c TARGET_DIRECTORY ps3recomp_runtime PROPERTIES
    INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/libs/video")
set_source_files_properties(apple/MpegVideo.c TARGET_DIRECTORY ps3recomp_runtime PROPERTIES
    INCLUDE_DIRECTORIES "${NFS_VIDEO_PREFIX}/include")
target_link_libraries(MyGameRecomp PRIVATE "${NFS_VIDEO_PREFIX}/lib/libavcodec.a"
    "${NFS_VIDEO_PREFIX}/lib/libswscale.a" "${NFS_VIDEO_PREFIX}/lib/libavutil.a")
set_source_files_properties(apple/NativeSpu.c apple/StackGuard.c TARGET_DIRECTORY ps3recomp_runtime PROPERTIES
    INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu")
# Build 18: the SPU hot block in TSD slots (tools/prepare_runtime.py writes this spu_context.h; NFS_HOT_TSD=0 turns it off).
set_property(SOURCE apple/NativeSpu.c TARGET_DIRECTORY ps3recomp_runtime APPEND PROPERTY
    COMPILE_OPTIONS "-include" "${port_runtime}/spu_context.h")
set_source_files_properties("${port_runtime}/main.cpp" TARGET_DIRECTORY MyGameRecomp PROPERTIES COMPILE_DEFINITIONS "main=nfs_guest_main")
# Use the template's single runtime with independently named native tables.
get_target_property(base_sources MyGameRecomp SOURCES)
list(FILTER base_sources EXCLUDE REGEX "/ppu_recomp_[0-9]+[.]cpp$|/spu_recomp[.]c$|/spu_workloads[.]c$")
set_property(TARGET MyGameRecomp PROPERTY SOURCES "${base_sources}")
option(NFS_FD_TLV "Keep the SPU job offset as a Darwin thread-local (before Build 13)" OFF)
# Build 88 test: u128 SPU helpers as vector-typed macros in the plain lifted SPU code too, as in inFAMOUS
# (spu_helpers_vec.h SPU_U128_VECARGS: +3.3% on the iPad there). The rc twins always have it. Same results.
option(NFS_SPU_VECARGS "Plain lifted SPU sources: u128 helpers as vector-typed macros (arm64)" ON)
if(NFS_FD_TLV)
    set_property(SOURCE apple/NativeSpu.c TARGET_DIRECTORY ps3recomp_runtime APPEND PROPERTY
        COMPILE_DEFINITIONS NFS_FD_TLV)
endif()
set(title_slugs "")
foreach(work IN LISTS PRIVATE_BUILD OTHER_BUILDS)
    file(STRINGS "${work}/title.txt" slug LIMIT_COUNT 1)
    if(slug IN_LIST title_slugs)
        message(FATAL_ERROR "Duplicate native module: ${slug}")
    endif()
    list(APPEND title_slugs "${slug}")
    file(GLOB ppu CONFIGURE_DEPENDS "${work}/title-ppu/*.cpp")
    # Skip the "._name" files exFAT drives (the T7) write next to each source.
    list(FILTER ppu EXCLUDE REGEX "/\\._[^/]*$")
    file(GLOB spu CONFIGURE_DEPENDS "${work}/title-spu/*/spu_recomp.c")
    file(GLOB spu_cached CONFIGURE_DEPENDS "${work}/title-spu/*/spu_recomp_rc.c")
    if(NOT ppu)
        message(FATAL_ERROR "No translated functions in ${work}.")
    endif()
    # Guest busy-wait hint blocks ("or 31,31,31") become a host backoff call (tools/spin_hints.py, apple/PpuSpin.c),
    # and guest setjmp calls also set a host one (tools/guest_sjlj.py, apple/GuestSjlj.cpp).
    execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/spin_hints.py"
        "${CMAKE_CURRENT_BINARY_DIR}/title-ppu-${slug}" ${ppu}
        OUTPUT_VARIABLE ppu_hinted OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
    foreach(f IN LISTS ppu_hinted)
        if(NOT f IN_LIST ppu)
            get_filename_component(name "${f}" NAME)
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${work}/title-ppu/${name}")
        endif()
    endforeach()
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/tools/spin_hints.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/guest_sjlj.py" "${CMAKE_CURRENT_SOURCE_DIR}/tools/title_fixes.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/apple/GuestSjlj.h")
    set(ppu ${ppu_hinted})
    # The same file, with its SPU job lookups also passed as a table (tools/hint_lookups.py, apple/NativeSpu.c).
    set(workloads "${CMAKE_CURRENT_BINARY_DIR}/title-spu-${slug}/spu_workloads.c")
    execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/hint_lookups.py"
        "${work}/title-spu/spu_workloads.c" "${workloads}" COMMAND_ERROR_IS_FATAL ANY)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${work}/title-spu/spu_workloads.c" "${CMAKE_CURRENT_SOURCE_DIR}/tools/hint_lookups.py")
    list(APPEND spu "${workloads}")
    set(importer "${work}/port-import/disc_import.c")
    set(public_api di_probe di_import di_installed di_have_eboot_key di_self_to_elf di_self_meta_key di_sha256_file di_status_name)
    set(renames "")
    foreach(fn IN LISTS public_api)
        list(APPEND renames "${fn}=${slug}_${fn}")
    endforeach()
    set_source_files_properties("${importer}" TARGET_DIRECTORY MyGameRecomp PROPERTIES COMPILE_DEFINITIONS "${renames}")
    if(nfs_tvos)
        set_property(SOURCE "${importer}" TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
            COMPILE_OPTIONS "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/TvImportShim.h")
    endif()
    set_source_files_properties(${ppu} TARGET_DIRECTORY MyGameRecomp PROPERTIES COMPILE_OPTIONS "-w;-ffp-contract=off")
    set_property(SOURCE ${ppu} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
        COMPILE_OPTIONS "-include" "${work}/title-ppu/ppu_recomp.h" "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/PpuMemory.h")
    set_source_files_properties(${spu} ${spu_cached} TARGET_DIRECTORY MyGameRecomp PROPERTIES
        COMPILE_DEFINITIONS SPU_USE_DISPATCH_MT COMPILE_OPTIONS "-O2" INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu")
    if(NFS_SPU_VECARGS)
        set_property(SOURCE ${spu} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY COMPILE_DEFINITIONS SPU_U128_VECARGS)
    endif()
    if(NFS_PGO STREQUAL "USE" AND NFS_PGO_TITLES AND NOT slug IN_LIST NFS_PGO_TITLES)
        set_property(SOURCE ${ppu} ${spu} ${spu_cached} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
            COMPILE_OPTIONS -fno-profile-use)
    endif()
    if(NOT NFS_FD_TLV)
        # Build 13: the job offset g_spu_frag_delta without the Darwin thread-local call (apple/SpuFragDelta.h).
        set_property(SOURCE ${spu} ${spu_cached} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
            COMPILE_DEFINITIONS NFS_FD_LIFTED)
        set_property(SOURCE ${spu} ${spu_cached} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
            COMPILE_OPTIONS "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/SpuFragDelta.h")
    endif()
    # Build 18: the SPU hot block in TSD slots, as in the runtime (port-runtime/spu_context.h).
    set_property(SOURCE ${spu} ${spu_cached} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
        COMPILE_OPTIONS "-include" "${port_runtime}/spu_context.h")
    if(spu_cached)
        # The SDK's V130 comparison redirects always clamp extended floats on arm64.
        # Use the original comparisons to preserve the runtime SPU_XFLOAT setting.
        set_property(SOURCE ${spu_cached} TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
            COMPILE_DEFINITIONS SPU_U128_VECARGS SPU_HELPERS_V130_NO_REDIRECT)
        if(slug STREQUAL "prostreet")
            # These profiled workloads spend much of their time in float comparisons.
            set_property(SOURCE "${work}/title-spu/prostreet_job26/spu_recomp_rc.c"
                "${work}/title-spu/prostreet_job28/spu_recomp_rc.c"
                TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
                COMPILE_OPTIONS "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/SpuFloatCompare.h")
        endif()
        # Build 15: the sound jobs (their lookup calls nfs_snd_rc_select, tools/lift_overlays.py), plain code and
        # rc twins alike, compare floats with operands hidden from the compiler, so flush-to-zero holds
        # (apple/SpuOpaqueCompare.h). Both paths, so the exact check compares like with like.
        foreach(rc IN LISTS spu_cached)
            get_filename_component(rc_dir "${rc}" DIRECTORY)
            file(STRINGS "${rc_dir}/spu_recomp.c" snd_rc REGEX "nfs_snd_rc_select" LIMIT_COUNT 1)
            if(snd_rc)
                set_property(SOURCE "${rc}" "${rc_dir}/spu_recomp.c" TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
                    COMPILE_OPTIONS "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/SpuOpaqueCompare.h")
            endif()
        endforeach()
    endif()
    # Build 15: the other jobs where clang folds a float equal-compare against 0 into a bit test (found with
    # tools/fp_fold_scan.py, 25 Nov: 42 places in all 3 games, 0 with the header). Plain code and rc twin alike.
    # Run the scan again after any re-lift; a job it lists goes here.
    foreach(f IN LISTS spu spu_cached)
        get_filename_component(f_dir "${f}" DIRECTORY)
        get_filename_component(f_job "${f_dir}" NAME)
        if(f_job MATCHES "^(undercover_job2|undercover_job15|prostreet_job1|prostreet_job3|prostreet_job5|prostreet_job15|carbon_job11)$")
            set_property(SOURCE "${f}" TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
                COMPILE_OPTIONS "-include" "${CMAKE_CURRENT_SOURCE_DIR}/apple/SpuOpaqueCompare.h")
        endif()
    endforeach()
    if(NFS_LIFTED_OBJECTS)
        target_sources(MyGameRecomp PRIVATE "${importer}")
    else()
        target_sources(MyGameRecomp PRIVATE ${ppu} ${spu} ${spu_cached} "${importer}")
    endif()
endforeach()
if(NFS_LIFTED_OBJECTS)
    file(GLOB_RECURSE lifted_objects "${NFS_LIFTED_OBJECTS}/*.o")
    if(NOT lifted_objects)
        message(FATAL_ERROR "No .o files in NFS_LIFTED_OBJECTS=${NFS_LIFTED_OBJECTS}")
    endif()
    set_source_files_properties(${lifted_objects} TARGET_DIRECTORY MyGameRecomp PROPERTIES EXTERNAL_OBJECT TRUE GENERATED TRUE)
    target_sources(MyGameRecomp PRIVATE ${lifted_objects})
endif()
set(catalog "${CMAKE_CURRENT_BINARY_DIR}/title_catalog.cpp")
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/generate_catalog.py"
    "${catalog}" ${title_slugs} COMMAND_ERROR_IS_FATAL ANY)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS tools/generate_catalog.py tools/titles.py)
target_sources(MyGameRecomp PRIVATE "${catalog}")
target_compile_options(MyGameRecomp PRIVATE "$<$<COMPILE_LANGUAGE:OBJCXX>:-fobjc-arc>")
target_sources(MyGameRecomp PRIVATE apple/HostHooks.cpp apple/GameHost.mm apple/CpuLog.c apple/PpuSpin.c apple/LaterTitles.c apple/Taskset2.c apple/Fiber.c apple/JobQueue.c apple/SpursQueue.c apple/GuestSjlj.cpp)
# Build 74: SPU printf for SPURS jobs (apple/SpuPrintf.c), built like the lifted SPU code.
target_sources(MyGameRecomp PRIVATE apple/SpuPrintf.c)
set_source_files_properties(apple/SpuPrintf.c TARGET_DIRECTORY MyGameRecomp PROPERTIES
    INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu" COMPILE_OPTIONS "-include;${port_runtime}/spu_context.h")
set_source_files_properties(apple/GameHost.mm TARGET_DIRECTORY MyGameRecomp PROPERTIES
    INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/libs/system")
target_include_directories(MyGameRecomp PRIVATE "${PRIVATE_BUILD}/port-import" "${CMAKE_CURRENT_SOURCE_DIR}/apple")
target_link_libraries(MyGameRecomp PRIVATE "-framework Foundation" "-framework CoreFoundation" "-framework QuartzCore" "-framework UniformTypeIdentifiers" z)
add_subdirectory("../PSTouch-iOS" PSTouch-iOS)  # controls, launcher and cross-device saves (iCloud or a folder the player picks)
set_property(SOURCE apple/GameHost.mm apple/Mobile.mm TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
    INCLUDE_DIRECTORIES "$<TARGET_PROPERTY:PSTouchSaves,INTERFACE_INCLUDE_DIRECTORIES>")
add_dependencies(MyGameRecomp PSTouchSavesArchive)
# force_load: the conflict prompt is a Swift extension (an Objective-C category), which a plain static link drops.
target_link_options(MyGameRecomp PRIVATE "-Wl,-force_load,$<TARGET_FILE:PSTouchSaves>")  # quoted: the path has spaces
target_link_libraries(MyGameRecomp PRIVATE "-framework CloudKit")
set_property(SOURCE apple/Mobile.mm apple/Desktop.mm TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
    INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/../PSTouch-iOS/include")
add_dependencies(MyGameRecomp PSTouchLauncherArchive)
target_link_libraries(MyGameRecomp PRIVATE "$<TARGET_LINKER_FILE:PSTouchLauncher>" "-framework SwiftUI" "-framework GameController")
if(NOT nfs_tvos)  # tvOS has no WebKit; its launcher uses the native screen.
    target_link_libraries(MyGameRecomp PRIVATE "-framework WebKit")
endif()
execute_process(COMMAND xcrun --find swiftc OUTPUT_VARIABLE swiftc OUTPUT_STRIP_TRAILING_WHITESPACE)
get_filename_component(swift_bin "${swiftc}" DIRECTORY)
get_filename_component(sdk_name "${CMAKE_OSX_SYSROOT}" NAME)
string(TOLOWER "${sdk_name}" sdk_name)
string(REGEX REPLACE "[0-9.].*$" "" sdk_name "${sdk_name}")
target_link_directories(MyGameRecomp PRIVATE "${swift_bin}/../lib/swift/${sdk_name}" "/usr/lib/swift")
set(nfs_shell apple/Mobile.mm)
if(nfs_tvos AND NFS_TVOS_SHELL)
    set(nfs_shell "${NFS_TVOS_SHELL}")
    set_property(SOURCE "${nfs_shell}" TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
        INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/../PSTouch-iOS/include")
endif()
if(CMAKE_SYSTEM_NAME STREQUAL "iOS" OR nfs_tvos)
    target_sources(MyGameRecomp PRIVATE "${nfs_shell}")
    # Only the mobile launcher includes this UI header. Keep UI usage requirements
    # out of the compilation commands for all three titles' generated game code.
    set_property(SOURCE "${nfs_shell}" TARGET_DIRECTORY MyGameRecomp APPEND PROPERTY
        INCLUDE_DIRECTORIES "$<TARGET_PROPERTY:PSTouchCore,INTERFACE_INCLUDE_DIRECTORIES>")
    add_dependencies(MyGameRecomp PSTouchCore)
    target_link_libraries(MyGameRecomp PRIVATE "$<TARGET_LINKER_FILE:PSTouchCore>")
    target_link_libraries(MyGameRecomp PRIVATE "-framework UIKit" "-framework GameController")
    set(plist Mobile)
    if(nfs_tvos)
        set(plist TV)
        set(platform AppleTVSimulator)
        if(NOT CMAKE_OSX_SYSROOT MATCHES "simulator|Simulator")
            set(platform AppleTVOS)
        endif()
    elseif(CMAKE_OSX_SYSROOT MATCHES "simulator|Simulator")
        set(platform iPhoneSimulator)
    else()
        set(platform iPhoneOS)
    endif()
else()
    target_sources(MyGameRecomp PRIVATE apple/Desktop.mm)
    target_link_libraries(MyGameRecomp PRIVATE "-framework Cocoa")
    set(plist Desktop)
endif()
configure_file("apple/${plist}.plist.in" "${CMAKE_CURRENT_BINARY_DIR}/Info.in" @ONLY)
set_target_properties(MyGameRecomp PROPERTIES OUTPUT_NAME NFSPS3 MACOSX_BUNDLE YES
    MACOSX_BUNDLE_INFO_PLIST "${CMAKE_CURRENT_BINARY_DIR}/Info.in"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/app")

set(xmb_resources "${CMAKE_CURRENT_SOURCE_DIR}/../PSTouch-iOS/Sources/PSTouchLauncher/Resources/PS3Dashboard")
file(GLOB_RECURSE xmb_files CONFIGURE_DEPENDS "${xmb_resources}/*")
foreach(resource IN LISTS xmb_files)
    file(RELATIVE_PATH rel "${xmb_resources}" "${resource}")
    get_filename_component(folder "${rel}" DIRECTORY)
    set_source_files_properties("${resource}" TARGET_DIRECTORY MyGameRecomp PROPERTIES
        MACOSX_PACKAGE_LOCATION "Resources/PS3Dashboard/${folder}")
endforeach()
target_sources(MyGameRecomp PRIVATE ${xmb_files})

set(assets "${CMAKE_CURRENT_SOURCE_DIR}/apple/Assets.xcassets")
set(iconset "${assets}/AppIcon.appiconset")
set(artwork "${iconset}/TwinRings.png")
set(icon_dir "${CMAKE_CURRENT_BINARY_DIR}/icons")
if(CMAKE_SYSTEM_NAME STREQUAL "iOS")
    string(TOLOWER "${platform}" icon_sdk)
    set(icons "${icon_dir}/Assets.car" "${icon_dir}/AppIcon60x60@2x.png" "${icon_dir}/AppIcon76x76@2x~ipad.png")
    add_custom_command(OUTPUT ${icons}
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${icon_dir}"
        COMMAND xcrun actool --compile "${icon_dir}" --platform "${icon_sdk}"
            --minimum-deployment-target "${CMAKE_OSX_DEPLOYMENT_TARGET}"
            --target-device iphone --target-device ipad --app-icon AppIcon
            --output-partial-info-plist "${icon_dir}/partial.plist" "${assets}"
        DEPENDS "${artwork}" "${assets}/Contents.json" "${iconset}/Contents.json" VERBATIM)
else()
    set(icons "${icon_dir}/AppIcon.icns")
    set(make_mac_icon "${CMAKE_CURRENT_SOURCE_DIR}/tools/make_mac_icon.swift")
    add_custom_command(OUTPUT ${icons}
        COMMAND xcrun --sdk macosx swift "${make_mac_icon}" "${artwork}" "${icon_dir}/AppIcon.iconset"
        COMMAND xcrun iconutil -c icns -o "${icons}" "${icon_dir}/AppIcon.iconset"
        DEPENDS "${artwork}" "${make_mac_icon}" VERBATIM)
endif()
add_custom_target(nfs_app_icons DEPENDS ${icons})
add_dependencies(MyGameRecomp nfs_app_icons)
target_sources(MyGameRecomp PRIVATE ${icons} apple/TemporalMotion.msl)
set_source_files_properties(apple/TemporalMotion.msl TARGET_DIRECTORY MyGameRecomp PROPERTIES MACOSX_PACKAGE_LOCATION Resources)
set_source_files_properties(${icons} TARGET_DIRECTORY MyGameRecomp PROPERTIES MACOSX_PACKAGE_LOCATION Resources)

set(notices "${CMAKE_CURRENT_BINARY_DIR}/THIRD_PARTY_NOTICES.txt")
if(EXISTS "${notices}")
    target_sources(MyGameRecomp PRIVATE "${notices}")
    set_source_files_properties("${notices}" TARGET_DIRECTORY MyGameRecomp PROPERTIES MACOSX_PACKAGE_LOCATION Resources)
endif()
