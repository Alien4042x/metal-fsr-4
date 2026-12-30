#pragma once
#include <stdint.h>
#include <stddef.h>
// Only op=0 uses params.reserved to negotiate a mapping lifetime. A peer
// that does not understand the request never returns the distinct reply.
constexpr uint32_t wfMapRequest=0x57464d31, wfMapAccepted=0x57464d32;
// op=0 only. Older libraries leave format[0] zero. Check before any GPU copies.
constexpr uint32_t wfLiteUnsharpened=0x57465531;
// op=0, format[1]. The peer accepts RGBA16F color with a D32S8 depth plane.
constexpr uint32_t wfLiteFloatColorDepth=0x57464331;
// Fixed-width process-local synchronous PE/Unix ABI; no COM/Metal pointer crosses it.
struct Fsr4FrameParams {
 uint32_t width,height,renderWidth,renderHeight;
 float jx,jy,mvx,mvy;
 uint32_t reset,inverted,jittered,reserved;
 float cx,cy,exposure,padding;
 uint32_t pitch[4],format[4],outputPitch;
};
struct FullMetalArgs {
 uint32_t version,size,op,pending,maxWidth,maxHeight,frame,completed;
 Fsr4FrameParams params;
 // ABI v1 reserved alignment gap. Native init returns 0xMMmmpp here.
 // Earlier native libraries leave this field zero.
 uint32_t modelVersion;
 uint64_t input[4],inputBytes[4],output,outputBytes;
 double gpuMs;
 uint64_t liveBytes;
 uint32_t validated;
 char error[256];
};
static_assert(sizeof(Fsr4FrameParams)==100,"shader parameter layout");
static_assert(offsetof(FullMetalArgs,modelVersion)==132,"native model tag");
static_assert(offsetof(FullMetalArgs,input)==136,"PE/native pointer alignment");
static_assert(sizeof(FullMetalArgs)==496,"full frame ABI");
