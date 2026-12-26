"""Verify the exact test inputs and aggregate equal-length A/B/B/A worker intervals."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from overlap_report import timings, summarize, presentation, require
import triplet
import convolution, round176, late


def build_hash(data):
    # llvm-mingw stamps COFF and the sole CodeView debug directory on link.
    # Reject anything other than the two expected timestamp fields.
    pe=int.from_bytes(data[60:64],'little')
    require(data[:2]==b'MZ' and data[pe:pe+4]==b'PE\0\0','unknown fixture')
    stamp=data[pe+8:pe+12]
    require(len(stamp)==4 and data.count(stamp)==2,'unexpected timestamps')
    pos=data.rindex(stamp)
    require(data[pos+8:pos+12]==b'\x02\0\0\0' and data[pos+24:pos+28]==b'RSDS','unknown debug record')
    return sha256(data.replace(stamp,bytes(4))).hexdigest()


def inputs(path, tuned):
    rec=json.loads((path/'check.json').read_text())
    common={k:rec[k] for k in ('native','driver','loader','provider','shaders','dxgi','frames','profiles','visible')}
    for key,name in [('scene','fixture/profile-cube.exe'),('adapter','amdxc64.dll')]:
        data=(path/name).read_bytes()
        require(sha256(data).hexdigest()==rec[key],'fixture changed')
        common[key]=build_hash(data)
    tail=rec['tail']
    require(len(tail)==183,'incomplete graph')
    for name,module in [('tiles/154.metal',convolution),('fast/176.metal',round176),('fast/188.metal',late)]:
        expected=module.convert(module.SOURCE.read_text()) if tuned else module.SOURCE.read_text()
        require(tail.pop(name)==sha256(expected.encode()).hexdigest(),'unexpected PSO '+name)
    common['unchanged']=sha256(json.dumps(tail,sort_keys=True).encode()).hexdigest()
    common['library']=tail['game.dylib']
    log=(path/'game.log').read_text(errors='replace')
    require(log.count('CUBE_PINNED zero_weights=2304')==1 and 'CUBE_PASS frame=' not in log,'unexpected library')
    require(('FG401_ARCHIVE hits=179 misses=3 ' if tuned else 'FG401_ARCHIVE hits=182 misses=0 ') in log,
            'wrong pipeline selection')
    return common


def image_pair(paths, count, first):
    require(inputs(paths[0],False)==inputs(paths[1],True),'input drift')
    checks=[]
    for p in paths:
        timings(p,count,True,True,True)
        info=triplet.verify(p/'triplet')
        require(info['metadata']['previous_id']==first and not info['all_black'] and not info['identical_rgb'],
                'unexpected snapshot')
        checks.append(info)
    diffs={}
    for name in triplet.FRAMES:
        a,b=[np.fromfile(p/'triplet'/(name+'.raw'),dtype=np.uint8) for p in paths]
        diffs[name]=int(np.count_nonzero(a!=b))
    require(not any(diffs.values()) and checks[0]==checks[1],f'changed snapshot {diffs}')
    return dict(previous_local=first-count,mismatched_bytes=diffs,check=checks[0])


def abba(paths,count,trim):
    require(len(set(p.resolve() for p in paths))==4 and 0<=trim<count,'four independent runs required')
    reference=inputs(paths[0],False)
    result=dict(inputs=reference,order=[],runs={},combined={})
    rows={key:[] for key in ('baseline','tuned')}
    for path,tuned in zip(paths,[False,True,True,False]):
        require(inputs(path,tuned)==reference,'different inputs')
        require(not (path/'triplet').exists(),'readback in timing run')
        data=timings(path,count,True,True,True)
        label='tuned' if tuned else 'baseline'
        rows[label].extend(data)
        delivered=presentation(path,data,trim)
        require(delivered is not None,'missing stable DXGI counters')
        result['order'].append(path.name)
        result['runs'][path.name]=dict(variant=label,delivery=delivered,**summarize(data,trim))
    for label,data in rows.items():
        # Pool individual samples, never take the median of two medians.
        summary=summarize(data,trim)['modes']
        for mode,stats in summary.items():
            samples=[r['delivery'][mode] for r in result['runs'].values() if r['variant']==label]
            for key in ('game_ok','generated','dxgi_count','time_us'):
                stats[key]=sum(x[key] for x in samples)
            stats['real_fps']=round(1e6*stats['game_ok']/stats['time_us'],3)
            stats['dxgi_fps']=round(1e6*stats['dxgi_count']/stats['time_us'],3)
        result['combined'][label]=summary
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths',nargs='+',type=Path)
    parser.add_argument('--count',type=int,required=True)
    parser.add_argument('--first',type=int)
    parser.add_argument('--trim',type=int,default=40)
    args=parser.parse_args()
    if args.first is not None:
        require(len(args.paths)==2,'two image runs required')
        result=image_pair(args.paths,args.count,args.first)
    else:
        result=abba(args.paths,args.count,args.trim)
    print(json.dumps(result,indent=2))
