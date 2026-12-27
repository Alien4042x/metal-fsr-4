"""Hidden 4.1.2 + async FG probe. Hold a fixed view through repeated history resets."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
from unittest.mock import patch

import numpy as np
from kcd import ARC, DLL, PIN, app, fixture, lite_fixture, need, smoke

PROFILES = (smoke.KCD_PROFILES[0],) * 2


def scene(body):
    # Cut to a closer stationary view once. Keep real jitter and the separate HUD list.
    # The second burst includes a single clear frame as observed between 8789 and 8791.
    edits = [
        ('option("CADENCE_SAMPLES",10,8,360)', 'option("CADENCE_SAMPLES",10,8,1200)'),
        ('struct SceneFFX {', '''
static bool inMap(unsigned i) { return i>=16 && i<FramesPerProfile-16; }
struct SceneFFX {'''),
        ('x.cameraFovAngleVertical=.857033f;', 'x.cameraFovAngleVertical=inMap(frames)?.54116f:.857033f;'),
        ('float(frames)*(.65f/60)', '0.f'),
        ('float(RW),float(RH)};list->SetGraphicsRoot32BitConstants',
         'float(RW),float(RH)};if(inMap(fsr.frames))settings[12]=settings[13]=.6f;list->SetGraphicsRoot32BitConstants'),
        ('const bool reset=firstInProfile', '''const unsigned local=frames%FramesPerProfile;
   const bool reset=(inMap(local)&&!(phase==1&&local==FramesPerProfile/2))||firstInProfile'''),
        ('!CadenceProbe&&!CheckAllProfiles&&frames==1',
         'phase==0&&(local==10||local==20||local==21||local==FramesPerProfile-18||local==FramesPerProfile-5)'),
    ]
    for old,new in edits:
        need(body.count(old)==1,'Cube fixture changed: '+old)
        body=body.replace(old,new)
    start=body.index('if(capture){const auto prefix=base')
    end=body.index('const double copyMs=',start)
    return body[:start]+'''if(capture)s.exportFrame(base+L"\\\\frame"+std::to_wstring(frames)+L".bin");
   '''+body[end:]


def width(path):
    rgb=np.fromfile(path,dtype=np.uint8).reshape(1440,3440,4)[720,1100:2340,:3].astype(int)
    edge=np.flatnonzero(np.max(np.abs(rgb-rgb[0]),axis=1)>35)
    need(len(edge)>100 and edge[0]>0 and edge[-1]<len(rgb)-1,'missing cube edges')
    return int(edge[-1]-edge[0]+1)


def verify(run,count,baseline):
    game=(run/'game.log').read_text(errors='replace')
    trace=(run/'dxgi.log').read_text()
    fixture.samples(trace,game)
    n=2*count
    need(f'PASS direct_ffx_cube frames={n} ' in game and game.count('DLL_NATIVE_FRAME frame=')==n
         and 'FG_GAME_FALLBACK' not in game and 'FAIL DLL_NATIVE' not in game,'incomplete run')
    frames=smoke.rows(run/'frames.csv',n)
    cadence=smoke.rows(run/'cadence.csv',n)
    generated=0
    results=[]
    for phase in range(2):
        times=[]
        for i in range(count):
            j=phase*count+i
            f,c=frames[j],cadence[j]
            reset=i==0 or (16<=i<count-16 and not (phase==1 and i==count//2))
            paused=not baseline and 17<=i<count-14
            generated+=int(not paused)
            need(tuple(int(f[k]) for k in ('frame','reset','backend','fsr4_dispatches','original_dispatches',
                  'outstanding','generated_callbacks'))==(j,reset,4,i+1,0,0,generated),f'bad upstream frame {j}')
            need(tuple(int(c[k]) for k in ('game_ok','generated','captured','queue_copies','missing',
                  'failures','other_status','render_width','render_height'))==
                  (j+1,generated,generated,generated,0,0,0,1720,720),f'bad FG or capture at {j}')
            if j:
                delta=int(c['time_us'])-int(cadence[j-1]['time_us'])
                need(delta>0,'non-increasing clock')
                if 18<=i<count-16 and not int(f['capture']) and not int(frames[j-1]['capture']):
                    times.append(delta/1000)
        presented=(phase+1)*count+generated
        need(f'BACKEND_DRAIN phase={phase} hr=00000000 count={presented} stats_hr=00000000 stats_count={presented} '
             in game,'presentation count mismatch')
        size=max(1,len(times)//4)
        results.append(dict(samples=len(times),median_ms=statistics.median(times),
                            first_ms=statistics.median(times[:size]),last_ms=statistics.median(times[-size:]),
                            max_ms=max(times)))
    widths=[width(run/f'frame{i}.bin') for i in (10,20,21,count-18,count-5)]
    need(abs(widths[0]-widths[-1])<=4 and max(widths[1:4])-min(widths[1:4])<=4 and
         min(widths[1:4])>widths[0]+20,'unexpected zoom in original frames')
    return dict(originals=n,generated=generated,presents=presented,original_widths_px=widths,bursts=results)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--dll',type=Path,default=DLL)
    cli.add_argument('--count',type=int,default=210,help='frames per block, including 16 before and after')
    cli.add_argument('--baseline',action='store_true',help='expect generation during every reset on old builds')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    need(48<=args.count<=1200,'invalid block length')
    with tempfile.TemporaryDirectory(dir=app.BASE,prefix='map-') as tmp, \
            lite_fixture(args.count,scene),patch.object(smoke,'QUALITY_PROFILES',PROFILES):
        run=Path(tmp) if args.dry_run else Path(tmp)/'cube'
        try:
            fixture.launch(run,args.dll.resolve(strict=True),PIN,args.dry_run,False,False,ARC)
            if not args.dry_run:
                print(json.dumps(verify(run,args.count,args.baseline),sort_keys=True))
        except (ValueError,subprocess.SubprocessError,OSError):
            for name in ('boot.log','dxgi.log','game.log','cadence.csv'):
                path=run/name
                if path.exists():
                    print(name, path.read_text(errors='replace')[-600:])
            raise


if __name__=='__main__':
    main()
