#pragma once
#import <Foundation/Foundation.h>
#include <CommonCrypto/CommonDigest.h>
#include <stdio.h>
#include <sys/stat.h>

// The cache holds Metal source produced by this build's shader translator.
// Change the directory version when changing its compiler, options or bindings.
static NSString *nfs_shader_path(const char *source, int stage) {
    const char *root = getenv("NFS_METAL_SHADER_DIRECTORY");
    const char *enabled = getenv("NFS_SHADER_CACHE");
    if (!root || !*root || (enabled && !strcmp(enabled, "0"))) return nil;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(source, (CC_LONG)strlen(source), digest);
    const char hex[] = "0123456789abcdef";
    char name[2 * CC_SHA256_DIGEST_LENGTH + 1];
    for (size_t i = 0; i < sizeof digest; ++i) {
        name[i * 2] = hex[digest[i] >> 4];
        name[i * 2 + 1] = hex[digest[i] & 15];
    }
    name[sizeof name - 1] = 0;
    return [NSString stringWithFormat:@"%s/%d-%s", root, stage, name];
}

static BOOL nfs_read_shader(NSString *path, char *out, size_t capacity) {
    if (!path) return NO;
    FILE *f = fopen(path.fileSystemRepresentation, "rb");
    if (!f) return NO;
    unsigned char expected[CC_SHA256_DIGEST_LENGTH], actual[CC_SHA256_DIGEST_LENGTH];
    struct stat st;
    BOOL valid = NO;
    if (!fstat(fileno(f), &st) && st.st_size > (off_t)sizeof expected &&
        (uint64_t)st.st_size - sizeof expected < capacity) {
        size_t n = (size_t)st.st_size - sizeof expected;
        if (fread(expected, 1, sizeof expected, f) == sizeof expected && fread(out, 1, n, f) == n) {
            CC_SHA256(out, (CC_LONG)n, actual);
            valid = memcmp(expected, actual, sizeof expected) == 0;
            if (valid) out[n] = 0;
        }
    }
    fclose(f);
    return valid;
}

static void nfs_store_shader(NSString *path, const char *msl) {
    if (!path) return;
    size_t n = strlen(msl);
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(msl, (CC_LONG)n, digest);
    NSMutableData *entry = [NSMutableData dataWithCapacity:sizeof digest + n];
    [entry appendBytes:digest length:sizeof digest];
    [entry appendBytes:msl length:n];
    static dispatch_queue_t queue;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        queue = dispatch_queue_create("org.nfsrecomp.shader-cache",
            dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_UTILITY, 0));
    });
    dispatch_async(queue, ^{
        [entry writeToFile:path options:NSDataWritingAtomic error:nil];
    });
}

static int nfs_translate_shader(const char *hlsl, int stage, char *msl, u32 capacity,
                                char *log, u32 log_size) {
    NSString *path = nfs_shader_path(hlsl, stage);
    if (nfs_read_shader(path, msl, capacity)) return 0;
    int rc = rsx_hlsl_to_msl(hlsl, stage, msl, capacity, log, log_size);
    if (rc == 0) nfs_store_shader(path, msl);
    return rc;
}
