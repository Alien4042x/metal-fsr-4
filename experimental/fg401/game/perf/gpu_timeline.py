"""D3D12 intervals for scene N+1 and the async FG job of frame N.

The scene timestamp ends before the upscaler. The FG bracket includes two
Metal stages and their queue waits. Intersecting brackets are not proof of
simultaneous instruction execution. Use separate runs for FPS and latency.
"""
import re
import statistics


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def instrument(src, separate=False):
    # Both A and Q wait on the HUD fence in finish(). It retires the
    # preceding scene on the same queue, including its timestamp resolve.
    changes=[(' void frame(float angle,',r'''
 ID3D12QueryHeap* marks=nullptr;
 ID3D12Resource* stampData=nullptr;
 UINT64 clockHz=0;
 unsigned sample=0;
 void beginMeasure(){
    if(!marks){
        D3D12_QUERY_HEAP_DESC desc{D3D12_QUERY_HEAP_TYPE_TIMESTAMP,4,0};
        check(d->CreateQueryHeap(&desc,IID_PPV_ARGS(&marks)),"scene heap");keep(marks);
        D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC b{};b.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
        b.Width=32;b.Height=b.DepthOrArraySize=b.MipLevels=b.SampleDesc.Count=1;
        b.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        check(d->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&b,D3D12_RESOURCE_STATE_COPY_DEST,nullptr,
          IID_PPV_ARGS(&stampData)),"scene buffer");keep(stampData);
        check(q->GetTimestampFrequency(&clockHz),"scene frequency");
        UINT64 gpu=0,cpu=0;LARGE_INTEGER freq{};QueryPerformanceFrequency(&freq);
        auto rc=q->GetClockCalibration(&gpu,&cpu);
        printf("SCENE_CLOCK hr=%08lx gpu=%llu cpu=%llu hz=%lld\n",static_cast<unsigned long>(rc),gpu,cpu,freq.QuadPart);
    }
    list->EndQuery(marks,D3D12_QUERY_TYPE_TIMESTAMP,0);
 }
 void endMeasure(){
    D3D12_RANGE read{0,32},none{};
    void* v=nullptr;
    check(stampData->Map(0,&read,&v),"scene ticks");
    UINT64 stamps[4];memcpy(stamps,v,sizeof(stamps));stampData->Unmap(0,&none);
    printf("SCENE_STAMP seq=%u freq=%llu start=%llu end=%llu display=%llu hud=%llu\n",
           ++sample,clockHz,stamps[0],stamps[1],stamps[2],stamps[3]);
 }
 void frame(float angle,'''),
    ('"list reset");UINT i=swap->GetCurrentBackBufferIndex();','"list reset");beginMeasure();UINT i=swap->GetCurrentBackBufferIndex();'),
    ('  fsr.run(list,color,depth,motion,exposure,upscaled,dt,reset);','''  list->EndQuery(marks,D3D12_QUERY_TYPE_TIMESTAMP,1);
  fsr.run(list,color,depth,motion,exposure,upscaled,dt,reset);'''),
    ('   if(asyncHud){submitWithoutDrain();}', '''   list->EndQuery(marks,D3D12_QUERY_TYPE_TIMESTAMP,2);
   if(asyncHud){submitWithoutDrain();}'''),
    ('  finish(earlyPresent);','''  list->EndQuery(marks,D3D12_QUERY_TYPE_TIMESTAMP,3);
  list->ResolveQueryData(marks,D3D12_QUERY_TYPE_TIMESTAMP,0,4,stampData,0);
  finish(earlyPresent);endMeasure();''')]
    for a,b in changes:
        need(src.count(a)==1,'fixture change '+a[:32])
        src=src.replace(a,b)
    if separate:
        # D3DMetal interpolates markers inside a submission. End the scene
        # here so a slow draw cannot be attributed to the four readbacks.
        # Reset only the list. The post-HUD fence still guards the allocator.
        key='  fsr.run(list,color,depth,motion,exposure,upscaled,dt,reset);'
        need(src.count(key)==1,'missing bridge boundary')
        src=src.replace(key,'''  check(list->Close(),"timeline scene close");
  ID3D12CommandList* rendered[]={list};
  q->ExecuteCommandLists(1,rendered);
  check(list->Reset(allocator,nullptr),"timeline input list");
  if(!sample)puts("TRANSFER_SEPARATE scene=1");
'''+key)
    return src


def records(log, label, keys, count):
    lines = re.findall(r'(?:^| )' + label + r' (.*)$', log, re.M)
    need(len(lines) == count, 'missing or duplicate ' + label)
    for line in lines:
        fields = {}
        for part in line.split():
            key, sep, value = part.partition('=')
            need(sep and key not in fields, 'malformed ' + label)
            fields[key] = value
        need(all(fields.get(key, '').isdigit() for key in keys), 'incomplete ' + label)
        yield tuple(int(fields[key]) for key in keys)


def analyze(game, dxgi, count, block):
    need(block >= 16 and count > 0 and count % (2 * block) == 0, 'unpaired load blocks')
    need(not re.search(r'\b(?:STAMP_INVALID|STAMP_UNAVAILABLE|ERROR|ASYNC_FALLBACK)\b', dxgi),
         'invalid queue trace')
    (sg, sc, hz), = records(game, 'SCENE_CLOCK', ['gpu', 'cpu', 'hz'], 1)
    (fg, fc), = records(dxgi, 'COMPUTE_CLOCK', ['gpu', 'cpu'], 1)
    need(game.count('SCENE_CLOCK hr=00000000 ') == dxgi.count('COMPUTE_CLOCK hr=00000000 ') == 1
         and min(sg, sc, hz, fg, fc) > 0, 'clock calibration failed')
    scene = list(records(game, 'SCENE_STAMP', ['seq', 'freq', 'start', 'end'], count))
    jobs = list(records(dxgi, 'STAMP', ['seq', 'freq'] + ['t'+str(i) for i in range(6)], count))
    freq = scene[0][1]
    # Both queues must use the same timeline within 10 us at calibration.
    need(freq > 0 and abs((fg - sg) / freq - (fc - sc) / hz) < .00001, 'unrelated GPU clocks')
    groups = {'48': [], '56': []}
    for i, ((s, sf, a, b), (j, jf, *t)) in enumerate(zip(scene, jobs)):
        need(s == j == i+1 and sf == jf == freq and 0 < a < b <= t[0] < t[-1]
             and t == sorted(t) and (not i or (a > scene[i-1][-1] and t[0] >= jobs[i-1][-1])),
             f'inconsistent GPU stamps on input {i}')
        if not 8 <= i % block < block-2:
            continue
        prev = jobs[i-1][2:]
        start, end = prev[0], prev[-1]
        overlap = max(0, min(b, end) - max(a, start))
        values = dict(period=t[0]-start, fg=end-start, scene=b-a, scene_offset=a-start,
                      overlap=overlap, after_scene=t[0]-b, outside=t[0]-max(end, b))
        groups['56' if i//block % 2 else '48'].append({k: v*1000/freq for k, v in values.items()})

    def summary(data):
        result = {'n': len(data)}
        for fn in (statistics.median, statistics.mean):
            result[fn.__name__] = {k: round(fn(row[k] for row in data), 3) for k in data[0]}
        return result

    return {steps: summary(group) for steps, group in groups.items()}
