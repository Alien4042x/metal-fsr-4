"""Build and validate the combined Wine package. Never install into a prefix."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'src/vendor/fsr-sdk'
LOCK = json.loads((ROOT / 'src/vendor/fsr-sdk-2.4.0-lock.json').read_text())
LOCAL = ROOT / '.local'
OUTPUT = ROOT / 'release'
ARCHIVE = 'metal-fsr4-macos-arm64.zip'
WINE = Path('lib/wine')
ARCHES = ('x86_64-windows', 'aarch64-windows')
FG = WINE / 'fg-4.0.2'
LOADER, UPSCALER, GENERATOR = ('amd_fidelityfx_' + k + '_dx12.dll'
                               for k in ('loader', 'upscaler', 'framegeneration'))
FSR_LIB = Path('lib/metal-fsr4.dylib')
FG_LIB = FG / 'metal-fg.dylib'
FILES = {WINE / arch / name for arch in ARCHES for name in (LOADER, UPSCALER, GENERATOR)}
FILES.update((FSR_LIB, FG_LIB, FG / 'amdxc64.dll', FG / 'dxgi.dll', FG / GENERATOR))
NOTICES = {Path('LICENSE'), Path('licenses/AMD-SDK-2.4.0.md'),
           *(p.relative_to(ROOT) for p in (ROOT / 'licenses').glob('*.txt'))}
PAYLOAD = FILES | NOTICES | {Path('README.md')}
LAYOUT = 'metal-fsr4-combined-1'
# Provider versions remain unchanged when the Wine adapters change. Keep the
# minimum compatible integration revision in sync with Hedera's staging check.
REVISION = 2
# The verified input is the shader set, independent of the ZIP's wrapper and PE files.
SHADERS = '4d4be3fda23358b6109e672b88adba2664c0656741d9681447a1a726e48ea1d0'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sections(path, data=None):
    """Read the embedded resources of a thin arm64 Mach-O dylib without loading it."""
    if data is None:
        data = path.read_bytes()
    require(len(data) >= 32 and struct.unpack_from('<II', data) == (0xfeedfacf, 0x100000c)
            and struct.unpack_from('<I', data, 12)[0] == 6, f'Expected an arm64 dylib: {path}')
    pos = 32
    result = {}
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        kind, size = struct.unpack_from('<II', data, pos)
        require(8 <= size <= len(data) - pos, f'Invalid Mach-O command in {path}')
        if kind == 0x19 and data[pos+8:pos+24].rstrip(b'\0') == b'__DATA_CONST':
            count = struct.unpack_from('<I', data, pos + 64)[0]
            require(72 + 80 * count <= size, 'Invalid Mach-O section count')
            for i in range(count):
                off = pos + 72 + 80 * i
                name = data[off:off+16].rstrip(b'\0')
                length, start = struct.unpack_from('<QI', data, off + 40)
                require(start + length <= len(data), f'Truncated {name!r}')
                result[name] = data[start:start+length]
        pos += size
    return result


def check_shaders(metal, dxil):
    h = hashlib.sha256()
    for files in (metal, dxil):
        for key, blob in sorted(files.items()):
            h.update(str(key).encode() + b'\0' + hashlib.sha256(blob).digest())
    require(len(metal) == 182 and len(dxil) == 78 and h.hexdigest() == SHADERS,
            'Unexpected FG shader set')


def check_embedded(directory, *, allow_previous=False):
    assets = plistlib.loads(sections(directory / FSR_LIB)[b'__fsr_assets'])
    graph = json.loads(assets['matrix/graph.json'])
    require(graph['sdk'] == LOCK['commit'] and graph['networks']['lite']['id'] == 'FSR4L-i8'
            and graph.get('winograd') and assets['cube/rcas.metal'], 'Unexpected upscaler graph')
    require(allow_previous or graph.get('active_extents') == 1,
            'Obsolete fixed-resolution Lite graph. Rebuild the combined package.')
    checks = {f'matrix/{k}.metal': mod['msl_sha256'] for k, mod in graph['modules'].items()
              if 'msl_sha256' in mod}
    require(len(checks) == 14, 'Missing upscaler shaders')
    for mode in ('standard', 'ultra'):
        checks[f'matrix/{mode}.bin'] = graph['networks']['lite'][mode]['initializer_sha256']
    for name, digest in checks.items():
        require(hashlib.sha256(assets[name]).hexdigest() == digest, f'Invalid embedded {name}')
    embedded = sections(directory / FG_LIB)
    fg_shaders(embedded)
    if not allow_previous:
        require(embedded.get(b'__fg_abi') == struct.pack('<II', 4, 2368),
                'Obsolete FG bridge. Rebuild metal-fg.dylib with the dispatch schedule.')
        entry = b'WfFgBeginNativeGraphForDisplay\0'
        for path in (FG / 'dxgi.dll', WINE / ARCHES[0] / LOADER, WINE / ARCHES[0] / GENERATOR):
            require(entry in (directory / path).read_bytes(), f'Missing FG display support in {path}')


def fg_shaders(embedded):
    metal = {int(k): v for k, v in plistlib.loads(embedded[b'__fg_metal']).items()}
    blob = embedded[b'__fg_dxil']
    require(blob[:8] == b'FGDXIL01', 'Missing FG DXIL header')
    dxil, pos = {}, 8
    for _ in range(78):
        key, size = struct.unpack_from('<64sI', blob, pos)
        pos += 68
        dxil[key.decode('ascii')] = blob[pos:pos+size]
        pos += size
    require(pos == len(blob), 'Truncated or trailing FG DXIL data')
    check_shaders(metal, dxil)
    return metal, dxil


def load_fg_assets(path):
    # Read data only. Recompile both libraries and source the AMD DLL from the SDK.
    with ZipFile(path) as archive:
        require(len(set(archive.namelist())) == len(archive.infolist()), 'Duplicate FG input entries')
        for name in (str(FG_LIB), 'fg-4.0.2/metal-fg.dylib'):
            if name in archive.namelist():
                require(archive.getinfo(name).file_size <= 96 * 1024**2, 'Unexpected FG library size')
                return fg_shaders(sections(name, archive.read(name)))
        import pack_release
        metal, dxil = pack_release.load_assets(archive)
        check_shaders(metal, dxil)
        return metal, dxil


def check_dll(path, builtin):
    data = path.read_bytes()
    require(data[:2] == b'MZ' and len(data) >= 88, f'Invalid DLL: {path}')
    off = struct.unpack_from('<I', data, 60)[0]
    require(data[off:off+6] == b'PE\0\0\x64\x86' and struct.unpack_from('<H', data, off+22)[0] & 0x2000,
            f'Expected x64 PE DLL: {path}')
    require((data[64:81] == b'Wine builtin DLL\0') == builtin, f'Wrong Wine DLL type: {path}')
    if path.name == 'dxgi.dll':
        require(b'WfFgBeginNativeGraph\0' in data and b'WfFgAdapterState\0' in data
                and b'FG_DXGI_AUTO' in data, 'Missing DXGI integration')
    if path.name == 'amdxc64.dll':
        require(b'WfCubeEnableTranslatedFp8\0' in data, 'Missing matrix adapter')


def verify(directory, *, allow_previous=False):
    require(directory.is_dir() and not directory.is_symlink(), f'Missing or linked package: {directory}')
    files = set()
    allowed_dirs = {d for p in PAYLOAD for d in p.parents}
    for path in directory.rglob('*'):
        rel = path.relative_to(directory)
        require(not path.is_symlink(), f'Unexpected symlink: {path}')
        if path.is_dir():
            require(rel in allowed_dirs, f'Unexpected directory: {path}')
        elif path.name != '.DS_Store':
            require(path.is_file(), f'Unexpected object: {path}')
            files.add(rel)
    expected = PAYLOAD | {Path('manifest.json'), Path(ARCHIVE)}
    require(files == expected, f'Package layout mismatch: {sorted(map(str, files ^ expected))}')
    meta = json.loads((directory / 'manifest.json').read_text())
    hashes = {str(p): sha(directory / p) for p in PAYLOAD}
    require(meta['layout'] == LAYOUT and meta['files'] == hashes, 'Package digest mismatch')
    require(allow_previous or meta.get('revision') == REVISION, 'Obsolete Metal FSR package revision')
    require(meta['sdk'] == LOCK['sdk'] and meta['upscaler'] == LOCK['upscale_model']
            and meta['frame_generation'] == LOCK['frame_generation_provider'], 'Unexpected SDK metadata')
    for rel in FILES:
        if rel.suffix == '.dll':
            check_dll(directory / rel, rel.parent != FG)
    for arch in ARCHES:
        for name in (LOADER, UPSCALER, GENERATOR):
            target = GENERATOR if name == GENERATOR else LOADER
            require(hashes[str(WINE / arch / name)] == hashes[str(WINE / ARCHES[0] / target)],
                    f'Inconsistent adapter: {arch}/{name}')
    require(hashes[str(FG / GENERATOR)] == LOCK['files']['signedbin/' + GENERATOR],
            'Incorrect AMD FG provider')
    require(hashes[str(WINE / ARCHES[0] / GENERATOR)] != hashes[str(WINE / ARCHES[0] / LOADER)],
            'FG forwarder and loader must be distinct')
    check_embedded(directory, allow_previous=allow_previous)
    hashes['manifest.json'] = sha(directory / 'manifest.json')
    with ZipFile(directory / ARCHIVE) as archive:
        require(sorted(archive.namelist()) == sorted(hashes), 'ZIP entries differ from the package')
        for entry in archive.infolist():
            require(stat.S_ISREG(entry.external_attr >> 16) and
                    hashlib.sha256(archive.read(entry)).hexdigest() == hashes[entry.filename],
                    f'Invalid ZIP entry: {entry.filename}')
    return hashes


def inputs(config):
    sdk_files = LOCK['files']
    for name, digest in sdk_files.items():
        require(sha(SDK / name) == digest, f'Unexpected SDK file: {name}')
    def tool(name, default):
        candidate = os.environ.get(name) or config.get(name) or default
        path = shutil.which(os.path.expanduser(str(candidate)))
        require(path, f'Set {name} to the tool path. See docs/build.md')
        return Path(path).absolute()

    cross = tool('SPIRV_CROSS', 'spirv-cross')
    winebuild = tool('WINEBUILD', 'winebuild')
    os.environ['MINGW_CXX'] = str(tool('MINGW_CXX', Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    archive = Path(os.environ.get('FG_ZIP') or config.get('FG_ZIP', '')).expanduser()
    require(archive.is_file(), 'Set FG_ZIP to the verified FG shader input ZIP. See docs/build.md')
    return cross, winebuild, archive


def compile_files(work, stage, config):
    sys.path[:0] = [str(ROOT / 'experimental' / name) for name in ('fsr412', 'fg402')]
    import build_cube
    import lite
    import matrix
    import pack_release

    cross, winebuild, fg_zip = inputs(config)
    metal, dxil = load_fg_assets(fg_zip)
    print('Building FSR 4.1.2 Lite with embedded weights and shaders...', flush=True)
    for api in ('vk', 'dx12'):
        name = f'amd_fidelityfx_upscaler_{api}.dll'
        (work / name).symlink_to(SDK / 'signedbin' / name)
    (work / 'spirv-cross').symlink_to(cross)
    lite.build(work, work / 'direct', cross)
    matrix.generate(work / 'direct', work / 'matrix', matrix.STAGES, winograd=True)
    build_cube.build(work / 'cube', assets=work, winograd=True)
    game = work / 'game'
    build_cube.build(game, kcd=True, sdk240=SDK, packed_input=True, assets=work,
                     embed_assets=True, winograd=True, winebuild=winebuild)
    (stage / FG).mkdir(parents=True)
    shutil.copyfile(game / 'native.dylib', stage / FSR_LIB)
    for arch in ARCHES:
        folder = stage / WINE / arch
        folder.mkdir()
        for name in (LOADER, UPSCALER, GENERATOR):
            shutil.copyfile(game / (LOADER if name == UPSCALER else name), folder / name)

    print('Building AMD FG 4.0.2, DXGI and the matrix adapter...', flush=True)
    native, proxy = pack_release.build_libraries(work, metal, dxil)
    shutil.copyfile(native, stage / FG_LIB)
    shutil.copyfile(proxy, stage / FG / 'dxgi.dll')
    shutil.copyfile(SDK / 'signedbin' / GENERATOR, stage / FG / GENERATOR)
    cxx = os.environ.get('MINGW_CXX', Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++')
    subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2', '-static', '-shared',
                    ROOT / 'experimental/fg402/adapter.cpp', '-o', stage / FG / 'amdxc64.dll',
                    '-luuid'], check=True)


def prepare_manifest(stage):
    # Keep launch policy independent of executable names, even in linked helpers.
    for path in (FG / 'dxgi.dll', WINE / ARCHES[0] / LOADER, WINE / ARCHES[0] / GENERATOR):
        blob = (stage / path).read_bytes().lower()
        require(all('.exe\0'.encode(enc) not in blob for enc in ('ascii', 'utf-16-le')),
                f'Unexpected executable-name literal in {path}')
    for rel in NOTICES:
        path = stage / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        src = SDK / 'docs/license.md' if rel.name == 'AMD-SDK-2.4.0.md' else ROOT / rel
        shutil.copyfile(src, path)
    shutil.copyfile(ROOT / 'docs/install.md', stage / 'README.md')
    manifest = dict(layout=LAYOUT, revision=REVISION, sdk=LOCK['sdk'], upscaler=LOCK['upscale_model'],
                    frame_generation=LOCK['frame_generation_provider'],
                    files={str(p): sha(stage / p) for p in sorted(PAYLOAD)})
    (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def finish(stage):
    prepare_manifest(stage)
    with ZipFile(stage / ARCHIVE, 'x', compression=ZIP_DEFLATED) as archive:
        for path in sorted(PAYLOAD | {Path('manifest.json')}):
            archive.write(stage / path, str(path))
    verify(stage)


def check_fg_extents(work):
    for test in ('game/test_extent', 'tail/test_schedule'):
        exe = work / Path(test).name
        subprocess.run(['clang++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-DWF_FG_PACKED_ASSETS', '-DWF_FG402_CUBE',
                        ROOT / f'experimental/fg401/{test}.cpp', '-o', exe], check=True)
        subprocess.run([exe], check=True)


def check_lite_recovery(work):
    exe = work / 'test_recovery'
    subprocess.run(['clang++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    ROOT / 'experimental/fsr412/test_recovery.cpp', '-o', exe], check=True)
    subprocess.run([exe], check=True)


def check_lite_gpu(stage, work):
    # Only run a library just built from source, never an input or existing ZIP.
    test = ROOT / 'experimental/fsr412/verify_extents.py'
    native = work / 'verify-lite.dylib'
    with ZipFile(stage / ARCHIVE) as package:
        native.write_bytes(package.read(str(FSR_LIB)))
    require(sha(native) == sha(stage / FSR_LIB), 'Lite ZIP library mismatch')
    candidates = [os.environ.get('FSR_TEST_PYTHON')] if os.environ.get('FSR_TEST_PYTHON') else [
        sys.executable, '/usr/bin/python3']
    python = next((p for p in candidates if Path(p).is_file() and subprocess.run(
        [p, '-B', '-c', 'import numpy'], stderr=subprocess.DEVNULL).returncode == 0), None)
    require(python, 'Set FSR_TEST_PYTHON to a Python interpreter with NumPy for Metal tests.')
    print('Checking packaged Lite on Metal with fixed and changing render sizes...', flush=True)
    run = subprocess.run([python, '-B', test, native], capture_output=True, timeout=180)
    require(run.returncode == 0, 'Metal validation failed: '+run.stderr[-1400:].decode(errors='replace'))
    check_lite_report(json.loads(run.stdout))


def check_lite_report(report):
    expected = {'1280x702', '1280x720', '1366x768', '1920x1080', '1920x1200',
                '2560x1440', '2560x1600', '3440x1440', '3840x2160'}
    require(expected <= report.keys() and all(row['frames'] >= 28 and row['history'] and
            row['depth_edges'] and row['output_resize'] and
            row['sharpening'] and row['rejected'] >= 5 and len(set(map(tuple,row['dynamic']))) >= 3
            for row in report.values()), 'Incomplete GPU coverage')
    require(report['1280x720']['layouts'] == 36, 'Missing format or depth orientation coverage')
    exposure = report['1280x720'].get('exposure_drs', {})
    require(exposure.get('frames') == 18 and exposure.get('formats') == [54, 41, 2]
            and exposure.get('equivalent_gain') is True
            and set(exposure.get('sensitive_to', [])) == {'exposure', 'preExposure', 'history'},
            'Incomplete exposure and dynamic resolution coverage')
    print(f"Verified {sum(row['frames'] for row in report.values())} frames across {len(report)} outputs.")


def destinations(config):
    targets = [OUTPUT]
    if config.get('mirror'):
        mirror = Path(config['mirror']).expanduser()
        require(mirror.is_absolute() and mirror.name == 'latest' and mirror.parent.is_dir()
                and not mirror.is_symlink() and not mirror.resolve().is_relative_to(OUTPUT.resolve())
                and not OUTPUT.resolve().is_relative_to(mirror.resolve()),
                'The optional mirror must be a separate absolute path ending in /latest')
        targets.append(mirror)
    return targets


def publish(stage, targets):
    # Stage beside each destination. Never remove an unrecognized directory.
    from contextlib import ExitStack
    with ExitStack() as stack:
        prepared = []
        for dest in targets:
            require(not dest.is_symlink(), f'Refusing linked output: {dest}')
            if dest.exists():
                verify(dest, allow_previous=True)
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=dest.parent, prefix='.fsr-stage-')))
            shutil.copytree(stage, tmp / 'next')
            verify(tmp / 'next')
            prepared.append((dest, tmp))
        moved = []
        try:
            for dest, tmp in prepared:
                if dest.exists():
                    dest.rename(tmp / 'previous')
                moved.append((dest, tmp))
                (tmp / 'next').rename(dest)
        except BaseException:
            for dest, tmp in reversed(moved):
                if dest.exists():
                    dest.rename(tmp / 'next')
                if (tmp / 'previous').exists():
                    (tmp / 'previous').rename(dest)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('build', 'verify', 'status'))
    args = parser.parse_args()
    settings = LOCAL / 'release.json'
    config = json.loads(settings.read_text()) if settings.exists() else {}
    targets = destinations(config)
    if args.command == 'status':
        print('FSR 4.1.2 Lite + AMD FG 4.0.2 | D3DMetal | 11 runtime files')
        for path in targets:
            print('Present' if (path / ARCHIVE).is_file() else 'Not built', path / ARCHIVE)
        print('Run ./build.sh verify to check the package. See docs/build.md for inputs.')
        return
    if args.command == 'build':
        LOCAL.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=LOCAL, prefix='release-') as name:
            work = Path(name)
            stage = work / 'package'
            check_fg_extents(work)
            check_lite_recovery(work)
            compile_files(work, stage, config)
            finish(stage)
            check_lite_gpu(stage, work)
            publish(stage, targets)
    reference = verify(targets[0])
    for path in targets[1:]:
        require(verify(path) == reference, f'Mirror differs from the release: {path}')
    print('Verified 11 runtime files, embedded assets, notices and ZIP contents.')
    for path in targets:
        print(path / ARCHIVE)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, BadZipFile, struct.error, subprocess.SubprocessError) as error:
        sys.exit(f'Release failed: {error}')
