#pragma once
#include <stdint.h>

// Fixed ultrawide ML FG 4.0.1 dispatch shape, checked against every SDK call.
namespace tail401 {
constexpr unsigned first = 154, last = 188, count = last-first+1;
constexpr unsigned earlyFirst = 2, earlyLast = 148, earlyCount = earlyLast-earlyFirst+1;
constexpr uint64_t weightsSize = 10657152, constantSize = 1472;
#ifdef WF_FG402_CUBE
// Measured ML 4.0.2 raw UAV view for 3440 x 1440. Both sides must agree
// on the physical allocation before Metal wraps the D3D12 mapping.
constexpr uint32_t bridgeVersion = 3;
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
struct Args {
    uint32_t version, length, op, frame;
    uint64_t weights, constants, src, dst, size;
    double gpuMs;
    uint32_t completed, dispatched, mode, firstPass;
    double copyInMs, copyOutMs;
};
static_assert(sizeof(Args)==96);
}
