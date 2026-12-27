"""Replay a captured KCD2 color pair in Cube. Depth and motion still belong to Cube."""
import argparse
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

import kcd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'fg401/game'))
import triplet

app,smoke,fixture,need=kcd.app,kcd.smoke,kcd.fixture,kcd.need
INPUTS=('previous','current','clean_previous','clean_current')

# The first frame resets FG. The fixture arms the readback on IDs 1 and 2.
# Upload the original RGBA bytes on either side of the separate HUD list.
snip=r'''
 ID3D12Resource* pixels[4]{};
 void replayPair(UINT i,UINT which){
   const char* names[]={"clean_previous.raw","previous.raw","clean_current.raw","current.raw"};
   const UINT k=(fsr.frames>2?2:0)+which;
   auto desc=back[i]->GetDesc();
   need(desc.Format==DXGI_FORMAT_R8G8B8A8_UNORM&&desc.Width==3440&&desc.Height==1440,"replay surface");
   D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp{};UINT64 bytes=0;
   d->GetCopyableFootprints(&desc,0,1,0,&fp,nullptr,nullptr,&bytes);
   if(!pixels[k]){
     pixels[k]=buffer(bytes,D3D12_HEAP_TYPE_UPLOAD);
     FILE* f=fopen(names[k],"rb");need(f!=nullptr,"open replay");
     void* mapped=nullptr;D3D12_RANGE empty{};
     check(pixels[k]->Map(0,&empty,&mapped),"map replay");
     for(UINT y=0;y<H;++y)
       need(fread((char*)mapped+fp.Offset+y*fp.Footprint.RowPitch,4,W,f)==W,"replay row");
     need(fgetc(f)==EOF&&!ferror(f),"replay size");fclose(f);pixels[k]->Unmap(0,nullptr);
   }
   D3D12_TEXTURE_COPY_LOCATION dst{},src{};
   dst.pResource=back[i];dst.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
   src.pResource=pixels[k];src.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;src.PlacedFootprint=fp;
   barrier(back[i],D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_STATE_COPY_DEST);
   list->CopyTextureRegion(&dst,0,0,0,&src,nullptr);
   barrier(back[i],D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_STATE_RENDER_TARGET);
 }
'''
def transform(src):
    for anchor,body in [(' void frame(float angle,',snip+' void frame(float angle,'),
                        ('   finish();\n   check(hudAllocator','   replayPair(i,0);finish();\n   check(hudAllocator'),
                        ('  drawOverlay(i,rt,vp,sc);','  drawOverlay(i,rt,vp,sc);replayPair(i,1);')]:
        need(src.count(anchor)==1,'source '+anchor)
        src=src.replace(anchor,body)
    return src


def replay(name,pair,dll,correct,dry):
    source=triplet.verify(pair)
    meta=source['metadata']
    need(source['pre_ui_changed_rgb_pixels'] and meta['format']==28 and meta['transfer']==0,
         'need two pre-UI and two original RGBA8 SDR frames')
    prepare=smoke.prepare

    def stage(*args):
        fx,prefix,env=prepare(*args)
        env.update(METAL_FG401_UI_CORRECTION=str(int(correct)),METAL_FG401_LATENCY='0')
        for key in INPUTS:
            path=fx/(key+'.raw')
            shutil.copyfile(pair/path.name,path)
            need(app.sha(path)==meta[key+'_sha256'],'source changed during staging')
        return fx,prefix,env

    with patch.object(smoke,'QUALITY_PROFILES',(smoke.KCD_PROFILES[0],)), \
            patch.object(smoke,'prepare',stage), kcd.lite_fixture(12,transform):
        fixture.main([name,'--dll',str(dll),'--pinned',str(kcd.PIN),'--archive',str(kcd.ARC),
                      '--diagnostics']+(['--dry-run'] if dry else []))
    if dry:
        return
    folder=app.run_dir(name,'smoke-runs')
    data=triplet.verify(folder/'triplet')['metadata']
    trace=(folder/'dxgi.log').read_text()
    need((data['previous_id'],data['current_id'])==(1,2),'unexpected replay sequence')
    need(('UI_REFERENCE recorded=2' in trace)==correct and 'INPUT_POLICY' not in trace,
         'unexpected correction or pacing state')
    for k in INPUTS:
        need(data[k+'_sha256']==meta[k+'_sha256'],'replay mismatch '+k)
    print('Verified both color pairs',name)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('pair',type=Path)
    cli.add_argument('--dll',type=Path,required=True)
    cli.add_argument('--correct',action='store_true')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    replay(args.name,args.pair,args.dll,args.correct,args.dry_run)
