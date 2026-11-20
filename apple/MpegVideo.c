#include "MpegVideo.h"
#include <libavcodec/avcodec.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#define FRAME_CAPACITY 32
struct NfsMpegVideo {
    AVCodecContext *ctx;
    AVFrame *frames[FRAME_CAPACITY];
    NfsMpegInfo metadata[FRAME_CAPACITY];
    unsigned head, count, reported;
    uint64_t pts_clock, dts_clock;
    pthread_mutex_t lock;
};

NfsMpegVideo *nfs_mpeg_open(void) {
    const AVCodec *codec = avcodec_find_decoder(AV_CODEC_ID_MPEG2VIDEO);
    if (!codec) return NULL;
    NfsMpegVideo *v = calloc(1, sizeof(*v));
    if (!v) return NULL;
    if (pthread_mutex_init(&v->lock, NULL)) { free(v); return NULL; }
    v->ctx = avcodec_alloc_context3(codec);
    if (v->ctx) {
        v->ctx->flags |= AV_CODEC_FLAG_COPY_OPAQUE;
        v->ctx->thread_count = 1;
        if (avcodec_open2(v->ctx, codec, NULL) >= 0) return v;
    }
    nfs_mpeg_close(v);
    return NULL;
}
void nfs_mpeg_reset(NfsMpegVideo *v) {
    pthread_mutex_lock(&v->lock);
    for (unsigned i = 0; i < FRAME_CAPACITY; ++i) av_frame_free(&v->frames[i]);
    if (v->ctx && avcodec_is_open(v->ctx)) avcodec_flush_buffers(v->ctx);
    v->count = v->head = v->reported = 0;
    v->pts_clock = v->dts_clock = 0;
    pthread_mutex_unlock(&v->lock);
}
void nfs_mpeg_close(NfsMpegVideo *v) {
    if (!v) return;
    nfs_mpeg_reset(v);
    avcodec_free_context(&v->ctx);
    pthread_mutex_destroy(&v->lock);
    free(v);
}

// MPEG sequence_end_code, optionally followed by container alignment bytes.
static int ends_sequence(const uint8_t *bytes, size_t size) {
    while (size && !bytes[size - 1]) --size;
    return size >= 4 && !memcmp(bytes + size - 4, "\x00\x00\x01\xb7", 4);
}

int nfs_mpeg_send(NfsMpegVideo *v, const uint8_t *bytes, const NfsMpegInfo *info) {
    AVPacket *packet = NULL;
    int status = 0, produced = 0;
    pthread_mutex_lock(&v->lock);
    if (v->count >= FRAME_CAPACITY - 2) { status = AVERROR(EAGAIN); goto done; }
    if (info) {
        if (!bytes || info->size > INT_MAX) { status = AVERROR(EINVAL); goto done; }
        packet = av_packet_alloc();
        if (!packet) { status = AVERROR(ENOMEM); goto done; }
        status = av_new_packet(packet, (int)info->size);
        if (status < 0) goto done;
        packet->opaque_ref = av_buffer_alloc(sizeof(*info));
        if (!packet->opaque_ref) { status = AVERROR(ENOMEM); goto done; }
        memcpy(packet->data, bytes, info->size);
        memcpy(packet->opaque_ref->data, info, sizeof(*info));
    }
    int final_picture = info && ends_sequence(bytes, info->size);
    status = avcodec_send_packet(v->ctx, packet);
    if (status == AVERROR_EOF && !packet) status = 0;
    if (status < 0) goto done;
    while (v->count < FRAME_CAPACITY) {
        AVFrame *frame = av_frame_alloc();
        if (!frame) { status = AVERROR(ENOMEM); break; }
        status = avcodec_receive_frame(v->ctx, frame);
        if (status < 0) {
            av_frame_free(&frame);
            if (status == AVERROR(EAGAIN) && final_picture) {
                // Display the delayed reference picture when the elementary stream
                // ends. A caller can wait for it before closing the PS3 sequence.
                final_picture = 0;
                status = avcodec_send_packet(v->ctx, NULL);
                if (!status) continue;
            }
            if (status == AVERROR_EOF) avcodec_flush_buffers(v->ctx);
            if (status == AVERROR(EAGAIN) || status == AVERROR_EOF) status = 0;
            break;
        }
        int bytes = av_image_get_buffer_size(frame->format, frame->width, frame->height, 1);
        if (bytes < 0) { av_frame_free(&frame); status = bytes; break; }
        unsigned tail = (v->head + v->count) % FRAME_CAPACITY;
        NfsMpegInfo *meta = &v->metadata[tail];
        *meta = (NfsMpegInfo){ .pts = UINT64_MAX, .dts = UINT64_MAX };
        if (frame->opaque_ref && frame->opaque_ref->size == sizeof(*meta))
            memcpy(meta, frame->opaque_ref->data, sizeof(*meta));
        meta->size = ((uint32_t)bytes + 127u) & ~127u;
        meta->width = frame->width;
        meta->height = frame->height;
        meta->progressive = !(frame->flags & AV_FRAME_FLAG_INTERLACED);
        meta->picture_type = frame->pict_type;
        static const AVRational rates[] = {{24000,1001}, {24,1}, {25,1}, {30000,1001},
                                           {30,1}, {50,1}, {60000,1001}, {60,1}, {0,0}};
        AVRational rate = v->ctx->framerate;
        if (!rate.num || !rate.den) rate = (AVRational){30,1};
        meta->rate_code = 1 + av_find_nearest_q_idx(rate, rates);
        const uint64_t step = av_rescale(90000, rate.den, rate.num);
        if (meta->pts == UINT64_MAX) meta->pts = v->pts_clock;
        if (meta->dts == UINT64_MAX) meta->dts = v->dts_clock;
        v->pts_clock = meta->pts + step;
        v->dts_clock = meta->dts + step;
        v->frames[tail] = frame;
        ++v->count;
        ++produced;
    }
done:
    pthread_mutex_unlock(&v->lock);
    av_packet_free(&packet);
    return status < 0 ? status : produced;
}
int nfs_mpeg_peek(NfsMpegVideo *v, NfsMpegInfo *info) {
    pthread_mutex_lock(&v->lock);
    int ready = v->reported < v->count;
    if (ready) {
        *info = v->metadata[(v->head + v->reported) % FRAME_CAPACITY];
        ++v->reported;
    }
    pthread_mutex_unlock(&v->lock);
    return ready;
}
int nfs_mpeg_take(NfsMpegVideo *v, uint8_t *dst, uint64_t available,
                  unsigned format, unsigned matrix, uint8_t alpha) {
    static const enum AVPixelFormat formats[] = { AV_PIX_FMT_ARGB, AV_PIX_FMT_RGBA, AV_PIX_FMT_UYVY422, AV_PIX_FMT_YUV420P };
    int status = 0;
    pthread_mutex_lock(&v->lock);
    if (!v->count) { status = AVERROR(EAGAIN); goto done; }
    AVFrame *f = v->frames[v->head];
    if (dst) {
        if (format >= sizeof(formats) / sizeof(formats[0])) { status = AVERROR(EINVAL); goto done; }
        enum AVPixelFormat target = formats[format];
        int size = av_image_get_buffer_size(target, f->width, f->height, 1);
        if (size < 0 || (uint64_t)size > available) { status = AVERROR(EINVAL); goto done; }
        uint8_t *planes[4]; int strides[4];
        av_image_fill_arrays(planes, strides, dst, target, f->width, f->height, 1);
        if (target == f->format) {
            av_image_copy(planes, strides, (const uint8_t **)f->data, f->linesize, target, f->width, f->height);
        } else {
            struct SwsContext *sws = sws_getContext(f->width, f->height, f->format, f->width, f->height,
                                                    target, SWS_BILINEAR, NULL, NULL, NULL);
            if (!sws) { status = AVERROR(EINVAL); goto done; }
            const int *coeff = sws_getCoefficients(matrix == 1 ? SWS_CS_ITU709 : SWS_CS_ITU601);
            sws_setColorspaceDetails(sws, coeff, f->color_range == AVCOL_RANGE_JPEG, coeff,
                                     format <= 1, 0, 1 << 16, 1 << 16);
            int rows = sws_scale(sws, (const uint8_t *const *)f->data, f->linesize, 0, f->height, planes, strides);
            sws_freeContext(sws);
            if (rows != f->height) { status = AVERROR(EINVAL); goto done; }
            if (format <= 1 && alpha != 255)
                for (int y = 0; y < f->height; ++y)
                    for (int x = 0; x < f->width; ++x)
                        planes[0][y * strides[0] + 4*x + (format ? 3 : 0)] = alpha;
        }
    }
    av_frame_free(&v->frames[v->head]);
    v->head = (v->head + 1) % FRAME_CAPACITY;
    --v->count;
    if (v->reported) --v->reported;
done:
    pthread_mutex_unlock(&v->lock);
    return status;
}
