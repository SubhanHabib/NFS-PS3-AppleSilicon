#import "TemporalUpscaler.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

enum { width = 320, height = 180 };

static id<MTLTexture> input(id<MTLDevice> device, MTLPixelFormat format, MTLStorageMode mode)
{
    // RSX keeps the zeta at guest canvas size when the color target is scaled.
    NSUInteger factor = format == MTLPixelFormatDepth32Float_Stencil8 ? 2 : 1;
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
        width:width*factor height:height*factor mipmapped:NO];
    desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    desc.storageMode = mode;
    return [device newTextureWithDescriptor:desc];
}

static void readTexture(id<MTLBlitCommandEncoder> pass, id<MTLTexture> texture,
                        id<MTLBuffer> buffer, size_t bytesPerRow)
{
    [pass copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
        sourceSize:MTLSizeMake(texture.width,texture.height,1) toBuffer:buffer destinationOffset:0
        destinationBytesPerRow:bytesPerRow destinationBytesPerImage:bytesPerRow*texture.height];
}

int main(int argc, char **argv)
{
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (@available(macOS 14.4, *)) {
            if (!device || ![MTLFXTemporalScalerDescriptor supportsDevice:device]) return 77;
        } else return 77;
        assert(argc == 2);
        NSError *error = nil;
        NSString *source = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&error];
        id<MTLLibrary> lib = [device newLibraryWithSource:source options:nil error:&error];
        assert(lib);
        id<MTLTexture> color = input(device, MTLPixelFormatBGRA8Unorm, MTLStorageModeShared);
        id<MTLTexture> zeta = input(device, MTLPixelFormatDepth32Float_Stencil8, MTLStorageModePrivate);
        NfsTemporalUpscaler *fx = [[NfsTemporalUpscaler alloc] initWithDevice:device library:lib
            color:color width:width*2 height:height*2];
        assert(fx);
        id<MTLCommandQueue> queue = [device newCommandQueue];
        id<MTLBuffer> motion = [device newBufferWithLength:width*height*4 options:MTLResourceStorageModeShared];
        id<MTLBuffer> depth = [device newBufferWithLength:width*height*4 options:MTLResourceStorageModeShared];
        id<MTLBuffer> image = [device newBufferWithLength:width*height*16 options:MTLResourceStorageModeShared];
        const NSUInteger maskRow = (width + 255) & ~255;
        id<MTLBuffer> mask = [device newBufferWithLength:maskRow*height options:MTLResourceStorageModeShared];
        uint32_t original[width*height], pixels[width*height], seed = 500;
        for (unsigned i = 0; i < width*height; ++i) {
            seed = 1664525 * seed + 1013904223;
            original[i] = 0xff000000 | ((seed >> 24) * 0x10101);
        }
        const unsigned shifts[][2] = {{0,0}, {4,0}, {8,6}, {18,12}, {0,0}};
        unsigned xOffset = 0, yOffset = 0;
        for (unsigned frame = 0; frame < 5; ++frame) {
            const BOOL cut = frame == 4;
            xOffset += shifts[frame][0];
            yOffset += shifts[frame][1];
            for (unsigned y = 0; y < height; ++y) {
                for (unsigned x = 0; x < width; ++x) {
                    const unsigned i = y*width+x;
                    // A stationary HUD panel over the moving camera image.
                    const BOOL panel = x < 64 && y < 64;
                    pixels[i] = panel ? original[i] :
                        original[((y+height-yOffset)%height)*width + (x+width-xOffset)%width];
                }
            }
            if (cut) memset(pixels, 0xff, sizeof pixels);
            [color replaceRegion:MTLRegionMake2D(0,0,width,height) mipmapLevel:0
                withBytes:pixels bytesPerRow:width*4];
            id<MTLCommandBuffer> command = [queue commandBuffer];
            MTLRenderPassDescriptor *scene = [MTLRenderPassDescriptor renderPassDescriptor];
            scene.depthAttachment.texture = zeta;
            scene.depthAttachment.loadAction = MTLLoadActionClear;
            scene.depthAttachment.storeAction = MTLStoreActionStore;
            scene.depthAttachment.clearDepth = 0.75;
            [[command renderCommandEncoderWithDescriptor:scene] endEncoding];
            vector_float2 jitter = {0,0};
            assert([fx encode:command color:color depth:zeta jitter:jitter reversed:NO reset:frame == 0]);
            id<MTLBlitCommandEncoder> blit = [command blitCommandEncoder];
            readTexture(blit, fx.scaler.motionTexture, motion, width*4);
            readTexture(blit, fx.scaler.depthTexture, depth, width*4);
            readTexture(blit, fx.output, image, width*8);
            if (@available(macOS 14.4, *)) readTexture(blit, fx.scaler.reactiveMaskTexture, mask, maskRow);
            [blit endEncoding];
            [command commit];
            [command waitUntilCompleted];
            assert(command.status == MTLCommandBufferStatusCompleted);

            _Float16 *vectors = motion.contents;
            float *depths = depth.contents;
            unsigned correct = 0, checked = 0;
            for (unsigned y = 8; y < height-8; ++y) {
                for (unsigned x = 8; x < width-8; ++x) {
                    const unsigned i = y*width+x;
                    assert(fabsf(depths[i] - 0.75f) < 0.0001f);
                    if (cut) assert(((uint8_t*)mask.contents)[y*maskRow+x] == 255);
                    else {
                        if (x < 72 && y < 72) {
                            if (x < 50 && y < 50) {
                                assert(fabsf(vectors[2*i]) < 0.5f && fabsf(vectors[2*i+1]) < 0.5f);
                            }
                            continue;
                        }
                        // Newly revealed pixels have no previous-frame surface to match.
                        if (x < shifts[frame][0]+8 || y < shifts[frame][1]+8 ||
                            (x-shifts[frame][0] < 72 && y-shifts[frame][1] < 72)) continue;
                        correct += fabsf(vectors[2*i] + shifts[frame][0]) < 1.5f &&
                                   fabsf(vectors[2*i+1] + shifts[frame][1]) < 1.5f;
                        ++checked;
                    }
                }
            }
            if (checked) assert(correct >= checked * 0.9);
            if (!cut) {
                unsigned total = 0;
                for (unsigned i = 0; i < width*height*4; ++i) total += ((uint8_t*)image.contents)[4*i];
                assert(total > width*height*4*32 && total < width*height*4*224);
            }
        }
    }
}
