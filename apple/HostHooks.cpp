#include "ppu_recomp.h"
#include <cstdint>

// Optional checkpoint instrumentation in the reference fork. This port uses the
// game's own save APIs; there is no host save-state session.
extern "C" {
int g_ss_on = 0;
void ppu_ss_point(ppu_context*, int, uint32_t) {}
int ps3_stdout_immediate() { return 1; }
}
