#pragma once

#include <memory>

namespace wfHudTrace {
class EdgeReadback {
    struct Copy {
        Microsoft::WRL::ComPtr<ID3D12Resource> buffer;
        Microsoft::WRL::ComPtr<ID3D12CommandAllocator> allocator;
        Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList> list;
    };
    std::array<Copy, 2> copies;
    Microsoft::WRL::ComPtr<ID3D12Resource> target;
    Microsoft::WRL::ComPtr<ID3D12Fence> fence;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT layout{};
    UINT64 size = 0;
    bool rgba = false;
    bool rgb10 = false;

    bool prepareCopy(ID3D12Device* device, UINT node, Copy& copy, D3D12_RESOURCE_STATES state) {
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_READBACK;
        heap.CreationNodeMask = heap.VisibleNodeMask = node ? node : 1;
        D3D12_RESOURCE_DESC buffer{};
        buffer.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        buffer.Width = size;
        buffer.Height = buffer.DepthOrArraySize = buffer.MipLevels = buffer.SampleDesc.Count = 1;
        buffer.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        if (FAILED(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buffer,
                       D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&copy.buffer))) ||
            FAILED(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&copy.allocator))) ||
            FAILED(device->CreateCommandList(node, D3D12_COMMAND_LIST_TYPE_DIRECT, copy.allocator.Get(),
                                             nullptr, IID_PPV_ARGS(&copy.list)))) return false;
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition = {target.Get(), 0, state, D3D12_RESOURCE_STATE_COPY_SOURCE};
        const bool transition = state != D3D12_RESOURCE_STATE_COPY_SOURCE;
        if (transition) copy.list->ResourceBarrier(1, &barrier);
        D3D12_TEXTURE_COPY_LOCATION src{}, dst{};
        src.pResource = target.Get();
        src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        dst.pResource = copy.buffer.Get();
        dst.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        dst.PlacedFootprint = layout;
        copy.list->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
        if (transition) {
            std::swap(barrier.Transition.StateBefore, barrier.Transition.StateAfter);
            copy.list->ResourceBarrier(1, &barrier);
        }
        return SUCCEEDED(copy.list->Close());
    }

    bool save(unsigned index, const wchar_t* path) {
        const auto width = layout.Footprint.Width, height = layout.Footprint.Height;
        auto file = _wfopen(path, L"wbx");
        if (!file) return false;
        void* mapped = nullptr;
        const D3D12_RANGE read{SIZE_T(layout.Offset), SIZE_T(size)}, noWrites{};
        if (FAILED(copies[index].buffer->Map(0, &read, &mapped))) {
            std::fclose(file);
            DeleteFileW(path);
            return false;
        }
        unsigned char header[18]{};
        header[2] = 2;
        header[12] = width & 255;
        header[13] = width >> 8;
        header[14] = height & 255;
        header[15] = height >> 8;
        header[16] = 24;
        header[17] = 0x20;
        std::array<unsigned char, 8192 * 3> row;
        bool ok = std::fwrite(header, 1, sizeof(header), file) == sizeof(header);
        for (UINT y = 0; y < height && ok; ++y) {
            const auto* pixels = static_cast<const unsigned char*>(mapped) +
                                 layout.Offset + size_t(y) * layout.Footprint.RowPitch;
            for (UINT x = 0; x < width; ++x) {
                const auto* pixel = pixels + 4 * x;
                auto* out = row.data() + 3 * x;
                if (rgb10) {
                    UINT value;
                    std::memcpy(&value, pixel, sizeof(value));
                    out[0] = ((value >> 20) & 1023) >> 2;
                    out[1] = ((value >> 10) & 1023) >> 2;
                    out[2] = (value & 1023) >> 2;
                } else {
                    out[0] = pixel[rgba ? 2 : 0];
                    out[1] = pixel[1];
                    out[2] = pixel[rgba ? 0 : 2];
                }
            }
            ok = std::fwrite(row.data(), 3, width, file) == width;
        }
        copies[index].buffer->Unmap(0, &noWrites);
        ok = std::fclose(file) == 0 && ok;
        if (!ok) DeleteFileW(path);
        return ok;
    }

public:
    const char* prepare(ID3D12CommandQueue* queue, const EdgePlan& plan) {
        target = plan.target;
        const auto desc = target->GetDesc();
        rgba = desc.Format == DXGI_FORMAT_R8G8B8A8_UNORM || desc.Format == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
        rgb10 = desc.Format == DXGI_FORMAT_R10G10B10A2_UNORM;
        const bool bgra = desc.Format == DXGI_FORMAT_B8G8R8A8_UNORM || desc.Format == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB;
        if (desc.Dimension != D3D12_RESOURCE_DIMENSION_TEXTURE2D || !(rgba || bgra || rgb10) ||
            desc.DepthOrArraySize != 1 || desc.MipLevels != 1 || desc.SampleDesc.Count != 1 ||
            !desc.Width || !desc.Height || desc.Width > 8192 || desc.Height > 8192) return "unsupported_surface";
        const auto queueDesc = queue->GetDesc();
        Microsoft::WRL::ComPtr<ID3D12Device> device;
        if (queueDesc.Type != D3D12_COMMAND_LIST_TYPE_DIRECT ||
            FAILED(queue->GetDevice(IID_PPV_ARGS(&device)))) return "unsupported_queue";
        device->GetCopyableFootprints(&desc, 0, 1, 0, &layout, nullptr, nullptr, &size);
        if (!size || size > 128ull * 1024 * 1024 || layout.Footprint.RowPitch < desc.Width * 4 ||
            layout.Footprint.Width != desc.Width || layout.Footprint.Height != desc.Height)
            return "invalid_readback_layout";
        if (FAILED(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence))) ||
            !prepareCopy(device.Get(), queueDesc.NodeMask, copies[0], plan.before) ||
            !prepareCopy(device.Get(), queueDesc.NodeMask, copies[1], plan.after))
            return "readback_setup_failed";
        return nullptr;
    }

    ID3D12CommandList* list(unsigned index) const { return copies[index].list.Get(); }

    bool finish(ID3D12CommandQueue* queue) {
        if (FAILED(queue->Signal(fence.Get(), 1))) return false;
        const HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        if (!event) return false;
        const bool ok = SUCCEEDED(fence->SetEventOnCompletion(1, event)) &&
                        WaitForSingleObject(event, 5000) == WAIT_OBJECT_0;
        CloseHandle(event);
        return ok && fence->GetCompletedValue() == 1;
    }

    bool savePair(const wchar_t* prefix) {
        wchar_t before[MAX_PATH], after[MAX_PATH];
        if (std::swprintf(before, MAX_PATH, L"%ls-before.tga", prefix) < 0 ||
            std::swprintf(after, MAX_PATH, L"%ls-after.tga", prefix) < 0) return false;
        if (!save(0, before)) return false;
        if (save(1, after)) return true;
        DeleteFileW(before);
        return false;
    }
};
}
