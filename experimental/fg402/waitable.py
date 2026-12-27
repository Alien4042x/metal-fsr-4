"""Cube-only AMD swapchain waitable-object control, without DXGI's timed input hold."""
import re
from versions import app


def instrument(source):
    # The handle must outlive the swapchain context. Declare it before Scene.
    changes=[
        ('sd.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;',
         'sd.Flags|=DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT;sd.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;'),
        ('  Scene s;const auto initStart=', '''  struct Waitable {
   HANDLE handle=nullptr;
   unsigned signals=0;
   long long waited=0;
   ~Waitable(){if(handle)CloseHandle(handle);}
  } ready;
  Scene s;const auto initStart='''),
        ('  need(!ProfileProbe||s.externalFg,', '''  ready.handle=s.swap->GetFrameLatencyWaitableObject();
  need(ready.handle&&ready.handle!=INVALID_HANDLE_VALUE,"no swapchain waitable handle");
  UINT maxLatency=0;
  check(s.swap->GetMaximumFrameLatency(&maxLatency),"unavailable queue limit");
  need(maxLatency==1,"unexpected frame latency");
  need(!ProfileProbe||s.externalFg,'''),
        ('   const auto gate=latency.now();', '''   const auto waitStart=latency.now();
   need(WaitForSingleObject(ready.handle,2000)==WAIT_OBJECT_0,"swapchain waitable signal");
   ++ready.signals;
   const auto gate=latency.now();
   ready.waited+=gate-waitStart;'''),
        ('s.fsr.verify();s.fsr.close();', r'''  printf("SWAP_WAITABLE signals=%u wait_us=%lld\n",ready.signals,ready.waited);
  s.fsr.verify();s.fsr.close();''')]
    for old,new in changes:
        app.need(source.count(old)==1,'changed waitable point '+old[:40])
        source=source.replace(old,new)
    return source


def verify(log,swap,count):
    records=re.findall(r'^SWAP_WAITABLE signals=(\d+) wait_us=(\d+)$',log,re.M)
    app.need(len(records)==1 and int(records[0][0])==count and swap['max_latency']==1 and
             int(swap['flags'],16)&0x40,'missing swapchain waitable evidence')
    return int(records[0][1])/1000/count
