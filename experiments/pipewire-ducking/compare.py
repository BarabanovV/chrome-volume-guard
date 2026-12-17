import argparse
import hashlib
import json
import math
import subprocess as sp
import time
from contextlib import contextmanager, ExitStack
from pathlib import Path

from lab import session, stop, wait_for

BUNDLED = Path('/usr/lib/chatgpt/resources/native/dictation-ducking')
SHA256 = '6a8517562755ee33554c6d5571ba8febfadd188d87b12047a4c70cf230f86186'
CASES = ('live', 'stop', 'replace', 'alert')


@contextmanager
def helper(lab, mode, terminate=False):
    if mode == 'control':
        yield
        return
    if mode == 'prototype':
        script = Path(__file__).resolve().with_name('prototype.py')
    elif mode == 'bundled':
        body = BUNDLED.read_bytes()
        if hashlib.sha256(body).hexdigest() != SHA256:
            raise RuntimeError('Unrecognized helper build, refusing to execute')
        script = lab.root / 'helper.py'
        script.write_bytes(body)
    else:
        raise ValueError(mode)

    p = sp.Popen(['/usr/bin/python3', '-BI', str(script)], env=lab.env, cwd=lab.root, stdin=sp.PIPE)
    try:
        wait_for(lab.monitor_attached)
        time.sleep(.10)
        if p.poll() is not None:
            raise RuntimeError('Helper exited before the test')
        yield
        if p.poll() is not None:
            raise RuntimeError('Helper exited during the test')
        if terminate:
            p.terminate()
        else:
            p.stdin.close()
        if p.wait(timeout=4) != 0:
            raise RuntimeError('Helper failed on exit')
    finally:
        p.stdin.close()
        stop(p)


def check(label, actual, expected):
    if len(actual) != len(expected) or not all(
        math.isclose(x, y, rel_tol=.01, abs_tol=.000001) for x, y in zip(actual, expected)
    ):
        raise AssertionError(f'{label} expected {expected}, observed {actual}')


def measure(lab, label, volume, left=1., right=1., mute=False, factor=1.):
    rms = lab.gain()
    props = lab.props()
    scalar = props['volume']
    check(label, props['channelVolumes'], [left, right])
    if props['mute'] != mute:
        raise AssertionError(f'{label} unexpected mute state')
    if volume is not None:
        check(label + ' scalar', [scalar], [volume])
    amplitude = 0 if mute else factor * scalar
    check(label + ' PCM', rms, [left * amplitude, right * amplitude])
    return [scalar, *rms]


def trial(lab, mode, case, initial):
    row = dict(mode=mode, case=case, initial=initial)
    with lab.play():
        lab.set(volume=initial)
        measure(lab, 'seed', initial)
    with ExitStack() as playback, ExitStack() as duck:
        playback.enter_context(lab.play())
        row['before'] = measure(lab, 'before', initial)
        if case == 'alert':
            playback.close()
        duck.enter_context(helper(lab, mode))
        if case == 'alert':
            playback.enter_context(lab.play())
            time.sleep(.12)
        expected = None if mode == 'bundled' else initial
        factor = .25 if mode == 'prototype' else 1.
        row['during'] = measure(lab, 'during', expected, factor=factor)
        if mode == 'bundled' and case != 'alert':
            check('bundled attenuation', row['during'], [initial / 4] * 3)
        if case != 'live':
            playback.close()
        if case == 'replace':
            playback.enter_context(lab.play())
            row['replacement'] = measure(lab, 'replacement', expected, factor=factor)
        duck.close()
        if case in ('live', 'replace'):
            row['after'] = measure(lab, 'after', expected)
    with lab.play():
        row['next'] = measure(lab, 'next', expected)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bundled', action='store_true')
    parser.add_argument('--repeat', type=int, default=1, choices=range(1, 11))
    args = parser.parse_args()
    modes = ['control', 'prototype']
    if args.bundled:
        modes.insert(1, 'bundled')
    for run in range(1, args.repeat + 1):
        for mode in modes:
            with session() as lab:
                for case, initial in [(c, .5) for c in CASES] + [('alert', 1.)]:
                    row = trial(lab, mode, case, initial)
                    print(json.dumps(dict(run=run, **row)), flush=True)


if __name__ == '__main__':
    main()
