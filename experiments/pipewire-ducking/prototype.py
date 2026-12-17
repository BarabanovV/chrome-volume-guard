import json
import math
import os
import signal
import subprocess as sp
import threading
from pathlib import Path


def stream(node):
    info = node.get('info') or {}
    props = info.get('props', {})
    if (props.get('media.class') != 'Stream/Output/Audio'
            or props.get('application.name') != 'GainLab'
            or props.get('node.name') != 'GainLab'):
        return None
    return (node['id'], props['object.serial'])


def snapshot(key):
    graph = json.loads(sp.check_output(['pw-dump', '-N'], timeout=2))
    for node in graph:
        if stream(node) == key:
            info = node['info']
            if info['state'] != 'running':
                return None
            return next((p for p in info['params']['Props'] if p.get('channelVolumes')), None)


def same(a, b):
    return len(a) == len(b) and all(math.isclose(x, y, abs_tol=1e-6) for x, y in zip(a, b))


def write(key, levels):
    payload = json.dumps({'softVolumes': levels})
    sp.run(['pw-cli', 'set-param', str(key[0]), 'Props', payload],
           check=True, stdout=sp.DEVNULL, timeout=2)


class Attenuator:
    def __init__(self):
        self.owned = {}
        self.skipped = set()
        self.pending = set()
        self.writes = 0

    def observe(self, node):
        key = stream(node)
        if not key or key in self.skipped:
            return
        info = node['info']
        if info['state'] != 'running':
            return
        if key in self.owned:
            if 'params' not in info['change-mask']:
                return
            if key in self.pending:
                for props in info['params'].get('Props', []):
                    if same(props.get('softVolumes', []), self.owned[key]):
                        self.pending.remove(key)
                        return
        self.update(key)

    def update(self, key, release=False):
        if key in self.skipped:
            return
        current = snapshot(key)
        if not current:
            return
        channels = current['channelVolumes']
        soft = current['softVolumes']
        previous = self.owned.get(key)
        if current.get('softMute') is not False:
            self.skipped.add(key)
            return
        if previous is None:
            if soft and not same(soft, [1.] * len(channels)) and not same(soft, channels):
                self.skipped.add(key)
                return
        elif not same(soft, previous):
            self.skipped.add(key)
            return
        if current['mute']:
            return
        target = [x * .25 for x in channels]
        if release:
            if previous and same(target, previous):
                write(key, channels)
        else:
            self.writes += 1
            if self.writes > 16:
                raise RuntimeError('Exceeded write budget for a single fixture')
            self.owned[key] = target
            self.pending.add(key)
            write(key, target)

    def close(self):
        for key in self.owned:
            self.update(key, release=True)


def run():
    runtime = Path(os.environ['PIPEWIRE_RUNTIME_DIR'])
    if (runtime != Path.cwd() / 'run' or runtime.parent.parent != Path('/tmp')
            or not runtime.parent.name.startswith('pw-test-')
            or not (runtime / 'pipewire-0').is_socket()
            or os.environ['PIPEWIRE_REMOTE'] != 'pipewire-0'):
        raise RuntimeError('Run the isolated lab instead')
    effect = Attenuator()
    with sp.Popen(['pw-dump', '-m', '-N'], stdout=sp.PIPE) as monitor:
        def finish(*_):
            monitor.terminate()

        def watch_stdin():
            os.read(0, 1)
            finish()

        signal.signal(signal.SIGTERM, finish)
        signal.signal(signal.SIGHUP, finish)
        threading.Thread(target=watch_stdin, daemon=True).start()
        try:
            block = bytearray()
            for line in monitor.stdout:
                block.extend(line)
                if line.rstrip() != b']':
                    continue
                for item in json.loads(block):
                    effect.observe(item)
                block.clear()
        finally:
            finish()
            effect.close()


if __name__ == '__main__':
    run()
