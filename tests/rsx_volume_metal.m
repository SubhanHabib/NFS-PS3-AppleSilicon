/* Include the staged Metal backend so this test exercises its resource handles,
 * texture descriptor, guest swizzle and slice upload on a host Mac GPU. */
#include "rsx_metal_backend.m"
#include "rsx_test_programs.h"
#include "RsxVolume.h"
#include <assert.h>

static NSString *fragment_source(void)
{
    static char hlsl[32768], msl[32768], diagnostic[4096];
    u8 instruction[16];
    rsx_test_fp_tex_r0_tc0(instruction, 4);
    int count = rsx_fp_decompile_buffered_ex(instruction, sizeof instruction, 0x40,
                                              1u << 20, hlsl, sizeof hlsl, NULL);
    assert(count == 1);
    int rc = rsx_hlsl_to_msl(hlsl, RSX_SHADER_STAGE_FRAGMENT, msl, sizeof msl,
                              diagnostic, sizeof diagnostic);
    if (rc) fprintf(stderr, "%s\n", diagnostic);
    assert(rc == 0);
    return [NSString stringWithUTF8String:msl];
}

static u32 upload_two_planes(void)
{
    u32 handle = eng_volume_create(NULL, RSX_BE_FMT_R8G8B8A8, 2, 2, 2, 1, 0xAAE4, 0xA5);
    assert(handle);
    NfsVolumeLayout layout;
    assert(nfs_volume_layout(&layout, 0xa5, 2, 2, 2, 1, 8));
    u8 source[32], rgba[16];
    for (u32 z = 0; z < 2; ++z) {
        const u8 argb[4] = {255, 128 * z, 32, 192 * (1 - z)};
        for (u32 i = 0; i < 4; ++i) memcpy(source + z * 16 + i * 4, argb, 4);
        nfs_volume_decode_slice(&layout.levels[0], z, source, NULL, rgba, 0);
        eng_texture_upload(NULL, handle, z, 0, 2, 2, rgba, 8, 2);
    }
    return handle;
}

int main(void)
{
    @autoreleasepool {
        s_dev = MTLCreateSystemDefaultDevice();
        if (!s_dev) return 77;
        /* One triangle over a three-pixel target interpolates the lookup's Z
         * coordinate through .25, .5 and .75, leaving the other axes fixed. */
        NSString *vertex = @"\nstruct T { float4 pos [[position]]; float4 tc [[user(locn3)]]; };\n"
            "vertex T vtx(uint i [[vertex_id]]) {"
            "  float2 p = float2(i == 1 ? 3 : -1, i == 2 ? 3 : -1);"
            "  return {float4(p, 0, 1), float4(.5, .5, .125 + .375 * (p.x + 1.0), 1.0)};"
            "}";
        NSError *error = nil;
        NSString *program = [fragment_source() stringByAppendingString:vertex];
        id<MTLLibrary> lib = [s_dev newLibraryWithSource:program options:nil error:&error];
        if (!lib) { NSLog(@"%@", error); return 1; }
        MTLRenderPipelineDescriptor *pipeline = [MTLRenderPipelineDescriptor new];
        pipeline.vertexFunction = [lib newFunctionWithName:@"vtx"];
        pipeline.fragmentFunction = [lib newFunctionWithName:@"main0"];
        pipeline.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm;
        id<MTLRenderPipelineState> state = [s_dev newRenderPipelineStateWithDescriptor:pipeline error:&error];
        if (!state) { NSLog(@"%@", error); return 1; }

        u32 volume = upload_two_planes();
        MTLTextureDescriptor *target = [MTLTextureDescriptor
            texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:3 height:1 mipmapped:NO];
        target.usage = MTLTextureUsageRenderTarget;
        target.storageMode = MTLStorageModeShared;
        id<MTLTexture> pixels = [s_dev newTextureWithDescriptor:target];
        MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
        pass.colorAttachments[0].texture = pixels;
        pass.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTLCommandQueue> queue = [s_dev newCommandQueue];
        id<MTLCommandBuffer> command = [queue commandBuffer];
        id<MTLRenderCommandEncoder> draw = [command renderCommandEncoderWithDescriptor:pass];
        [draw setRenderPipelineState:state];
        [draw setFragmentTexture:eng_obj(volume) atIndex:4];
        MTLSamplerDescriptor *descriptor = [MTLSamplerDescriptor new];
        descriptor.minFilter = descriptor.magFilter = MTLSamplerMinMagFilterLinear;
        id<MTLSamplerState> sampler = [s_dev newSamplerStateWithDescriptor:descriptor];
        for (u32 i = 0; i < 16; ++i) [draw setFragmentSamplerState:sampler atIndex:i];
        [draw drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [draw endEncoding];
        [command commit];
        [command waitUntilCompleted];
        if (command.status != MTLCommandBufferStatusCompleted) { NSLog(@"%@", command.error); return 1; }

        u8 actual[12];
        [pixels getBytes:actual bytesPerRow:12 fromRegion:MTLRegionMake2D(0, 0, 3, 1) mipmapLevel:0];
        const u8 expected[] = {0, 32, 192, 255, 64, 32, 96, 255, 128, 32, 0, 255};
        assert(memcmp(expected, actual, sizeof actual) == 0);
    }
    return 0;
}
