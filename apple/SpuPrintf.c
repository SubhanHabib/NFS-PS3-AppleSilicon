/* SPU printf for SPURS code (jobs and tasks).
 *
 * The SPU side of spu_printf, as in Shift's job binaries:
 *   1. store r4 to r19 (the format and up to 15 arguments) at sp - 0x100,
 *   2. write that local store address to the outbound mailbox,
 *   3. write the event word (port 1, data 0) to the outbound interrupt mailbox,
 *   4. read the inbound mailbox: the send result, nonzero means failed,
 *   5. read the inbound mailbox again: printf's return value.
 *
 * On the console a PPU handler reads the arguments from local store, prints,
 * and writes both words back to the SPU's inbound mailbox. Here SPURS code has
 * no SPU thread to write to: the runtime hands the event to the queue Shift
 * attached to SPURS port 1, Shift's handler calls sys_spu_thread_write_spu_mb,
 * finds no thread, and the job waits on its inbound mailbox forever. Shift's
 * animation job (shift_jq2) printed an assert this way; the job never ended,
 * the pushing thread kept its lock and the race stayed black.
 *
 * So this serves the printf here: it prints the message to the log, answers
 * both mailbox reads, and the job goes on (after an assert, to its stop).
 * SPU thread groups keep the runtime's path (they have a thread to reply to). */
#include "spu_context.h"
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern int (*g_spu_user_event_hook)(spu_context *, uint32_t);

static int (*s_previous)(spu_context *, uint32_t);
static int s_installed;
static int s_lines = 64;

enum { ARGS = 0x100, MAX_ARGS = 15, TEXT = 512 };

static uint32_t ls32(const spu_context *ctx, uint32_t lsa)
{
    const uint8_t *p = ctx->ls + (lsa & SPU_LS_MASK & ~3u);
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static uint64_t ls64(const spu_context *ctx, uint32_t lsa)
{
    return (uint64_t)ls32(ctx, lsa) << 32 | ls32(ctx, lsa + 4);
}

/* A format the SPU really meant: inside local store, printable, terminated. */
static int plausible_text(const spu_context *ctx, uint32_t lsa)
{
    if (!lsa || lsa >= SPU_LS_SIZE) return 0;
    for (uint32_t i = 0; lsa + i < SPU_LS_SIZE && i < TEXT; ++i) {
        uint8_t c = ctx->ls[lsa + i];
        if (!c) return i > 0;
        if (c < 0x20 && c != '\n' && c != '\t' && c != '\r') return 0;
        if (c >= 0x7F) return 0;
    }
    return 0;
}

static void append(char *out, size_t *len, const char *fmt, ...)
{
    if (*len >= TEXT - 1) return;
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(out + *len, TEXT - *len, fmt, ap);
    va_end(ap);
    if (n > 0) *len = *len + (size_t)n < TEXT - 1 ? *len + (size_t)n : TEXT - 1;
}

/* Formats the message the way the PPU handler would, with the arguments the
 * SPU stored (each in the preferred slot of its own quadword). Returns the
 * length. Exposed for the test. */
size_t nfs_spu_printf_format(const spu_context *ctx, uint32_t args, char *out)
{
    size_t len = 0;
    unsigned next = 1;   /* r5 onwards; r4 is the format */
    out[0] = 0;
    uint32_t fmt = ls32(ctx, args);
    if (!plausible_text(ctx, fmt)) {
        append(out, &len, "(format at 0x%X not readable)", fmt);
        return len;
    }
#define NEXT_ARG() (next <= MAX_ARGS ? args + 0x10u * next++ : 0u)
    for (uint32_t p = fmt; p < SPU_LS_SIZE && ctx->ls[p];) {
        char c = (char)ctx->ls[p++];
        if (c != '%') { append(out, &len, "%c", c); continue; }
        char spec[32] = "%";
        size_t s = 1;
        int longs = 0;
        while (p < SPU_LS_SIZE && s < sizeof spec - 4) {
            c = (char)ctx->ls[p];
            if (strchr("-+ #0123456789.", c)) { spec[s++] = c; ++p; continue; }
            if (c == '*') {   /* width or precision from the next argument */
                uint32_t a = NEXT_ARG();
                s += (size_t)snprintf(spec + s, sizeof spec - s, "%d", a ? (int32_t)ls32(ctx, a) : 0);
                if (s >= sizeof spec - 4) s = sizeof spec - 5;
                ++p;
                continue;
            }
            if (c == 'l' || c == 'L' || c == 'q' || c == 'j') { ++longs; ++p; continue; }
            if (c == 'h' || c == 'z' || c == 't') { ++p; continue; }
            break;
        }
        if (p >= SPU_LS_SIZE || !ctx->ls[p]) break;
        char conv = (char)ctx->ls[p++];
        if (conv == '%') { append(out, &len, "%%"); continue; }
        if (conv == 'n') { NEXT_ARG(); continue; }
        uint32_t a = NEXT_ARG();
        if (!a) { append(out, &len, "<?>"); continue; }
        switch (conv) {
        case 'd': case 'i': case 'u': case 'x': case 'X': case 'o': case 'c':
            if (longs >= 2 && conv != 'c') {
                spec[s++] = 'l'; spec[s++] = 'l'; spec[s++] = conv; spec[s] = 0;
                append(out, &len, spec, ls64(ctx, a));
            } else {
                spec[s++] = conv; spec[s] = 0;
                append(out, &len, spec, ls32(ctx, a));
            }
            break;
        case 'f': case 'F': case 'e': case 'E': case 'g': case 'G': case 'a': case 'A': {
            uint64_t bits = ls64(ctx, a);
            double d;
            memcpy(&d, &bits, sizeof d);
            spec[s++] = conv; spec[s] = 0;
            append(out, &len, spec, d);
            break;
        }
        case 's': {
            uint32_t str = ls32(ctx, a);
            char text[TEXT];
            size_t n = 0;
            if (str && str < SPU_LS_SIZE)
                while (str + n < SPU_LS_SIZE && n < sizeof text - 1 && ctx->ls[str + n]) {
                    uint8_t b = ctx->ls[str + n];
                    text[n++] = b >= 0x20 && b < 0x7F ? (char)b : '.';
                }
            text[n] = 0;
            spec[s++] = 's'; spec[s] = 0;
            append(out, &len, spec, str && str < SPU_LS_SIZE ? text : "(null)");
            break;
        }
        case 'p':
            append(out, &len, "0x%X", ls32(ctx, a));
            break;
        default:
            append(out, &len, "%%%c", conv);
            break;
        }
    }
#undef NEXT_ARG
    return len;
}

static int serve(spu_context *ctx, uint32_t value)
{
    if (!ctx->spu_group_id && value == 0x01000000u && ctx->ch_out_mbox.count && !ctx->ch_in_mbox.count) {
        uint32_t args = ctx->ch_out_mbox.value;
        if (!(args & 0xF) && args && args <= SPU_LS_SIZE - ARGS && plausible_text(ctx, ls32(ctx, args))) {
            spu_channel_read(&ctx->ch_out_mbox);
            char text[TEXT];
            size_t len = nfs_spu_printf_format(ctx, args, text);
            uint32_t printed = (uint32_t)len;
            if (s_lines > 0) {
                --s_lines;
                while (len && (text[len - 1] == '\n' || text[len - 1] == '\r')) text[--len] = 0;
                for (char *q = text; *q; ++q) if (*q == '\n' || *q == '\r') *q = '|';
                fprintf(stderr, "[spu-printf] img=%d pc=0x%05X: %s\n", ctx->image_id,
                        (unsigned)ctx->pc & SPU_LS_MASK, text);
            }
            spu_channel_write(&ctx->ch_in_mbox, 0);             /* sent */
            spu_channel_write(&ctx->ch_in_mbox, printed);       /* printf's return */
            return 1;
        }
    }
    return s_previous ? s_previous(ctx, value) : 0;
}

/* Called once the runtime has set its own hook (it does that at start-up,
 * after constructors run), so the runtime's delivery stays the fallback. */
void nfs_spu_printf_install(void)
{
    if (__atomic_exchange_n(&s_installed, 1, __ATOMIC_ACQ_REL)) return;
    s_previous = g_spu_user_event_hook;
    g_spu_user_event_hook = serve;
    fprintf(stderr, "[spu-printf] serving SPU printf for SPURS code\n");
}
