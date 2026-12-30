#pragma once
#include <stdint.h>
#include "../../../src/runtime/fg402_extents.hpp"

// The offline 4.0.1 probes retain their reference dispatch shapes.
namespace tail401 {
constexpr unsigned first = 154, last = 188, count = last-first+1;
constexpr unsigned earlyFirst = 2, earlyLast = 148, earlyCount = earlyLast-earlyFirst+1;
constexpr uint64_t weightsSize = 10657152, constantSize = 1472;
#ifdef WF_FG402_CUBE
// The ML 4.0.2 4K model has fixed physical tensor strides. Active dispatch
// sizes vary independently of the raw UAV view and page-aligned backing.
#ifdef WF_FG_PACKED_ASSETS
constexpr uint32_t bridgeVersion = 4;
#else
constexpr uint32_t bridgeVersion = 3;
#endif
constexpr uint64_t scratchSize = 58397248, transfer = scratchSize;
#else
constexpr uint32_t bridgeVersion = 2;
constexpr uint64_t scratchSize = 232915648, transfer = 64ull << 20;
#endif
constexpr uint64_t backing = (scratchSize + 65535) & ~65535ull;
enum Mode : uint32_t { Control, Metal, Wide, Direct, Dual, Fused, Both, Front, Matrix, Middle, Tiles, Stem, Shared, Fast, Modes };
constexpr uint32_t readDxilAssets = 3;
constexpr const char* names[] = {"control","metal","wide","direct","dual","fused","both","front","matrix","middle","tiles","stem","shared","fast"};
constexpr bool inPlace(unsigned mode) { return mode==Shared || mode==Fast; }
constexpr bool stem(unsigned mode) { return mode==Stem || inPlace(mode); }
constexpr bool tiled(unsigned mode) { return mode==Tiles || stem(mode); }
constexpr bool fullEarly(unsigned mode) { return mode==Middle || tiled(mode); }
constexpr bool matrix(unsigned mode) { return mode==Matrix || fullEarly(mode); }
constexpr bool extended(unsigned mode) { return mode==Front || matrix(mode); }
constexpr unsigned endEarly(unsigned mode) { return fullEarly(mode)?earlyLast:106u; }
constexpr unsigned beginEarly(unsigned mode) { return stem(mode)?earlyFirst:extended(mode)?57u:91u; }
constexpr unsigned nEarly(unsigned mode) { return endEarly(mode)-beginEarly(mode)+1; }
constexpr uint64_t earlyBytes(unsigned mode) { return (fullEarly(mode)?28ull:extended(mode)?24ull:16ull)<<20; }
constexpr bool prefetch(unsigned p) { return (p>=28 && p<=49 && p%3==1) || (p>=123 && p<=144 && !(p%3)); }
constexpr bool noWeights(unsigned p) {
    if (p<57) {
        if (p<=25) return p==18 || (p&1);
        if (p<=49) return p%3==0;
        return p!=50 && p!=52;
    }
    if (p>=107 && p<=148)
        return p!=108 && p!=110 && p!=115 && p!=117 && p!=119 && p!=145 && p!=147 &&
               !(p>=121 && p<=142 && (p-121)%3==0) && !prefetch(p);
    return p<=81 ? !(p&1) : p<=85 || (p&1);
}
constexpr unsigned waves(unsigned p) { return p>=26 && p<=47 && p%3==2 ? 4 : p>=63 && p<=77 && (p&1) ? 2 : 1; }
constexpr bool early(unsigned mode) { return extended(mode) || mode==Dual || mode==Fused || mode==Both; }
constexpr bool mapped(unsigned mode) { return extended(mode) || mode==Direct || mode==Dual || mode==Fused; }
constexpr unsigned start(unsigned mode) { return mode==Metal ? 156 : first; }
constexpr unsigned passes(unsigned mode) {
    return mode==Control ? 0u : (last-start(mode)+1)+(early(mode)?nEarly(mode):0u);
}
struct Grid { unsigned x,y,z; };
constexpr Grid grid(unsigned pso) {
    if (pso>=earlyFirst && pso<=56) {
        if (pso<=17) {
            if (pso&1) return {pso==9 || pso==17 ? 235u:119u,1,1};
            return {pso==8 || pso==16 ? 14u:7u,96,1};
        }
        if (pso==18) return {14,6,1};
        if (pso==19 || pso==53) return {36,1,1};
        if (pso==20 || pso==22) return {4,24,6};
        if (pso==21 || pso==23 || pso==51) return {12,1,1};
        if (pso==24) return {2,12,12};
        if (pso==25) return {5,1,1};
        if (pso<=49) return prefetch(pso)?Grid{5190,1,1}: pso%3==0?Grid{5,1,1}:Grid{2,12,12};
        if (pso==50) return {2,12,6};
        if (pso==52) return {4,24,1};
        if (pso==54) return {7,96,1};
        return {pso==55?119u:235u,1,1};
    }
    if (pso>=57 && pso<=81) {
        if (!(pso&1)) return {pso==58 || pso==60 || pso==80 ? 36u:12u,1,1};
        if (pso<=59) return {4,48,1};
        if (pso==61) return {4,24,8};
        if (pso<=77) return {2,24,8};
        return pso==79 ? Grid{4,24,4} : Grid{7,48,1};
    }
    if (pso==82 || pso==87 || pso==89) return {119,1,1};
    if (pso==83) return {14,192,1};
    if (pso==84 || pso==85) return {235,1,1};
    if (pso==86 || pso==88) return {7,96,1};
    if (pso==90) return {7,48,6};
    if (pso==107 || pso==120 || (pso>=122 && pso<=143 && (pso-122)%3==0)) return {36,1,1};
    if (pso==108) return {7,48,3};
    if (pso==109 || pso==116 || pso==118 || pso==146) return {119,1,1};
    if (pso==110 || pso==147) return {14,96,1};
    if (pso==111 || pso==113 || pso==114 || pso==148) return {235,1,1};
    if (pso==112) return {14,192,1};
    if (pso==115 || pso==117) return {7,96,1};
    if (pso==119) return {4,48,1};
    if (prefetch(pso)) return {326,1,1};
    if (pso>=121 && pso<=142) return {4,48,3};
    if (pso==145) return {7,48,2};
    if (pso>=91 && pso<=106) return pso&1 ? Grid{36,1,1} : Grid{4,48,6};
    if (pso==154 || pso==188) return {27,360,1};
    if (pso==155 || pso==187) return {439,1,1};
    if (pso==156) return {14,180,1};
    if (pso==166) return {7,90,1};
    if (pso==186) return {27,180,2};
    const bool small = pso>=167 && pso<=176;
    if (pso&1) return {small?112u:221u,1,1};
    return small ? Grid{14,90,1} : Grid{27,180,1};
}
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
// The provider owns the active dispatch sizes. Do not scale the historical
// grid: even a smaller image may need MORE groups to clear its right border.
constexpr bool translated(unsigned p) {
    return (p>=earlyFirst && p<=earlyLast) || (p>=first && p<=last);
}
constexpr bool validDispatch(unsigned p,Grid g) {
    if (!translated(p) || !g.x || !g.y) return false;
    const auto reference=grid(p);
    if (g.z!=reference.z) return false; // Channel partitions depend on weights only.
    if (prefetch(p)) return g.x==reference.x && g.y==1;
    if (reference.y==1) {
        // Up to 33 right padding columns, one left column and two padded
        // rows in the largest (960 x 540) tensor, at 32 points per group.
        return g.y==1 && g.x<=((960+34)*2+540*34+31)/32;
    }
    // Bounds of the pinned 4K tensors in threadgroups. The SDK rounds
    // the two stages independently. No 8K allocation is admitted here.
    if (p>=first) {
        if (p==154 || p==188) return g.x<=30 && g.y<=540;
        if (p==156) return g.x<=15 && g.y<=270;
        if (p==166) return g.x<=8 && g.y<=135;
        if (p>=168 && p<=176) return g.x<=15 && g.y<=135;
        return g.x<=30 && g.y<=270;
    }
    if (p==18) return g.x<=15 && g.y<=9;
    if (p==83 || p==112) return g.x<=15 && g.y<=288;
    if (p==8 || p==16 || p==110 || p==147) return g.x<=15 && g.y<=144;
    if (p<=17 || p==54 || p==86 || p==88 || p==115 || p==117)
        return g.x<=8 && g.y<=144;
    if (p==81 || p==90 || p==108 || p==145) return g.x<=8 && g.y<=72;
    if (p>=24 && p<=50) return g.x<=2 && g.y<=18;
    if (p>=63 && p<=77) return g.x<=2 && g.y<=36;
    if (p==20 || p==22 || p==52 || p==61 || p==79) return g.x<=4 && g.y<=36;
    return g.x<=4 && g.y<=72;
}
// The first convolution of each stage uses a uint4 from the SDK's b1
// buffer. One threadgroup covers 32 pixels of one row. The final pass
// writes the same late-stage dimensions with a different constant slot.
constexpr unsigned sizeSlot(unsigned p) {
    return p==2 ? 2 : p==154 ? 73 : p==188 ? 90 : 0;
}
constexpr bool matchesTensor(unsigned p,Grid g,unsigned width,unsigned height) {
    return sizeSlot(p) && width && height && width<=(p==2?256u:960u) &&
           height<=(p==2?144u:540u) && g.x==(width+31)/32 && g.y==height && g.z==1;
}
struct Schedule {
    Grid groups[last+1];
    bool valid() const {
        for(unsigned p=earlyFirst;p<=last;++p)
            if(translated(p) && !validDispatch(p,groups[p]))return false;
        return groups[first].x==groups[last].x && groups[first].y==groups[last].y;
    }
};
#endif
struct Args {
    uint32_t version, length, op, frame;
    uint64_t weights, constants, src, dst, size;
    double gpuMs;
    uint32_t completed, dispatched, mode, firstPass;
    double copyInMs, copyOutMs;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    Schedule schedule;
#endif
};
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
static_assert(sizeof(Args)==2368 && sizeof(Schedule)==2268);
#else
static_assert(sizeof(Args)==96);
#endif
}
