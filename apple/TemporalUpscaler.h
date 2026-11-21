#import <Metal/Metal.h>
#import <MetalFX/MetalFX.h>

@interface NfsTemporalUpscaler : NSObject
- (instancetype)initWithDevice:(id<MTLDevice>)device library:(id<MTLLibrary>)library
                         color:(id<MTLTexture>)color width:(NSUInteger)width height:(NSUInteger)height;
@property(nonatomic, readonly) id<MTLFXTemporalScaler> scaler;
@property(nonatomic, readonly) id<MTLTexture> output;
- (BOOL)encode:(id<MTLCommandBuffer>)command color:(id<MTLTexture>)color depth:(id<MTLTexture>)zeta
        jitter:(vector_float2)jitter reversed:(BOOL)reversed reset:(BOOL)reset;
@end
