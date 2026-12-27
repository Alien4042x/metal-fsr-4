#pragma once
// The client, provider and transport must use the same API and upscaler headers.
#ifdef WF_FSR_SDK_240
#include <upscalers/include/ffx_upscale.h>
#include <api/include/dx12/ffx_api_dx12.h>
static_assert(FFX_UPSCALER_VERSION == ((4u<<22)|(1u<<12)|2u), "Expected AMD FSR Upscaling 4.1.2");
#else
#include "../vendor/fsr-sdk/upscalers/include/ffx_upscale.h"
#include "../vendor/fsr-sdk/api/include/dx12/ffx_api_dx12.h"
#endif
