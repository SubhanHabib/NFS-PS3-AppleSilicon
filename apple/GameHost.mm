#import "GameHost.h"
#include "cellGame.h"
#include <TargetConditionals.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <limits.h>
#include <atomic>
#include <mutex>
#if TARGET_OS_IPHONE
#import <UIKit/UIKit.h>  // the generated header names UIKit types (the save folder picker)
#endif
#import "PSTouchSaves-Swift.h"

int nfs_guest_main(int, char **);
static void (^onGuestStop)(NSString *);
extern "C" void nfs_cpu_log_start(void);
extern "C" volatile int64_t g_ss_clock_off_ns;   // ps3recomp sys_timer.c: offset of every guest clock
static std::atomic<bool> didStop;
static std::mutex frameQosLock;
static pthread_t frameThread;
static unsigned frameWorkers;
static unsigned frameWorkersNeeded;
static pthread_override_t frameQosOverride;

extern "C" void nfs_frame_workers_started(unsigned count) {
    std::lock_guard<std::mutex> guard(frameQosLock);
    if (!frameThread || frameWorkers >= frameWorkersNeeded) return;
    frameWorkers += count;
    // ProStreet starts six resident Job Manager workers, Undercover five (one per
    // SPU group, Build 18). Boost only the PPU that produces each frame, once
    // those workers are running.
    if (frameWorkers >= frameWorkersNeeded) {
        frameQosOverride = pthread_override_qos_class_start_np(frameThread, QOS_CLASS_USER_INTERACTIVE, 0);
        fprintf(stderr, "[NFS frame QoS] primary PPU override %s after %u workers\n",
                frameQosOverride ? "active" : "failed", frameWorkers);
    }
}

static void endFrameQos() {
    std::lock_guard<std::mutex> guard(frameQosLock);
    if (frameQosOverride) pthread_override_qos_class_end_np(frameQosOverride);
    frameQosOverride = nullptr;
    frameThread = nullptr;
    frameWorkers = 0;
    frameWorkersNeeded = 0;
}
NSURL *gameLibrary(void) {
    // Developer override for automated tests: read a library imported elsewhere.
    NSString *root = NSProcessInfo.processInfo.environment[@"NFS_LIBRARY_ROOT"];
    if (root.length) return [NSURL fileURLWithPath:root isDirectory:YES];
    NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask].firstObject;
    return [support URLByAppendingPathComponent:@"NFS PS3 Recomps" isDirectory:YES];  // old app name kept: players keep their games and saves
}
const Game *installedGame(NSString *titleID) {
    for (unsigned i = 0; i < gameCount; i++) {
        if ([titleID isEqualToString:@(games[i].id)] && games[i].installed(gameLibrary().fileSystemRepresentation, nullptr, 0))
            return &games[i];
    }
    return nullptr;
}
// The TITLE in a disc's PARAM.SFO, for a game this build has no entry for.
static NSString *sfoTitle(NSURL *sfo) {
    NSData *data = [NSData dataWithContentsOfURL:sfo];
    const uint8_t *b = (const uint8_t *)data.bytes;
    if (data.length < 20 || memcmp(b, "\0PSF", 4)) return nil;
    auto le32 = [&](size_t at) { return (uint32_t)b[at] | (uint32_t)b[at+1] << 8 | (uint32_t)b[at+2] << 16 | (uint32_t)b[at+3] << 24; };
    uint32_t keys = le32(8), values = le32(12), count = le32(16);
    for (uint32_t n = 0; n < count && 20 + 16 * (size_t)n + 16 <= data.length; n++) {
        size_t entry = 20 + 16 * (size_t)n;
        size_t key = keys + (b[entry] | b[entry+1] << 8);
        uint32_t used = le32(entry + 4), at = values + le32(entry + 12);
        if (key + 6 > data.length || memcmp(b + key, "TITLE\0", 6) || (size_t)at + used > data.length) continue;
        NSString *title = [[NSString alloc] initWithBytes:b + at length:strnlen((const char *)b + at, used) encoding:NSUTF8StringEncoding];
        return title.length ? title : nil;
    }
    return nil;
}
NSArray<NSDictionary *> *storedGames(void) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSURL *library = gameLibrary(), *userData = [library URLByAppendingPathComponent:@"UserData" isDirectory:YES];
    // Title IDs only (BLES01234): the library also holds UserData, and on the Mac PrivateBuilds.
    NSRegularExpression *titleID = [NSRegularExpression regularExpressionWithPattern:@"^[A-Z]{4}[0-9]{5}$" options:0 error:nil];
    NSMutableOrderedSet<NSString *> *ids = [NSMutableOrderedSet orderedSet];
    for (NSURL *root in @[library, userData])
        for (NSString *name in [fm contentsOfDirectoryAtPath:root.path error:nil] ?: @[])
            if ([titleID numberOfMatchesInString:name options:0 range:NSMakeRange(0, name.length)]) [ids addObject:name];
    NSMutableArray *found = [NSMutableArray array];
    for (NSString *gameID in ids) {
        NSURL *disc = [library URLByAppendingPathComponent:gameID isDirectory:YES];
        NSURL *hdd = [userData URLByAppendingPathComponent:gameID isDirectory:YES];
        NSString *title = nil;
        for (unsigned i = 0; i < gameCount && !title; i++) if ([gameID isEqualToString:@(games[i].id)]) title = @(games[i].title);
        if (!title) title = sfoTitle([disc URLByAppendingPathComponent:@"PS3_GAME/PARAM.SFO"]) ?: gameID;
        NSURL *cache = [[fm URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject
                        URLByAppendingPathComponent:[@"NFS PS3 Recomps" stringByAppendingPathComponent:gameID]];
        [found addObject:@{@"id":gameID, @"title":title, @"folders":@[disc.path, hdd.path, cache.path],
                           @"keep":@[[hdd URLByAppendingPathComponent:@"home/00000001/savedata"].path],
                           @"playable":@(installedGame(gameID) != nullptr), @"savesKept":@YES}];
    }
    return found;
}

static void report(void *context, double fraction, const char *name) {
    ImportProgress callback = (__bridge ImportProgress)context;
    NSString *file = [[NSFileManager.defaultManager stringWithFileSystemRepresentation:name length:strlen(name)] lastPathComponent];
    dispatch_async(dispatch_get_main_queue(), ^{ callback(fraction, file); });
}
void importDisc(NSURL *source, NSURL *key, ImportProgress progress, ImportResult completion) {
    BOOL scoped = [source startAccessingSecurityScopedResource];
    BOOL keyScoped = [key startAccessingSecurityScopedResource];
    NSFileAccessIntent *disc = [NSFileAccessIntent readingIntentWithURL:source options:0];
    NSArray *intents = @[disc];
    NSFileAccessIntent *discKey = nil;
    if (key) {
        discKey = [NSFileAccessIntent readingIntentWithURL:key options:0];
        intents = @[disc,discKey];
    }
    NSFileCoordinator *coord = [[NSFileCoordinator alloc] initWithFilePresenter:nil];
    NSOperationQueue *worker = [NSOperationQueue new];
    worker.qualityOfService = NSQualityOfServiceUserInitiated;
    [coord coordinateAccessWithIntents:intents queue:worker byAccessor:^(NSError *coordError) {
        char error[512] = {};
        di_status status = DI_ERR_OPEN;
        const Game *matched = nullptr;
        if (!coordError) {
            di_callbacks cb = {report, (__bridge void *)progress, nullptr};
            for (unsigned i = 0; i < gameCount; i++) {
                di_info info{};
                status = games[i].probe(disc.URL.fileSystemRepresentation, discKey.URL.fileSystemRepresentation, &info, error, sizeof(error));
                if (status == DI_ERR_WRONG_GAME) continue;
                if (status == DI_OK) {
                    matched = &games[i];
                    status = matched->importData(disc.URL.fileSystemRepresentation, discKey.URL.fileSystemRepresentation,
                                                 gameLibrary().fileSystemRepresentation, &cb, error, sizeof(error));
                }
                break;
            }
            if (status == DI_ERR_WRONG_GAME) {
                snprintf(error, sizeof(error), "This disc revision has no native module in this build.");
            }
        }
        if (keyScoped) [key stopAccessingSecurityScopedResource];
        if (scoped) [source stopAccessingSecurityScopedResource];
        if (status == DI_OK) {
            NSURL *game = [gameLibrary() URLByAppendingPathComponent:@(matched->id)];
            [game setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:nil];
        }
        NSString *message = coordError.localizedDescription ?: @(error);
        dispatch_async(dispatch_get_main_queue(), ^{ completion(status, message, matched); });
    }];
}
extern "C" void nfs_guest_failure(const char *reason) {
    if (didStop.exchange(true)) return;
    fprintf(stderr, "[NFS] %s\n", reason);
    NSString *message = @(reason);
    dispatch_async(dispatch_get_main_queue(), ^{ if (onGuestStop) onGuestStop(message); });
}
static void *runGame(void *raw) {
    @autoreleasepool {
        const Game *game = (const Game *)raw;
        char elf[PATH_MAX];
        if (!game->installed(gameLibrary().fileSystemRepresentation, elf, sizeof(elf))) {
            nfs_guest_failure("The installed executable did not pass verification.");
            return nullptr;
        }
        NSURL *disc = [gameLibrary() URLByAppendingPathComponent:@(game->id)];
        NSURL *hdd = [gameLibrary() URLByAppendingPathComponent:[@"UserData" stringByAppendingPathComponent:@(game->id)]];
        NSURL *cache = [[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:[@"NFS PS3 Recomps" stringByAppendingPathComponent:@(game->id)]];
        // Test hook: NFS_FRESH_USERDATA=1 (set at launch) boots this game as on a new device. It moves
        // UserData/<ID> (HDD install and saves) and the game's cache folder to "<ID>.old-<unix time>"
        // next to them, so the game runs its first-boot install and makes a new save. Nothing is deleted.
        const char *fresh = getenv("NFS_FRESH_USERDATA");
        if (fresh && strcmp(fresh, "1") == 0) {
            NSString *suffix = [NSString stringWithFormat:@"%s.old-%ld", game->id, (long)time(nullptr)];
            for (NSURL *folder in @[hdd, cache]) {
                if (![NSFileManager.defaultManager fileExistsAtPath:folder.path]) continue;
                NSURL *moved = [folder.URLByDeletingLastPathComponent URLByAppendingPathComponent:suffix isDirectory:YES];
                NSError *moveError = nil;
                BOOL ok = [NSFileManager.defaultManager moveItemAtURL:folder toURL:moved error:&moveError];
                printf("[nfs] NFS_FRESH_USERDATA: %s -> %s %s\n", folder.lastPathComponent.UTF8String, suffix.UTF8String,
                       ok ? "moved" : moveError.localizedDescription.UTF8String);
            }
            fflush(stdout);
        }
        NSError *error = nil;
        if (![NSFileManager.defaultManager createDirectoryAtURL:hdd withIntermediateDirectories:YES attributes:nil error:&error]) {
            nfs_guest_failure(error.localizedDescription.UTF8String);
            return nullptr;
        }
        // Test hook: NFS_DELETE_INSTALL=1 (set at launch) deletes this game's HDD install folder,
        // UserData/<ID>/game/<ID>_INSTALL, before boot, so the game runs its one-time install again.
        // Nothing else is touched; save data stays.
        const char *deleteInstall = getenv("NFS_DELETE_INSTALL");
        if (deleteInstall && strcmp(deleteInstall, "1") == 0) {
            NSURL *install = [hdd URLByAppendingPathComponent:[NSString stringWithFormat:@"game/%s_INSTALL", game->id] isDirectory:YES];
            NSError *deleteError = nil;
            BOOL deleted = [NSFileManager.defaultManager removeItemAtURL:install error:&deleteError];
            printf("[nfs] NFS_DELETE_INSTALL: game/%s_INSTALL %s\n", game->id,
                   deleted ? "deleted" : deleteError.localizedDescription.UTF8String);
            fflush(stdout);
        }
        if (![NSFileManager.defaultManager createDirectoryAtURL:cache withIntermediateDirectories:YES attributes:nil error:&error]) {
            nfs_guest_failure(error.localizedDescription.UTF8String);
            return nullptr;
        }
        // UIKit can redirect stderr even for a normal launch. Keep per-wait
        // traces off the guest threads unless a developer explicitly enables them.
        setenv("PS3_VERBOSE", "0", 0);
        setenv("FREEZE_DUMP", "0", 0);
        setenv("PS3_TELEM", "0", 0);
        setenv("VRAM_DMA_LOG", "0", 0);
        setenv("NFS_CACHE_ROOT", cache.fileSystemRepresentation, 1);
        // Keep host shaders outside the PS3's writable disk and save data.
        NSURL *shaders = [[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory
            inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:@"NFS Metal Shaders/v1" isDirectory:YES];
        if ([NSFileManager.defaultManager createDirectoryAtURL:shaders withIntermediateDirectories:YES attributes:nil error:nil])
            setenv("NFS_METAL_SHADER_DIRECTORY", shaders.fileSystemRepresentation, 1);
        setenv("PS3_VFS_ROOT", disc.fileSystemRepresentation, 1);
        setenv("PS3_HDD0_ROOT", hdd.fileSystemRepresentation, 1);
        NSURL *saves = [hdd URLByAppendingPathComponent:@"home/00000001/savedata" isDirectory:YES];
        setenv("SAVEDATA_ROOT", saves.fileSystemRepresentation, 1);
        setenv("PS3_TITLE", game->title, 1);
        if (strcmp(game->id, "BLES00175") == 0) {
            setenv("GCM_FRAGMENTED_DEFAULT_RING", "1", 0);
            // Raise the PPU thread that makes each frame once the six job workers run.
            setenv("NFS_FRAME_QOS", "1", 0);
        }
        // Hot Pursuit, Most Wanted (2012) and Rivals wait for a frame in a usleep loop; their vblank handlers release the RSX.
        // Their rings also hold JUMPs to themselves that the title patches later, while it keeps writing past them.
        // Resyncing to PUT skipped the commands up to PUT, including the frame fence, and Hot Pursuit froze before
        // its races (5 Dec). Wait for the patch, as for Shift and Undercover. The Run (BLES01298) comes from the
        // same generation, so it starts with the same settings (23 Dec, not yet run).
        if (strcmp(game->id, "BLES00950") == 0 || strcmp(game->id, "BLES01660") == 0 || strcmp(game->id, "BLES01894") == 0 ||
            strcmp(game->id, "BLES01298") == 0) {
            setenv("GCM_PUMP_USLEEP", "1", 0);
            setenv("GCM_WAIT_FOR_JUMP_PATCH", "1", 0);
        }
        // The Run waited on "Connecting to Autolog servers" forever: the net-start dialog said the
        // network was up, but PSN stays offline here and no sign-in ever comes. Report no network,
        // as a PS3 with no cable does; it then says it can't reach Autolog and goes on offline
        // (23 Dec, tools/patches/netctl-netstart-offline.patch).
        if (strcmp(game->id, "BLES01298") == 0)
            setenv("PS3_NETSTART_OFFLINE", "1", 0);
        // Rivals caps itself at 30 fps: it waits for the RSX to set label 0x40 to 2, and its vblank
        // handler counts that label down. A vblank could count it down before the PPU looked, and the
        // game waited forever (5 Dec). Hold vblanks until the PPU has seen it (tools/patches/gcm-vblank-hold.patch).
        if (strcmp(game->id, "BLES01894") == 0) {
            setenv("GCM_VBLANK_HOLD_LABEL", "0x40", 0);
            // Rivals lets its PPU run 3 frames ahead of the RSX but has only 2 command halves.
            // When the RSX waited on the SPU's MLAA job, the PPU rebuilt the half the RSX was
            // still in, so job commits were lost and the job queue filled until the game hung (5 Dec).
            // Allow 2 frames ahead, as the halves need (tools/patches/gcm-guest-poke.patch).
            setenv("GCM_GUEST_POKE", "0184C444:2:1", 0);
            // Rivals' car revved but stayed at 0 mph: its wheel raycasts and terrain heightfield
            // use async/RSX paths that never return a hit here (6 Dec, runs rv46-rv58). Frostbite
            // reads "-Table.Member value" settings only if allowCommandlineSettings is "true", and
            // the EBOOT hard-codes "false" at 0x13092E4 (patching EBOOT.elf breaks its SHA check),
            // so poke "true\0" there and pass the two physics settings as process args.
            setenv("PPU_POKE", "13092e4:74727565,13092e8:0", 0);
            setenv("PS3_ARGV", "-Physics.EnableASyncWheelRaycasts;false;-Physics.HeightfieldRSXStreaming;false", 0);
        }
        // Hot Pursuit's car paint came out white: an SPU job builds its reflection cube from three
        // 256x256 FP16 main-memory targets (0x900000, 0xB80000, 0xE00000, in one tile) that stayed
        // GPU-only, so guest memory still held its fill pattern. Copy just those three back, at
        // labels, without stalling the GPU, every 2nd frame: clean paint at 30 fps on the iPad
        // (25 Dec, runs hpX/hpY/hpZ; tools/patches/rsx-wb-every.patch).
        if (strcmp(game->id, "BLES00950") == 0) {
            setenv("RT_WRITEBACK", "2", 0);
            setenv("RT_WB_MAX", "65536", 0);
            setenv("RT_WB_TILED", "1", 0);
            setenv("RT_WB_ASYNC", "1", 0);
            setenv("RT_WB_2D_LAZY", "900000,B80000,E00000", 0);
            setenv("RT_WB_ONLY", "900000:256x256,B80000:256x256,E00000:256x256", 0);
            setenv("RT_WB_EVERY", "2", 0);
        }
        // Most Wanted (2012) draws its lighting and post passes into main-memory targets and then
        // reads them back with SPU jobs, NV3089 blits and M2MF copies, so the world was almost black
        // (7 Dec). Store every main-memory target at labels, semaphores and 2D methods, tiled ones
        // too; the one at 0x900000 only at labels and just before a blit or copy reads it
        // (tools/patches/rsx-main-rt-writeback-wide.patch, gcm-rt-writeback-hooks.patch). Its shadow
        // maps are read on units above 3 (tools/patches/rsx-shadow-units.patch).
        if (strcmp(game->id, "BLES01660") == 0) {
            setenv("RT_WRITEBACK", "2", 0);
            setenv("RT_WB_MAX", "400000", 0);
            setenv("RT_WB_TILED", "1", 0);
            setenv("RT_WB_2D_LAZY", "900000", 0);
            setenv("SHADOW_UNITS", "16", 0);
            // Copy render targets back without stopping the GPU at each label: 20-24 -> 26-28 fps
            // on the iPad (tools/patches/rsx-wb-async.patch).
            setenv("RT_WB_ASYNC", "1", 0);
            // Its SPU picks each 32x32 tile's lighting shader from the depth+stencil copy at
            // 0x01080000 right after a 2D-engine method, so a 2D method waits for that copy to
            // land. Without it the car had brighter and darker 32x32 squares (25 Dec, runs
            // mwE10-E15, mwG1; waiting for every copy there cost 3 fps on the Mac, this costs none).
            setenv("RT_WB_2D_WAIT", "01080000", 0);
            // Its final picture at 0x01080000 (1280x704) is read back too. With only its top-left
            // 640x352 stored there, the blur pass smeared three quarters of the screen: ghost
            // copies of the car and signs (22 Dec, runs mwT14-mwT19; tools/patches/rsx-wb-full.patch).
            // Its six 128x128 sky cube faces (local memory 0x02180000-0x021D0000) are read back
            // as well: game code builds the ambient light from them. Without them the car and
            // world came out near black, with dark 32x32 lighting tiles (25 Dec, runs mwD10/D11).
            setenv("RT_WB_FULL", "01080000,02180000,02190000,021A0000,021B0000,021C0000,021D0000", 0);
        }
        // Shift: some ring CALLs point into a draw list that a later list has overwritten.
        // Wait briefly at such a CALL, then skip it, and never walk a stale return address
        // (GCM_CALL_GUARD, tools/patches/gcm-call-guard.patch). Each draw list ends in a JUMP
        // to itself that an SPU job patches later, so wait for that patch instead of resyncing.
        // Its SPU "Fragment Patcher" chain grows one job at a time, so it has to resume at its END
        // instead of re-running every old job (SPURS_JC_RESUME, tools/patches/spurs-jobchain-resume.patch).
        if (strcmp(game->id, "BLES00682") == 0) {
            setenv("GCM_CALL_GUARD", "1", 0);
            setenv("GCM_WAIT_FOR_JUMP_PATCH", "1", 0);
            setenv("SPURS_JC_RESUME", "1", 0);
            // Build 52: Shift stays black after "Loading Trophies" until it gets the sysutil
            // DRAWING_BEGIN/END events (0x121/0x122) that the firmware sends around a system
            // dialog. Send them when a message dialog opens and closes
            // (tools/patches/msgdialog-drawing-events.patch). NFS_DRAWING_EVENTS=0 turns it off.
            setenv("NFS_DRAWING_EVENTS", "1", 0);
            // Phone speed: the FMOD sound thread finds each SPU job's code with a linear scan.
            // Try the code it found last time first (checked byte for byte, as the scan does):
            // 0 differences in 21 million lookups, and the thread took 26 % less CPU on the Mac
            // (470 -> 347 ms/s). NFS_JOB_HINT=0 turns it off (apple/NativeSpu.c nfs_lookup).
            setenv("NFS_JOB_HINT", "1", 0);
            // Phone speed: keep one walker thread per SPU job chain instead of making a new host
            // thread for each Run/Kick (about 200 a second in a race). SPURS_JC_KEEP=0 turns it off
            // (tools/patches/spurs-jc-keep.patch).
            setenv("SPURS_JC_KEEP", "1", 0);
            // Phone speed: a second set of job helper threads, so a JOBLIST that finds the first
            // set busy does not make 3 new threads (tools/patches/spurs-job-pools.patch).
            // SPURS_JOB_POOLS=1 turns it off.
            setenv("SPURS_JOB_POOLS", "2", 0);
            // Phone speed: a finished fiber's host thread waits for the next fiber instead of
            // exiting; each fiber run made a new 64 MB host thread, about 300 a second in a race
            // (apple/Fiber.c). NFS_FIBER_KEEP=0 turns it off.
            setenv("NFS_FIBER_KEEP", "1", 0);
            // Phone speed: on the iPad the race's main PPU thread ran two thirds of its time on
            // the efficiency cores. Boost it from the start (Shift has no resident job workers to
            // wait for). NFS_FRAME_QOS=0 turns it off.
            setenv("NFS_FRAME_QOS", "1", 0);
            // Phone speed: run each job chain's JOB commands on 4 pool threads without waiting
            // for each one (up to the chain's maxContention; a SYNC waits for them). The
            // "Fragment Patcher" chain's jobs ran one after another and the main thread spun on
            // them for half its time. iPad Pro M4 race at speed, same build, cool iPad:
            // 34-54 fps off, 58-60 fps on; 6 threads was slower than 4
            // (tools/patches/spurs-job-async.patch). SPURS_JOB_ASYNC=0 turns it off.
            setenv("SPURS_JOB_ASYNC", "4", 0);
        }
        if (strcmp(game->id, "BLES00449") == 0) {
            setenv("GCM_WAIT_FOR_JUMP_PATCH", "1", 0);
            // Build 15: Undercover queues about 100 RSX fences a frame and nothing reads them
            // between its render-thread finishes, so 4096 piled up and each finish then took
            // 0.9 s (the regular freezes in free roam and police chases). When a wait starts,
            // skip to the newest 32 (the finish waits for the newest one). GCM_REF_QMAX=4096
            // turns it off. See tools/patches/gcm-fence-backlog.patch.
            setenv("GCM_REF_QMAX", "32", 0);
            // Build 18: raise the PPU thread that makes each frame once the five job workers run,
            // as for ProStreet. NFS_FRAME_QOS=0 turns it off.
            setenv("NFS_FRAME_QOS", "1", 0);
        }
        // ProStreet's and Undercover's idle SPU job threads spin on the decrementer.
        // Let them yield, then sleep, with one left polling. A wait is three reads from
        // one place within 2 us, so the jobs' own timing reads do not count (Build 10).
        // Carbon's job threads do not spin. NFS_SPU_IDLE=0 or NFS_FRAME_QOS=0 turns one off.
        if (strcmp(game->id, "BLES00175") == 0 || strcmp(game->id, "BLES00449") == 0)
            setenv("NFS_SPU_IDLE", "8:64:200:24:1", 0);
        setenv("SPU_LIFTED_RECV", "1", 0);
#if TARGET_OS_IPHONE
        // Build 14: no checksum helper threads on iPhone and iPad. They work ahead on last frame's
        // textures (TEXCS) and vertex ranges (GEOCS), but each new FIFO put throws that work away:
        // about 11 % of the texture work and, in Carbon, 4 % of the geometry work was used. They
        // took 20-30 % of an efficiency core, the cores the SPU jobs and the sound jobs need.
        // The RSX thread hashes what it uses itself (same results). Set either to 1 to turn it back on.
        setenv("PS3RECOMP_ENGINE_TEXCS", "0", 0);
        setenv("PS3RECOMP_ENGINE_GEOCS", "0", 0);
#endif
        // Carbon's audio jobs and Undercover's intro wait for real SPU signals.
        if (strcmp(game->id, "BLUS30016") == 0 || strcmp(game->id, "BLES00449") == 0)
            setenv("SPU_CH_BLOCK", "1", 1);
        // Carbon waits for its file requests with a deadline of 4294967295 ms, its "forever", read from
        // sys_time_get_system_time. The guest clocks count from when the Mac booted, so after 49.7 days
        // of Mac uptime that deadline had already passed: each wait returned before the file was open,
        // a read went out on a null file, and loading hung (5 Dec, Mac up 60 days). A PS3's clock counts
        // from when the console booted, so start the guest clocks at NFS_CLOCK_BASE_S seconds instead.
        // NFS_CLOCK_BASE_S=0 keeps the Mac's uptime.
        if (strcmp(game->id, "BLUS30016") == 0)
            setenv("NFS_CLOCK_BASE_S", "60", 0);
        const char *clockBase = getenv("NFS_CLOCK_BASE_S");
        if (clockBase && atof(clockBase) > 0)
            g_ss_clock_off_ns = (int64_t)(atof(clockBase) * 1e9) - (int64_t)clock_gettime_nsec_np(CLOCK_MONOTONIC);
        NSURL *sfo = [disc URLByAppendingPathComponent:@"PS3_GAME/PARAM.SFO"];
        cellGame_init_from_paramsfo(sfo.fileSystemRepresentation);
        // Most Wanted's BLES01659 disc has the BLES01660 EBOOT.BIN (the import checks its hash;
        // tools/titles.py TITLE_ALIASES).
        const bool titleAlias = strcmp(game->id, "BLES01660") == 0 && strcmp(cellGame_get_title_id(), "BLES01659") == 0;
        // Hot Pursuit's BLES00949 disc likewise has the BLES00950 EBOOT.BIN.
        const bool hpAlias = strcmp(game->id, "BLES00950") == 0 && strcmp(cellGame_get_title_id(), "BLES00949") == 0;
        if (strcmp(cellGame_get_title_id(), game->id) != 0 && !titleAlias && !hpAlias) {
            nfs_guest_failure("The installed disc metadata does not match the selected game.");
            return nullptr;
        }
        game->selectCode();
        char title[] = "NFSPS3";
        char *argv[] = {title, elf, nullptr};
        const char *frameQos = getenv("NFS_FRAME_QOS");
        const unsigned qosWorkers = strcmp(game->id, "BLES00175") == 0 ? 6 : strcmp(game->id, "BLES00449") == 0 ? 5 : 0;
        const bool qosNow = strcmp(game->id, "BLES00682") == 0;   // Shift: boost at once
        if ((qosWorkers || qosNow) && frameQos && strcmp(frameQos, "1") == 0) {
            std::lock_guard<std::mutex> guard(frameQosLock);
            frameThread = pthread_self();
            frameWorkersNeeded = qosWorkers;
            if (!qosWorkers) {
                frameQosOverride = pthread_override_qos_class_start_np(frameThread, QOS_CLASS_USER_INTERACTIVE, 0);
                fprintf(stderr, "[NFS frame QoS] primary PPU override %s at start\n",
                        frameQosOverride ? "active" : "failed");
            }
        }
        int code = nfs_guest_main(2, argv);
        endFrameQos();
        nfs_guest_failure([[NSString stringWithFormat:@"%s stopped (status %d).", game->title, code] UTF8String]);
    }
    return nullptr;
}
// Cross-device saves (PSTouchSaves): this game's save folder on the PS3's hard disk.
static NSURL *saveFolder(const Game *game) {
    NSURL *hdd = [gameLibrary() URLByAppendingPathComponent:[@"UserData" stringByAppendingPathComponent:@(game->id)]];
    return [hdd URLByAppendingPathComponent:@"home/00000001/savedata" isDirectory:YES];
}
static void launchGuest(const Game *game);
// Brings in newer saves from another device before the game opens them (asking the player when both
// changed), sends saves out while it plays and when it stops. Without a sync folder or iCloud it starts at once.
void startGame(const Game *game, void (^stopped)(NSString *)) {
    NSString *slot = [@"ps3." stringByAppendingString:@(game->id)];
    NSURL *saves = saveFolder(game);
    PSTouchSaveSync *sync = PSTouchSaveSync.shared;
    if (!sync.isOn) { onGuestStop = [stopped copy]; launchGuest(game); return; }
    onGuestStop = [^(NSString *reason) { [sync stopWatchingWithSlot:slot directory:saves]; stopped(reason); } copy];
    [NSFileManager.defaultManager createDirectoryAtURL:saves withIntermediateDirectories:YES attributes:nil error:nil];
    void (^go)(PSTouchSaveSyncResult *) = ^(PSTouchSaveSyncResult *result) {
        NSLog(@"PSTouchSaves %@: %@", slot, result.message);
        launchGuest(game);
        [sync watchWithSlot:slot directory:saves every:90];
    };
    [sync prepareAskingWithSlot:slot directory:saves completion:go];  // asks which saves to keep when both devices changed
}
static void launchGuest(const Game *game) {
    nfs_cpu_log_start();
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 16 * 1024 * 1024);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_t thread;
    int result = pthread_create(&thread, &attr, runGame, (void *)game);
    pthread_attr_destroy(&attr);
    if (result) nfs_guest_failure(strerror(result));
}
