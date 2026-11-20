#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>

typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef pthread_mutex_t SRWLOCK;
#define SRWLOCK_INIT PTHREAD_MUTEX_INITIALIZER
#define AcquireSRWLockExclusive pthread_mutex_lock
#define ReleaseSRWLockExclusive pthread_mutex_unlock
#define GCM_OFFSET_TABLE_PAGES 4096u
#define GCM_OFFSET_TABLE_IO_ADDR 0x3000u
#define GCM_OFFSET_TABLE_EA_ADDR 0x5000u

static u16 s_io_address_table[65536], s_ea_address_table[65536];
static uint8_t guest[0x7000];
static unsigned writes;
static u32 invalidated_start;
static u64 invalidated_end;

static void gcm_discard_scanouts(u32 start, u64 end) {
    invalidated_start = start;
    invalidated_end = end;
}

static void vm_write16(u32 address, u16 value) {
    assert(address >= GCM_OFFSET_TABLE_IO_ADDR && address + 1 < sizeof guest);
    guest[address] = (uint8_t)(value >> 8);
    guest[address + 1] = (uint8_t)value;
    writes++;
}
static u16 entry(u32 address, u32 page) {
    return ((u16)guest[address + 2 * page] << 8) | guest[address + 2 * page + 1];
}

#include "offset_functions.inc"

int main(void) {
    gcm_reset_offset_tables();
    assert(invalidated_start == 0 && invalidated_end == (UINT64_C(1) << 32));
    populate_offset_table(0x40100000, 0x200000, 0x100001);
    assert(!writes);
    gcm_publish_offset_tables();
    assert(writes == 2 * GCM_OFFSET_TABLE_PAGES);
    assert(entry(GCM_OFFSET_TABLE_IO_ADDR, 0x401) == 2);
    assert(entry(GCM_OFFSET_TABLE_EA_ADDR, 3) == 0x402);
    gcm_publish_offset_tables();
    assert(writes == 2 * GCM_OFFSET_TABLE_PAGES);
    clear_offset_table(0x40100000, 0x200000, 0x100001);
    assert(invalidated_start == 0x200000 && invalidated_end == 0x400000);
    assert(entry(GCM_OFFSET_TABLE_IO_ADDR, 0x402) == 0xffff);
    assert(entry(GCM_OFFSET_TABLE_EA_ADDR, 3) == 0xffff);
    populate_offset_table(0x30100000, 0x200000, 1);
    assert(entry(GCM_OFFSET_TABLE_EA_ADDR, 2) == 0x301);
    assert(entry(GCM_OFFSET_TABLE_IO_ADDR, 0x301) == 2);
    assert(writes == 2 * GCM_OFFSET_TABLE_PAGES + 6);
    gcm_reset_offset_tables();
    gcm_publish_offset_tables();
    assert(entry(GCM_OFFSET_TABLE_EA_ADDR, 2) == 0xffff);
}
