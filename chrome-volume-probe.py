import importlib.util
import json
import math
import os
import select
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path
from chrome_volume_audit import Journal, HELPER, environment, epoch_key

APP='ChromeVolumeGuardRegressionProbe'


class Busy(RuntimeError):
    pass


def quiet():
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():continue
        try:
            if path.stat().st_uid==os.getuid() and str(HELPER).encode() in (path/'cmdline').read_bytes().split(b'\0'):
                raise Busy('dictation is active')
        except OSError:
            pass


def graph():
    ns=json.loads(subprocess.check_output(['pw-dump','--no-colors'],timeout=3))
    owners={n['id']:(n.get('info') or {}).get('props',{}) for n in ns}
    for n in ns:
        p=(n.get('info') or {}).get('props',{})
        binary=Path(str(owners.get(p.get('client.id'),{}).get('application.process.binary') or '')).name
        if n.get('type')=='PipeWire:Interface:Node' and p.get('media.class')=='Stream/Input/Audio' and binary in ('ChatGPT','Codex','codex'):
            raise Busy('dictation capture is active')
    return ns


def node():
    return next((n for n in graph() if n.get('type')=='PipeWire:Interface:Node' and
                 (n.get('info') or {}).get('props',{}).get('application.name')==APP),None)


def values():
    n=node()
    return next((p for p in (n or {}).get('info',{}).get('params',{}).get('Props',[]) if 'volume'in p),{})


def wait_for(predicate,label):
    end=time.monotonic()+3
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.025)
    raise RuntimeError(label)


def start_stream():
    p=subprocess.Popen(['pw-cat','--playback','--raw','--rate=48000','--channels=2','--format=f32',
                        '--target=0','--media-role='+APP,'--properties',json.dumps({'application.name':APP}),'-'],
                       stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        wait_for(lambda:node() is not None,'probe stream did not appear')
        time.sleep(.12)
        return p
    except BaseException:
        p.terminate();p.wait(timeout=3);raise


def stop_stream(p):
    p.terminate();p.wait(timeout=3)
    wait_for(lambda:node() is None,'probe stream did not disappear')


def worker():


    loader=SourceFileLoader('installed_ducking',str(HELPER))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    module=importlib.util.module_from_spec(spec);loader.exec_module(module)
    if not callable(getattr(module,'playback_nodes',None)) or not callable(getattr(module,'duck_pipewire',None)):
        raise RuntimeError('helper interface unsupported')
    original=module.playback_nodes
    ready=False
    def scoped(ns):
        nonlocal ready
        ns=[n for n in ns if (n.get('info') or {}).get('props',{}).get('application.name')==APP]
        if ns and not ready:
            print('ready',flush=True);ready=True
        return original(ns)
    module.playback_nodes=scoped
    module.duck_pipewire()


def run_probe():
    cases=[]
    stream=helper=None
    try:
        quiet()
        for baseline in (1.0,.6):
            stream=start_stream()
            subprocess.run(['pw-cli','set-param',str(node()['id']),'Props',json.dumps({'volume':baseline})],
                           check=True,stdout=subprocess.DEVNULL,timeout=2)
            wait_for(lambda:math.isclose(values().get('volume',-1),baseline,abs_tol=1e-6),'baseline not applied')

            for cycle in (1,2):
                quiet()
                previous=values()
                helper=subprocess.Popen([sys.executable,__file__,'--worker'],stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                readable,_,_=select.select([helper.stdout],[],[],3)
                if not readable or helper.stdout.readline().strip()!=b'ready':
                    raise RuntimeError('helper did not enumerate the diagnostic stream')
                time.sleep(.2)
                if helper.poll() is not None:
                    raise RuntimeError('helper interface unavailable')
                during=values().get('volume')
                if not isinstance(during,(int,float)):raise RuntimeError('missing probe volume')
                current=values()
                attenuated=(during<previous['volume']-1e-6 or
                            any(x<y-1e-6 for x,y in zip(current.get('softVolumes',[]),previous.get('softVolumes',[]))))
                if not attenuated:raise RuntimeError('temporary attenuation was not observed')
                stop_stream(stream);stream=None
                helper.stdin.close();code=helper.wait(timeout=4)
                if code:raise RuntimeError('helper worker failed')
                helper=None
                quiet()
                stream=start_stream()
                after=values().get('volume')
                if not isinstance(after,(int,float)):raise RuntimeError('missing restored probe volume')
                cases.append({'baseline':baseline,'cycle':cycle,'during':during,'after':after,
                              'preserved':math.isclose(after,baseline,abs_tol=1e-6)})
            subprocess.run(['pw-cli','set-param',str(node()['id']),'Props','{"volume":1.0}'],
                           stdout=subprocess.DEVNULL,check=True,timeout=2)
            stop_stream(stream);stream=None
        return {'result':'clean' if all(c['preserved'] for c in cases) else 'reproduced','cases':cases,
                'method':'installed helper algorithm scoped to unlinked silent non-browser streams; no audio samples or microphone capture'}
    finally:
        if helper is not None:
            helper.stdin.close()
            try:helper.wait(timeout=4)
            except subprocess.TimeoutExpired:helper.kill();helper.wait(timeout=2)
        if stream is not None:
            try:
                ns=json.loads(subprocess.check_output(['pw-dump','--no-colors'],timeout=3))
                n=next((n for n in ns if n.get('type')=='PipeWire:Interface:Node' and
                        (n.get('info') or {}).get('props',{}).get('application.name')==APP),None)
                if n is not None:
                    subprocess.run(['pw-cli','set-param',str(n['id']),'Props','{"volume":1.0}'],
                                   check=False,stdout=subprocess.DEVNULL,timeout=2)
            finally:stream.terminate();stream.wait(timeout=3)


if __name__=='__main__':
    if '--worker' in sys.argv:
        worker()
    else:
        journal=Journal();before=epoch_key(journal.env)
        try:
            result=run_probe()
        except Busy:
            result={'result':'deferred','reason':'parallel_dictation'}
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
            result={'result':'unsupported','reason':type(error).__name__,
                    'note':'No conclusion about the upstream fix; inspect compatibility before retrying'}
        journal.refresh(force=True)
        if epoch_key(journal.env)!=before:
            result={'result':'unsupported','reason':'software_environment_changed_during_probe'}
        journal.record('probe_deferred' if result['result']=='deferred' else 'regression_probe',**result)
        print(json.dumps(result,ensure_ascii=False,indent=2))
