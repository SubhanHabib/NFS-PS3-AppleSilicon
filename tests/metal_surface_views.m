/* Use the production handle and pool implementation to exercise ownership
 * across release, in-flight reads, reuse, and actual channel sampling. */
#include "rsx_metal_backend.m"
#include <assert.h>

static void sampled_color(u32 handle, const u8 expected[4])
{
    NSError *error = nil;
    NSString *shader = @"#include <metal_stdlib>\nusing namespace metal;\n"
        "kernel void sample_pixel(texture2d<float, access::read> image [[texture(0)]],"
        " device uchar4 *out [[buffer(0)]]) {"
        " out[0] = uchar4(round(image.read(uint2(0)) * 255.0f)); }";
    id<MTLLibrary> lib = [s_dev newLibraryWithSource:shader options:nil error:&error];
    assert(lib);
    id<MTLComputePipelineState> pipeline = [s_dev newComputePipelineStateWithFunction:
        [lib newFunctionWithName:@"sample_pixel"] error:&error];
    assert(pipeline);
    id<MTLBuffer> result = [s_dev newBufferWithLength:4 options:MTLResourceStorageModeShared];
    id<MTLCommandQueue> queue = [s_dev newCommandQueue];
    id<MTLCommandBuffer> command = [queue commandBuffer];
    id<MTLComputeCommandEncoder> compute = [command computeCommandEncoder];
    [compute setComputePipelineState:pipeline];
    [compute setTexture:eng_obj(handle) atIndex:0];
    [compute setBuffer:result offset:0 atIndex:0];
    [compute dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
    [compute endEncoding];
    [command commit];
    [command waitUntilCompleted];
    assert(command.status == MTLCommandBufferStatusCompleted);
    assert(!memcmp(result.contents, expected, 4));
}

static void check_stencil_view(void)
{
    id<MTLCommandQueue> queue = [s_dev newCommandQueue];
    const u32 handle = eng_depth_target_create(NULL, 8, 8);
    assert(handle);
    id<MTLTexture> depth = eng_obj_enc(handle);
    id<MTLTexture> view = eng_stencil_view(handle, depth);
    assert(view && eng_stencil_view(handle, depth) == view);
    NSString *source = @"#include <metal_stdlib>\nusing namespace metal;\n"
        "kernel void stencil(texture2d<uint, access::read> image [[texture(0)]],"
        "device uint *out [[buffer(0)]]) { out[0] = image.read(uint2(3, 3)).r; }";
    NSError *error = nil;
    id<MTLLibrary> library = [s_dev newLibraryWithSource:source options:nil error:&error];
    id<MTLComputePipelineState> pipeline = [s_dev newComputePipelineStateWithFunction:
        [library newFunctionWithName:@"stencil"] error:&error];
    assert(pipeline);
    id<MTLBuffer> pixel = [s_dev newBufferWithLength:4 options:MTLResourceStorageModeShared];
    for (unsigned pass = 1; pass <= 2; ++pass) {
        const unsigned value = 57 * pass;
        id<MTLCommandBuffer> cb = [queue commandBuffer];
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.stencilAttachment.texture = depth;
        rp.stencilAttachment.loadAction = MTLLoadActionClear;
        rp.stencilAttachment.storeAction = MTLStoreActionStore;
        rp.stencilAttachment.clearStencil = value;
        [[cb renderCommandEncoderWithDescriptor:rp] endEncoding];
        id<MTLComputeCommandEncoder> encoder = [cb computeCommandEncoder];
        [encoder setComputePipelineState:pipeline];
        [encoder setTexture:view atIndex:0];
        [encoder setBuffer:pixel offset:0 atIndex:0];
        [encoder dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
        [encoder endEncoding];
        [cb commit];
        [cb waitUntilCompleted];
        assert(cb.status == MTLCommandBufferStatusCompleted && *(u32 *)pixel.contents == value);
    }
    eng_obj_release(NULL, handle);
    assert(!s_eng_stencil_view[handle - 1]);
    const u32 reused = eng_depth_target_create(NULL, 8, 8);
    assert(reused == handle && eng_stencil_view(reused, eng_obj_enc(reused)) != view);
    eng_obj_release(NULL, reused);
}

int main(void)
{
    @autoreleasepool {
        s_dev = MTLCreateSystemDefaultDevice();
        if (!s_dev) return 77;
        check_stencil_view();
        s_view_stats = 1;
        MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:
            MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];
        desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead | MTLTextureUsagePixelFormatView;
        desc.storageMode = MTLStorageModeShared;
        const u32 parent = eng_pool_new(desc);
        assert(parent);
        id<MTLTexture> backing = eng_obj(parent);
        const u8 original[] = {35, 70, 140, 255}, swapped[] = {140, 70, 35, 255};
        [backing replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:original bytesPerRow:4];
        assert(eng_surface_view(NULL, parent, 0xAAE4, 0xA5) == parent);
        sampled_color(parent, original);
        const u32 view = eng_surface_view(NULL, parent, 0xAA6C, 0xA5);
        assert(view && view != parent);
        assert(eng_surface_view(NULL, parent, 0xAA6C, 0x85) == view);
        id<MTLTexture> first_view = eng_obj(view);
        sampled_color(view, swapped);

        /* Encoded reads through views must hold the physical backing busy. */
        s_eng_enc_serial = 7;
        assert(eng_obj_enc_raw(view));
        assert(s_eng_obj_use[parent - 1] == 7);
        eng_obj_release(NULL, parent);
        u32 other = eng_pool_new(desc);
        assert(other && eng_obj(other) != backing);
        atomic_store(&s_eng_done_serial, 7);
        u32 reused = eng_pool_new(desc);
        assert(reused && eng_obj(reused) == backing);
        u32 next_view = eng_surface_view(NULL, reused, 0xAA6C, 0xA5);
        assert(next_view && eng_obj(next_view) == first_view);
        const u8 revised[] = {8, 16, 38, 200}, revised_swapped[] = {38, 16, 8, 200};
        [backing replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:revised bytesPerRow:4];
        sampled_color(next_view, revised_swapped);
        assert(s_view_identity == 1 && s_view_live == 1 && s_view_pooled == 1 && s_view_new == 1);
    }
    return 0;
}
