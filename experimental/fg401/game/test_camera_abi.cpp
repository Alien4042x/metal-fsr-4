// Compile with the same MinGW headers as the opt-in DXGI probe, -fsyntax-only.
#define CINTERFACE
#include <windows.h>
#include <d3d12.h>
#include <cstddef>

#define VERIFY(Table, Method, Slot) static_assert(offsetof(Table##Vtbl, Method) == Slot * sizeof(void*))
VERIFY(ID3D12Device, CreateRootSignature, 16);
VERIFY(ID3D12Device, CreateDepthStencilView, 21);
VERIFY(ID3D12GraphicsCommandList, SetGraphicsRootSignature, 30);
VERIFY(ID3D12GraphicsCommandList, SetGraphicsRootConstantBufferView, 38);
VERIFY(ID3D12Resource, Map, 8);
VERIFY(ID3D12Resource, GetGPUVirtualAddress, 11);
#undef VERIFY
