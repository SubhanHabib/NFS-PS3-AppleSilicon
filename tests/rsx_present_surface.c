#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef uint32_t u32;
#define ENG_INVALID UINT32_MAX
#define ENG_TRACING() 0

typedef struct { u32 location, offset, width, height; int valid; } eng_display_buffer;
typedef struct { u32 location, offset, w, h, handle; } Surface;
static struct {
    u32 width, height, n_surfaces, frames, last_present_surface, guest_draws, last_guest_draws;
    int ready;
    Surface surfaces[3];
    eng_display_buffer display_buffers[8];
    struct Backend { void *user; void (*present)(void *, u32); } *be;
} g;
static u32 current_target, drawable_presents, flushes, last_handle;
static u32 eng_current_surface(void) { return current_target; }
static void eng_trace_pass_boundary(int force) { (void)force; }
static void eng_dump_surfaces(void) {}
static void eng_trace_tick(u32 n) { (void)n; }
static void eng_geo_frame(void) {}
static void eng_tcs_frame(void) {}
static void eng_gcs_frame(void) {}
static void eng_rscale_take_request(void) {}
static void present(void *user, u32 handle)
{
    (void)user;
    if (handle) { ++drawable_presents; last_handle = handle; }
    else ++flushes;
}

#include "present_surface.inc"

int main(void)
{
    struct Backend backend = {.present = present};
    g.be = &backend;
    g.ready = 1;
    g.width = 1280;
    g.height = 720;
    g.surfaces[0] = (Surface){.w = 1600, .h = 1600, .handle = 1};
    g.surfaces[1] = (Surface){.w = 1280, .h = 720, .offset = 0x100000, .handle = 2};
    g.n_surfaces = 2;
    current_target = 0;
    eng_present(0);
    assert(drawable_presents == 0 && flushes == 1);
    current_target = 1;
    eng_present(0);
    assert(drawable_presents == 1 && last_handle == 2);

    g.display_buffers[0] = (eng_display_buffer){.valid = 1, .offset = 0x100000};
    g.display_buffers[1] = (eng_display_buffer){.valid = 1, .offset = 0x500000};
    current_target = 0;
    eng_present(1);
    eng_present(2);
    assert(drawable_presents == 1 && flushes == 3 && g.frames == 1);
    eng_present(0);
    assert(drawable_presents == 2 && last_handle == 2);
    g.surfaces[2] = (Surface){.w = 1280, .h = 720, .offset = 0x500000, .handle = 3};
    g.n_surfaces = 3;
    eng_present(1);
    assert(drawable_presents == 3 && last_handle == 3);
}
