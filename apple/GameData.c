#include "GameData.h"
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef struct {
    uint16_t key, format;
    uint32_t used, capacity, start;
} PsfEntry;

_Static_assert(sizeof(PsfEntry) == 16, "PSF index entry layout");
_Static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "Apple Silicon PSF host byte order");

static int append_string(unsigned char *file, const char *key, const char *value, size_t limit,
                         uint32_t key_base, uint32_t data_base, unsigned *count, unsigned *keys, unsigned *bytes) {
    size_t used = strnlen(value, limit);
    if (used == limit) return 0;
    PsfEntry entry = { *keys, 0x0204, (uint32_t)used + 1, (uint32_t)((limit + 3) & ~3u), *bytes };
    memcpy(file + 20 + 16 * (*count)++, &entry, sizeof(entry));
    memcpy(file + key_base + *keys, key, strlen(key) + 1);
    memcpy(file + data_base + *bytes, value, used);
    *keys += (unsigned)strlen(key) + 1;
    *bytes += entry.capacity;
    return 1;
}

static int save_metadata(const char *path, const uint8_t *param) {
    /* 25 entries at most: category, parental level, title, 20 localized titles,
     * title ID and version. The fixed space for the key table is zero padded. */
    uint8_t file[4096] = {0};
    uint32_t header[] = {0x46535000, 0x101, 20 + 25 * 16, 20 + 25 * 16 + 256, 0};
    unsigned count = 0, keys = 0, bytes = 0;
    if (!append_string(file, "CATEGORY", "GD", 4, header[2], header[3], &count, &keys, &bytes)) return 0;
    PsfEntry level = { keys, 0x0404, 4, 4, bytes };
    memcpy(file + 20 + count++ * 16, &level, sizeof(level));
    memcpy(file + header[2] + keys, "PARENTAL_LEVEL", sizeof("PARENTAL_LEVEL"));
    keys += sizeof("PARENTAL_LEVEL");
    for (int i = 0; i < 4; i++) file[header[3] + bytes + i] = param[0xa94 + 3 - i];
    bytes += 4;
    if (!append_string(file, "TITLE", (const char *)param, 128, header[2], header[3], &count, &keys, &bytes)) return 0;
    for (unsigned i = 0; i < 20; i++) {
        const char *title = (const char *)param + 128 * (i + 1);
        if (!title[0]) continue;
        char key[12];
        snprintf(key, sizeof(key), "TITLE_%02u", i);
        if (!append_string(file, key, title, 128, header[2], header[3], &count, &keys, &bytes)) return 0;
    }
    if (!append_string(file, "TITLE_ID", (const char *)param + 0xa80, 10, header[2], header[3], &count, &keys, &bytes) ||
        !append_string(file, "VERSION", (const char *)param + 0xa8c, 6, header[2], header[3], &count, &keys, &bytes)) return 0;
    header[4] = count;
    memcpy(file, header, sizeof(header));
    char temp[PATH_MAX];
    int len = snprintf(temp, sizeof temp, "%s.XXXXXX", path);
    if (len < 0 || (size_t)len >= sizeof temp) return 0;
    int fd = mkstemp(temp);
    if (fd < 0) return 0;
    FILE *stream = fdopen(fd, "wb");
    int ok = 0;
    if (stream) {
        const size_t size = header[3] + bytes;
        ok = fwrite(file, 1, size, stream) == size;
        if (fclose(stream) != 0) ok = 0;
    } else close(fd);
    if (ok && rename(temp, path) == 0) return 1;
    unlink(temp);
    return 0;
}

static int load_metadata(const char *path, uint8_t *param) {
    FILE *stream = fopen(path, "rb");
    if (!stream) return 0;
    uint8_t file[8192];
    size_t n = fread(file, 1, sizeof file, stream);
    fclose(stream);
    if (n < 20) return 0;
    uint32_t header[5];
    memcpy(header, file, sizeof header);
    if (header[0] != 0x46535000 || header[2] > header[3] || header[3] > n ||
        header[2] < 20 || header[4] > (header[2] - 20) / 16) return 0;
    for (uint32_t i = 0; i < header[4]; i++) {
        PsfEntry entry;
        memcpy(&entry, file + 20 + i * 16, sizeof entry);
        if (entry.key >= header[3] - header[2] || entry.start > n - header[3] ||
            entry.used > n - header[3] - entry.start) return 0;
        const char *key = (const char *)file + header[2] + entry.key;
        if (!memchr(key, 0, header[3] - header[2] - entry.key)) return 0;
        const uint8_t *value = file + header[3] + entry.start;
        if (!strcmp(key, "PARENTAL_LEVEL") && entry.format == 0x0404 && entry.used == 4) {
            for (int j = 0; j < 4; j++) param[0xa94 + j] = value[3-j];
        }
        if (entry.format != 0x0204 || !entry.used) continue;
        size_t offset, size;
        if (!strcmp(key, "TITLE")) { offset = 0; size = 128; }
        else if (!strcmp(key, "TITLE_ID")) { offset = 0xa80; size = 10; }
        else if (!strcmp(key, "VERSION")) { offset = 0xa8c; size = 6; }
        else if (strlen(key) == 8 && !memcmp(key, "TITLE_", 6) &&
                 key[6] >= '0' && key[6] <= '1' && key[7] >= '0' && key[7] <= '9') {
            offset = 128 * (1 + (key[6] - '0') * 10 + key[7] - '0'); size = 128;
        } else continue;
        size_t used = strnlen((const char *)value, entry.used);
        if (used >= size || used == entry.used) return 0;
        memcpy(param + offset, value, used + 1);
    }
    return 1;
}

int nfs_game_data_metadata(const char *directory, uint8_t *param, int write_file) {
    char path[PATH_MAX];
    int len = snprintf(path, sizeof path, "%s/PARAM.SFO", directory);
    if (len < 0 || (size_t)len >= sizeof path) return 0;
    return write_file ? save_metadata(path, param) : load_metadata(path, param);
}

int32_t nfs_game_data_size(const char *directory) {
    DIR *dir = opendir(directory);
    if (!dir) return 0;
    int64_t total = 0;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        char path[PATH_MAX];
        int len = snprintf(path, sizeof path, "%s/%s", directory, entry->d_name);
        struct stat st;
        if (len < 0 || (size_t)len >= sizeof path || lstat(path, &st)) continue;
        if (S_ISREG(st.st_mode)) total += ((int64_t)st.st_size + 1023) / 1024;
        if (S_ISDIR(st.st_mode)) total += nfs_game_data_size(path);
        if (total >= INT32_MAX) { total = INT32_MAX; break; }
    }
    closedir(dir);
    return (int32_t)total;
}
