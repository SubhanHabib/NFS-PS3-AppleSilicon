#import <Metal/Metal.h>
#import <MetalFX/MetalFX.h>

@interface NfsTemporalUpscaler : NSObject
- (instancetype)initWithDevice:(id<MTLDevice>)device library:(id<MTLLibrary>)library
                         color:(id<MTLTexture>)color width:(NSUInteger)width height:(NSUInteger)height;
@property(nonatomic, readonly) id<MTLFXTemporalScaler> scaler;
@property(nonatomic, readonly) id<MTLTexture> output;
/* 4 bytes: 1 when the last encode saw a scene cut (test logs only). */
@property(nonatomic, readonly) id<MTLBuffer> cutFlag;
- (BOOL)encode:(id<MTLCommandBuffer>)command color:(id<MTLTexture>)color depth:(id<MTLTexture>)zeta
        jitter:(vector_float2)jitter reversed:(BOOL)reversed reset:(BOOL)reset;
@end
