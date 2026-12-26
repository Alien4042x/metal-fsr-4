#pragma once
#include <atomic>
#include <vector>

// Single hidden swapchain only. Observe the actual DXGI calls downstream of
// the AMD wrapper. These are CPU submission timestamps, not display scanout.
struct Fg401Pace {
    using Present=HRESULT (STDMETHODCALLTYPE*)(IDXGISwapChain*,UINT,UINT);
    using Present1=HRESULT (STDMETHODCALLTYPE*)(IDXGISwapChain1*,UINT,UINT,const DXGI_PRESENT_PARAMETERS*);
    struct Event {
        LONGLONG start=0, end=0;
        UINT flags=0, interval=0, api=0;
        HRESULT hr=E_PENDING;
        IDXGISwapChain* chain=nullptr;
    };
    struct Callback { UINT64 frame=0; LONGLONG tick=0; bool generated=false; };
    inline static Fg401Pace* current=nullptr;
    inline static thread_local bool inside=false;
    using Make=HRESULT (STDMETHODCALLTYPE*)(IDXGIFactory2*,IUnknown*,HWND,const DXGI_SWAP_CHAIN_DESC1*,
                                            const DXGI_SWAP_CHAIN_FULLSCREEN_DESC*,IDXGIOutput*,IDXGISwapChain1**);
    Microsoft::WRL::ComPtr<IDXGIFactory2> factory;
    Make make=nullptr;
    unsigned created=0;
    void** table=nullptr;
    Present orig=nullptr;
    Present1 orig1=nullptr;
    std::vector<Event> events;
    std::vector<Callback> callbacks;
    std::atomic<unsigned> submitted{0},copied{0};
    LONGLONG frequency=0;

    static LONGLONG tick() {
        LARGE_INTEGER q{};
        return QueryPerformanceCounter(&q)?q.QuadPart:0;
    }
    template<class Invoke>
    HRESULT record(IDXGISwapChain* chain,UINT interval,UINT flags,UINT api,Invoke call) {
        if (inside || (flags&DXGI_PRESENT_TEST)) return call();
        inside=true;
        const auto i=submitted.fetch_add(1);
        Event e{tick(),0,flags,interval,api,E_PENDING,chain};
        e.hr=call();
        e.end=tick();
        if (i<events.size()) events[i]=e;
        inside=false;
        return e.hr;
    }
    static HRESULT STDMETHODCALLTYPE present(IDXGISwapChain* s,UINT i,UINT f) {
        return current->record(s,i,f,0,[&](){return current->orig(s,i,f);});
    }
    static HRESULT STDMETHODCALLTYPE present1(IDXGISwapChain1* s,UINT i,UINT f,const DXGI_PRESENT_PARAMETERS* p) {
        return current->record(s,i,f,1,[&](){return current->orig1(s,i,f,p);});
    }
    template<class T> void change(unsigned slot,T from,T to) {
        DWORD old=0,tmp=0;
        auto p=table+slot;
        need(from && to && *p==reinterpret_cast<void*>(from) &&
             VirtualProtect(p,sizeof(void*),PAGE_READWRITE,&old),"unexpected DXGI slot");
        *p=reinterpret_cast<void*>(to);
        need(VirtualProtect(p,sizeof(void*),old,&tmp),"DXGI page protection");
    }
    static HRESULT STDMETHODCALLTYPE create(IDXGIFactory2* f,IUnknown* queue,HWND wnd,const DXGI_SWAP_CHAIN_DESC1* d,
                                            const DXGI_SWAP_CHAIN_FULLSCREEN_DESC* full,IDXGIOutput* out,IDXGISwapChain1** result) {
        auto& self=*current;
        auto hr=self.make(f,queue,wnd,d,full,out,result);
        if (SUCCEEDED(hr) && result && *result) {
            Microsoft::WRL::ComPtr<IDXGISwapChain4> inner;
            if (SUCCEEDED((*result)->QueryInterface(IID_PPV_ARGS(inner.GetAddressOf())))) {
                ++self.created;
                self.table=*reinterpret_cast<void***>(inner.Get());
            }
        }
        return hr;
    }
    void start(IDXGISwapChain4* chain) {
        LARGE_INTEGER hz{};
        need(!current && !Visible && MaxFrames<=160 && QueryPerformanceFrequency(&hz) && hz.QuadPart>0,
             "single hidden cadence probe");
        frequency=hz.QuadPart;
        events.resize(MaxFrames*2);
        callbacks.resize(MaxFrames*2);
        check(chain->GetParent(IID_PPV_ARGS(factory.GetAddressOf())),"presentation factory");
        table=*reinterpret_cast<void***>(factory.Get());
        make=reinterpret_cast<Make>(table[15]);
        current=this;
        change(15,make,&create);
        table=nullptr;
    }
    void wrapped(IDXGISwapChain4* outer) {
        auto replacement=table;
        table=*reinterpret_cast<void***>(factory.Get());
        change(15,&create,make);
        factory.Reset();
        table=replacement;
        printf("FG401_CHAIN created=%u distinct=%u\n",created,unsigned(table && table!=*reinterpret_cast<void***>(outer)));
        if (!table || created!=1 || table==*reinterpret_cast<void***>(outer)) {table=nullptr;return;}
        orig=reinterpret_cast<Present>(table[8]);
        orig1=reinterpret_cast<Present1>(table[22]);
        change(8,orig,&present);
        change(22,orig1,&present1);
    }
    void callback(UINT64 frame,bool generated) {
        auto i=copied.fetch_add(1);
        if (i<callbacks.size()) callbacks[i]={frame,tick(),generated};
    }
    void finish() {
        // Called only after the SDK's wait-for-presents and the queue drain.
        if (table) { change(22,&present1,orig1); change(8,&present,orig); }
        printf("FG401_PACE hz=%lld calls=%u callbacks=%u\n",frequency,submitted.load(),copied.load());
        for (size_t j=0;j<events.size();++j) {
            auto& e=events[j];
            auto& c=callbacks[j];
            printf("FG401_OUT index=%u frame=%llu generated=%u callback=%lld start=%lld end=%lld "
                   "hr=%08lx api=%u sync=%u flags=%u same=%u\n",
                   unsigned(j),(unsigned long long)c.frame,unsigned(c.generated),c.tick,e.start,e.end,
                   (unsigned long)e.hr,e.api,e.interval,e.flags,unsigned(e.chain && e.chain==events[0].chain));
        }
        current=nullptr;
    }
};
