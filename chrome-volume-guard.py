import codecs
import json
import math
import os
import selectors
import subprocess
import time
from pathlib import Path
from chrome_volume_audit import Journal, build_report

HELPER = b'/usr/lib/chatgpt/resources/native/dictation-ducking'
CHROME = frozenset(('Google Chrome', 'Chromium'))
CODEX = frozenset(('ChatGPT', 'Codex', 'codex'))
PROBE = 'ChromeVolumeGuardRegressionProbe'
SETTLE = .04
DIAGNOSTIC_LABELS = ('Chrome volume guard verification (silent)', 'Chrome guard native-helper verification (silent)',
                     'Chrome gain recovery (silent)', 'Chrome gain recovery (unlinked silent probe)',
                     'Playback guard verification (silent)')


def log(message):
    print(message, flush=True)


def helper_process(pid):
    try:
        return HELPER in (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
    except OSError:
        return False


def find_helpers():
    result = []
    for path in Path('/proc').iterdir():
        if path.name.isdigit():
            try:
                if path.stat().st_uid == os.getuid() and helper_process(int(path.name)):
                    result.append(int(path.name))
            except OSError:
                pass
    return result


def helper_parent(pid):

    try:
        status = (Path('/proc') / str(pid) / 'status').read_text()
        parent = int(next(line.split()[1] for line in status.splitlines() if line.startswith('PPid:')))
        return parent if helper_process(parent) else None
    except (OSError, ValueError, StopIteration):
        return None


def merge(graph, updates):
    for update in updates:
        ident = update['id']
        if set(update) == {'id'} or ('info' in update and update['info'] is None):
            graph.pop(ident, None)
            continue
        old = graph.setdefault(ident, {'id': ident, 'info': {}})
        if 'type' in update:
            old['type'] = update['type']
        for key, value in (update.get('info') or {}).items():
            if key in ('props', 'params'):
                old['info'].setdefault(key, {}).update(value or {})
            else:
                old['info'][key] = value


def props(node):
    return (node.get('info') or {}).get('props', {})


def client_binary(node, graph):
    owner = graph.get(props(node).get('client.id'), {})
    binary = props(owner).get('application.process.binary') or props(node).get('application.process.binary')
    return Path(str(binary or '')).name


def playback_node(node, graph, names=None):
    p = props(node)
    if (node.get('type') != 'PipeWire:Interface:Node' or p.get('media.class') != 'Stream/Output/Audio'
            or p.get('object.serial') is None or p.get('node.virtual') in (True, 'true')
            or p.get('node.passive') in (True, 'true') or p.get('state.restore-props') in (False, 'false')):
        return False
    app = p.get('application.name')
    if names is not None and app not in names:
        return False
    if app in CODEX or client_binary(node, graph) in CODEX or PROBE in (app, p.get('media.role')):
        return False
    return bool(app or p.get('application.id') or p.get('media.role') or p.get('application.process.binary'))


def chrome_node(node, graph):
    return props(node).get('application.name') in CHROME and playback_node(node, graph)


def category(node):
    p = props(node)
    app = p.get('application.name')
    if app in CHROME:
        return 'browser'
    if app in ('Slack', 'Telegram Desktop'):
        return app.split()[0].lower()
    return 'notification' if p.get('media.role') == 'Notification' else 'other'


def recording(graph):
    return any(node.get('type') == 'PipeWire:Interface:Node' and
               props(node).get('media.class') == 'Stream/Input/Audio' and
               client_binary(node, graph) in CODEX for node in graph.values())


def volume(node):
    return next((p.get('volume') for p in (node.get('info') or {}).get('params', {}).get('Props', [])
                 if 'volume' in p), None)


def residual(gain):
    return (isinstance(gain, (int, float)) and math.isfinite(gain) and 0 <= gain < 1 and
            (gain == 0 or any(math.isclose(gain, .25 ** n, abs_tol=1e-6, rel_tol=1e-5)
                              for n in range(1, 11))))


def needs_repair(node, graph, names=None):
    gain = volume(node)
    return (residual(gain) and playback_node(node, graph, names)
            and (gain > 0 or props(node).get('application.name') in CHROME))


def fresh_graph():
    values = json.loads(subprocess.check_output(['pw-dump', '--no-colors'], timeout=3))
    return {n['id']: n for n in values}


class Guard:
    def __init__(self, names=None, journal=None):
        self.names = names
        self.graph = {}
        self.selector = selectors.DefaultSelector()
        self.helpers = {}
        self.dictating = False
        self.deadline = None
        self.journal = journal
        self.audit_error = None

    def audit(self, method, *args, **data):
        if self.journal is None:return
        try:
            getattr(self.journal,method)(*args,**data)
            self.audit_error=None
        except (OSError,ValueError) as error:
            if self.audit_error != type(error).__name__:
                self.audit_error=type(error).__name__
                log(f'Audit storage unavailable ({self.audit_error}); audio protection continues')

    def observe(self, candidate=False):
        active = bool(self.helpers) or recording(self.graph)
        if active:
            self.deadline = None
        elif (self.dictating or candidate) and self.deadline is None:
            self.deadline = time.monotonic() + SETTLE
        self.dictating = active
        if self.journal is not None:
            serials={props(n).get('object.serial') for n in self.graph.values()
                     if chrome_node(n,self.graph) and props(n).get('media.name') not in DIAGNOSTIC_LABELS}
            self.audit('activity', active, serials)

    def watch_helper(self, pid):
        if pid in self.helpers:
            return
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            return
        if not helper_process(pid):
            os.close(fd)
            return
        self.helpers[pid] = fd
        self.selector.register(fd, selectors.EVENT_READ, ('helper', pid))

    def update(self, updates):
        merge(self.graph, updates)
        candidate = False
        for update in updates:
            node = self.graph.get(update['id'], {})
            p = props(node)
            if node.get('type') == 'PipeWire:Interface:Client' and p.get('application.process.binary') in ('pw-cli', 'pw-dump'):
                parent = helper_parent(p.get('application.process.id'))
                if parent:
                    self.watch_helper(parent)
            if needs_repair(node, self.graph, self.names):
                candidate = True
        self.observe(candidate)

    def reconcile(self):
        if self.helpers or recording(self.graph):
            return
        for old in self.graph.values():
            if not needs_repair(old, self.graph, self.names):
                continue
            for pid in find_helpers():
                self.watch_helper(pid)
            if self.helpers:
                self.observe()
                return
            current = fresh_graph()
            if recording(current):
                return
            node = current.get(old['id'], {})
            serial = props(old)['object.serial']
            if (props(node).get('object.serial') != serial or volume(node) != volume(old)
                    or not needs_repair(node, current, self.names)):
                continue
            try:
                subprocess.run(['pw-cli', 'set-param', str(node['id']), 'Props', '{"volume":1.0}'],
                               stdout=subprocess.DEVNULL, check=True, timeout=2)
            except subprocess.SubprocessError:
                self.audit('record', 'repair_unverified', serial=serial, category=category(node))
                continue
            verified = fresh_graph().get(node['id'], {})
            after = volume(verified) if props(verified).get('object.serial') == serial else None
            kind = 'repair_unverified'
            if after == 1:
                kind = 'diagnostic_repair' if props(node).get('media.name') in DIAGNOSTIC_LABELS else 'repair'
                log(f"Restored {category(node)} gain {volume(node):.6g} -> 1 (serial {serial})")
            self.audit('record', kind, gain_before=volume(node), gain_after=after,
                       compounded=volume(node)<.249, serial=serial, category=category(node))

    def run(self):
        decoder = json.JSONDecoder()
        utf8 = codecs.getincrementaldecoder('utf-8')()
        pending = ''
        started = snapshot_at = time.monotonic()
        try:
            self.audit('record','service_start')
            for pid in find_helpers():
                self.watch_helper(pid)
            with subprocess.Popen(['pw-dump', '--monitor', '--no-colors'], stdout=subprocess.PIPE) as monitor:
                self.monitor = monitor
                self.selector.register(monitor.stdout, selectors.EVENT_READ, ('graph', None))
                log('Watching dictation exits and attenuated playback streams, no periodic polling')
                try:
                    while True:
                        timeout = None if self.deadline is None else max(0, self.deadline - time.monotonic())
                        for key, _ in self.selector.select(timeout):
                            kind, pid = key.data
                            if kind == 'helper':
                                self.selector.unregister(key.fileobj)
                                os.close(self.helpers.pop(pid))
                                self.observe()
                                continue
                            block = os.read(monitor.stdout.fileno(), 65536)
                            if not block:
                                raise RuntimeError('PipeWire monitor disconnected')
                            pending += utf8.decode(block)
                            while pending.strip():
                                pending = pending.lstrip()
                                try:
                                    updates, end = decoder.raw_decode(pending)
                                except json.JSONDecodeError:
                                    break
                                pending = pending[end:]
                                self.update(updates)
                        if self.deadline is not None and time.monotonic() >= self.deadline:
                            self.deadline = None
                            self.reconcile()
                        if self.journal is not None and time.monotonic()>=snapshot_at:
                            self.audit('snapshot',chrome_streams=sum(chrome_node(n,self.graph) for n in self.graph.values()),
                                       playback_streams=sum(playback_node(n,self.graph,self.names) for n in self.graph.values()),
                                       recording=bool(self.helpers) or recording(self.graph),
                                       session_seconds=round(time.monotonic()-started))
                            snapshot_at=time.monotonic()+86400
                finally:
                    monitor.terminate()
        finally:
            self.selector.close()
            for fd in self.helpers.values():
                os.close(fd)
            self.audit('record','service_end',session_seconds=round(time.monotonic()-started))


if __name__ == '__main__':
    import signal, sys
    journal=Journal()
    if '--report' in sys.argv:
        print(json.dumps(build_report(journal),ensure_ascii=False,indent=2))
    else:
        def stop(*_):raise SystemExit(0)
        signal.signal(signal.SIGTERM,stop)
        signal.signal(signal.SIGINT,stop)
        Guard(journal=journal).run()
