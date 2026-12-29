#pragma once
// Encodes one verified 3440 x 1440 FSR4L-i8 configuration into a caller-owned
// command buffer. The caller supplies textures, clears history on first use
// and keeps each context ordered on one queue. No presentation or FG here.
#include <stdexcept>
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonDigest.h>
#include <algorithm>
#include <cmath>
#include <vector>

namespace fsr412 {
static void check(bool ok, NSString *message) {
    if (!ok) throw std::runtime_error(message.UTF8String ?: "FSR4L failed");
}

static NSString *sha(NSData *data) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data.bytes, (CC_LONG)data.length, hash);
    NSMutableString *s = [NSMutableString string];
    for (unsigned char c : hash) [s appendFormat:@"%02x", c];
    return s;
}

#ifdef WF_FSR412_EMBEDDED_ASSETS
extern "C" const unsigned char assetStart[] __asm("section$start$__DATA_CONST$__fsr_assets");
extern "C" const unsigned char assetEnd[] __asm("section$end$__DATA_CONST$__fsr_assets");

static NSDictionary<NSString *, NSData *> *embeddedAssets() {
    static NSDictionary<NSString *, NSData *> *const files = []() {
        const auto start = reinterpret_cast<uintptr_t>(assetStart);
        const auto end = reinterpret_cast<uintptr_t>(assetEnd);
        check(end > start, @"Empty embedded FSR assets");
        NSData *bytes = [NSData dataWithBytesNoCopy:const_cast<unsigned char *>(assetStart)
                                            length:end-start freeWhenDone:NO];
        id contents = [NSPropertyListSerialization propertyListWithData:bytes
                              options:NSPropertyListImmutable format:nil error:nil];
        check([contents isKindOfClass:[NSDictionary class]], @"Invalid embedded FSR assets");
        return (NSDictionary<NSString *, NSData *> *)contents;
    }();
    return files;
}
#endif

static NSData *readFile(NSString *dir, NSString *file, NSString *hash = nil) {
    NSString *path = [dir stringByAppendingPathComponent:file];
#ifdef WF_FSR412_EMBEDDED_ASSETS
    NSData *d = embeddedAssets()[path];
#else
    NSData *d = [NSData dataWithContentsOfFile:path];
#endif
    check([d isKindOfClass:[NSData class]] && d.length && (!hash || [sha(d) isEqualToString:hash]),
          [@"Bad or missing asset " stringByAppendingString:file]);
    return d;
}

using Pipeline = id<MTLComputePipelineState>;
using Pipelines = NSDictionary<NSString *, Pipeline> *;

static Pipelines compile(id<MTLDevice> device, NSString *dir, NSDictionary *modules) {
    auto options = [MTLCompileOptions new];
    options.languageVersion = MTLLanguageVersion3_1;
    options.mathMode = MTLMathModeSafe;
    NSMutableDictionary *pipes = [NSMutableDictionary dictionary];
    for (NSString *key in [modules.allKeys sortedArrayUsingSelector:@selector(compare:)]) {
        NSDictionary *meta = modules[key];
        if (!meta[@"msl_sha256"]) continue;
        NSData *bytes = readFile(dir, [key stringByAppendingString:@".metal"], meta[@"msl_sha256"]);
        NSString *src = [[NSString alloc] initWithData:bytes encoding:NSUTF8StringEncoding];
        NSError *err = nil;
        id<MTLLibrary> lib = [device newLibraryWithSource:src options:options error:&err];
        check(lib != nil, [NSString stringWithFormat:@"%@ compile %@", key, err]);
        id<MTLFunction> fn = [lib newFunctionWithName:meta[@"entry"]];
        check(fn != nil, [@"Missing kernel " stringByAppendingString:key]);
        Pipeline p = [device newComputePipelineStateWithFunction:fn error:&err];
        check(p != nil, [NSString stringWithFormat:@"%@ link %@", key, err]);
        NSArray *size = meta[@"local"];
        NSUInteger threads = [size[0] unsignedIntValue] * [size[1] unsignedIntValue] * [size[2] unsignedIntValue];
        check(p.threadExecutionWidth == 32 && threads && threads <= p.maxTotalThreadsPerThreadgroup,
              [@"Incompatible threadgroup " stringByAppendingString:key]);
        pipes[key] = p;
    }
    check(pipes.count == 14, @"Expected 14 distinct Lite pipelines");
    return pipes;
}

using Texture = id<MTLTexture>;
using Buffer = id<MTLBuffer>;
constexpr unsigned W = 3440, H = 1440;
constexpr auto rgba = MTLPixelFormatRGBA16Float;
struct Constants {
    float invSize[2], scale[2], invScale[2], jitter[2], motionScale[2], texSize[2], maxRender[2], cancel[2];
    uint32_t width, height, reset, renderW, renderH;
    float preExposure, prevExposure;
    uint32_t rcas;
    float sharpness, pad;
};
static_assert(sizeof(Constants) == 104);

struct Encoder {
    id<MTLSamplerState> sampler;
    Buffer scratch, weights;
    Texture history, mv, depth, color, recurrent, exposure, autoexp, reprojected, output;
    Constants c{};
    uint32_t sizes[9][4]{};
    struct Pass { Pipeline pipeline; MTLSize grid, local; };
    std::vector<Pass> passes;

    Encoder(id<MTLDevice> dev, NSString *dir, NSDictionary *graph, Pipelines pipes,
            unsigned rw, unsigned rh) {
        check(rw && rh && rw <= W && rh <= H, @"Invalid render size");
        bool ultra = float(W)/rw >= 2.99f;
        auto sd = [MTLSamplerDescriptor new];
        sd.sAddressMode = sd.tAddressMode = MTLSamplerAddressModeClampToEdge;
        sd.minFilter = sd.magFilter = MTLSamplerMinMagFilterLinear;
        sampler = [dev newSamplerStateWithDescriptor:sd];
        check(sampler != nil, @"No sampler");
        NSDictionary *net = graph[@"networks"][@"lite"];
        NSString *preset = ultra ? @"ultra" : @"standard";
        NSDictionary *plan = net[preset];
        NSArray *order = plan[@"order"], *grid = plan[@"dispatch"], *shifts = net[@"shifts"];
        check([net[@"display"] isEqual:@[@(W),@(H)]] && order.count == 10 && grid.count == order.count &&
              shifts.count == 9 && [plan[@"scratch"] unsignedIntValue] == 99820992, @"Unexpected schedule");
        for (unsigned i=0; i<9; ++i) {
            unsigned s = [shifts[i] unsignedIntValue];
            check(s <= 2, @"Bad tensor size");
            sizes[i][0] = W >> s;
            sizes[i][1] = H >> s;
        }
        for (unsigned i=0; i<10; ++i) {
            NSArray *l = graph[@"modules"][order[i]][@"local"];
            MTLSize local = MTLSizeMake([l[0] unsignedIntValue],[l[1] unsignedIntValue],[l[2] unsignedIntValue]);
            MTLSize groups = MTLSizeMake([grid[i][0] unsignedIntValue],[grid[i][1] unsignedIntValue],1);
            check(pipes[order[i]] && groups.width && groups.height && groups.width <= 243 && groups.height <= 360,
                  @"Invalid dispatch");
            passes.push_back({pipes[order[i]], groups, local});
        }
        scratch = [dev newBufferWithLength:[plan[@"scratch"] unsignedIntValue] options:MTLResourceStorageModePrivate];
        NSData *bytes = readFile(dir, [preset stringByAppendingString:@".bin"], plan[@"initializer_sha256"]);
        check(bytes.length == 27392, @"Unexpected weights");
        weights = [dev newBufferWithBytes:bytes.bytes length:bytes.length options:MTLResourceStorageModeShared];
        check(scratch && weights, @"Buffer allocation failed");
        c.width=W; c.height=H; c.renderW=rw; c.renderH=rh;
        c.scale[0]=float(W)/rw; c.scale[1]=float(H)/rh;
        c.invScale[0]=1.f/c.scale[0]; c.invScale[1]=1.f/c.scale[1];
        c.invSize[0]=1.f/W; c.invSize[1]=1.f/H;
        c.texSize[0]=W; c.texSize[1]=H;
        c.maxRender[0]=rw; c.maxRender[1]=rh;
        c.motionScale[0]=1.f/rw; c.motionScale[1]=1.f/rh;
        c.preExposure=c.prevExposure=1.f;
    }

    void validate(bool forSharpening=false) const {
        auto checkTexture=[](Texture t, MTLPixelFormat fmt, unsigned w, unsigned h) {
            check(t && t.pixelFormat == fmt && t.width == w && t.height == h &&
                  t.textureType == MTLTextureType2D, @"Invalid FSR4L texture");
        };
        MTLPixelFormat colorFormat=rgba;
#ifdef WF_FSR412_PACKED_INPUT
        if (color && color.pixelFormat==MTLPixelFormatRG11B10Float)
            colorFormat=MTLPixelFormatRG11B10Float;
#endif
        checkTexture(color,colorFormat,c.renderW,c.renderH);
        checkTexture(mv,MTLPixelFormatRG16Float,c.renderW,c.renderH);
        checkTexture(depth,MTLPixelFormatR32Float,c.renderW,c.renderH);
        checkTexture(history,rgba,W,H);
        checkTexture(reprojected,rgba,W,H);
        checkTexture(output,rgba,W,H);
        checkTexture(recurrent,MTLPixelFormatRGBA8Unorm,W,H);
        checkTexture(autoexp,MTLPixelFormatR32Float,2,1);
        checkTexture(exposure,MTLPixelFormatRG32Float,1,1);
        check(history!=output && history!=reprojected && output!=reprojected && output!=color,
              @"Aliased FSR4L texture");
        check(c.width==W && c.height==H && c.rcas==unsigned(forSharpening), @"Unsupported FSR4L options");
    }

    void encode(id<MTLCommandBuffer> cb, bool forSharpening=false) const {
        validate(forSharpening);
        for (unsigned i=0;i<passes.size();++i) encodePass(cb,i,weights);
    }

protected:
    void encodePass(id<MTLCommandBuffer> cb, unsigned i, Buffer model) const {
        const Pass& pass=passes[i];
        auto enc=[cb computeCommandEncoder];
        [enc setComputePipelineState:pass.pipeline];
        [enc setBuffer:scratch offset:0 atIndex:0];
        if (i==0) {
            [enc setBuffer:weights offset:0 atIndex:1];
            [enc setBytes:&c length:sizeof(c) atIndex:2];
            Texture in[]={history,mv,depth,color,recurrent,exposure,autoexp,reprojected};
            [enc setTextures:in withRange:NSMakeRange(0,8)];
            [enc setSamplerState:sampler atIndex:0];
        } else if (i==9) {
            [enc setBytes:&c length:sizeof(c) atIndex:1];
            Texture out[]={color,exposure,reprojected,history,output,recurrent,autoexp};
            [enc setTextures:out withRange:NSMakeRange(0,7)];
        } else if (i==2 || i==5 || i==7) {
            [enc setBuffer:model offset:0 atIndex:1];
            if (i!=2) [enc setBytes:sizes length:sizeof(sizes) atIndex:2];
        } else {
            [enc setBytes:sizes length:sizeof(sizes) atIndex:1];
        }
        [enc dispatchThreadgroups:pass.grid threadsPerThreadgroup:pass.local];
        [enc endEncoding];
    }
};
} // namespace fsr412
