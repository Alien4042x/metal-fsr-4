"""Verify a hidden AQQA control before kcd.py check/steam/game --city.

Use the async HUD timing DXGI in async-check/city-timing/dxgi.dll with
lead.py NAME AQQA 48 --queue-mode 4 --dll DLL --pair TRANSFER_DIRECTORY.
The control tests a separate HUD submission only. It cannot certify the
game's own Present order when the game draws UI in the original list.
"""
import argparse
import json
import re
from unittest.mock import patch
import zipfile

import lead
from lead import app, kcd, need


def check_marks(trace):
    observed = re.findall(r' HUD_AT_PRESENT captured=(\d+) pending=([01])$', trace, re.M)
    # Two 48-frame Q blocks between the two A blocks.
    expected = [(str(i), str(int(49 <= i <= 144)))
                for i in range(1, 193) if i <= 4 or i % 15 == 0]
    need('HUD_MARK_SKIP' not in trace and trace.count(' HUD_AT_PRESENT ') == len(expected)
         and observed == expected, 'missing, repeated or unexpected HUD timing')


def verify(folder):
    dst = kcd.CHECK/'city-timing'
    trace = (folder/'dxgi.log').read_text()
    check_marks(trace)
    lead.check_policy(trace, 4)
    cfg = json.loads((folder/'check.json').read_text())
    report = json.loads((folder/'lead.json').read_text())
    need(report['order'] == 'AQQA' and report['block'] == 48 and cfg['visible'] is False,
         'expected hidden AQQA, 48 frames per block')
    need(cfg['environment']['METAL_FG401_LATENCY'] == '4' and
         cfg['environment']['METAL_FG401_UI_CORRECTION'] == '1', 'wrong policy')
    target = kcd.CHECK/'response-transfer'
    proof = json.loads((target/'summary.json').read_text())
    for key in ('native', 'loader'):
        need(cfg[key] == proof['runs']['txrFastQ1']['hashes'][key], 'incorrect transfer pair')
    with patch.object(kcd, 'TARGET', target), \
            patch.object(lead.smoke, 'QUALITY_PROFILES', (lead.smoke.KCD_PROFILES[0],)), \
            kcd.lite_fixture(192, lead.scene):
        lead.fixture.verify(folder, dll=dst/'dxgi.dll', pinned=kcd.PIN)
        points = lead.analyze(folder, 'AQQA', 48)
        need(set(points) == {'A', 'Q'} and all(lead.describe(s)['n'] == 76 for s in points.values())
             and (folder/'game.log').read_text(errors='replace').count('TRANSFER_MAP lifetime=context') == 1,
             'incomplete timing control or wrong loader')
    data = {k: cfg[k] for k in ('native', 'loader', 'dxgi', 'tail', 'provider', 'driver')}
    data.update(graph=app.sha(kcd.BASE/'matrix/graph.json'), rcas=app.sha(kcd.BASE/'cube/rcas.metal'))
    with zipfile.ZipFile(dst/'control.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('lead.json', 'check.json', 'game.log', 'dxgi.log', 'latency.csv',
                     'queries.csv', 'cadence.csv', 'frames.csv'):
            archive.write(folder/name, name)
    (dst/'verified.json').write_text(json.dumps(data, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    verify(app.run_dir(parser.parse_args().name, 'smoke-runs'))
    print('Cube A 10/10 complete, Q 6/6 pending. Both controls passed.')
