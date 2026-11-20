#include "spu_recomp.h"
#include <assert.h>
#include <string.h>

_Thread_local uint32_t example_delta;
void example_rc_spu_func_00000080(spu_context *);
void example_rc_spu_func_00000100(spu_context *);
static const void *const *registered;

void spu_rc_add_pairs(const void *const *pairs, unsigned count) {
    assert(count == 2);
    registered = pairs;
}

int main(void) {
    static spu_context baseline, cached;
    assert(registered && registered[0] == (const void *)example_spu_func_00000080);
    assert(registered[1] == (const void *)example_rc_spu_func_00000080);
    assert(registered[2] == (const void *)example_spu_func_00000100);
    assert(registered[3] == (const void *)example_rc_spu_func_00000100);
    for (unsigned origin = 0; origin < 0x30000; origin += 128) {
        example_delta = origin;
        baseline.gpr[6]._u32[0] = origin / 128;
        cached = baseline;
        example_spu_func_00000080(&baseline);
        example_rc_spu_func_00000080(&cached);
        assert(!memcmp(&baseline, &cached, sizeof baseline));
        assert(cached.pc == origin + 0x100);
        assert(cached.gpr[8]._u32[0] == origin / 128 + 11);
    }
    return 0;
}
