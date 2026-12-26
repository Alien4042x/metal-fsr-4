#pragma once

#include <d3d12.h>
#include <wrl/client.h>
#include <array>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <utility>

// WKPDID_D3DDebugObjectNameW from DirectX-Headers. Older MinGW headers omit it.
inline constexpr GUID d3d12WideDebugName{0x4cca5fd8, 0x921f, 0x42c8,
                                       {0x85, 0x66, 0x70, 0xca, 0xf2, 0xa9, 0xb7, 0x41}};

inline bool isNamedHudTexture(ID3D12Resource* resource) {
    wchar_t wide[128]{};
    UINT size = sizeof(wide) - sizeof(wchar_t);
    if (SUCCEEDED(resource->GetPrivateData(d3d12WideDebugName, &size, wide)) &&
        std::wcscmp(wide, L"$Cached3DHUD") == 0) return true;
    char name[128]{};
    size = sizeof(name) - 1;
    return SUCCEEDED(resource->GetPrivateData(WKPDID_D3DDebugObjectName, &size, name)) &&
        std::strcmp(name, "$Cached3DHUD") == 0;
}

class HudDumpTrigger {
    static constexpr unsigned recordingLimit = 16;
    wchar_t path[MAX_PATH]{};
    unsigned remaining = 0;
    bool started = false;

public:
    HudDumpTrigger() {
        const DWORD length = GetEnvironmentVariableW(L"METAL_FG_HUD_TRIGGER_PATH", path, MAX_PATH);
        if (length < 4 || length >= MAX_PATH || path[1] != L':' || path[2] != L'\\')
            path[0] = 0;
    }

    bool beginRecording() {
        if (!path[0]) return false;
        if (!started) {
            const DWORD attributes = GetFileAttributesW(path);
            if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_DIRECTORY))
                return false;
            started = true;
            remaining = recordingLimit;
            std::fprintf(stderr, "HUD_DUMP trigger_started recordings=%u\n", recordingLimit);
        }
        if (!remaining) return false;
        --remaining;
        return true;
    }

    bool firstRecording() const { return remaining == recordingLimit - 1; }
    bool lastRecording() const { return remaining == 0; }
    void finish() { remaining = 0; }
};

class HudTextureDump {
    wchar_t path[MAX_PATH]{};
    Microsoft::WRL::ComPtr<ID3D12Resource> source, readback;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT layout{};
    UINT64 size = 0;
    bool sawHud = false;
    bool attempted = false;

    void copy(ID3D12Device* device, ID3D12GraphicsCommandList* list,
              const D3D12_RESOURCE_TRANSITION_BARRIER& observed) {
        const auto desc = observed.pResource->GetDesc();
        const auto format = desc.Format;
        if (desc.Dimension != D3D12_RESOURCE_DIMENSION_TEXTURE2D ||
            desc.DepthOrArraySize != 1 || desc.MipLevels != 1 || desc.SampleDesc.Count != 1 ||
            !desc.Width || !desc.Height || desc.Width > 8192 || desc.Height > 8192 ||
            (format != DXGI_FORMAT_R8G8B8A8_UNORM && format != DXGI_FORMAT_R8G8B8A8_UNORM_SRGB &&
             format != DXGI_FORMAT_B8G8R8A8_UNORM && format != DXGI_FORMAT_B8G8R8A8_UNORM_SRGB)) {
            std::fprintf(stderr, "HUD_DUMP unsupported_format_or_shape format=%u width=%llu height=%u\n",
                         unsigned(format), static_cast<unsigned long long>(desc.Width), desc.Height);
            return;
        }

        device->GetCopyableFootprints(&desc, 0, 1, 0, &layout, nullptr, nullptr, &size);
        if (!size || size > 128ull * 1024 * 1024 ||
            layout.Footprint.RowPitch < desc.Width * 4 ||
            layout.Footprint.Width != desc.Width || layout.Footprint.Height != desc.Height) {
            std::fputs("HUD_DUMP invalid_readback_layout\n", stderr);
            return;
        }
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_READBACK;
        heap.CreationNodeMask = heap.VisibleNodeMask = 1;
        D3D12_RESOURCE_DESC buffer{};
        buffer.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        buffer.Width = size;
        buffer.Height = buffer.DepthOrArraySize = buffer.MipLevels = buffer.SampleDesc.Count = 1;
        buffer.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        if (FAILED(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buffer,
                   D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&readback)))) {
            std::fputs("HUD_DUMP readback_allocation_failed\n", stderr);
            return;
        }

        source = observed.pResource;
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition = {source.Get(), 0, observed.StateAfter, D3D12_RESOURCE_STATE_COPY_SOURCE};
        list->ResourceBarrier(1, &barrier);
        D3D12_TEXTURE_COPY_LOCATION src{}, dst{};
        src.pResource = source.Get();
        src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        dst.pResource = readback.Get();
        dst.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        dst.PlacedFootprint = layout;
        list->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
        std::swap(barrier.Transition.StateBefore, barrier.Transition.StateAfter);
        list->ResourceBarrier(1, &barrier);
    }

public:
    void enable() {
        const DWORD length = GetEnvironmentVariableW(L"METAL_FG_HUD_DUMP_PATH", path, MAX_PATH);
        if (!length || length >= MAX_PATH || length < 4 || path[1] != L':' || path[2] != L'\\')
            path[0] = 0;
    }

    // Called after the original barrier batch, before the next game command.
    void observe(ID3D12Device* device, ID3D12GraphicsCommandList* list,
                 UINT count, const D3D12_RESOURCE_BARRIER* barriers) {
        if (!path[0] || attempted) return;
        constexpr unsigned shaderRead = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE |
                                        D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE;
        for (UINT i = count; i > 0; --i) {
            const auto& barrier = barriers[i - 1];
            // An alias barrier later in the batch makes the earlier resource unsafe to read.
            if (barrier.Type == D3D12_RESOURCE_BARRIER_TYPE_ALIASING) return;
            if (barrier.Type != D3D12_RESOURCE_BARRIER_TYPE_TRANSITION) continue;
            const auto& transition = barrier.Transition;
            if (!transition.pResource || !isNamedHudTexture(transition.pResource)) continue;
            sawHud = true;
            const unsigned after = transition.StateAfter;
            if (barrier.Flags == D3D12_RESOURCE_BARRIER_FLAG_NONE &&
                (transition.Subresource == 0 || transition.Subresource == D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES) &&
                transition.StateBefore == D3D12_RESOURCE_STATE_RENDER_TARGET && after && !(after & ~shaderRead)) {
                attempted = true;
                copy(device, list, transition);
            }
            return;
        }
    }

    // The owner waits for the continuation fence before exporting the texture.
    bool copyRecorded() const { return readback != nullptr; }

    void save(bool reportMissing = true) {
        if (!path[0]) return;
        if (!readback) {
            if (!attempted && reportMissing)
                std::fputs(sawHud ? "HUD_DUMP no_supported_render_target_to_shader_transition\n"
                                 : "HUD_DUMP named_texture_transition_missing\n", stderr);
            return;
        }
        const UINT width = layout.Footprint.Width, height = layout.Footprint.Height;
        std::array<unsigned char, 8192 * 4> row;
        const DWORD rowBytes = width * 4;
        void* mapped = nullptr;
        const D3D12_RANGE read{SIZE_T(layout.Offset), SIZE_T(size)};
        if (FAILED(readback->Map(0, &read, &mapped))) {
            std::fputs("HUD_DUMP readback_map_failed\n", stderr);
            return;
        }
        const D3D12_RANGE noWrites{};
        HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            std::fprintf(stderr, "HUD_DUMP cannot_create_file error=%lu\n", static_cast<unsigned long>(GetLastError()));
            readback->Unmap(0, &noWrites);
            return;
        }
        unsigned char header[18]{};
        header[2] = 2;  // Uncompressed true color.
        header[12] = width & 255;
        header[13] = width >> 8;
        header[14] = height & 255;
        header[15] = height >> 8;
        header[16] = 32;
        header[17] = 0x28;  // Top-left origin and 8 bits of alpha.
        const auto write = [file](const void* data, DWORD length) {
            DWORD written = 0;
            return WriteFile(file, data, length, &written, nullptr) && written == length;
        };
        bool ok = write(header, sizeof(header));
        unsigned transparent = 0, partial = 0, opaque = 0;
        const auto format = layout.Footprint.Format;
        const bool rgba = format == DXGI_FORMAT_R8G8B8A8_UNORM || format == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
        for (UINT y = 0; y < height && ok; ++y) {
            const auto* pixels = static_cast<const unsigned char*>(mapped) +
                                 layout.Offset + size_t(y) * layout.Footprint.RowPitch;
            std::memcpy(row.data(), pixels, rowBytes);
            for (UINT x = 0; x < rowBytes; x += 4) {
                if (rgba) std::swap(row[x], row[x + 2]);
                const auto alpha = row[x + 3];
                transparent += alpha == 0;
                partial += alpha > 0 && alpha < 255;
                opaque += alpha == 255;
            }
            ok = write(row.data(), rowBytes);
        }
        readback->Unmap(0, &noWrites);
        ok = CloseHandle(file) && ok;
        if (ok) std::fprintf(stderr, "HUD_DUMP saved width=%u height=%u transparent=%u partial=%u opaque=%u format=%u\n",
                             width, height, transparent, partial, opaque, unsigned(format));
        else std::fputs("HUD_DUMP incomplete_file\n", stderr);
    }

    void abandonSubmittedCopy() {
        if (!readback) return;
        // Keep both references until process exit if the GPU may still own the copy.
        source.Detach();
        readback.Detach();
        std::fputs("HUD_DUMP readback_completion_unconfirmed\n", stderr);
    }
};
