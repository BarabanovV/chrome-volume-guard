import array
import json
import math
import sys
import subprocess as sp
import tempfile
import time
from contextlib import contextmanager, ExitStack
from pathlib import Path

SINK = 'DuckingLab'
PLAYER = 'GainLab'
AUDIO = ['--raw', '--rate=48000', '--channels=2', '--format=f32', '--latency=10ms', '--target=' + SINK]
CONFIG = """
context.properties = { default.clock.rate = 48000 default.clock.quantum = 256 }
context.objects = [
    { factory = adapter args = {
        factory.name = support.null-audio-sink
        node.name = DuckingLab
        media.class = Audio/Sink
        audio.position = [ FL FR ]
    } }
]
"""


def wait_for(check, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.015)
    raise RuntimeError(f'timeout: {check}')


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=2)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()


@contextmanager
def session():
    if sys.byteorder != 'little':
        raise RuntimeError('This fixture requires little-endian float32 PCM')
    with tempfile.TemporaryDirectory(prefix='pw-test-', dir='/tmp') as tmp, ExitStack() as stack:
        root = Path(tmp)
        runtime = root / 'run'
        runtime.mkdir(mode=0o700)
        config = root / 'config' / 'pipewire' / 'pipewire.conf.d'
        config.mkdir(parents=True)
        (config / '90-lab.conf').write_text(CONFIG)
        bus = f'unix:path={runtime}/bus'
        env = dict(GIO_USE_VFS='local', PATH='/usr/bin:/bin', HOME=tmp, LC_ALL='C.UTF-8',
                   XDG_RUNTIME_DIR=str(runtime), XDG_CONFIG_HOME=tmp + '/config',
                   XDG_STATE_HOME=tmp + '/state', XDG_CACHE_HOME=tmp + '/cache',
                   XDG_DATA_HOME=tmp + '/data', PIPEWIRE_RUNTIME_DIR=str(runtime),
                   PIPEWIRE_REMOTE='pipewire-0', PULSE_SERVER=f'unix:{runtime}/pulse/native',
                   DBUS_SESSION_BUS_ADDRESS=bus, DBUS_SYSTEM_BUS_ADDRESS=f'unix:path={runtime}/no-system')
        log = stack.enter_context((root / 'server.log').open('wb'))

        def start(args, **kw):
            p = sp.Popen(args, env=env, cwd=root, stderr=log, **kw)
            stack.callback(stop, p)
            return p

        start(['dbus-daemon', '--session', '--nofork', '--address=' + bus])
        wait_for((runtime / 'bus').is_socket)
        start(['pipewire'])
        wait_for((runtime / 'pipewire-0').is_socket)
        start(['wireplumber', '-p', 'policy'])
        start(['pipewire-pulse'])
        wait_for((runtime / 'pulse/native').is_socket)
        lab = Lab(root, env)
        wait_for(lambda: lab.node(SINK))
        if [n['info']['props'].get('node.name') for n in lab.nodes() if
            n['info']['props'].get('media.class') in ('Audio/Sink', 'Audio/Source')] != [SINK]:
            raise RuntimeError('unexpected audio devices')
        with (root / 'monitor').open('wb') as out:
            start(['pw-cat', '-r', *AUDIO, '-P', '{ stream.capture.sink=true node.name=LabMeter }', '-'], stdout=out)
            wait_for(lambda: lab.node('LabMeter'))
            yield lab


class Lab:
    def __init__(self, root, env):
        self.root, self.env = root, env

    def cli(self, *args):
        return sp.check_output(args, timeout=3, env=self.env)

    def monitor_attached(self):
        graph = json.loads(self.cli('pw-dump', '-N'))
        return sum(
            n['type'] == 'PipeWire:Interface:Client'
            and n['info']['props'].get('application.process.binary') == 'pw-dump'
            for n in graph
        ) >= 2

    def nodes(self):
        return [n for n in json.loads(self.cli('pw-dump', '-N')) if n['type'] == 'PipeWire:Interface:Node']

    def node(self, name=PLAYER):
        return next((n for n in self.nodes() if n['info']['props'].get('node.name') == name), None)

    def props(self):
        return self.node()['info']['params']['Props'][0]

    def set(self, **params):
        self.cli('pw-cli', 'set-param', str(self.node()['id']), 'Props', json.dumps(params))

    @contextmanager
    def play(self):
        p = sp.Popen(['/usr/bin/python3', '-BI', str(Path(__file__).resolve().with_name('tone.py'))],
                     cwd=self.root, env=self.env)
        try:
            wait_for(lambda: (n := self.node()) and n['info']['state'] == 'running')
            yield
        finally:
            stop(p)
            wait_for(lambda: not self.node())

    def gain(self):
        pos = (self.root / 'monitor').stat().st_size
        wait_for(lambda: (self.root / 'monitor').stat().st_size >= pos + 8 * 12000)
        with (self.root / 'monitor').open('rb') as f:
            f.seek(-4800 * 8, 2)
            pcm = array.array('f', f.read(4800 * 8))
        reference_rms = .125 / math.sqrt(2)
        return [
            round(math.sqrt(sum(x * x for x in pcm[i::2]) / 4800) / reference_rms, 6)
            for i in (0, 1)
        ]
