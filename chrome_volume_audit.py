import fcntl
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

STATE = Path.home() / '.local/state/chrome-volume-guard'
HELPER = Path('/usr/lib/chatgpt/resources/native/dictation-ducking')
DAY = 86400
LOG_LIMIT = 2 * 1024 * 1024
COUNTERS = ('repairs', 'diagnostic_repairs', 'chrome_cycles', 'recreated_cycles', 'interrupted_cycles',
            'clean_cycles', 'clean_interrupted_cycles')


def environment():
    try:
        digest = hashlib.sha256(HELPER.read_bytes()).hexdigest()
    except OSError:
        digest = 'unavailable'
    try:
        result = subprocess.run(['dpkg-query','-W','-f=${Package} ${Version}\n','chatgpt','pipewire','wireplumber'],
                                capture_output=True,text=True,timeout=3)
        packages = dict(line.split(' ',1) for line in result.stdout.splitlines() if ' ' in line)
    except (OSError,subprocess.SubprocessError):
        packages = {}
    return {'helper_sha256':digest, 'packages':packages}


def epoch_key(env):
    return hashlib.sha256(json.dumps(env,sort_keys=True).encode()).hexdigest()[:20]


def assessment(state, now=None):
    now = time.time() if now is None else now
    epoch = state.get('epoch') or {}
    since = max(epoch.get('since',now), epoch.get('last_repair_at',0))
    clean_days = max(0,(now-since)/DAY)
    probe = epoch.get('last_probe') or {}
    if probe.get('result') == 'reproduced' or epoch.get('repairs',0):
        status = 'needed'
    else:
        status = 'collecting_evidence'


    ready = (clean_days >= 30 and epoch.get('clean_cycles',0) >= 20 and
             epoch.get('clean_interrupted_cycles',0) >= 5 and probe.get('result') == 'clean' and
             now-probe.get('at',0) <= 7*DAY and not epoch.get('last_repair_at'))
    if ready:
        status = 'review_for_observation_trial'
    return {'status':status, 'clean_days':round(clean_days,2),
            'clean_chrome_cycles':epoch.get('clean_cycles',0),
            'clean_cycles_with_stream_disappearance':epoch.get('clean_interrupted_cycles',0),
            'last_probe':probe,
            'policy':'30 days, 20 Chrome dictations, 5 stream-disappearance cycles, recent clean probe in same version epoch; review only, no automatic stop/delete'}


def build_report(journal):
    state=journal.read()
    result=assessment(state)
    matches=(state.get('epoch') or {}).get('key')==epoch_key(journal.env)
    if not matches:result['status']='version_changed_or_no_observations'
    return {'assessment':result,'state':state,'installed_environment':journal.env,'environment_matches_state':matches}


class Journal:
    def __init__(self, directory=STATE, env=None, clock=time.time):
        self.directory = Path(directory)
        self.clock = clock
        self.env = environment() if env is None else env
        self.fixed_env = env is not None
        self.signature = self.helper_signature()
        self.cycle = None
        self.initial = True

    def helper_signature(self):
        try:
            s=HELPER.stat();return s.st_ino,s.st_size,s.st_mtime_ns
        except OSError:
            return None

    def refresh(self, force=False):
        signature=self.helper_signature()
        if not self.fixed_env and (force or signature != self.signature):
            self.env=environment();self.signature=signature

    def read(self):
        try:
            return json.loads((self.directory/'state.json').read_text())
        except (OSError,ValueError):
            return {}

    def record(self, kind, **data):
        self.refresh()
        if not self.fixed_env and (self.read().get('epoch') or {}).get('key') not in (None,epoch_key(self.env)):
            self.refresh(force=True)
        self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        now=self.clock();key=epoch_key(self.env)
        lock=os.open(self.directory/'audit.lock',os.O_CREAT|os.O_RDWR,0o600)
        with os.fdopen(lock,'w') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            state=self.read()
            records=[]
            if (state.get('epoch') or {}).get('key') != key:
                previous=state.get('epoch')
                if previous:state['history']=(state.get('history',[])+[previous])[-12:]
                state['epoch']={'key':key,'environment':self.env,'since':now,**dict.fromkeys(COUNTERS,0)}
                records.append({'event':'environment_epoch','data':self.env})
            epoch=state['epoch']
            if kind == 'repair':
                epoch['repairs']+=1;epoch['last_repair_at']=now
                epoch['clean_cycles']=epoch['clean_interrupted_cycles']=0
            elif kind == 'diagnostic_repair':epoch['diagnostic_repairs']+=1
            elif kind == 'dictation_end' and data.get('chrome_seen') and not data.get('partial') and data.get('cycle_epoch') == key:
                epoch['chrome_cycles']+=1;epoch['clean_cycles']+=1
                if data.get('stream_recreated'):
                    epoch['recreated_cycles']+=1
                if data.get('stream_disappeared'):
                    epoch['interrupted_cycles']+=1;epoch['clean_interrupted_cycles']+=1
            elif kind == 'regression_probe':
                epoch['last_probe']={'at':now,**data}
            state.update({'schema':1,'updated_at':now})
            records.append({'event':kind,'data':data})
            path=self.directory/'events.jsonl'
            for record in records:
                record.update({'at':datetime.fromtimestamp(now,timezone.utc).isoformat(),'epoch':key})
                line=json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n'
                if path.exists() and path.stat().st_size+len(line.encode())>LOG_LIMIT:
                    for i in (3,2,1):
                        old=self.directory/('events.jsonl' if i==1 else f'events.{i-1}.jsonl')
                        if old.exists():old.replace(self.directory/f'events.{i}.jsonl')
                fd=os.open(path,os.O_CREAT|os.O_APPEND|os.O_WRONLY,0o600)
                with os.fdopen(fd,'a') as output:output.write(line)
            temporary=self.directory/f'.state-{os.getpid()}.json'
            fd=os.open(temporary,os.O_CREAT|os.O_TRUNC|os.O_WRONLY,0o600)
            with os.fdopen(fd,'w') as output:json.dump(state,output,ensure_ascii=False,indent=2)
            temporary.replace(self.directory/'state.json')
        return key

    def activity(self, active, serials):
        serials=set(serials)
        if active and self.cycle is None:
            key=self.record('dictation_start',chrome_seen=bool(serials),partial=self.initial)
            self.cycle={'started':self.clock(),'chrome_seen':bool(serials),'serials':serials,
                        'disappeared':False,'stream_recreated':False,'partial':self.initial,'cycle_epoch':key}
        if active:
            c=self.cycle
            if c['serials']-serials:c['disappeared']=True
            if c['disappeared'] and serials-c['serials']:c['stream_recreated']=True
            c['chrome_seen'] |= bool(serials);c['serials']=serials
        elif self.cycle is not None:
            c=self.cycle;self.cycle=None
            self.record('dictation_end',chrome_seen=c['chrome_seen'],stream_recreated=c['stream_recreated'],
                        stream_disappeared=c['disappeared'],partial=c['partial'],cycle_epoch=c['cycle_epoch'],
                        seconds=round(max(0,self.clock()-c['started']),2))
        self.initial=False

    def snapshot(self, **data):
        self.refresh(force=True)
        self.record('snapshot',**data)


if __name__ == '__main__':
    journal=Journal()
    print(json.dumps(build_report(journal),ensure_ascii=False,indent=2))
