#import "GameHost.h"
#include "cellGame.h"
#include <pthread.h>
#include <limits.h>
#include <atomic>

int nfs_guest_main(int, char **);
static void (^onGuestStop)(NSString *);
static std::atomic<bool> didStop;
NSURL *gameLibrary(void) {
    NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask].firstObject;
    return [support URLByAppendingPathComponent:@"NFS PS3 Recomps" isDirectory:YES];
}
const Game *installedGame(NSString *titleID) {
    for (unsigned i = 0; i < gameCount; i++) {
        if ([titleID isEqualToString:@(games[i].id)] && games[i].installed(gameLibrary().fileSystemRepresentation, nullptr, 0))
            return &games[i];
    }
    return nullptr;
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
        NSError *error = nil;
        if (![NSFileManager.defaultManager createDirectoryAtURL:hdd withIntermediateDirectories:YES attributes:nil error:&error]) {
            nfs_guest_failure(error.localizedDescription.UTF8String);
            return nullptr;
        }
        NSURL *cache = [[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:[@"NFS PS3 Recomps" stringByAppendingPathComponent:@(game->id)]];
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
        if (strcmp(game->id, "BLES00175") == 0)
            setenv("GCM_FRAGMENTED_DEFAULT_RING", "1", 0);
        if (strcmp(game->id, "BLES00449") == 0)
            setenv("GCM_WAIT_FOR_JUMP_PATCH", "1", 0);
        setenv("SPU_LIFTED_RECV", "1", 0);
        // Carbon's audio jobs and Undercover's intro wait for real SPU signals.
        if (strcmp(game->id, "BLUS30016") == 0 || strcmp(game->id, "BLES00449") == 0)
            setenv("SPU_CH_BLOCK", "1", 1);
        NSURL *sfo = [disc URLByAppendingPathComponent:@"PS3_GAME/PARAM.SFO"];
        cellGame_init_from_paramsfo(sfo.fileSystemRepresentation);
        if (strcmp(cellGame_get_title_id(), game->id) != 0) {
            nfs_guest_failure("The installed disc metadata does not match the selected game.");
            return nullptr;
        }
        game->selectCode();
        char title[] = "NFSPS3";
        char *argv[] = {title, elf, nullptr};
        int code = nfs_guest_main(2, argv);
        nfs_guest_failure([[NSString stringWithFormat:@"%s stopped (status %d).", game->title, code] UTF8String]);
    }
    return nullptr;
}
void startGame(const Game *game, void (^stopped)(NSString *)) {
    onGuestStop = [stopped copy];
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 16 * 1024 * 1024);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_t thread;
    int result = pthread_create(&thread, &attr, runGame, (void *)game);
    pthread_attr_destroy(&attr);
    if (result) nfs_guest_failure(strerror(result));
}
