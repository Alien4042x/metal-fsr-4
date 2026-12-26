"""Generate the FP16 and E4M3 tile specializations for the second Metal stage."""
from hashlib import sha256

if __package__:
    from . import accumulate, activation, residual
else:
    import accumulate, activation, residual


def generate(folder, verify=False):
    target = folder / 'tiles'
    if not verify:
        target.mkdir(exist_ok=True)
    hashes = {}
    for module in (accumulate, activation, residual):
        for p in module.PASSES:
            name = f'{p}.metal'
            source = (folder / 'matrix' / name).read_text()
            program = module.convert(p, source)
            if p == 154:
                program = accumulate.output154(program)
            data = program.encode()
            if not verify:
                (target / name).write_bytes(data)
            if p in hashes or (target / name).read_bytes() != data:
                raise ValueError(f'wrong or duplicate tile program {p}')
            hashes[p] = sha256(data).hexdigest()
    if set(hashes) != set(range(154, 189, 2)):
        raise ValueError('incomplete tile set')
    return hashes
