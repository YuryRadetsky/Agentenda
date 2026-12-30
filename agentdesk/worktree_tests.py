"""Verified offline test commands, run by the local Codex sandbox without an LLM."""
from __future__ import annotations
import hashlib,json,os,shutil,subprocess,sys,tempfile,time,re,uuid
from .safe_io import read_object,isolated_module
from .provider_transport import discover,environment,binary_identity,MAX_TRACE
from .handoff import CREDENTIAL
from .worktrees import load,inspect,digest,materialize_candidate
from .worktree_runner import status as execution_status,stop_child

SHA=re.compile(r'[0-9a-f]{64}\Z')
TIMEOUT=120


def options(storage,jid):return detect(load(storage,jid)[2])


def detect(work):
    out=[]
    # Exact case: macOS also answers for Tests/, which is not a Python suite.
    if 'tests' in os.listdir(work) and not (work/'tests').is_symlink() and any((work/'tests').rglob('test*.py')):out.append({'id':'python-unittest','label':'Python unittest','argv':[sys.executable,'-B','-m','unittest','discover','-s','tests','-q']})
    swift=shutil.which('swift',path=environment()['PATH'])
    if swift and (work/'Package.swift').is_file():out.append({'id':'swift-package','label':'Swift Package tests','argv':[swift,'test']})
    npm=shutil.which('npm',path=environment()['PATH']);pkg=work/'package.json'
    if npm and pkg.is_file() and not pkg.is_symlink() and pkg.stat().st_size<=100000:
        try:data=read_object(pkg,100000);has_test=isinstance(data.get('scripts',{}).get('test'),str)
        except (ValueError,TypeError,AttributeError):has_test=False
        if has_test:out.append({'id':'npm-test','label':'npm test','argv':[npm,'test']})
    return out


def paths(storage,jid,sha,kind):
    if not isinstance(sha,str) or not SHA.fullmatch(sha) or kind not in ('python-unittest','swift-package','npm-test'):raise ValueError('Invalid test identity')
    _,job,_=load(storage,jid);key='test-'+kind+'-'+sha
    return job,job/(key+'.json'),job/(key+'.claim')


def candidate(job,sha,kind):return job/('candidate-'+kind+'-'+sha)


def contents(tree,names=None):
    if names is None:names=[p for p in tree.rglob('*') if p.is_file()]
    return {p:hashlib.sha256(p.read_bytes()).digest() if p.is_file() and not p.is_symlink() else None for p in names}


def preview(storage,jid,sha,kind,discovery=discover):
    job,path,claim=paths(storage,jid,sha,kind)
    if claim.exists() or path.exists():raise ValueError('This exact test attempt already exists; no automatic retry')
    if execution_status(storage,jid)['status']!='review_required':raise ValueError('Tests require a completed implementation attempt')
    if inspect(storage,jid)['patch_sha256']!=sha:raise ValueError('Patch changed; inspect it again')
    match=next((x for x in options(storage,jid) if x['id']==kind),None)
    if match is None:raise ValueError('Test command not available for this project')
    cli=discovery('codex');tool=binary_identity(match['argv'][0])
    args=[cli['identity']['path'],'sandbox','--permission-profile',':workspace','-C',str(candidate(job,sha,kind)),'--sandbox-state-disable-network','--',*match['argv']]
    m={'mode':'verified_offline_test','id':jid,'patch_sha256':sha,'kind':kind,'command':match['argv'],'sandbox_args':args,'tool_identity':tool,'sandbox_identity':cli['identity'],'version':cli['version'],'timeout_seconds':TIMEOUT,'uses_model':False,'network':False,'automatic_merge':False}
    return {'manifest':m,'fingerprint':digest(m)}


def save(path,state):
    tmp=path.with_name(path.name+'-'+uuid.uuid4().hex+'.tmp')
    fd=os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as out:
        json.dump(state,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
    os.replace(tmp,path)


def status(storage,jid,sha,kind):
    _,path,claim=paths(storage,jid,sha,kind)
    state=read_object(path,optional=True)
    if state is None:return {'status':'starting' if claim.exists() else 'not_started','verified':False}
    if state.get('patch_sha256')!=sha or state.get('kind')!=kind:raise ValueError('Test receipt does not match the reviewed patch or command')
    if state['status']=='running' and time.time()-state.get('started_at',0)>TIMEOUT+15:state.update(status='interrupted_unknown',verified=False)
    if state['status'] in ('passed','failed'):
        try:current=inspect(storage,jid)['patch_sha256']
        except (ValueError,OSError):current=None
        if current!=sha:state.update(status='stale',verified=False,error='Patch changed after testing')
    return state


def execute(storage,jid,sha,kind,expected,discovery=discover,stop_event=None):
    plan=preview(storage,jid,sha,kind,discovery);m=plan['manifest']
    if plan['fingerprint']!=expected:raise ValueError('Test plan changed; approve the new preview')
    if binary_identity(m['command'][0])!=m['tool_identity'] or binary_identity(m['sandbox_args'][0])!=m['sandbox_identity']:raise ValueError('Executable changed')
    job,path,claim=paths(storage,jid,sha,kind);tree=candidate(job,sha,kind)
    try:fd=os.open(claim,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    except FileExistsError:raise ValueError('Test already claimed; no retry') from None
    state={'status':'running','patch_sha256':sha,'kind':kind,'command':m['command'],'started_at':time.time(),'verified':False,'merged':False,'uses_model':False};save(path,state)
    child=None;started=time.monotonic()
    try:
        if stop_event and stop_event.is_set():raise KeyboardInterrupt
        with tempfile.TemporaryDirectory(prefix='test-codex-home-',dir=job) as home,tempfile.TemporaryFile(dir=job) as stdout,tempfile.TemporaryFile(dir=job) as stderr:
            # Test what the owner would apply. Ignored files in the agent's
            # workspace are absent from the patch and must not affect evidence.
            tree.mkdir(mode=0o700);materialize_candidate(storage,jid,sha,tree);original=contents(tree)
            # Empty Codex home: local sandbox requires no account. Never load a
            # user's extra writable roots, plugins, credentials or provider overrides.
            env=environment()|{'CODEX_HOME':home}
            cmd=[*isolated_module('agentdesk.worktree_supervisor'),str(os.getpid()),str(TIMEOUT),str(job/('test-watchdog-'+sha+'.json')),*m['sandbox_args']]
            child=subprocess.Popen(cmd,cwd=tree,env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,start_new_session=True)
            while child.poll() is None:
                if stop_event and stop_event.is_set():raise KeyboardInterrupt
                if time.monotonic()-started>TIMEOUT or os.fstat(stdout.fileno()).st_size>MAX_TRACE or os.fstat(stderr.fileno()).st_size>MAX_TRACE:raise ValueError('Test exceeded limit')
                time.sleep(.1)
            stop_child(child);code=child.returncode;stdout.seek(0);stderr.seek(0);raw=stdout.read(MAX_TRACE+1)+b'\n'+stderr.read(MAX_TRACE+1);log=raw.decode('utf-8','replace')
            if CREDENTIAL.search(log):log='Output omitted because it may contain a credential.'
            state.update(status='passed' if code==0 else 'failed',exit_code=code,verified=True,output_excerpt=log[-4000:])
        if contents(tree,original)!=original or inspect(storage,jid)['patch_sha256']!=sha:state.update(status='stale',verified=False,error='Tests changed the reviewed patch; inspect again')
    except KeyboardInterrupt:state.update(status='cancelled',error='Test cancelled; no retry')
    except (ValueError,OSError,TypeError,KeyError):state.update(status='failed_to_verify',verified=False,error='Sandbox or test runner could not produce stable evidence')
    finally:stop_child(child);shutil.rmtree(tree,ignore_errors=True);state['elapsed_seconds']=round(time.monotonic()-started,2);save(path,state)
    return state
