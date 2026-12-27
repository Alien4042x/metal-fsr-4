// Only mouse motion delivered to Cube's client area. All times use the same
// monotonic clock as CubeLatency. Keep the latest horizontal position only.
#include <mutex>
struct CubeMouse {
    std::mutex guard;
    std::chrono::steady_clock::time_point delivered{};
    int lastX=-1;
    float position=0;
    unsigned serial=0;
    void receive(const MSG& msg,HWND window,HWND canvas) {
        if(msg.message!=WM_MOUSEMOVE || (msg.hwnd!=window && msg.hwnd!=canvas))return;
        auto at=std::chrono::steady_clock::now();
        POINT pt={short(LOWORD(msg.lParam)),short(HIWORD(msg.lParam))};
        if(msg.hwnd!=canvas)MapWindowPoints(msg.hwnd,canvas,&pt,1);
        RECT r{};
        if(!GetClientRect(canvas,&r)||!PtInRect(&r,pt)||r.right<=0)return;
        std::lock_guard<std::mutex> lock(guard);
        if(pt.x==lastX)return;
        lastX=pt.x;
        position=1.6f*(float(pt.x)/r.right-.5f);
        delivered=at;
        ++serial;
    }
    bool ready(){
        std::lock_guard<std::mutex> lock(guard);
        return serial>=4;
    }
    float sample(CubeLatency& latency,unsigned i){
        std::lock_guard<std::mutex> lock(guard);
        latency.start(i);
        const auto us=std::chrono::duration_cast<std::chrono::microseconds>(delivered-latency.epoch).count();
        printf("CUBE_MOUSE %u %u %lld\n",i,serial,static_cast<long long>(serial?us:0));
        return position;
    }
};
static CubeMouse mouse;
