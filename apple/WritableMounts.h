#pragma once
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

// PS3 services and raw syscalls must agree on the writable roots, including
// the bare mount used by stat(). Game saves live on HDD0 and caches on HDD1.
static inline int nfs_writable_path(const char *guest, char *out, size_t size) {
    if (!guest || !out || !size || strncmp(guest, "/dev_hdd", 8)) return 0;
    const char *setting;
    if (guest[8] == '0') setting = "PS3_HDD0_ROOT";
    else if (guest[8] == '1') setting = "NFS_CACHE_ROOT";
    else return 0;
    if (guest[9] && guest[9] != '/') return 0;
    const char *root = getenv(setting);
    if (!root || !*root) return 0;
    const char *rel = guest + 9;
    while (*rel == '/') ++rel;
    snprintf(out, size, "%s/%s", root, rel);
    for (char *p = out; *p; ++p) {
        if (*p == '\\') *p = '/';
    }
    return 1;
}

#include <unistd.h>
// Some disc dumps keep an ISO 9660 name's empty extension as a trailing dot
// ("initfs_Ps3.", Shift's UI/SUBTITLES). The game asks for the name without
// it, so a lookup that misses falls back to the dotted name when that exists.
static inline void nfs_stray_dot(char *out, size_t size) {
    size_t n = strlen(out);
    if (!n || n + 2 > size || out[n - 1] == '.' || out[n - 1] == '/') return;
    if (access(out, F_OK) == 0) return;
    out[n] = '.'; out[n + 1] = 0;
    if (access(out, F_OK) != 0) out[n] = 0;
}
