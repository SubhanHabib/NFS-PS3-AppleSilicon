#import <Foundation/Foundation.h>
#include <assert.h>
#include <unistd.h>
typedef uint32_t u32;
static unsigned translations;
static int rsx_hlsl_to_msl(const char *hlsl, int stage, char *msl, u32 capacity, char *log, u32 size) {
    ++translations;
    snprintf(msl, capacity, "converted %s %d", hlsl, stage);
    return 0;
}
#import "ShaderCache.h"

int main(void) {
    @autoreleasepool {
        char out[128] = {}, log[128] = {};
        assert(nfs_translate_shader("test", 1, out, sizeof out, log, sizeof log) == 0);
        assert(translations == 1 && strcmp(out, "converted test 1") == 0);
        NSString *path = nfs_shader_path("test", 1);
        for (unsigned i = 0; i < 200 && access(path.fileSystemRepresentation, F_OK) != 0; ++i)
            usleep(10000);
        assert(nfs_read_shader(path, out, sizeof out));
        assert(!nfs_read_shader(path, out, 4));
        assert(nfs_translate_shader("test", 1, out, sizeof out, log, sizeof log) == 0 && translations == 1);
        assert(![nfs_shader_path("test", 0) isEqual:path]);
        assert(![nfs_shader_path("other", 1) isEqual:path]);
        NSMutableData *corrupt = [NSMutableData dataWithContentsOfFile:path];
        ((uint8_t *)corrupt.mutableBytes)[0] ^= 1;
        assert([corrupt writeToFile:path atomically:YES]);
        assert(nfs_translate_shader("test", 1, out, sizeof out, log, sizeof log) == 0 && translations == 2);
        setenv("NFS_SHADER_CACHE", "0", 1);
        assert(nfs_translate_shader("test", 1, out, sizeof out, log, sizeof log) == 0 && translations == 3);
    }
    return 0;
}
