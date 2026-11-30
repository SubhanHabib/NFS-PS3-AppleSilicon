#if __has_include(<MetalFX/MetalFX.h>)
#import "TemporalUpscaler.h"

static id<MTLTexture> makeTexture(id<MTLDevice> device, MTLPixelFormat format, NSUInteger width,
                                  NSUInteger height, MTLTextureUsage usage)
{
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
        width:width height:height mipmapped:NO];
    desc.usage = usage;
    desc.storageMode = MTLStorageModePrivate;
    return [device newTextureWithDescriptor:desc];
}

@implementation NfsTemporalUpscaler {
    id<MTLComputePipelineState> _luminance, _region, _flow, _resolve, _detectCut;
    id<MTLTexture> _history[2], _regions, _tiles, _motion, _reactive, _depth;
    id<MTLBuffer> _cut;
    unsigned _slot;
}

- (id<MTLBuffer>)cutFlag { return _cut; }

- (instancetype)initWithDevice:(id<MTLDevice>)device library:(id<MTLLibrary>)library
                         color:(id<MTLTexture>)color width:(NSUInteger)width height:(NSUInteger)height
{
    self = [super init];
    if (!self || ![MTLFXTemporalScalerDescriptor supportsDevice:device]) return nil;
    if (@available(iOS 17.4, macOS 14.4, *)) {
        NSUInteger w = color.width, h = color.height;
        MTLFXTemporalScalerDescriptor *desc = [MTLFXTemporalScalerDescriptor new];
        desc.inputWidth = w; desc.inputHeight = h;
        desc.outputWidth = width; desc.outputHeight = height;
        desc.colorTextureFormat = color.pixelFormat;
        desc.outputTextureFormat = color.pixelFormat;
        desc.depthTextureFormat = MTLPixelFormatR32Float;
        desc.motionTextureFormat = MTLPixelFormatRG16Float;
        desc.reactiveMaskTextureEnabled = YES;
        desc.reactiveMaskTextureFormat = MTLPixelFormatR8Unorm;
        desc.autoExposureEnabled = YES;
        _scaler = [desc newTemporalScalerWithDevice:device];
        if (!_scaler || (color.usage & _scaler.colorTextureUsage) != _scaler.colorTextureUsage) return nil;
        _output = makeTexture(device, desc.outputTextureFormat, width, height, _scaler.outputTextureUsage | MTLTextureUsageShaderRead);
        MTLTextureUsage rw = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
        for (unsigned i = 0; i < 2; ++i)
            _history[i] = makeTexture(device, MTLPixelFormatR8Unorm, (w+1)/2, (h+1)/2, rw);
        _regions = makeTexture(device, MTLPixelFormatRG16Float, (w+63)/64, (h+63)/64, rw);
        _tiles = makeTexture(device, MTLPixelFormatRG16Float, (w+7)/8, (h+7)/8, rw);
        _motion = makeTexture(device, desc.motionTextureFormat, w, h, _scaler.motionTextureUsage | MTLTextureUsageShaderWrite);
        _depth = makeTexture(device, desc.depthTextureFormat, w, h, _scaler.depthTextureUsage | MTLTextureUsageShaderWrite);
        MTLTextureUsage maskUsage;
#if (__IPHONE_OS_VERSION_MAX_ALLOWED >= 270000 || __MAC_OS_X_VERSION_MAX_ALLOWED >= 270000)
        if (@available(iOS 27, macOS 27, *)) maskUsage = _scaler.reactiveMaskTextureUsage;
        else
#endif
            maskUsage = _scaler.reactiveTextureUsage;
        _reactive = makeTexture(device, desc.reactiveMaskTextureFormat, w, h, maskUsage | MTLTextureUsageShaderWrite);
        _cut = [device newBufferWithLength:sizeof(uint32_t) options:MTLResourceStorageModePrivate];
        if (!_history[0] || !_history[1] || !_regions || !_tiles || !_motion || !_depth || !_reactive || !_output || !_cut) return nil;
        id<MTLComputePipelineState> (^pipeline)(NSString *) = ^(NSString *name) {
            id<MTLFunction> function = [library newFunctionWithName:name];
            NSError *pipelineError = nil;
            id<MTLComputePipelineState> state = function ? [device newComputePipelineStateWithFunction:function error:&pipelineError] : nil;
            if (!state) NSLog(@"[NFS MetalFX] %@ pipeline failed %@", name, pipelineError);
            return state;
        };
        _luminance = pipeline(@"sceneLuminance");
        _region = pipeline(@"sceneRegion");
        _flow = pipeline(@"sceneFlow");
        _detectCut = pipeline(@"sceneCut");
        _resolve = pipeline(@"sceneInputs");
        if (!_luminance || !_region || !_flow || !_resolve || !_detectCut) return nil;
        _scaler.inputContentWidth = w; _scaler.inputContentHeight = h;
        _scaler.motionVectorScaleX = 1; _scaler.motionVectorScaleY = 1;
        _scaler.outputTexture = _output;
        _scaler.motionTexture = _motion;
        _scaler.depthTexture = _depth;
        _scaler.reactiveMaskTexture = _reactive;
        return self;
    }
    return nil;
}

static void dispatchGrid(id<MTLComputeCommandEncoder> pass, id<MTLComputePipelineState> pipeline,
                         id<MTLTexture> extent)
{
    [pass setComputePipelineState:pipeline];
    [pass dispatchThreads:MTLSizeMake(extent.width,extent.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
}

- (BOOL)encode:(id<MTLCommandBuffer>)command color:(id<MTLTexture>)color depth:(id<MTLTexture>)zeta
        jitter:(vector_float2)jitter reversed:(BOOL)reversed reset:(BOOL)reset
{
    if (color.width != _scaler.inputWidth || color.height != _scaler.inputHeight ||
        color.pixelFormat != _scaler.colorTextureFormat || zeta.width < color.width ||
        zeta.height < color.height || !(zeta.usage & MTLTextureUsageShaderRead)) return NO;
    id<MTLComputeCommandEncoder> pass = [command computeCommandEncoder];
    if (!pass) return NO;
    pass.label = @"NFS temporal motion and depth";
    id<MTLTexture> now = _history[_slot], previous = reset ? now : _history[1u - _slot];
    [pass setTexture:color atIndex:0]; [pass setTexture:now atIndex:1];
    [pass setBytes:&jitter length:sizeof jitter atIndex:0];
    dispatchGrid(pass, _luminance, now);
    // The default compute encoder executes dispatches serially on Apple GPUs.
    [pass setTexture:now atIndex:0]; [pass setTexture:previous atIndex:1]; [pass setTexture:_regions atIndex:2];
    [pass setComputePipelineState:_region];
    [pass dispatchThreadgroups:MTLSizeMake(_regions.width, _regions.height, 1)
         threadsPerThreadgroup:MTLSizeMake(_region.threadExecutionWidth, 1, 1)];
    [pass setTexture:_tiles atIndex:2]; [pass setTexture:_regions atIndex:3];
    dispatchGrid(pass, _flow, _tiles);
    [pass setComputePipelineState:_detectCut];
    [pass setBuffer:_cut offset:0 atIndex:0];
    [pass dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
    [pass setTexture:zeta atIndex:3]; [pass setTexture:_depth atIndex:4];
    [pass setTexture:_motion atIndex:5]; [pass setTexture:_reactive atIndex:6];
    dispatchGrid(pass, _resolve, _motion);
    [pass endEncoding];
    _scaler.colorTexture = color; _scaler.depthReversed = reversed; _scaler.reset = reset;
    _scaler.jitterOffsetX = jitter.x; _scaler.jitterOffsetY = jitter.y;
    [_scaler encodeToCommandBuffer:command];
    _slot ^= 1u;
    return YES;
}
@end
#endif
