/* Save, list and load the way Shift (BLES00682) does, against the patched
 * cellSaveData.c, with the game's callbacks played by host code that reads and
 * writes the guest structures (big endian, 32-bit pointers).
 *
 * Shift's boot log: AutoSave2 whose funcStat answers OK_LAST (a space probe),
 * ListLoad2 whose funcList answers OK_LAST, AutoLoad2, then FixedLoad2 that
 * reads HED-DATA (28 bytes) and USR-DATA (2140160 bytes), both secure files. */
#include "cellSaveData.c"
#include <sys/mman.h>

uint8_t *vm_base;
uint32_t ppu_vm_size;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
ps3_guest_caller_fn g_ps3_guest_caller;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void ps3_hle_register_ctx(uint32_t nid, const char *name, void (*fn)(ppu_context *))
{ (void)nid; (void)name; (void)fn; }

#define DIR_NAME   "BLES00682-NFS_SHIFT"
#define HED_SIZE   28u
#define USR_SIZE   2140160u
#define USERDATA   0x0FEF0000u

/* Guest addresses used by the fake game. */
enum {
    G_DIR = 0x00100000, G_PREFIX = 0x00100040, G_HED_NAME = 0x00100080, G_USR_NAME = 0x001000A0,
    G_SETBUF = 0x00110000, G_LISTBUF = 0x00120000, G_SETLIST = 0x00130000, G_PARAM = 0x00140000,
    G_FIXED_ENTRY = 0x00150000,
    G_HED_OUT = 0x00200000, G_USR_OUT = 0x00300000, G_HED_IN = 0x00600000, G_USR_IN = 0x00800000,
};

/* The callback OPDs the fake game registers. */
enum {
    OPD_STAT_PROBE = 0x01704B50, OPD_STAT_SAVE = 0x01704B60, OPD_FILE_SAVE = 0x01704B70,
    OPD_LIST = 0x01704AF0, OPD_STAT_LOAD = 0x01704AF8, OPD_FIXED = 0x01704B08,
    OPD_STAT_FIXED = 0x01704B18, OPD_FILE_LOAD = 0x01704B28, OPD_FILE_FAIL = 0x01704B38,
};

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __func__, __LINE__); \
    printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint32_t file_step, last_exc[8];
static int last_is_new = -1, expect_new;
static uint32_t usr_seed;

static void put_str(uint32_t ea, const char *s) { memcpy(vm_base + ea, s, strlen(s) + 1); }
static const char *str_at(uint32_t ea) { return (const char *)vm_base + ea; }
static void fill(uint32_t ea, uint32_t n, uint32_t seed)
{
    for (uint32_t i = 0; i < n; i++) vm_base[ea + i] = (uint8_t)((i * 2654435761u + seed) >> 13);
}

static void set_file_op(uint32_t set, uint32_t op, uint32_t name, uint32_t buf, uint32_t size)
{
    vm_write32(set + 0, op);
    vm_write32(set + 8, CELL_SAVEDATA_FILETYPE_SECUREFILE);
    memset(vm_base + set + 12, 0x5A, 16);
    vm_write32(set + 28, name);
    vm_write32(set + 32, 0);
    vm_write32(set + 36, size);
    vm_write32(set + 40, size);
    vm_write32(set + 44, buf);
}

static void check_userdata(uint32_t cb)
{
    CHECK(vm_read32(cb + 16) == USERDATA, "userdata 0x%08X not echoed", vm_read32(cb + 16));
}

static void fake_game(uint32_t opd, uint64_t a0, uint64_t a1, uint64_t a2, uint64_t a3,
                      uint64_t a4, uint64_t a5, uint64_t a6, uint64_t a7)
{
    (void)a3; (void)a4; (void)a5; (void)a6; (void)a7;
    const uint32_t cb = (uint32_t)a0, get = (uint32_t)a1, set = (uint32_t)a2;
    switch (opd) {
    case OPD_STAT_PROBE:
        check_userdata(cb);
        CHECK(vm_read32(get + 0) > 0, "no free space reported");
        vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_LAST);
        break;
    case OPD_STAT_SAVE:
        check_userdata(cb);
        last_is_new = (int)vm_read32(get + 4);
        CHECK(!strcmp(str_at(get + 32), DIR_NAME), "stat dir '%s'", str_at(get + 32));
        memset(vm_base + G_PARAM, 0, 1552);
        put_str(G_PARAM + 0, "NEED FOR SPEED SHIFT");
        put_str(G_PARAM + 128, "Career");
        put_str(G_PARAM + 256, "Profile and progress");
        vm_write32(G_PARAM + 1280, 0);
        vm_write32(set + 0, G_PARAM);
        vm_write32(set + 4, 1);             /* reCreateMode: NO_NOBROKEN */
        vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        break;
    case OPD_FILE_SAVE:
    case OPD_FILE_FAIL:
        check_userdata(cb);
        last_exc[file_step & 7] = vm_read32(get);
        if (file_step == 0) {
            set_file_op(set, CELL_SAVEDATA_FILEOP_WRITE, G_HED_NAME, G_HED_OUT, HED_SIZE);
            vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        } else if (file_step == 1 && opd == OPD_FILE_SAVE) {
            set_file_op(set, CELL_SAVEDATA_FILEOP_WRITE, G_USR_NAME, G_USR_OUT, USR_SIZE);
            vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        } else {
            vm_write32(cb, opd == OPD_FILE_FAIL ? (uint32_t)CELL_SAVEDATA_CBRESULT_ERR_FAILURE
                                                : CELL_SAVEDATA_CBRESULT_OK_LAST);
        }
        file_step++;
        break;
    case OPD_LIST: {
        check_userdata(cb);
        const uint32_t n = vm_read32(get + 4), list = vm_read32(get + 8);
        CHECK(vm_read32(get) == 1 && n == 1, "list dirNum=%u dirListNum=%u", vm_read32(get), n);
        CHECK(n && list && !strcmp(str_at(list), DIR_NAME), "listed '%s'", list ? str_at(list) : "");
        memset(vm_base + G_FIXED_ENTRY, 0, 48);
        put_str(G_FIXED_ENTRY, DIR_NAME);
        vm_write32(set + 8, 1);
        vm_write32(set + 12, G_FIXED_ENTRY);
        vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_LAST);
        break;
    }
    case OPD_STAT_LOAD:
        check_userdata(cb);
        last_is_new = (int)vm_read32(get + 4);
        vm_write32(cb, last_is_new ? (uint32_t)CELL_SAVEDATA_CBRESULT_ERR_NODATA
                                   : CELL_SAVEDATA_CBRESULT_OK_LAST);
        break;
    case OPD_FIXED: {
        check_userdata(cb);
        const uint32_t list = vm_read32(get + 8);
        CHECK(vm_read32(get) == 1 && vm_read32(get + 4) == 1 && list && !strcmp(str_at(list), DIR_NAME),
              "fixed list dirNum=%u listed=%u", vm_read32(get), vm_read32(get + 4));
        vm_write32(set + 0, G_DIR);
        vm_write32(set + 4, 0);
        vm_write32(set + 8, 0);
        vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        break;
    }
    case OPD_STAT_FIXED: {
        check_userdata(cb);
        last_is_new = (int)vm_read32(get + 4);
        CHECK(!last_is_new, "existing save reported as new");
        CHECK(!strcmp(str_at(get + 64), "NEED FOR SPEED SHIFT"), "title '%s'", str_at(get + 64));
        CHECK(!strcmp(str_at(get + 192), "Career"), "subtitle '%s'", str_at(get + 192));
        const uint32_t num = vm_read32(get + 1628), listed = vm_read32(get + 1632), files = vm_read32(get + 1636);
        CHECK(num == 2 && listed == 2 && files, "fileNum=%u fileListNum=%u", num, listed);
        int hed = 0, usr = 0;
        for (uint32_t i = 0; files && i < listed; i++) {
            const uint32_t e = files + i * 56;
            const uint64_t size = ((uint64_t)vm_read32(e + 8) << 32) | vm_read32(e + 12);
            const char *name = str_at(e + 40);
            CHECK(vm_read32(e) == CELL_SAVEDATA_FILETYPE_SECUREFILE, "%s type %u", name, vm_read32(e));
            if (!strcmp(name, "HED-DATA")) { hed = 1; CHECK(size == HED_SIZE, "HED-DATA size %llu", (unsigned long long)size); }
            if (!strcmp(name, "USR-DATA")) { usr = 1; CHECK(size == USR_SIZE, "USR-DATA size %llu", (unsigned long long)size); }
        }
        CHECK(hed && usr, "file list missed HED-DATA or USR-DATA");
        vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        break;
    }
    case OPD_FILE_LOAD:
        check_userdata(cb);
        last_exc[file_step & 7] = vm_read32(get);
        if (file_step == 0) {
            set_file_op(set, CELL_SAVEDATA_FILEOP_READ, G_HED_NAME, G_HED_IN, HED_SIZE);
            vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        } else if (file_step == 1) {
            set_file_op(set, CELL_SAVEDATA_FILEOP_READ, G_USR_NAME, G_USR_IN, USR_SIZE);
            vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_NEXT);
        } else {
            vm_write32(cb, CELL_SAVEDATA_CBRESULT_OK_LAST);
        }
        file_step++;
        break;
    default:
        CHECK(0, "unexpected guest call 0x%08X", opd);
    }
}

#define P(ea) ((void *)(uintptr_t)(ea))

static s32 auto_save(uint32_t stat, uint32_t file)
{
    file_step = 0;
    memset(last_exc, 0xFF, sizeof last_exc);
    return cellSaveDataAutoSave2(0, P(G_DIR), 0, P(G_SETBUF), (CellSaveDataStatCallback)P(stat),
                                 (CellSaveDataFileCallback)P(file), 0, P(USERDATA));
}

static s32 fixed_load(void)
{
    file_step = 0;
    memset(last_exc, 0xFF, sizeof last_exc);
    memset(vm_base + G_HED_IN, 0, HED_SIZE);
    memset(vm_base + G_USR_IN, 0, USR_SIZE);
    return cellSaveDataFixedLoad2(0, P(G_SETLIST), P(G_SETBUF), (CellSaveDataFixedCallback)P(OPD_FIXED),
                                  (CellSaveDataStatCallback)P(OPD_STAT_FIXED),
                                  (CellSaveDataFileCallback)P(OPD_FILE_LOAD), 0, P(USERDATA));
}

static int same(uint32_t a, uint32_t b, uint32_t n) { return !memcmp(vm_base + a, vm_base + b, n); }

int main(int argc, char **argv)
{
    if (argc < 2) return 2;
    vm_base = mmap(NULL, 1ull << 32, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0);
    if (vm_base == MAP_FAILED) return 3;
    ppu_vm_size = 0xFFFFFFFFu;
    g_ps3_guest_caller = fake_game;
    char root[1024], dir[1100], path[1200];
    snprintf(root, sizeof root, "%s/home/00000001/savedata", argv[1]);
    snprintf(dir, sizeof dir, "%s/" DIR_NAME, root);
    setenv("SAVEDATA_ROOT", root, 1);

    put_str(G_DIR, DIR_NAME);
    put_str(G_PREFIX, "BLES00682");
    put_str(G_HED_NAME, "HED-DATA");
    put_str(G_USR_NAME, "USR-DATA");
    vm_write32(G_SETBUF + 0, 4);              /* dirListMax */
    vm_write32(G_SETBUF + 4, 8);              /* fileListMax */
    vm_write32(G_SETBUF + 32, 4 * 48);        /* bufSize */
    vm_write32(G_SETBUF + 36, G_LISTBUF);
    vm_write32(G_SETLIST + 0, 0);
    vm_write32(G_SETLIST + 4, 0);
    vm_write32(G_SETLIST + 8, G_PREFIX);
    fill(G_HED_OUT, HED_SIZE, 7);
    fill(G_USR_OUT, USR_SIZE, usr_seed = 11);

    /* First boot: no save yet. The game is told the data is new. */
    s32 rc = cellSaveDataAutoLoad2(0, P(G_DIR), 0, P(G_SETBUF), (CellSaveDataStatCallback)P(OPD_STAT_LOAD),
                                   (CellSaveDataFileCallback)P(OPD_FILE_LOAD), 0, P(USERDATA));
    CHECK(rc == CELL_OK && last_is_new == 1, "first AutoLoad2 rc=0x%X isNew=%d", rc, last_is_new);

    /* Space probe: OK_LAST from funcStat writes nothing. */
    rc = auto_save(OPD_STAT_PROBE, OPD_FILE_SAVE);
    CHECK(rc == CELL_OK, "probe rc=0x%X", rc);
    CHECK(file_step == 0, "probe ran the file callback");
    CHECK(!dir_has_save(dir), "probe made a save");

    /* The real save. */
    rc = auto_save(OPD_STAT_SAVE, OPD_FILE_SAVE);
    CHECK(rc == CELL_OK, "save rc=0x%X", rc);
    CHECK(last_is_new == 1, "first save not reported as new");
    CHECK(file_step == 3, "file callback ran %u times", file_step);
    CHECK(last_exc[0] == 0 && last_exc[1] == HED_SIZE && last_exc[2] == USR_SIZE,
          "excSize %u %u %u", last_exc[0], last_exc[1], last_exc[2]);
    snprintf(path, sizeof path, "%s/USR-DATA", dir);
    struct stat st;
    CHECK(stat(path, &st) == 0 && st.st_size == USR_SIZE, "USR-DATA on disk");
    snprintf(path, sizeof path, "%s/PARAM.SFO", dir);
    FILE *sfo = fopen(path, "rb");
    char line[256] = "";
    if (sfo) { fgets(line, sizeof line, sfo); fclose(sfo); }
    CHECK(!strncmp(line, "TITLE=NEED FOR SPEED SHIFT", 26), "PARAM.SFO '%s'", line);

    /* Next boot: ListLoad2 probe, AutoLoad2, FixedLoad2 reads both files back. */
    rc = cellSaveDataListLoad2(0, P(G_SETLIST), P(G_SETBUF), (CellSaveDataListCallback)P(OPD_LIST),
                               (CellSaveDataStatCallback)P(OPD_STAT_LOAD),
                               (CellSaveDataFileCallback)P(OPD_FILE_LOAD), 0, P(USERDATA));
    CHECK(rc == CELL_OK, "ListLoad2 rc=0x%X", rc);
    rc = cellSaveDataAutoLoad2(0, P(G_DIR), 0, P(G_SETBUF), (CellSaveDataStatCallback)P(OPD_STAT_LOAD),
                               (CellSaveDataFileCallback)P(OPD_FILE_LOAD), 0, P(USERDATA));
    CHECK(rc == CELL_OK && last_is_new == 0, "AutoLoad2 rc=0x%X isNew=%d", rc, last_is_new);
    rc = fixed_load();
    CHECK(rc == CELL_OK, "FixedLoad2 rc=0x%X", rc);
    CHECK(file_step == 3 && last_exc[1] == HED_SIZE && last_exc[2] == USR_SIZE,
          "load steps %u exc %u %u", file_step, last_exc[1], last_exc[2]);
    CHECK(same(G_HED_IN, G_HED_OUT, HED_SIZE), "HED-DATA bytes differ");
    CHECK(same(G_USR_IN, G_USR_OUT, USR_SIZE), "USR-DATA bytes differ");

    /* A later save (after a race) overwrites the same files. */
    fill(G_USR_OUT, USR_SIZE, usr_seed = 99);
    rc = auto_save(OPD_STAT_SAVE, OPD_FILE_SAVE);
    CHECK(rc == CELL_OK && last_is_new == 0, "second save rc=0x%X isNew=%d", rc, last_is_new);
    rc = fixed_load();
    CHECK(rc == CELL_OK && same(G_USR_IN, G_USR_OUT, USR_SIZE), "second save not read back (rc=0x%X)", rc);

    /* A save the game abandons part-way reports the failure. */
    rc = auto_save(OPD_STAT_SAVE, OPD_FILE_FAIL);
    CHECK(rc == CELL_SAVEDATA_ERROR_CBRESULT, "failed save rc=0x%X", rc);

    printf("%s (%d failures)\n", failures ? "FAILED" : "OK", failures);
    return failures ? 1 : 0;
}
