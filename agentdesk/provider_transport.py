"""Bounded provider CLI transport. No shell, project checkout, or inherited API-key environment.

The initial adapter is text-only. Provider sandboxing is not an OS-level proof that
all local reads are impossible; never use this for unsupervised repository work.
"""
from __future__ import annotations
import contextlib, json, math, os, re, shutil, signal, stat, subprocess, sys, tempfile, time
from pathlib import Path
from .handoff import CREDENTIAL

MAX_TRACE=1_000_000
MAX_PROMPT=24_000
MAX_RESULT=8000
CODEX_FEATURES=('shell_tool','unified_exec','apps','plugins','remote_plugin','external_agent_memory_import','multi_agent_v2')
MODEL_NAME=re.compile(r'[A-Za-z0-9._:-]{1,120}\Z')
TRUSTED_PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin'
CODEX_MAC_BUNDLE=Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex')


def claude_profile():
    # Opt in by creating the dedicated local profile via the documented login.
    # Never inspect Desktop data or copy credentials between accounts.
    path=Path.home()/'.claude-agentdesk'
    return 'agentdesk' if path.exists() or path.is_symlink() else 'default'


def _profile_directory(provider,auth_profile):
    # Validate only directory metadata, not its contents or authorization.
    if auth_profile=='agentdesk' and provider=='claude':
        path=Path.home()/'.claude-agentdesk'
        try:st=path.lstat()
        except OSError:raise ValueError('Dedicated Claude profile unavailable') from None
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077:
            raise ValueError('Dedicated Claude profile must be an owner-only directory')
        return path
    if auth_profile!='default':raise ValueError('Unknown provider authorization profile')
    return None


def environment(provider=None,auth_profile='default'):
    # Real, explicitly approved requests keep the selected authorization profile.
    # Never inherit API keys, custom providers, proxies or MCP overrides.
    env={'HOME':str(Path.home()),'USER':os.environ.get('USER',''),
         'PATH':TRUSTED_PATH,'LANG':'en_US.UTF-8'}
    path=_profile_directory(provider,auth_profile)
    if path is not None:env['CLAUDE_CONFIG_DIR']=str(path)
    return env


def _metadata_environment(provider,home,config):
    # Metadata discovery must not use a real HOME, credential profile, or
    # inherited provider configuration; do not copy any parent environment.
    env={'HOME':str(home),'PATH':TRUSTED_PATH,'LANG':'en_US.UTF-8'}
    if provider=='claude':env['CLAUDE_CONFIG_DIR']=str(config)
    elif provider=='codex':env['CODEX_HOME']=str(config)
    return env


def binary_identity(path):
    try:p=Path(path).resolve(strict=True);st=p.stat()
    except (OSError,RuntimeError,TypeError):raise ValueError('Provider executable unavailable') from None
    if not stat.S_ISREG(st.st_mode) or not os.access(p,os.X_OK):raise ValueError('Provider executable unavailable')
    return {'path':str(p),'dev':st.st_dev,'ino':st.st_ino,'size':st.st_size,'mtime':st.st_mtime_ns}


def discover(provider):
    if provider not in ('claude','codex'):raise ValueError('Unknown provider')
    profile=claude_profile() if provider=='claude' else 'default'
    _profile_directory(provider,profile)
    path=shutil.which(provider,path=TRUSTED_PATH)
    if not path and provider=='codex':
        if CODEX_MAC_BUNDLE.is_file():path=str(CODEX_MAC_BUNDLE)
    if not path:raise ValueError('Provider CLI not installed or not on PATH')
    identity=binary_identity(path)
    # This proves local executable/flag compatibility, not login validity or
    # successful model calls. No authorization command, input or real HOME.
    with tempfile.TemporaryDirectory(prefix='agentdesk-preflight-') as tmp:
        root=Path(tmp);home=root/'home';config=root/'config';scratch=root/'workspace'
        home.mkdir(mode=0o700);config.mkdir(mode=0o700);scratch.mkdir(mode=0o700)
        env=_metadata_environment(provider,home,config)
        def info(args):
            try:p=subprocess.run([identity['path'],*args],capture_output=True,stdin=subprocess.DEVNULL,timeout=5,env=env,cwd=scratch,text=True)
            except (OSError,subprocess.TimeoutExpired):raise ValueError('Provider CLI compatibility check failed') from None
            if p.returncode or len(p.stdout)>300_000:raise ValueError('Provider CLI compatibility check failed')
            return p.stdout
        version=info(['--version']).strip()[:100];helptext=info(['--help'] if provider=='claude' else ['exec','--help'])
        needed=('--restricted','--tools','--strict-mcp-config','--no-session-persistence','--max-budget-usd','--permission-mode','--output-format') if provider=='claude' else ('--sandbox','--ephemeral','--ignore-user-config','--no-subagents','--no-read-memories','--web-search','--json','--skip-git-repo-check')
        if not all(flag in helptext for flag in needed):raise ValueError('Installed provider version lacks required safety flags')
        if provider=='codex':
            features=info(['features','list'])
            if not all(re.search(r'^'+re.escape(f)+r'\s',features,re.M) for f in CODEX_FEATURES):raise ValueError('Codex feature controls changed; adapter requires review')
            if '--ask-for-approval' not in info(['--help']):raise ValueError('Codex approval control unavailable')
    return {'identity':identity,'version':version,'auth_profile':profile}


def command(provider,identity,model):
    if model not in ('','inherit','default') and (not isinstance(model,str) or not MODEL_NAME.fullmatch(model)):raise ValueError('Unsupported model name')
    path=identity['path']
    if provider=='claude':
        args=[path,'--restricted','--print','--output-format','json','--tools','','--strict-mcp-config','--mcp-config','{"mcpServers":{}}','--permission-mode','plan','--no-session-persistence','--max-budget-usd','0.10']
        if model not in ('','inherit','default'):args+=['--model',model]
    elif provider=='codex':
        args=[path,'--ask-for-approval','never','exec','--sandbox','read-only','--ephemeral','--ignore-user-config','--no-subagents','--no-read-memories','--web-search','disabled','--skip-git-repo-check','--json']
        for f in CODEX_FEATURES:args+=['--disable',f]
        if model not in ('','inherit','default'):args+=['--model',model]
        args+=['-']
    else:raise ValueError('Unknown provider')
    return args


def codex_command(cli,model):
    local=cli.get('local_model')
    args=command('codex',cli['identity'],local['name'] if local else model)
    if local:args[-1:-1]=['--oss','--local-provider','ollama']
    return args


@contextlib.contextmanager
def codex_environment(local,parent):
    """A local model gets an empty profile, so no signed-in account can be used."""
    if not local:
        yield environment();return
    with tempfile.TemporaryDirectory(prefix='codex-home-',dir=parent,ignore_cleanup_errors=True) as home:
        yield environment()|{'CODEX_HOME':home}


def worker_environment(manifest,parent):
    if manifest.get('agent')=='claude':return contextlib.nullcontext(environment('claude',manifest['auth_profile']))
    return codex_environment(manifest.get('local_model'),parent)


def claude_usage(item):
    u=usage(item.get('usage'));cost=item.get('total_cost_usd')
    if type(cost) in (float,int) and math.isfinite(cost) and 0<=cost<=100:u['reported_estimated_cost_usd']=round(cost,6)
    return u


def claude_result(raw):
    item=json.loads(raw)
    if not isinstance(item,dict) or item.get('type')!='result' or item.get('subtype')!='success' or item.get('is_error') is not False:raise ValueError('Claude did not report a successful result')
    return item


def warning(item):
    # Codex reports missing metadata for a local model this way.
    return isinstance(item,dict) and item.get('type')=='error' and item.get('severity')=='warning'


def usage(value):
    if not isinstance(value,dict):return {}
    result={}
    for key in ('input_tokens','output_tokens','cached_input_tokens','cache_read_input_tokens','cache_creation_input_tokens'):
        val=value.get(key)
        if type(val) is int and 0<=val<=100_000_000:result[key]=val
    return result


def parse_output(provider,raw):
    if not isinstance(raw,bytes) or not raw or len(raw)>MAX_TRACE:raise ValueError('Missing or oversized provider output')
    if provider=='claude':
        item=claude_result(raw);result=item.get('result');u=claude_usage(item)
    elif provider=='codex':
        completed=0;started=0;result=None;u={}
        for line in raw.splitlines():
            item=json.loads(line)
            if not isinstance(item,dict):raise ValueError('Invalid Codex event')
            typ=item.get('type')
            if typ in ('error','turn.failed'):raise ValueError('Codex reported a failure')
            if typ=='turn.started':started+=1
            if typ=='turn.completed':completed+=1;u=usage(item.get('usage'))
            if typ in ('item.started','item.updated','item.completed'):
                payload=item.get('item')
                if warning(payload):continue
                if not isinstance(payload,dict) or payload.get('type') not in ('agent_message','reasoning'):raise ValueError('Unexpected Codex tool or item; result not accepted')
                if typ=='item.completed' and payload['type']=='agent_message':result=payload.get('text')
        if started!=1 or completed!=1:raise ValueError('Codex did not complete exactly one turn')
    else:raise ValueError('Unknown provider')
    if not isinstance(result,str) or not result.strip() or len(result)>MAX_RESULT or CREDENTIAL.search(result):raise ValueError('Empty, oversized or credential-shaped response')
    return {'draft':result.strip(),'usage':u}


# Stable diagnostic classes only: do not retain provider stderr, account identifiers,
# prompts, URLs or arbitrary tool output. Usage is reported, not inferred.
DIAGNOSTICS={
 'authentication':'Provider authorization was rejected or expired.',
 'quota':'Provider reported an allowance or rate limit.',
 'budget':'Provider reported its estimated budget limit.',
 'unsupported_option':'Provider rejected an adapter option or configuration.',
 'policy':'Provider reported a restricted, blocked or unauthorized action.',
 'network':'Provider reported a connection or network failure.',
 'invalid_json':'Provider did not return valid structured output.',
 'rejected_result':'Provider result was incomplete, failed or unexpected.',
 'exit_error':'Provider CLI exited unsuccessfully; exact cause not identified.',
 'transport_error':'Provider transport failed before an accepted response.',
}
class Diagnostic(ValueError):
    def __init__(self,code,reported_usage=None):
        super().__init__(DIAGNOSTICS[code]);self.code=code;self.reported_usage=reported_usage or {}

def diagnose(provider,raw,stderr,returncode,parse_error=None):
    text=(raw[:MAX_TRACE]+b'\n'+stderr[:MAX_TRACE]).lower();u={}
    if provider=='claude':
        try:
            item=json.loads(raw)
            if isinstance(item,dict) and item.get('type')=='result':u=claude_usage(item)
        except (ValueError,TypeError):pass
    patterns=(('budget',(b'error_max_budget',b'budget exceeded',b'budget limit')),('quota',(b'rate limit',b'usage limit',b'usage_limit_reached',b'quota exceeded',b'quota_exceeded',b'hit your limit',b'reached your limit')),('authentication',(b'not logged in',b'authentication failed',b'failed to authenticate',b'login reached its time limit',b'authentication error',b'oauth token expired',b'unauthorized',b'invalid api key',b'please log in')),('unsupported_option',(b'unknown option',b'unknown argument',b'unsupported option',b'invalid argument',b'incompatible flag')),('policy',(b'permission denied',b'not allowed',b'policy violation',b'blocked by policy')),('network',(b'connection refused',b'network error',b'connection reset',b'etimedout',b'enotfound')))
    for code,needles in patterns:
        if any(n in text for n in needles):return Diagnostic(code,u)
    if returncode:return Diagnostic('exit_error',u)
    if isinstance(parse_error,json.JSONDecodeError):return Diagnostic('invalid_json',u)
    return Diagnostic('rejected_result',u)

def run(request):
    provider=request['provider'];identity=request['identity'];prompt=request['prompt'];timeout=request['timeout_seconds'];parent=request['parent_pid']
    if type(timeout) is not int or timeout not in (30,60,90,120) or not isinstance(prompt,str) or not prompt.strip() or len(prompt.encode())>MAX_PROMPT or CREDENTIAL.search(prompt):raise ValueError('Invalid approved request')
    if binary_identity(identity['path'])!=identity:raise ValueError('Provider executable changed since approval')
    args=command(provider,identity,request['model'])
    with tempfile.TemporaryDirectory(prefix='agentdesk-provider-') as tmp:
        root=Path(tmp);scratch=root/'workspace';scratch.mkdir(mode=0o700)
        # Files are outside the CLI working directory and cleaned on return.
        with tempfile.TemporaryFile(dir=root) as stdin,tempfile.TemporaryFile(dir=root) as stdout,tempfile.TemporaryFile(dir=root) as stderr:
            stdin.write(prompt.encode());stdin.seek(0)
            child=subprocess.Popen(args,cwd=scratch,env=environment(provider,request.get('auth_profile','default')),stdin=stdin,stdout=stdout,stderr=stderr)
            try:
                deadline=time.monotonic()+timeout
                while child.poll() is None:
                    if os.getppid()!=parent or time.monotonic()>=deadline or os.fstat(stdout.fileno()).st_size>MAX_TRACE or os.fstat(stderr.fileno()).st_size>MAX_TRACE:
                        # Worker launches this wrapper as a new process group. Kill
                        # all descendants if the parent vanishes or time/size expires.
                        os.killpg(os.getpgrp(),signal.SIGKILL)
                    time.sleep(.1)
                stdout.seek(0);raw=stdout.read(MAX_TRACE+1);stderr.seek(0);errors=stderr.read(MAX_TRACE+1)
                if child.returncode:raise diagnose(provider,raw,errors,child.returncode)
                try:return parse_output(provider,raw)
                except ValueError as exc:raise diagnose(provider,raw,errors,0,exc) from None
            finally:
                if child.poll() is None:child.kill();child.wait()


def main():
    try:
        if os.getpid()!=os.getpgrp():raise ValueError('Provider transport must have its own process group')
        request=json.loads(sys.stdin.buffer.read(50_001))
        result=run(request);print(json.dumps({'ok':True,'result':result},ensure_ascii=False))
    except Diagnostic as exc:
        print(json.dumps({'ok':False,'diagnostic':exc.code,'usage':exc.reported_usage}))
    except (ValueError,TypeError,KeyError,OSError,json.JSONDecodeError):
        # Never return raw CLI logs, which may contain auth details or private data.
        print(json.dumps({'ok':False,'diagnostic':'transport_error','usage':{}}))

if __name__=='__main__':main()
