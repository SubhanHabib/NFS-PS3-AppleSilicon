/* Firmware calls that only the later titles import: Shift, Hot Pursuit, Most
 * Wanted (2012) and Rivals. ProStreet, Carbon and Undercover import none of
 * these NIDs (checked against their import tables), so they are unaffected.
 *
 * An unregistered import returns CELL_OK. For an online, music, search, voice,
 * advert or keyboard service that is wrong: the title then waits for a callback
 * or reads an out-parameter that never arrives. These report the service as
 * unavailable, so each game takes the path it takes on a console that is
 * offline or has no such device. Fibers and job queues need real
 * implementations and are not here; Taskset2 is in Taskset2.c.
 *
 * PRX loading: Rivals loads Engine.BuildInfo_Ps3_retail.sprx, and only uses it
 * if sys_prx_load_module and sys_prx_start_module both succeed. Otherwise it
 * keeps its built-in build-info object. The runtime cannot load a PRX, and a
 * faked CELL_OK made Rivals store a null object and call through it. */
#include <stdint.h>

typedef uint64_t (*nfs_hle_fn)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
extern void ps3_hle_register(uint32_t nid, const char *name, void *handler);
extern int32_t cellSpursInitializeWithAttribute(void *spurs, const void *attr);

#define ERR(code) ((uint64_t)(int64_t)(int32_t)(code))

static uint64_t ok(void) { return 0; }
static uint64_t np_offline(void) { return ERR(0x8002AA0C); }          /* SCE_NP_ERROR_OFFLINE */
static uint64_t commerce_offline(void) { return ERR(0x80024401); }    /* SCE_NP_COMMERCE2_ERROR_NOT_INITIALIZED (libs/network/sceNpCommerce2.h) */
static uint64_t music_unavailable(void) { return ERR(0x8002C1FF); }   /* CELL_MUSIC2_ERROR_GENERIC */
static uint64_t search_unavailable(void) { return ERR(0x8002C8FF); }  /* CELL_SEARCH_ERROR_GENERIC */
static uint64_t celp8_unavailable(void) { return ERR(0x806140A1); }   /* CELL_CELP8ENC_ERROR_FAILED */
static uint64_t celp_unavailable(void) { return ERR(0x80614001); }    /* CELL_CELPENC_ERROR_FAILED */
static uint64_t jpgenc_unavailable(void) { return ERR(0x80611104); }  /* CELL_JPGENC_ERROR_NOT_SUPPORTED (libs/codec/cellJpgEnc.h) */
static uint64_t ads_unavailable(void) { return ERR(0x8001003F); }     /* no advert service */
static uint64_t kb_no_device(void) { return ERR(0x80121205); }        /* CELL_KB_ERROR_NO_DEVICE */
static uint64_t not_patch(void) { return ERR(0x8002CB27); }           /* CELL_GAME_ERROR_NOTPATCH: booted from disc */
static uint64_t prx_unavailable(void) { return ERR(0x8001112E); }     /* CELL_PRX_ERROR_UNKNOWN_MODULE */

/* The 2012 engine starts SPURS through the newer entry. Its attribute layout
 * is the one cellSpursInitializeWithAttribute reads (nSpus, priorities, name
 * prefix); the extra CellSpurs2 space is not used by the runtime. */
static uint64_t spurs_initialize2(uint64_t spurs, uint64_t attr)
{
    return ERR(cellSpursInitializeWithAttribute((void *)(uintptr_t)spurs, (const void *)(uintptr_t)attr));
}

static const struct { uint32_t nid; const char *name; void *fn; } later_titles[] = {
    {0x8297F1ECu, "sceNpManagerRequestTicket2", np_offline},
    {0x442381F7u, "sceNpManagerSubSignin", np_offline},
    {0xA1709ABDu, "sceNpManagerGetEntitlementById", np_offline},
    {0xB66D1C46u, "sceNpManagerGetEntitlementIdList", np_offline},
    {0xBDC07FD5u, "sceNpManagerGetNetworkTime", np_offline},
    {0xFF0A2378u, "sceNpLookupUserProfileAsync", np_offline},
    {0xBF9EEA93u, "sceNpLookupAvatarImageAsync", np_offline},
    {0x01FBBC9Bu, "sceNpBasicSendMessageGui", np_offline},
    {0xBE81C71Cu, "sceNpBasicSetPresenceDetails", np_offline},
    {0x5E849303u, "sceNpBasicSetPresenceDetails2", np_offline},
    {0x64A704CCu, "sceNpBasicRecvMessageAttachmentLoad", np_offline},
    {0x806960ABu, "sceNpBasicRecvMessageCustom", np_offline},
    {0xBCDBB2ABu, "sceNpBasicAddPlayersHistoryAsync", np_offline},
    {0x260CAEDDu, "sceNpBasicGetFriendPresenceByNpId2", np_offline},
    {0x6CA9EFD4u, "sceNpCommerce2DoDlListStartAsync", commerce_offline},
    {0x410D42BEu, "sceNpCommerce2DoDlListFinishAsync", commerce_offline},
    {0x7370D8D0u, "sceNpCommerce2GetCategoryContentsCreateReq", commerce_offline},
    {0x972AB46Cu, "sceNpCommerce2GetContentInfo", commerce_offline},
    {0x9825A0FCu, "sceNpCommerce2DoProductBrowseStartAsync", commerce_offline},
    {0xB23E3BD1u, "sceNpCommerce2DoProductBrowseFinishAsync", commerce_offline},
    {0x9D9CB96Bu, "sceNpCommerce2DestroyGetCategoryContentsResult", commerce_offline},
    {0xA5A863FEu, "sceNpCommerce2SetBGDLAvailability", commerce_offline},
    {0x3D627D81u, "sceNpCommerce2GetBGDLAvailability", commerce_offline},
    {0xDE7AB33Du, "sceNpCommerce2DoProductCodeStartAsync", commerce_offline},
    {0xA9F945B3u, "sceNpCommerce2DoProductCodeFinishAsync", commerce_offline},
    {0xD8A473A3u, "sceNpCommerce2InitGetCategoryContentsResult", commerce_offline},
    {0xE51A4944u, "sceNpCommerce2GetGameProductInfoFromContentInfo", commerce_offline},
    {0xFC216890u, "sceNpCommerce2GetCategoryInfoFromContentInfo", commerce_offline},
    {0x9CDE07CCu, "sceNpCommerce2GetProductInfoListStart", commerce_offline},
    {0x146618DFu, "sceNpCommerce2GetProductInfoListGetResult", commerce_offline},
    {0xBE50B11Eu, "cellMusicInitialize2", music_unavailable},
    {0x2BDC5D6Bu, "cellMusicSetSelectionContext2", music_unavailable},
    {0x4014C246u, "cellMusicSetVolume2", music_unavailable},
    {0x98947A6Eu, "cellMusicSetPlaybackCommand2", music_unavailable},
    {0x648B7611u, "cellMusicGetPlaybackStatus2", music_unavailable},
    {0x6674DE2Du, "cellMusicGetContentsId2", music_unavailable},
    {0xC81CCF8Au, "cellSearchInitialize", search_unavailable},
    {0x0A4C8295u, "cellSearchStartListSearch", search_unavailable},
    {0x3B210319u, "cellSearchGetContentInfoByOffset", search_unavailable},
    {0x9663A44Bu, "cellSearchGetContentInfoByContentId", search_unavailable},
    {0x025CE169u, "cellSearchGetMusicSelectionContext", search_unavailable},
    {0x7BE4DC31u, "cellMusicFinalize2", ok},
    {0x774033D6u, "cellSearchEnd", ok},
    {0xBFAB7616u, "cellSearchFinalize", ok},
    {0x000E53CCu, "sceNpManagerSubSignout", ok},
    {0x2D677E0Cu, "cellCelp8EncQueryAttr", celp8_unavailable},
    {0x2EB6EFEEu, "cellCelp8EncOpen", celp8_unavailable},
    {0xCD48AD62u, "cellCelp8EncOpenEx", celp8_unavailable},
    {0x0F6AB57Bu, "cellCelp8EncStart", celp8_unavailable},
    {0x2099F86Eu, "cellCelp8EncEncodeFrame", celp8_unavailable},
    {0x29DA1EA6u, "cellCelp8EncWaitForOutput", celp8_unavailable},
    {0x48C5020Du, "cellCelp8EncGetAu", celp8_unavailable},
    {0xBBBC2C1Cu, "cellCelp8EncEnd", celp8_unavailable},
    {0xFD2566B4u, "cellCelp8EncClose", celp8_unavailable},
    {0x9EB084DBu, "cellCelpEncOpenEx", celp_unavailable},
    {0xA4BFAE51u, "cellJpgEncOpen", jpgenc_unavailable},
    {0x2AE79BE8u, "cellJpgEncWaitForInput", jpgenc_unavailable},
    {0x636DC89Eu, "cellJpgEncEncodePicture2", jpgenc_unavailable},
    {0x9B4E3A74u, "cellJpgEncWaitForOutput", jpgenc_unavailable},
    {0x4262E880u, "cellJpgEncGetStreamInfo", jpgenc_unavailable},
    {0x969FC5F7u, "cellJpgEncClose", jpgenc_unavailable},
    {0xFF0A21B7u, "cellKbRead", kb_no_device},
    {0xCE4374F6u, "cellGamePatchCheck", not_patch},
    {0x26090058u, "sys_prx_load_module", prx_unavailable},
    {0x9F18429Du, "sys_prx_start_module", prx_unavailable},
    {0x889864B4u, "libad_async.0x889864B4", ads_unavailable},
    {0x42FDBDFBu, "libad_async.0x42FDBDFB", ads_unavailable},
    {0x44946174u, "sceAdAsyncOpenContext", ads_unavailable},
    {0x48B4DA2Fu, "libad_async.0x48B4DA2F", ads_unavailable},
    {0x7A7A1ED3u, "sceAdAsyncConnectContext", ads_unavailable},
    {0x853E785Du, "libad_async.0x853E785D", ads_unavailable},
    {0x9FD61D8Eu, "sceAdAsyncFlushReports", ads_unavailable},
    {0xA8096B3Eu, "libad_async.0xA8096B3E", ads_unavailable},
    {0xCF1CBCF5u, "sceAdAsyncCloseContext", ads_unavailable},
    {0x03C1A02Fu, "libad_core.0x03C1A02F", ads_unavailable},
    {0x260DB83Du, "libad_core.0x260DB83D", ads_unavailable},
    {0x6AE5A677u, "libad_core.0x6AE5A677", ads_unavailable},
    {0x9104F4BEu, "libad_core.0x9104F4BE", ads_unavailable},
    {0x9AE33D35u, "libad_core.0x9AE33D35", ads_unavailable},
    {0xA642E894u, "libad_core.0xA642E894", ads_unavailable},
    {0xAC495EB8u, "sceAdGetAssetInfo", ads_unavailable},
    {0xB00B4A26u, "libad_core.0xB00B4A26", ads_unavailable},
    {0xB35EA795u, "libad_core.0xB35EA795", ads_unavailable},
    {0xD1ADA7AEu, "sceAdCloseContext", ads_unavailable},
    {0xDFA9D08Du, "sceAdGetSpaceInfo", ads_unavailable},
    {0xE73C90BAu, "sceAdGetConnectionInfo", ads_unavailable},
    {0x30AA96C4u, "cellSpursInitializeWithAttribute2", spurs_initialize2},
};

__attribute__((constructor)) static void nfs_register_later_titles(void)
{
    for (unsigned i = 0; i < sizeof later_titles / sizeof later_titles[0]; ++i)
        ps3_hle_register(later_titles[i].nid, later_titles[i].name, later_titles[i].fn);
}
