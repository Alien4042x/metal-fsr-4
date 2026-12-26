"""Inspect a fixed ROI from a verified FG diagnostic capture. No colour correction."""
import argparse
import base64
import html
import json
from pathlib import Path
import struct
import zlib

import numpy as np
from triplet import FRAMES, verify

# Coordinates in the 3440x1440 capture, origin at top left.
BOX = (2430, 666, 570, 440)
POINT = (2674, 929)


def luma(rgb):
    return ((rgb.astype(np.int32) @ [54, 183, 19]) + 128) >> 8


def compare(images, distance=4, point=(244, 263)):
    a, m, b = images
    if a.shape != m.shape or b.shape != m.shape or m.ndim != 3 or m.shape[2] != 3:
        raise ValueError('expected three equal RGB images')
    x, y = point
    d = distance
    if d < 1 or not d <= x < m.shape[1]-d or not 0 <= y < m.shape[0]:
        raise ValueError('sample outside image')
    levels = [luma(p) for p in images]

    def dip(v):
        return (v[:, d:-d] <= 20) & (v[:, :-2*d] >= 64) & (v[:, 2*d:] >= 64)
    new = dip(levels[1]) & ~dip(levels[0]) & ~dip(levels[2])
    same = np.all(m[:, d:-d] == b[:, d:-d], axis=2)
    return dict(distance=d, dark_centers=int(new.sum()), matching_current=int((new & same).sum()),
                samples=[[int(v[y, x+t]) for t in (-d, 0, d)] for v in levels])


def png(rgb):
    # Encode the unmodified RGB bytes, ignoring the unused swapchain alpha.
    def chunk(tag, data):
        return struct.pack('>I', len(data))+tag+data+struct.pack('>I', zlib.crc32(tag+data))
    h, w, _ = rgb.shape
    header = struct.pack('>2I5B', w, h, 8, 2, 0, 0, 0)
    data = b''.join(b'\0'+row.tobytes() for row in rgb)
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', header)+chunk(b'IDAT', zlib.compress(data, 6))+
            chunk(b'IEND', b''))


def report(folder, out):
    meta = verify(folder)['metadata']
    if meta['format'] != 28 or meta['transfer'] != 0:
        raise ValueError('this inspection requires RGBA8 SDR')
    left, top, w, h = BOX
    images = [np.memmap(folder/(name+'.raw'), dtype=np.uint8, mode='r',
                        shape=(1440, 3440, 4))[top:top+h, left:left+w, :3] for name in FRAMES]
    point = (POINT[0]-left, POINT[1]-top)
    values = compare(images, point=point)
    labels = ['Originál '+str(meta['previous_id']), 'Mezisnímek FG', 'Originál '+str(meta['current_id'])]
    figures = []
    for label, im, levels in zip(labels, images, values['samples']):
        data = base64.b64encode(png(im)).decode('ascii')
        line = ' · '.join(map(str, levels))
        figures.append(f'<figure><figcaption>{html.escape(label)}</figcaption><div><img width="{w}" height="{h}" alt="{html.escape(label)}" src="data:image/png;base64,{data}"><i></i></div><code>{line}</code></figure>')
    a, n = values['matching_current'], values['dark_centers']
    out.write_text(f"""<!doctype html><html lang="cs"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>KCD2 · Porovnání snímků</title>
<style>
*{{box-sizing:border-box}}body{{background:#11151b;color:#eff4f9;font:17px/1.5 system-ui;margin:4vw auto;padding:0 3vw;max-width:1850px}}
h1{{font-size:clamp(24px,3vw,44px);line-height:1.2;margin:.4em 0}}p{{max-width:86ch;color:#bac6d4}}small,code,figcaption{{font:600 15px/1.5 ui-monospace,monospace}}
small,figure:nth-child(2) figcaption,figure:nth-child(2) code{{color:#ffce85}}
section{{display:grid;grid-template-columns:repeat(3,1fr);gap:1vw;margin:22px 0}}figure{{margin:0}}figure div{{position:relative}}figcaption,code{{display:block;padding:9px 0}}img{{display:block;width:100%;height:auto}}
i{{display:none;position:absolute;left:{100*(point[0]+.5)/w}%;top:{100*(point[1]+.5)/h}%;width:7%;aspect-ratio:1;border:2px solid #6fffdc;border-radius:50%;transform:translate(-50%,-50%);box-shadow:0 0 0 1px #141619}}
input:checked~section i{{display:block}}label{{cursor:pointer}}input{{accent-color:#6fffdc}}
@media(max-width:850px){{section{{grid-template-columns:1fr}}}}
</style><body><small>KCD2 &nbsp;/&nbsp; AMD FG 4.0.1 &nbsp;/&nbsp; 3440 × 1440</small>
<h1>Co se děje na hraně postavy</h1>
<p>Stejný výřez ze tří po sobě jdoucích obrazů před zobrazením. Sleduj zátylek a profil obličeje. Kliknutím na přepínač označíš stejný bod ve všech třech obrazech.</p>
<input type="checkbox" id="mark"><label for="mark"> Označit bod {POINT[0]} × {POINT[1]}</label>
<section>{''.join(figures)}</section>
<p>Čísla pod každým výřezem udávají jas čtyři pixely vlevo, uprostřed a čtyři pixely vpravo na škále 0–255. Měříme na stejných souřadnicích obrazovky. Pohyb mezi snímky může změnit, který objekt je na daném místě.</p>
<p>Ve výřezu {w} × {h} má mezisnímek {n} tmavých bodů mezi světlejšími sousedy, kde stejnou podmínku nesplňuje ani jeden originál. U {a} z nich odpovídají všechny tři barevné kanály druhému originálu. Počítáme střed o jasu nejvýše 20 a sousedy o jasu alespoň 64. Tato zkouška pomáhá najít tenké kontury. Sama neurčí, která část FG je způsobuje.</p>
</body></html>""", encoding='utf-8')
    return values


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    print(json.dumps(report(args.folder, args.output), indent=2))
