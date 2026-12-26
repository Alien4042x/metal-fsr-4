"""Reproducible, hidden FSR4 + FG4.0.1 queue test, isolated from the Steam session."""
import argparse
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixture'))
import smoke

app, need = smoke.app, smoke.need
ORDER = ('off','standard','exact','exact','standard','off')
PROFILES = tuple((name,1720,720) for name in ORDER)


def configure(source, profiles):
    need(profiles == PROFILES, 'unexpected order')
    text = original(source, profiles)
    # Reset angle and history at the same point in every block. Keep renderer,
    # FFX loader, HUD path, callback counters and output swapchain identical.
    hook = 'if(frames)s.switchProfile(phase);'
    angle = 'float(frames)*(.65f/60)'
    need(text.count(hook) == text.count(angle) == 1, 'fixture layout changed')
    return text.replace(hook, hook + '''
    need(SetEnvironmentVariableA("WF_CUBE_BLOCK",Profiles[phase].name)!=0,"cube timing switch");
''').replace(angle, 'float(frames%FramesPerProfile)*(.65f/60)')


original = smoke.kcd_source


def launch(name, dll, count, compute, dry, pipeline=False, snapshot=False):
    need(8 <= count <= 360, 'out of range sample count')
    dll = dll.resolve(strict=True)
    need(b'WF_CUBE_BLOCK' in dll.read_bytes(), 'requires WF_FG401_CUBE_TIMING test DLL')
    cfg = app.inputs()
    build = app.environment

    def env(*args):
        data = build(*args)
        data['WF_CUBE_SDK_ASYNC'] = str(int(compute))
        data['WF_CUBE_PIPELINE'] = str(int(pipeline))
        if snapshot:
            folder=args[0]/'triplet'
            folder.mkdir()
            (folder/'capture.trigger').touch()
            data['METAL_FG401_TRIPLET_DIR']=app.win(folder)
        return data

    with patch.object(smoke,'kcd_source',configure), patch.object(app,'environment',env), \
         patch.object(app,'DXGI',dll), patch.object(smoke,'COUNT',count):
        if dry:
            with tempfile.TemporaryDirectory(dir=app.BASE, prefix='queue-check-') as tmp:
                smoke.run_smoke(Path(tmp), cfg, True, PROFILES)
        else:
            run = app.run_dir(name,'overlap')
            run.mkdir()
            smoke.run_smoke(run, cfg, False, PROFILES)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--dll', required=True, type=Path)
    cli.add_argument('--count', default=144, type=int)
    cli.add_argument('--compute', action='store_true')
    cli.add_argument('--dry-run', action='store_true')
    cli.add_argument('--pipeline',action='store_true')
    cli.add_argument('--snapshot',action='store_true')
    args = cli.parse_args()
    launch(args.name, args.dll, args.count, args.compute, args.dry_run, args.pipeline, args.snapshot)
