"""Reproduce crowded command lists in hidden Cube without launching KCD2."""
import argparse
import re
import sys
from unittest.mock import patch

sys.dont_write_bytecode = True
from overlap_trial import OUT, PAIR, PREPARED, app, camera, kcd, need, route

base_scene = camera.scene


def crowded(source):
    source = base_scene(source)
    allocation = 'perView=buffer(1280,D3D12_HEAP_TYPE_UPLOAD);'
    marker = '  // Original mesh/camera/fragment shader;'
    need(source.count(allocation) == source.count(marker) == 1, 'unexpected camera fixture')
    # Keep the actual motion draw and frame data intact. Use a smaller
    # viewport and empty scissor on the same target, with 300 aligned CBVs.
    # This used to exhaust the per-list cap and invalidate the whole frame.
    source = source.replace(allocation, 'perView=buffer(1280+300*256,D3D12_HEAP_TYPE_UPLOAD);')
    return source.replace(marker, r'''  {
   D3D12_VIEWPORT small=vp;small.Width=64;small.Height=64;
   D3D12_RECT none={0,0,0,0};
   list->RSSetViewports(1,&small);list->RSSetScissorRects(1,&none);
   const auto base=perView->GetGPUVirtualAddress();
   for(unsigned obj=1;obj<=300;++obj){
    list->SetGraphicsRootConstantBufferView(1,base+256*obj);
    list->DrawInstanced(3,1,0,0);
   }
   list->SetGraphicsRootConstantBufferView(1,base);
   list->RSSetViewports(1,&vp);list->RSSetScissorRects(1,&sc);
  }
''' + marker)


def check_crowded(trace):
    need('CONTEXT version=4.0.2 id=f600000001000002 shaders=78 mode=fast ' in trace,
         'wrong FG provider')
    bindings = [int(n) for n in re.findall(r' CAMERA frame=\d+ .*? bindings=(\d+) ',trace)]
    need(len(bindings)>=12 and all(b-a>=300 for a,b in zip([0]+bindings,bindings)),
         'missing crowded draws')


def empty_projection(source):
    source = crowded(source)
    # Model the zero projection diagonals logged in KCD2. Use 520 live
    # unrelated resources to exceed the upload cache after the view is bound.
    edits = [('ID3D12Resource* perView=nullptr;',
              'ID3D12Resource* perView=nullptr; ID3D12Resource* churn[520]{};'),
             ('perView=buffer(1280+300*256,D3D12_HEAP_TYPE_UPLOAD);',
              '''perView=buffer(1280+300*256,D3D12_HEAP_TYPE_UPLOAD);
  for(auto& staging:churn)staging=buffer(1280,D3D12_HEAP_TYPE_UPLOAD);'''),
             ('proj[14]=1;', 'proj[14]=1;std::memset(proj,0,16*sizeof(float));'),
             ('list->SetGraphicsRootConstantBufferView(1,base);',
              '''list->SetGraphicsRootConstantBufferView(1,base);
   for(auto* staging:churn)need(staging->GetGPUVirtualAddress()!=0,"invalid staging VA");''')]
    for before, after in edits:
        need(source.count(before)==1, 'unexpected projection fixture source')
        source=source.replace(before,after)
    return source


def check_rays(trace):
    check_crowded(trace)
    entries = re.findall(r' CAMERA frame=(\d+) .*? admitted=1 .*?uploads=512 .*?projection=rays\r?$',trace,re.M)
    need(entries==list(map(str,range(12))), 'no proof of ray projection under cache pressure')


def run(name, dry, rays=False):
    folder = app.run_dir(name, 'smoke-runs')
    need(not folder.exists(), 'choose a fresh Cube run name')
    scene=empty_projection if rays else crowded
    dll=OUT/('city-rays.dll' if rays else 'city-camera.dll')
    with route(True), patch.object(kcd, 'PIN', PREPARED), patch.object(camera, 'scene', scene), \
            patch.dict(camera.SETTINGS, METAL_FG401_LATENCY='4', METAL_FG_EARLY_RECORD='1',
                       METAL_FG_HANDOFF='park'):
        camera.run(name, dll, PAIR, dry)
    if not dry:
        (check_rays if rays else check_crowded)((folder/'dxgi.log').read_text())


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--dry-run', action='store_true')
    cli.add_argument('--rays', action='store_true')
    args = cli.parse_args()
    run(args.name, args.dry_run, args.rays)
