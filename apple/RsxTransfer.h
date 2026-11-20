#ifndef NFS_RSX_TRANSFER_H
#define NFS_RSX_TRANSFER_H

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define NFS_RSX_LOCAL_DMA UINT32_C(0xfeed0000)
#define NFS_RSX_MAIN_DMA  UINT32_C(0xfeed0001)

typedef struct {
    uint32_t input_dma, output_dma, input, output;
    int32_t input_pitch, output_pitch;
    uint32_t columns, rows, format;
} NfsRsxTransfer;

/* Return a host pointer and the number of consecutive mapped bytes from offset. */
typedef uint8_t *(*NfsRsxMap)(uint32_t dma, uint32_t offset, uint32_t *available);

static inline int nfs_rsx_dma(uint32_t handle)
{
    return handle == NFS_RSX_LOCAL_DMA || handle == NFS_RSX_MAIN_DMA;
}

static inline int nfs_rsx_m2mf_format(uint32_t format)
{
    unsigned input = format & 255, output = format >> 8;
    return input >= 1 && input <= 4 && output >= 1 && output <= 4;
}

/* Cover every byte addressed by the transfer, including rows with a negative pitch. */
static inline int nfs_rsx_extent(uint32_t offset, int32_t pitch, uint32_t rows,
                                 uint32_t columns, uint32_t step, int64_t *lo, int64_t *hi)
{
    int64_t last = (int64_t)offset + (int64_t)pitch * (rows - 1);
    *lo = last < offset ? last : offset;
    int64_t row = last > offset ? last : offset;
    if (*lo < 0 || row > UINT32_MAX) return 0;
    *hi = row + (uint64_t)(columns - 1) * step + 1;
    return *hi <= (INT64_C(1) << 32);
}

static inline int nfs_rsx_m2mf_copy(const NfsRsxTransfer *t, NfsRsxMap map)
{
    uint32_t steps[2] = {t->format & 255, t->format >> 8};
    uint32_t dma[2] = {t->input_dma, t->output_dma};
    uint32_t start[2] = {t->input, t->output};
    int32_t pitch[2] = {t->input_pitch, t->output_pitch};
    int64_t low[2], high[2];
    if (!nfs_rsx_dma(dma[0]) || !nfs_rsx_dma(dma[1]) ||
        !t->columns || !t->rows || !nfs_rsx_m2mf_format(t->format)) return 0;
    for (unsigned i = 0; i < 2; ++i)
        if (!nfs_rsx_extent(start[i], pitch[i], t->rows, t->columns, steps[i],
                            &low[i], &high[i])) return 0;

    int overlap = dma[0] == dma[1] && low[0] < high[1] && low[1] < high[0];
    size_t bytes = (size_t)t->rows * t->columns;
    if (bytes / t->rows != t->columns) return 0;
    uint8_t *saved = overlap ? malloc(bytes) : NULL;
    if (overlap && !saved) return 0;

    /* Resolve each IO page separately. Consecutive RSX pages can map disjoint host pages.
       The first pass validates both mappings and preserves the input of overlapping moves. */
    for (unsigned pass = 0; pass < 2; ++pass) {
        for (uint32_t y = 0; y < t->rows; ++y) {
            uint32_t row[2] = {start[0] + (uint32_t)((int64_t)pitch[0] * y),
                               start[1] + (uint32_t)((int64_t)pitch[1] * y)};
            uint32_t x = 0;
            while (x < t->columns) {
                uint8_t *ptr[2];
                uint32_t count = t->columns - x;
                for (unsigned i = 0; i < 2; ++i) {
                    uint32_t available = 0;
                    ptr[i] = map(dma[i], row[i] + x * steps[i], &available);
                    if (!ptr[i] || !available) { free(saved); return 0; }
                    uint32_t span = (available - 1) / steps[i] + 1;
                    if (count > span) count = span;
                }
                uint8_t *tmp = saved ? saved + (size_t)y * t->columns + x : NULL;
                if (!pass && tmp) {
                    for (uint32_t j = 0; j < count; ++j) tmp[j] = ptr[0][j * steps[0]];
                } else if (pass) {
                    if (steps[1] == 1 && (tmp || steps[0] == 1))
                        memmove(ptr[1], tmp ? tmp : ptr[0], count);
                    else
                        for (uint32_t j = 0; j < count; ++j)
                            ptr[1][j * steps[1]] = tmp ? tmp[j] : ptr[0][j * steps[0]];
                }
                x += count;
            }
        }
    }
    free(saved);
    return 1;
}
#endif
