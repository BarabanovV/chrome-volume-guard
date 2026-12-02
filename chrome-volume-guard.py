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
SETTLE = .25
DIAGNOSTIC_LABELS = ('Chrome volume guard verification (silent)', 'Chrome guard native-helper verification (silent)',
                     'Chrome gain recovery (silent)', 'Chrome gain recovery (unlinked silent probe)')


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
    return Path(str(props(owner).get('application.process.binary') or '')).name


def chrome_node(node, graph, names=CHROME):
    p = props(node)
    return (node.get('type') == 'PipeWire:Interface:Node' and
            p.get('media.class') == 'Stream/Output/Audio' and
            p.get('application.name') in names and client_binary(node, graph) not in CODEX)


def recording(graph):
    return any(node.get('type') == 'PipeWire:Interface:Node' and
               props(node).get('media.class') == 'Stream/Input/Audio' and
               client_binary(node, graph) in CODEX for node in graph.values())


def volume(node):
    return next((p.get('volume') for p in (node.get('info') or {}).get('params', {}).get('Props', [])
                 if 'volume' in p), None)


def residual(gain):


    return (isinstance(gain, (int, float)) and math.isfinite(gain) and 0 <= gain < 1 and
            (gain <= 1e-6 or any(math.isclose(gain, .25 ** n, abs_tol=1e-6, rel_tol=.001)
                                 for n in range(1, 11))))


def fresh_graph():
    values = json.loads(subprocess.check_output(['pw-dump', '--no-colors'], timeout=3))
    return {n['id']: n for n in values}


class Guard:
    def __init__(self, names=CHROME, journal=None):
        self.names = names
        self.graph = {}
        self.selector = selectors.DefaultSelector()
        self.helpers = {}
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

    def observe(self):
        if self.journal is not None:
            serials={props(n).get('object.serial') for n in self.graph.values()
                     if chrome_node(n,self.graph,self.names) and props(n).get('media.name') not in DIAGNOSTIC_LABELS}
            self.audit('activity',bool(self.helpers) or recording(self.graph),serials)

    def schedule(self):

        if self.deadline is None:
            self.deadline = time.monotonic() + SETTLE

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
        touched = any(chrome_node(self.graph.get(u['id'], {}), self.graph, self.names) or
                      props(self.graph.get(u['id'], {})).get('media.class') == 'Stream/Input/Audio'
                      for u in updates)
        merge(self.graph, updates)
        for update in updates:
            node = self.graph.get(update['id'], {})
            p = props(node)
            if node.get('type') == 'PipeWire:Interface:Client' and p.get('application.process.binary') in ('pw-cli', 'pw-dump'):
                parent = helper_parent(p.get('application.process.id'))
                if parent:
                    self.watch_helper(parent)
                    touched = True
            if chrome_node(node, self.graph, self.names) or p.get('media.class') == 'Stream/Input/Audio':
                touched = True
        if touched:
            self.schedule()
        self.observe()

    def reconcile(self):
        candidates = [n for n in self.graph.values()
                      if chrome_node(n, self.graph, self.names) and residual(volume(n))]
        if not candidates or self.helpers or recording(self.graph):
            return


        current = fresh_graph()
        helpers = find_helpers()
        for pid in helpers:
            self.watch_helper(pid)
        if self.helpers or recording(current):
            return
        for old in candidates:
            node = current.get(old['id'], {})
            if not chrome_node(node, current, self.names) or \
                    props(node).get('object.serial') != props(old).get('object.serial') or not residual(volume(node)):
                continue
            subprocess.run(['pw-cli', 'set-param', str(node['id']), 'Props', '{"volume":1.0}'],
                           stdout=subprocess.DEVNULL, check=True, timeout=2)
            log(f"Restored Chrome gain {volume(node):.6g} -> 1 (serial {props(node)['object.serial']}); sliders/mute unchanged")
            if self.journal is not None:
                verified=fresh_graph().get(node['id'],{})
                ok=props(verified).get('object.serial')==props(node)['object.serial'] and volume(verified)==1
                kind=('diagnostic_repair' if props(node).get('media.name') in DIAGNOSTIC_LABELS else 'repair') if ok else 'repair_unverified'
                self.audit('record',kind,gain_before=volume(node),gain_after=volume(verified),
                           compounded=volume(node)<.249,serial=props(node)['object.serial'])

    def run(self):
        decoder = json.JSONDecoder()
        utf8 = codecs.getincrementaldecoder('utf-8')()
        pending = ''
        snapshot_at=time.monotonic()
        started=time.monotonic()
        try:
            self.audit('record','service_start')
            for pid in find_helpers():
                self.watch_helper(pid)
            with subprocess.Popen(['pw-dump', '--monitor', '--no-colors'], stdout=subprocess.PIPE) as monitor:
                self.monitor = monitor
                self.selector.register(monitor.stdout, selectors.EVENT_READ, ('graph', None))
                log('Watching PipeWire events; Chrome only; no periodic polling')
                try:
                    while True:
                        due=[self.deadline] if self.deadline is not None else []
                        if self.journal is not None:due.append(snapshot_at)
                        timeout=None if not due else max(0,min(due)-time.monotonic())
                        for key, _ in self.selector.select(timeout):
                            kind, pid = key.data
                            if kind == 'helper':
                                self.selector.unregister(key.fileobj)
                                os.close(self.helpers.pop(pid))
                                self.schedule()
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
                            self.audit('snapshot',chrome_streams=sum(chrome_node(n,self.graph,self.names) for n in self.graph.values()),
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
