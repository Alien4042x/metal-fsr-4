#pragma once
#include <cstdint>
#if defined(WF_FSR412_LITE)
inline constexpr uint32_t wfFsr4ModelVersion=0x040102;
inline constexpr char wfFsr4VersionName[]="4.1.2 Lite WineForge experimental";
#else
inline constexpr uint32_t wfFsr4ModelVersion=0x040002;
inline constexpr char wfFsr4VersionName[]="4.0.2 WineForge experimental";
#endif
// Private provider ID. Keep the existing 4.0.2 ID and the original AMD IDs.
inline constexpr uint64_t wfFsr4VersionId=0x5746465352340000ull | (wfFsr4ModelVersion & 0xffffu);
inline constexpr bool wfFsr4MatchesModel(uint32_t actual) {
    return actual==wfFsr4ModelVersion || (!actual && wfFsr4ModelVersion==0x040002);
}
struct WfFsr4Status {
    uint32_t size=sizeof(WfFsr4Status),backend=0;
    uint64_t fsr4Dispatches=0,originalDispatches=0,allocatedBytes=0;
    char reason[192]{};
};
using PfnWfFsr4Status=uint32_t (*)(void**,WfFsr4Status*);
using PfnWfFsr4HistoryReadback=uint32_t (*)(void**,void*,void*,uint32_t,uint32_t);
using PfnWfFsr4TensorReadback=uint32_t (*)(void**,void*,void*,uint32_t,uint32_t,uint32_t);
