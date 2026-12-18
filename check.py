"""Compare two local Godot desktop copies in an isolated temporary Wine prefix."""
import json, os, subprocess, sys, time, re
from pathlib import Path
from pack import NAME, HELPER, ORIGINAL, digest
here=Path(__file__).resolve().parent
root=Path(os.environ['WINEPREFIX']).resolve().parent
if root.parent!=Path('/tmp') or not root.name.startswith('ddfix.') or here.parent!=root:
    raise RuntimeError('Only run in an isolated scratch test directory.')
old, new=root/'baseline',root/'test'
assert digest((old/NAME).read_bytes())==ORIGINAL
assert (new/'Darkest.exe').read_bytes()==(new/'TestHolder.exe').read_bytes()
assert (new/'Darkest.exe').stat().st_size < 50000
wine=sys.argv[1]

def run(path,args,log=None,env=None):
    return subprocess.Popen([wine,str(path),*args],env=os.environ | (env or {}),cwd=str(path.parent),
        stdout=log or subprocess.PIPE, stderr=subprocess.STDOUT)
def sample(p):
    folder=getattr(p,'manager_path',None)
    if folder is None:
        for item in Path('/proc').glob('[0-9]*'):
            try:
                if not (item/'comm').read_text().startswith('DD1 Mod Manager'): continue
                if (item/'cwd').resolve() not in (new,old): continue
                if not any('dd1_status_probe.dll' in m or NAME in m for m in (item/'maps').read_text().splitlines()): continue
                folder=item
                p.manager_path=item
                break
            except OSError: pass
    if folder is None: return None
    try:
        fds=[int(i.name) for i in (folder/'fd').iterdir()]
        return len(fds),max(fds),len((folder/'maps').read_bytes().splitlines())
    except (ValueError, OSError): return None
def probe(manager,label,frames,scenario=False,stress=False):
    logfile=root/(label+'.out')
    args=['--headless','--audio-driver','Dummy','--max-fps','60','--quit-after',str(frames),'--log-file','Z:'+str(root/(label+'.log'))]
    if stress: args+=["--verbose",'--script','Z:'+str(here/'stress.gd')]
    env={'WINEDEBUG':'-all,+process'}
    if not stress: env['DD1_STATUS_TRACE']='1'
    else: env['WINEDEBUG']='-all'
    with logfile.open('wb') as out:
        p=run(manager/NAME,args,out,env)
        started=time.monotonic()
        states=[]
        samples=[]
        action=None
        while p.poll() is None:
            content=logfile.read_text(errors='ignore')
            if scenario and 'Main window initialization completed' in content:
                if action is None:
                    action=time.monotonic()
                elapsed=time.monotonic()-action
                if not states and elapsed>1.0:
                    states.append(run(new/'Darkest.exe',['game','2100']))
                if len(states)==1 and elapsed>4.5:
                    states.append(run(new/'TestHolder.exe',['mutex','2200']))
            if 'Native session gate installed' in content or 'Main window initialization completed' in content:
                f=sample(p)
                if f: samples.append(f)
            if time.monotonic()-started>210:
                p.terminate()
                raise RuntimeError('test timed out')
            time.sleep(.25)
        for child in states: child.wait(timeout=5)
    text=logfile.read_text(errors='ignore')
    status=[json.loads(s.split('] ',1)[1]) for s in text.splitlines() if s.startswith('[DD1StatusFix] {')]
    launches=[s for s in text.splitlines() if 'steam_workshop_helper.exe' in s and '--status' in s and 'CreateProcessInternalW' in s]
    print(label,'exit',p.returncode,'native',len(status),'status_create',len(launches),
          'all helper lines',text.count('steam_workshop_helper.exe'),'samples #',len(samples),'fd/maxfd/maps',samples[:1],samples[-1:], flush=True)
    print([s[:190] for s in text.splitlines() if 'ERROR' in s or 'STRESS' in s or 'bad probe' in s][:5])
    assert p.returncode==0 and 'ERROR:' not in text and 'were leaked at exit' not in text
    if samples:
        print("sample path",getattr(p,"manager_path",None),"deciles",samples[::max(len(samples)//10,1)])
        print('resource limits', min(samples),max(samples))
    if manager==old:
        assert len(launches)>=4, 'The stock installation must spawn the helper in the control run'
        return
    assert 'steam_workshop_helper.exe' not in text
    if stress:
        assert 'STRESS PASS 20000' in text
        return
    transitions=[]
    for obs in status:
        state='game' if obs['game_running'] else 'lease' if obs['lease_busy'] else 'ready' if obs['launch_ready'] else 'unknown'
        assert obs['process_scan_ok'] and obs['launch_ready']==(state=='ready')
        if not transitions or state!=transitions[-1]: transitions.append(state)
    print('transitions',transitions,flush=True)
    if scenario: assert transitions==['ready','game','ready','lease','ready']
    assert len(status)>=6

if __name__=='__main__':
    for part in sys.argv[2:]:
        if part=='baseline': probe(old,part,540)
        if part=='scenario': probe(new,part,660,True)
        if part=='stress': probe(new,part,2000,stress=True)
        if part=='idle': probe(new,part,2800)
