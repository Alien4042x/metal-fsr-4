#pragma once
#include "abi.hpp"
#include "../capture176.hpp"
#include "../../../src/bridge/dll_native_split.hpp"
#include "../../../src/bridge/wine_unix_dispatch.hpp"
#include <winternl.h>
#include <memory>

// Hidden cube only. Validate the real SDK's complete command stream, replace one
// or two contiguous regions, and time the *same* generation submission in A/B.
struct TailTrial {
    using Slice = FgCapture176::Slice;
    using Buffer = FgCapture176::Buffer;
    using Query = LONG(NTAPI*)(HANDLE,const void*,int,void*,SIZE_T,SIZE_T*);
    struct Frame {
        FgGroupList::Trace trace{};
        unsigned intercepted=0, dispatched=0;
        double wall=0, native=0, headMs=0, middleMs=0, tailMs=0;
        Clock::time_point boundary{};
        struct Stage {double gpu=0, in=0, out=0, total=0;} stage[2];
        Buffer pixels;
    };
    FgCapture176 views;
    Slice before, after, earlyBefore, earlyAfter, readback, weights, upload, firstWeights;
    ID3D12Device* device=nullptr;
    Microsoft::WRL::ComPtr<ID3D12Fence> fence;
    UINT64 serial=0;
    Query query=nullptr;
    WineUnixDispatch call=nullptr;
    uint64_t handles[2]{};
    bool graphLoaded=false;
    tail401::Args args{};
    unsigned char constants[tail401::count][tail401::constantSize]{};
    std::vector<Frame> frames;
    unsigned char earlyConstants[tail401::earlyCount][tail401::constantSize]{};
    unsigned variant=tail401::Modes;
    Microsoft::WRL::ComPtr<ID3D12CommandAllocator> allocator;
    Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList> middle;
    bool metal=false, pixels=false;
    void* mappedRead=nullptr;
    void* mappedWrite=nullptr;
    bool dual() const { return tail401::early(variant); }
    unsigned stages() const { return dual()?2u:1u; }
    unsigned expected() const { return tail401::passes(variant); }
    unsigned current=0;
#ifdef WF_FG401_GAME
    // SDK frame IDs can skip and are independent of the two reusable records.
    unsigned sequence=0;
#endif
    std::atomic<ID3D12GraphicsCommandList*> pending{nullptr};
    std::unique_ptr<DllNativeSplit> split;
    inline static TailTrial* active=nullptr;

    void invoke(unsigned op) {
        args.op=op;
        args.completed=args.dispatched=0;
        args.gpuMs=0;
        const LONG rc=call(handles[1],0,&args);
        if (rc) fprintf(stderr,"TAIL_CALL op=%u status=%ld\n",op,rc);
        need(!rc && args.completed==1,"native tail call");
    }
    void loadNative(const wchar_t* library = nullptr) {
        auto nt=GetModuleHandleW(L"ntdll.dll");
        query=reinterpret_cast<Query>(GetProcAddress(nt,"NtQueryVirtualMemory"));
        call=wineUnixDispatch(nt);
        wchar_t path[4096]{};
        const auto n=library ? wcslen(library) : GetEnvironmentVariableW(L"WF_FG401_TAIL_LIB",path,4096);
        need(query && call && n && n<4096,"tail path and Wine dispatch");
        if(library) memcpy(path,library,(n+1)*sizeof(wchar_t));
        UNICODE_STRING name{USHORT(n*2),USHORT(n*2+2),path};
        auto status=query(GetCurrentProcess(),&name,1002,handles,sizeof(handles),nullptr);
        need(!status && handles[0] && handles[1],"tail native library");
        args.version=tail401::bridgeVersion;
        args.mode=variant;
        args.length=sizeof(args);
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
        args.schedule={};
#endif
        args.size=tail401::transfer;
        args.constants=uintptr_t(constants);
        invoke(0);
        graphLoaded=true;
    }
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE) && defined(WF_FG401_GAME)
    // Only after the provider and all of its queue work have drained. The
    // FgCapture176 observers are pinned and keep their original addresses.
    void releaseGraph(){
        need(!pending.load()&&!split,"live FG recording at teardown");
        if(graphLoaded){invoke(2);graphLoaded=false;}
        if(mappedRead)views.direct->Unmap(0,nullptr);
        mappedRead=mappedWrite=nullptr;
        firstWeights={};
        {
            std::lock_guard<std::mutex> lock(views.guard);
            views.views.clear();views.uploads.clear();views.direct.Reset();
        }
        if(handles[0])
            need(!query(GetCurrentProcess(),&handles[0],1004,nullptr,0,nullptr),"close Metal library");
        handles[0]=handles[1]=0;
        sequence=current=0;
    }
#endif
    void init(ID3D12Device* d,const char* mode,bool capture,bool deferredNative=false) {
        for (unsigned i=0;i<tail401::Modes;i++) if (!strcmp(mode,tail401::names[i])) variant=i;
        need(!active && variant<tail401::Modes,"tail mode");
        active=this;
        metal=variant!=tail401::Control;
        pixels=capture;
        device=d;
        frames.resize(MaxFrames);
        views.install(device);
        check(d->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"tail fence");
        if (pixels) {
            need(MaxFrames==8 && views.allocate(before,tail401::scratchSize) &&
                 views.allocate(after,tail401::scratchSize) &&
                 views.allocate(earlyBefore,tail401::scratchSize) &&
                 views.allocate(earlyAfter,tail401::scratchSize),"tail validation buffers");
        }
        if (metal || pixels) need(views.allocate(weights,tail401::weightsSize),"weights allocation");
        if (!metal) return;
        if (tail401::inPlace(variant)) {
            views.directBytes=tail401::scratchSize;
            views.directBacking=tail401::backing;
            if (!deferredNative) loadNative();
            return;
        }
        need(views.allocate(readback,tail401::transfer),
             "tail readback buffers");
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type=D3D12_HEAP_TYPE_UPLOAD;
        auto desc=readback.buffer->GetDesc();
        if (tail401::mapped(variant)) desc.Width=tail401::backing;
        check(d->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,D3D12_RESOURCE_STATE_GENERIC_READ,
              nullptr,IID_PPV_ARGS(upload.buffer.GetAddressOf())),"tail upload buffer");
        upload.bytes=tail401::transfer;
        if (tail401::mapped(variant)) {
            D3D12_RANGE all{0,tail401::transfer},none{};
            check(readback.buffer->Map(0,&all,&mappedRead),"persistent readback");
            check(upload.buffer->Map(0,&none,&mappedWrite),"persistent upload");
        }
        loadNative();
    }
    void observeQueue(ID3D12CommandQueue* queue) {
        auto slot=*reinterpret_cast<void***>(queue)+10;
        need(*slot && !DllNativeSplit::queueOriginal,"exclusive tail observer");
        DWORD old=0,tmp=0;
        need(VirtualProtect(slot,sizeof(void*),PAGE_READWRITE,&old),"tail queue protection");
        DllNativeSplit::queueOriginal=reinterpret_cast<DllNativeSplit::Execute>(*slot);
        *slot=reinterpret_cast<void*>(&execute);
        need(VirtualProtect(slot,sizeof(void*),old,&tmp),"restore queue protection");
    }
    void wait(ID3D12CommandQueue* q) {
        const auto value=++serial;
        check(q->Signal(fence.Get(),value),"tail signal");
        HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);
        need(event!=nullptr,"tail event");
        check(fence->SetEventOnCompletion(value,event),"tail completion");
        const auto rc=WaitForSingleObject(event,15000);
        CloseHandle(event);
        need(rc==WAIT_OBJECT_0 && fence->GetCompletedValue()==value,"tail timeout");
    }
    static void STDMETHODCALLTYPE execute(ID3D12CommandQueue* q,UINT n,ID3D12CommandList*const* lists) noexcept {
        try {
            auto& t=*active;
            auto list=t.pending.load(std::memory_order_acquire);
            if (!list || std::find(lists,lists+n,list)==lists+n)
                return DllNativeSplit::queueOriginal(q,n,lists);
            // Do not attribute any earlier queued rendering to this dispatch.
            need(n==1 && t.current<t.frames.size(),"unexpected FG submission batch");
            t.wait(q);
            const auto start=Clock::now();
            t.frames[t.current].boundary=start;
            if (t.metal) DllNativeSplit::execute(q,n,lists);
            else DllNativeSplit::queueOriginal(q,n,lists);
            t.wait(q);
            auto& frame=t.frames[t.current];
            const auto end=Clock::now();
            frame.wall=elapsed(start,end)*1000.0;
            if (t.dual()) frame.tailMs=elapsed(frame.boundary,end)*1000.0;
            if (t.metal) {
                need(t.split && !t.split->abandoned && t.split->submitted,"lost tail split");
                t.split->completion();
                need(t.split->completed && frame.dispatched==t.expected(),"tail incomplete");
                t.split.reset();
                t.middle.Reset();
                t.allocator.Reset();
            }
            t.pending.store(nullptr,std::memory_order_release);
        } catch (const std::exception& e) {
            fprintf(stderr,"FAIL TAIL_EXECUTE %s count=%u\n",e.what(),n);
            ExitProcess(87);
        }
    }

    void native(bool prefix) {
        const auto started=Clock::now();
        auto& frame=frames.at(current);
        const auto first=prefix?tail401::beginEarly(variant):tail401::start(variant);
        const auto n=prefix?tail401::nEarly(variant):tail401::last-first+1;
        const auto bytes=prefix?tail401::earlyBytes(variant):tail401::transfer;
        need(frame.intercepted==tail401::count+tail401::earlyCount &&
             frame.dispatched==(!prefix && dual()?tail401::nEarly(variant):0),"wrong tail bindings");
        void *src=nullptr,*dst=nullptr,*init=nullptr;
        D3D12_RANGE span{0,SIZE_T(bytes)},none{};
        if (tail401::mapped(variant)) {
            src=mappedRead;
            dst=mappedWrite;
        } else {
            check(readback.buffer->Map(0,&span,&src),"tail input map");
            check(upload.buffer->Map(0,&none,&dst),"tail output map");
        }
        if (!current && !frame.dispatched) check(weights.buffer->Map(0,nullptr,&init),"weights map");
#ifdef WF_FG401_GAME
        args.frame=sequence;
#else
        args.frame=current;
#endif
        args.firstPass=first;
        args.size=bytes;
        args.constants=prefix?uintptr_t(earlyConstants[first-tail401::earlyFirst]):uintptr_t(constants[first-tail401::first]);
        args.weights=uintptr_t(init);
        args.src=uintptr_t(src);
        args.dst=uintptr_t(dst);
        invoke(1);
        need(args.dispatched==n && args.gpuMs>0,"incomplete native segment");
        frame.native+=args.gpuMs;
        frame.dispatched+=args.dispatched;
        if (!tail401::mapped(variant)) {
            upload.buffer->Unmap(0,&span);
            readback.buffer->Unmap(0,&none);
        }
        if (init) weights.buffer->Unmap(0,&none);
        args.src=args.dst=args.weights=0;
        frame.stage[prefix?0:1]={args.gpuMs,args.copyInMs,args.copyOutMs,elapsed(started,Clock::now())*1000.0};
    }
    void bridge() {
        auto& frame=frames.at(current);
        if (dual()) {
            frame.headMs=elapsed(frame.boundary,Clock::now())*1000.0;
            native(true);
            const auto start=Clock::now();
            // The middle list reads the first result and records the second input.
            // Reuse both mapped buffers only after all of its copies have finished.
            ID3D12CommandList* batch[]={middle.Get()};
            DllNativeSplit::queueOriginal(split->queue,1,batch);
            wait(split->queue);
            frame.middleMs=elapsed(start,Clock::now())*1000.0;
        }
        native(false);
        frame.boundary=Clock::now();
    }
    void cut(ID3D12GraphicsCommandList*& cmd,Slice scratch,Slice initializer,
             ID3D12DescriptorHeap* heap,bool prefix) {
        const bool begin=prefix || !dual();
        const auto bytes=prefix?tail401::earlyBytes(variant):tail401::transfer;
        need(scratch.bytes>=bytes && heap && initializer.buffer,"tail split input");
        if (begin && !current) {
            firstWeights=initializer;
            FgCapture176::read(cmd,initializer,weights,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        }
        need(FgCapture176::same(initializer,firstWeights),"weights switched");
        if (tail401::inPlace(variant)) {
            need(views.direct && scratch.buffer.Get()==views.direct.Get() && scratch.offset==0 &&
                 scratch.bytes==tail401::scratchSize && views.direct->GetDesc().Width==tail401::backing,
                 "shared UAV identity");
            if (!mappedRead) {
                need(!current && begin,"late shared mapping");
                check(views.direct->Map(0,nullptr,&mappedRead),"map FG scratch");
                need(mappedRead!=nullptr,"empty FG scratch");
                mappedWrite=mappedRead;
                printf("FG401_SHARED bytes=%llu backing=%llu in_place=1\n",
                       (unsigned long long)scratch.bytes,(unsigned long long)tail401::backing);
            }
        } else {
            scratch.bytes=bytes;
            FgCapture176::read(cmd,scratch,readback,D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        }
        if (begin) {
            need(!split && !DllNativeSplit::current,"tail split state");
            split=std::make_unique<DllNativeSplit>(device,cmd,[this](){bridge();},false);
            if (prefix) {
                auto type=split->tail->GetType();
                check(device->CreateCommandAllocator(type,IID_PPV_ARGS(allocator.GetAddressOf())),"middle allocator");
                check(device->CreateCommandList(0,type,allocator.Get(),nullptr,
                      IID_PPV_ARGS(middle.GetAddressOf())),"middle list");
                cmd=middle.Get();
            }
        } else {
            need(middle && cmd==middle.Get() && split,"middle submission");
            check(middle->Close(),"middle close");
            cmd=split->head;
        }
        cmd->SetDescriptorHeaps(1,&heap);
        // Keep both queue fences. Each API owns the same UAV exclusively
        // until its command buffer completes, including the middle list.
        if (tail401::inPlace(variant)) return;
        D3D12_RESOURCE_BARRIER b{};
        b.Transition={scratch.buffer.Get(),D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                      D3D12_RESOURCE_STATE_UNORDERED_ACCESS,D3D12_RESOURCE_STATE_COPY_DEST};
        cmd->ResourceBarrier(1,&b);
        cmd->CopyBufferRegion(scratch.buffer.Get(),scratch.offset,upload.buffer.Get(),0,bytes);
        std::swap(b.Transition.StateBefore,b.Transition.StateAfter);
        cmd->ResourceBarrier(1,&b);
    }
    struct List final : FgGroupList {
        TailTrial& owner;
        Frame& frame;
        ID3D12DescriptorHeap* heap=nullptr;
        UINT64 tables[2]{},cbv=0;
        Slice u0,t0;
        List(ID3D12GraphicsCommandList* actual,TailTrial& t,Frame& f)
            :FgGroupList(actual,f.trace),owner(t),frame(f) {}
        void STDMETHODCALLTYPE SetDescriptorHeaps(UINT n,ID3D12DescriptorHeap*const* heaps) override {
            heap=nullptr;
            for (UINT i=0;i<n;++i)
                if (heaps[i]->GetDesc().Type==D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV) heap=heaps[i];
            FgGroupList::SetDescriptorHeaps(n,heaps);
        }
        void STDMETHODCALLTYPE SetComputeRootSignature(ID3D12RootSignature* sig) override {
            tables[0]=tables[1]=cbv=0;
            FgGroupList::SetComputeRootSignature(sig);
        }
        void STDMETHODCALLTYPE SetComputeRootDescriptorTable(UINT i,D3D12_GPU_DESCRIPTOR_HANDLE handle) override {
            if (i<2) tables[i]=handle.ptr;
            FgGroupList::SetComputeRootDescriptorTable(i,handle);
        }
        void STDMETHODCALLTYPE SetComputeRootConstantBufferView(UINT i,UINT64 address) override {
            if (i==1 || i==2) cbv=address;
            FgGroupList::SetComputeRootConstantBufferView(i,address);
        }
        bool samePrefetch() {
            if (!heap || !tables[0] || tables[1] || !t0.buffer) return false;
            const auto delta=tables[0]-heap->GetGPUDescriptorHandleForHeapStart().ptr;
            const auto stride=owner.views.increment;
            if (delta>=UINT64(heap->GetDesc().NumDescriptors)*stride || delta%stride) return false;
            std::lock_guard<std::mutex> lock(owner.views.guard);
            auto it=owner.views.views.find(heap->GetCPUDescriptorHandleForHeapStart().ptr+delta);
            return it!=owner.views.views.end() && !it->second.uav && FgCapture176::same(it->second.slice,t0);
        }
        void STDMETHODCALLTYPE Dispatch(UINT x,UINT y,UINT z) override {
            const unsigned p=trace.count-prepareSteps;
            need(p<191 && p==pipeline,"unverified generation shader sequence");
            const bool prefix=p>=tail401::earlyFirst && p<=tail401::earlyLast;
            if (!prefix && (p<tail401::first || p>tail401::last)) return FgGroupList::Dispatch(x,y,z);
            const auto first=prefix?tail401::earlyFirst:tail401::first;
            const auto last=prefix?tail401::earlyLast:tail401::last;
            Slice scratch,initializer,cb;
            need(frame.intercepted==p-first+(prefix?0:tail401::earlyCount),"tail order");
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
            const tail401::Grid observed{x,y,z};
            need(tail401::validDispatch(p,observed),"FG dispatch outside 4K model");
            auto& saved=owner.args.schedule.groups[p];
            // Both segments are recorded before the first Metal invocation.
            // A prepared command buffer cannot be reused for a different grid.
            if (!owner.current) {
                saved=observed;
                if (p==tail401::last)
                    need(owner.args.schedule.valid(),"inconsistent FG dispatch schedule");
            } else need(x==saved.x && y==saved.y && z==saved.z,"FG dispatch changed within context");
#else
            const auto grid=tail401::grid(p);
            need(x==grid.x && y==grid.y && z==grid.z,"tail grid");
#endif
            const bool replace=prefix?(owner.dual() && p>=tail401::beginEarly(owner.variant) && p<=tail401::endEarly(owner.variant)):
                                      (owner.metal && p>=tail401::start(owner.variant));
            if (tail401::prefetch(p)) {
                // KEEP_ALIVE reads only the common t0 view. It binds neither
                // scratch nor tensor constants. Keep the dispatch in the graph.
                need(samePrefetch(),"wrong weight prefetch view");
                if (replace) trace.order[trace.count++]={pipeline,x,y,z};
                else FgGroupList::Dispatch(x,y,z);
                ++frame.intercepted;
                return;
            }
            need(owner.views.resolve(heap,tables,cbv,tail401::noWeights(p),scratch,initializer,cb),"tail descriptor resolution");
            const bool snapshot=owner.pixels && owner.current==4;
            if (p==first) {
                u0=scratch;
                if (snapshot) FgCapture176::read(cmd,u0,prefix?owner.earlyBefore:owner.before,
                                                D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
            }
            if (p==first) t0=initializer;
            need(FgCapture176::same(scratch,u0) && (tail401::noWeights(p) ? !initializer.buffer : FgCapture176::same(initializer,t0)),
                 "unexpected tail resource change");
            if (replace) {
                // Even when the first substituted shader clears a border, we
                // already resolved its stage's weight backing on PSO 2.
                if (p==(prefix?tail401::beginEarly(owner.variant):tail401::start(owner.variant)))
                    owner.cut(cmd,u0,t0,heap,prefix);
            }
            if (snapshot && !owner.metal && p==92)
                FgCapture176::read(cmd,initializer,owner.weights,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
            if (replace || snapshot) {
                need(cb.bytes==tail401::constantSize,"unexpected tensor constant size");
                void* ptr=nullptr;
                D3D12_RANGE range{SIZE_T(cb.offset),SIZE_T(cb.offset+cb.bytes)},none{};
                check(cb.buffer->Map(0,&range,&ptr),"constant map");
                auto dst=prefix?owner.earlyConstants[p-first]:owner.constants[p-first];
                memcpy(dst,static_cast<const unsigned char*>(ptr)+cb.offset,cb.bytes);
                cb.buffer->Unmap(0,&none);
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
                if (const auto slot=tail401::sizeSlot(p)) {
                    uint32_t size[2];
                    memcpy(size,dst+16*slot,sizeof(size));
                    need(tail401::matchesTensor(p,observed,size[0],size[1]),"FG tensor/dispatch mismatch");
                }
#endif
                if (snapshot) {
                    char sha[65]{};
                    need(metalFgShaderCache::sha256(dst,cb.bytes,sha),"constant digest");
                    printf("FG401_CONSTANT pso=%u sha256=%s\n",p,sha);
                }
            }
            if (replace) trace.order[trace.count++]={pipeline,x,y,z};
            else FgGroupList::Dispatch(x,y,z);
            ++frame.intercepted;
            if (snapshot && p==last)
                FgCapture176::read(cmd,u0,prefix?owner.earlyAfter:owner.after,D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        }
    };

#ifndef WF_FG401_GAME
    void image(ID3D12GraphicsCommandList* cmd,ID3D12Resource* src,UINT64 index,UINT pitch) {
        auto& frame=frames.at(index);
        need(!frame.pixels && pitch==((::W*4+255u)&~255u),"tail pixel footprint");
        Slice dest;
        need(views.allocate(dest,UINT64(pitch)*::H),"tail image allocation");
        frame.pixels=dest.buffer;
        D3D12_TEXTURE_COPY_LOCATION to{},from{};
        from.pResource=src;from.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        to.pResource=frame.pixels.Get();to.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        to.PlacedFootprint.Footprint={DXGI_FORMAT_R8G8B8A8_UNORM,::W,::H,1,pitch};
        cmd->CopyTextureRegion(&to,0,0,0,&from,nullptr);
    }
    void finish(const std::wstring& base) {
        need(!pending.load() && !split,"generation not submitted");
        D3D12_RANGE none{};
        for (unsigned i=0;i<frames.size();++i) {
            auto& f=frames[i];
            need(f.wall>0 && f.trace.prepared==5 && f.trace.count==196 && f.intercepted==tail401::count+tail401::earlyCount &&
                 f.trace.executed+f.dispatched==196 && f.dispatched==expected(),"incomplete tail graph");
            printf("FG401_TAIL frame=%u mode=%s prepare=5 dx12=%u metal=%u bytes=%llu wall_ms=%.6f native_ms=%.6f\n",
                   i,tail401::names[variant],f.trace.executed-5,f.dispatched,
                   (unsigned long long)(metal && !tail401::inPlace(variant)?tail401::transfer+(dual()?tail401::earlyBytes(variant):0):0),f.wall,f.native);
            if (metal) for (unsigned k=2-stages();k<2;++k) {
                const auto& s=f.stage[k];
                printf("FG401_STAGE frame=%u first=%u gpu_ms=%.6f cpu_in_ms=%.6f cpu_out_ms=%.6f call_ms=%.6f mapped=%u\n",
                       i,k?tail401::start(variant):tail401::beginEarly(variant),s.gpu,s.in,s.out,s.total,
                       unsigned(tail401::mapped(variant)));
            }
            if (dual()) printf("FG401_SPLIT frame=%u head_ms=%.6f middle_ms=%.6f tail_ms=%.6f\n",
                               i,f.headMs,f.middleMs,f.tailMs);
            if (!pixels) continue;
            need(f.pixels!=nullptr,"missing generated image");
            void* ptr=nullptr;
            check(f.pixels->Map(0,nullptr,&ptr),"image readback");
            char hash[65]{};
            const auto pitch=(::W*4+255u)&~255u;
            std::vector<unsigned char> packed(UINT64(::W)*::H*4);
            for (unsigned y=0;y<::H;++y)
                memcpy(packed.data()+y*::W*4,static_cast<const unsigned char*>(ptr)+y*pitch,::W*4);
            need(metalFgShaderCache::sha256(packed.data(),packed.size(),hash),"generated image digest");
            f.pixels->Unmap(0,&none);
            printf("FG401_IMAGE frame=%u sha256=%s\n",i,hash);
        }
        if (pixels) {
            auto save=[&](const Slice& sample,const wchar_t* name) {
                void* ptr=nullptr;
                check(sample.buffer->Map(0,nullptr,&ptr),"tail snapshot");
                auto f=_wfopen((base+L"\\"+name).c_str(),L"wbx");
                bool ok=f && fwrite(ptr,1,sample.bytes,f)==sample.bytes;
                if (f) ok=fclose(f)==0 && ok;
                sample.buffer->Unmap(0,&none);
                need(ok,"tail snapshot write");
            };
            save(weights,L"t0.bin");
            save(earlyBefore,L"early-before.bin");
            save(earlyAfter,L"early-after.bin");
            save(before,L"u0-before.bin");
            save(after,L"u0-after.bin");
        }
        if (metal) {
            invoke(2);
            if (tail401::inPlace(variant)) {
                need(mappedRead && mappedRead==mappedWrite,"lost FG scratch");
                views.direct->Unmap(0,nullptr);
                mappedRead=mappedWrite=nullptr;
            } else if (tail401::mapped(variant)) {
                D3D12_RANGE all{0,tail401::transfer};
                upload.buffer->Unmap(0,&all);
                readback.buffer->Unmap(0,&none);
                mappedRead=mappedWrite=nullptr;
            }
            need(!query(GetCurrentProcess(),&handles[0],1004,nullptr,0,nullptr),"tail close");
        }
    }
#endif
};
