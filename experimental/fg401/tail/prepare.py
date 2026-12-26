"""Generate the pinned 2..148 and 154..188 Metal programs from a local reference translation."""
import argparse
from hashlib import sha256
from pathlib import Path
import even
import odd
from probe import checked, OUT, DOUBLE, FRONT, FULL_EARLY, TILED, STEM, FAST, need
from stem import padding as stem_padding
from front import body, join, padding
from middle import padding as mid_padding
from early import even as early_even, odd as early_odd
import resident
import matrix
import tiles
import compact
import fast_activation
import fast_fp16


def generate_fast(folder, verify=False):
    target=folder/'fast'
    if not verify:
        target.mkdir(exist_ok=True)
    converters={p:module.convert for module in (fast_activation,fast_fp16) for p in module.PASSES}
    need(set(converters)==set(FAST),'unexpected optimized pass set')
    for p,convert in converters.items():
        name=f'{p}.metal'
        data=convert(p,(folder/'tiles'/name).read_text()).encode()
        if not verify:
            (target/name).write_bytes(data)
        checked(target/name,sha256(data).hexdigest())


def check_sources(folder,kind='metal'):
    if kind in FRONT:
        root=folder.parent/'front'
        padding.verify(root)
        for i,(_,_,sha) in {**body.PINS,**join.PINS}.items():
            checked(root/'loops'/f'{i}.metal',sha)
    if kind in STEM:stem_padding.verify(folder.parent/'stem')
    if kind in FULL_EARLY:mid_padding.verify(folder.parent/'middle')
    if kind=='matrix' or kind in FULL_EARLY:
        matrix.generate(folder,verify=True,include_middle=kind in FULL_EARLY,include_stem=kind in STEM)
    if kind in TILED:tiles.generate(folder,verify=True)
    if kind in STEM:compact.generate(folder,verify=True)
    if kind=='fast':generate_fast(folder,verify=True)
    if kind in DOUBLE:
        early=folder.parent/'early'
        early_odd.verify(early)
        for i,(_,_,sha) in early_even.PINS.items():
            checked(early/'loops'/f'{i}.metal',sha)
    if kind=='fused':resident.verify(folder)
    odd.verify(folder)
    for i, (_, _, sha) in even.PINS.items():
        checked(folder/'loops'/f'{i}.metal',sha)


def generate(reference):
    dest=OUT/'tail'
    even.generate(reference.resolve(strict=True)/'work',dest)
    odd.generate(dest)
    resident.generate(dest)
    early_even.generate(reference.resolve(strict=True)/'work',OUT/'early')
    early_odd.generate(OUT/'early')
    for module in (body,join):
        module.generate(reference.resolve(strict=True)/'work',OUT/'front')
    padding.generate(OUT/'front')
    for module in (matrix.mid_body,matrix.mid_join):
        module.generate(reference.resolve(strict=True)/'work',OUT/'middle')
    mid_padding.generate(OUT/'middle')
    for module in (matrix.stem_input,matrix.stem_body):
        module.generate(reference.resolve(strict=True)/'work',OUT/'stem')
    stem_padding.generate(OUT/'stem')
    matrix.generate(dest)
    tiles.generate(dest)
    compact.generate(dest)
    generate_fast(dest)
    check_sources(dest,'fast')
    check_sources(dest,'stem')
    check_sources(dest,'tiles')
    check_sources(dest,'middle')
    check_sources(dest,'matrix')
    check_sources(dest,'fused')


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('reference',type=Path)
    generate(args.parse_args().reference)
    print('Verified 182 programs plus resident 154, matrix and tile specializations')
