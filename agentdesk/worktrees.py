"""Owner-approved, detached Git worktrees backed by a private shallow repository.

The original checkout is read only. No shared Git metadata, hardlinks, remotes,
submodules, uncommitted changes or ignored local files are copied. The CLI is a
first vertical slice; task dispatch and adopting changes are separate steps.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile, uuid
from pathlib import Path
from .safe_io import read_object,read_regular

MAX_FILES=5000
MAX_BYTES=256*1024*1024
MAX_PATCH=64*1024
MAX_GIT_OUTPUT=2*1024*1024
HEX=re.compile(r'[0-9a-f]{40,64}\Z')
JOB=re.compile(r'[0-9a-f]{32}\Z')
GIT=shutil.which('git',path='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def git(cwd,*args,index=None,input_bytes=None,allowed_codes=(0,),work_tree=None):
    if not GIT:raise ValueError('Git is required')
    env={'HOME':str(Path.home()),'PATH':'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin',
         'LANG':'C','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
         'GIT_TERMINAL_PROMPT':'0','GIT_OPTIONAL_LOCKS':'0','GIT_ALLOW_PROTOCOL':'file',
         'GIT_LFS_SKIP_SMUDGE':'1','GIT_ATTR_NOSYSTEM':'1'}
    if index is not None:env['GIT_INDEX_FILE']=str(index)
    base=[GIT,'-c','core.hooksPath='+os.devnull,'-c','core.fsmonitor=false','-c','core.attributesFile='+os.devnull,
          '-c','protocol.file.allow=always','-c','submodule.recurse=false']
    if work_tree is not None:base.append('--work-tree='+str(work_tree))
    if args and args[0] in ('status','add','apply','diff','worktree','commit','fetch','ls-files','checkout-index','update-index'):
        # Git filters and included configuration can run local executables
        # during status, staging and checkout. Reject these before touching
        # the source/index, outside the provider sandbox.
        _safe_config(cwd,base,env)
    try:
        p=subprocess.run([*base,*args],
             cwd=cwd,env=env,capture_output=True,input=input_bytes,timeout=60)
    except (OSError,subprocess.TimeoutExpired):raise ValueError('Local Git operation failed or timed out') from None
    if p.returncode not in allowed_codes or len(p.stdout)>MAX_GIT_OUTPUT:raise ValueError('Local Git operation failed or exceeded its output limit')
    return p.stdout


def _safe_config(cwd,base,env):
    try:p=subprocess.run([*base,'config','--no-includes','--null','--name-only','--list'],cwd=cwd,env=env,capture_output=True,timeout=5)
    except (OSError,subprocess.TimeoutExpired):raise ValueError('Unable to verify repository configuration') from None
    if p.returncode or len(p.stdout)>MAX_GIT_OUTPUT:raise ValueError('Unable to verify repository configuration')
    keys=[key.decode('utf-8','replace').lower() for key in p.stdout.split(b'\0') if key]
    if any(k.startswith(('include.','includeif.','filter.')) or k=='diff.external' or k.startswith('diff.') and k.endswith(('.command','.textconv')) or k.startswith('merge.') and k.endswith('.driver') for k in keys):
        raise ValueError('Repository config includes external filters, drivers or included config; unsafe for automatic review. Use a clean project without these integrations.')


def root_path(path):
    p=Path(path).expanduser()
    if not p.is_absolute() or p.is_symlink():raise ValueError('Choose an absolute, non-symlink repository root')
    try:p=p.resolve(strict=True)
    except OSError:raise ValueError('Repository folder unavailable') from None
    if not p.is_dir() or p==Path.home().resolve() or p==Path(p.anchor):raise ValueError('Choose a project folder')
    actual=Path(os.fsdecode(git(p,'rev-parse','--show-toplevel').strip())).resolve()
    if actual!=p:raise ValueError('Choose the exact Git checkout root')
    env={'HOME':str(Path.home()),'PATH':'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_COUNT':'0'}
    _safe_config(p,[GIT],env)
    return p


def safe_name(raw):
    name=raw.decode('utf-8','strict') if isinstance(raw,bytes) else raw
    parts=name.split('/')
    if not name or len(name)>1024 or any(p in ('','.','..') or p.casefold()=='.git' for p in parts) or any(not c.isprintable() or c=='\\' for c in name):
        raise ValueError('Unsafe or unsupported file path')
    leaf=parts[-1].casefold()
    if (leaf=='.env' or leaf.startswith('.env.') and leaf not in ('.env.example','.env.sample','.env.template')
        or leaf.endswith(('.pem','.p12','.pfx','.key','.mobileprovision'))
        or leaf in ('credentials.json','client_secret.json','id_rsa','id_ed25519')):
        raise ValueError('Possible sensitive file in scope; remove it from the approved snapshot first')
    return name


def preview(source):
    p=root_path(source)
    head=git(p,'rev-parse','--verify','HEAD^{commit}').decode().strip()
    if not HEX.fullmatch(head):raise ValueError('Invalid Git commit')
    tree=git(p,'rev-parse','HEAD^{tree}').decode().strip()
    files=[]; total=0
    for item in git(p,'ls-tree','-r','-l','-z',head).split(b'\0'):
        if not item:continue
        meta,raw=item.split(b'\t',1);mode,kind,oid,size=meta.split()
        if mode not in (b'100644',b'100755') or kind!=b'blob':raise ValueError('Symlinks and submodules are not supported in isolated execution')
        name=safe_name(raw);total+=int(size);files.append(name)
        if len(files)>MAX_FILES or total>MAX_BYTES:raise ValueError('Snapshot exceeds file or size limit')
    manifest={'version':1,'repository':str(p),'commit':head,'tree':tree,'files':files,
              'file_count':len(files),'tracked_bytes':total,'scope':'committed HEAD only',
              'dirty_checkout_excluded':True,
              'network':False,'original_metadata_shared':False,'automatic_merge':False}
    return {'manifest':manifest,'fingerprint':digest(manifest)}


def default_root():
    from .workspace import storage_home
    return storage_home()/'isolated-worktrees'

def private_root(path,create=False):
    path=Path(path).expanduser()
    if not path.is_absolute():raise ValueError('Worktree storage must be an absolute path')
    if create:path.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:st=path.lstat()
    except OSError:raise ValueError('Worktree storage not found') from None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077:raise ValueError('Worktree storage must be owner-only and not a symlink')
    return path.resolve(strict=True)


def prepare(source,expected,storage=None,*,job_id=None):
    plan=preview(source);m=plan['manifest']
    if expected!=plan['fingerprint']:raise ValueError('Snapshot changed; review the new preview before preparing')
    root=Path(storage or default_root()).expanduser().resolve()
    source=Path(m['repository'])
    if root.is_relative_to(source) or source.is_relative_to(root):raise ValueError('Worktree storage must not overlap the original repository')
    root=private_root(storage or default_root(),create=True)
    jid=job_id or uuid.uuid4().hex
    if not isinstance(jid,str) or not JOB.fullmatch(jid):raise ValueError('Invalid worktree ID')
    job=root/jid;job.mkdir(mode=0o700);repo=job/'repo.git';work=job/'workspace'
    # A shallow fetch copies objects into our own repository rather than linking
    # the source .git. No origin remote is retained and no source hooks run.
    try:
        git(job,'init','--bare','--template=',str(repo))
        git(repo,'fetch','--no-tags','--depth=1','--no-recurse-submodules',str(source),m['commit'])
        fetched=git(repo,'rev-parse','FETCH_HEAD^{commit}').decode().strip()
        if fetched!=m['commit'] or git(repo,'rev-parse','FETCH_HEAD^{tree}').decode().strip()!=m['tree']:raise ValueError('Fetched snapshot differs from approval')
        git(repo,'worktree','add','--detach',str(work),m['commit'])
        if git(work,'status','--porcelain=v1','--untracked-files=all'):raise ValueError('Could not establish clean isolated baseline')
        record={'id':jid,'plan':plan,'workspace':str(work),'state':'prepared'}
        with (job/'manifest.json').open('x') as f:json.dump(record,f,ensure_ascii=False,indent=2)
        return record
    except BaseException:
        # Only the just-created private job path is removed; no source cleanup.
        shutil.rmtree(job,ignore_errors=True)
        raise


def load(storage,jid):
    if not isinstance(jid,str) or not JOB.fullmatch(jid):raise ValueError('Invalid worktree ID')
    root=private_root(storage or default_root());job=root/jid
    if job.is_symlink() or not job.is_dir():raise ValueError('Unknown isolated worktree')
    jstat=job.lstat()
    if jstat.st_uid!=os.getuid() or jstat.st_mode & 0o077:raise ValueError('Unsafe isolated worktree directory')
    path=job/'manifest.json'
    record=read_object(path,MAX_GIT_OUTPUT)
    try:
        m=record['plan']['manifest']
        if not isinstance(m,dict) or not isinstance(m.get('repository'),str) or not isinstance(m.get('commit'),str) or not HEX.fullmatch(m['commit']):raise ValueError('Invalid job manifest')
    except (KeyError,TypeError):raise ValueError('Invalid job manifest') from None
    work=job/'workspace';repo=job/'repo.git'
    if record['id']!=jid or digest(m)!=record['plan']['fingerprint'] or record['workspace']!=str(work) or work.is_symlink() or repo.is_symlink():raise ValueError('Worktree identity changed')
    common=Path(os.fsdecode(git(work,'rev-parse','--path-format=absolute','--git-common-dir').strip())).resolve()
    top=Path(os.fsdecode(git(work,'rev-parse','--show-toplevel').strip())).resolve()
    if top!=work.resolve() or common!=repo.resolve() or git(work,'rev-parse','--verify',m['commit']+'^{commit}').decode().strip()!=m['commit']:raise ValueError('Worktree no longer points to its isolated repository')
    return record,job,work


def review_snapshot(storage,jid):
    record,job,work=load(storage,jid);base=record['plan']['manifest']['commit']
    # Reject symlinks and oversized changes before materializing a review patch.
    paths=git(work,'ls-files','-z','--cached','--others','--exclude-standard').split(b'\0')
    paths=set(p for p in paths if p);total=0
    if len(paths)>MAX_FILES:raise ValueError('Review exceeds file limit')
    for raw in paths:
        name=safe_name(raw);path=work/name
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent!=work and parent.is_relative_to(work)):raise ValueError('Symlinks in result are not supported')
        if path.exists():
            st=path.stat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.getuid():raise ValueError('Unsupported result file type or hardlink')
            total+=st.st_size
            if total>MAX_BYTES:raise ValueError('Review exceeds size limit')
    # Temporary index includes new files without modifying the agent's index.
    with tempfile.TemporaryDirectory(prefix='review-',dir=job) as tmp:
        idx=Path(tmp)/'index'
        git(work,'read-tree',base,index=idx);git(work,'add','-A','--','.',index=idx)
        changed=git(work,'diff','--cached','--name-status','--no-renames','-z',base,index=idx).split(b'\0')
        changes=[{'status':changed[i].decode(),'path':safe_name(changed[i+1])} for i in range(0,len(changed)-1,2)]
        patch=git(work,'diff','--cached','--binary','--full-index','--no-ext-diff','--no-textconv','--no-renames',base,index=idx)
        stats=git(work,'diff','--cached','--numstat','-z','--no-renames',base,index=idx).split(b'\0');binary=[]
        for entry in stats:
            if entry:
                added,deleted,name=entry.split(b'\t',2)
                if added==b'-' or deleted==b'-':binary.append(safe_name(name))
        whitespace=git(work,'diff','--cached','--check','--no-ext-diff','--no-textconv',base,index=idx,allowed_codes=(0,2))
    truncated=len(patch)>MAX_PATCH
    result={'id':jid,'base':base,'changes':changes,'patch':None if truncated else patch.decode('utf-8','replace'),
            'patch_truncated':truncated,'patch_sha256':hashlib.sha256(patch).hexdigest(),'binary_files':binary,
            'checks':{'whitespace':'issues_found' if whitespace else 'passed','build_tests':'not_verified'},
            'review_required':True,'merged':False,'workspace':str(work)}
    return result,patch

def inspect(storage,jid):
    return review_snapshot(storage,jid)[0]

def materialize_candidate(storage,jid,expected,target):
    """Write exactly base plus the reviewed patch, without ignored workspace files."""
    record,job,work=load(storage,jid);result,patch=review_snapshot(storage,jid)
    if result['patch_sha256']!=expected:raise ValueError('Changes changed after review; inspect them again')
    with tempfile.TemporaryDirectory(prefix='candidate-index-',dir=job) as tmp:
        idx=Path(tmp)/'index'
        git(work,'read-tree',record['plan']['manifest']['commit'],index=idx)
        if patch:git(work,'apply','--cached','-',index=idx,input_bytes=patch)
        # The target as work tree: attributes come from the candidate itself,
        # not from an ignored .gitattributes in the agent's workspace.
        git(work,'checkout-index','--all',index=idx,work_tree=target)

def export_patch(storage,jid,expected):
    record,job,_=load(storage,jid);result,patch=review_snapshot(storage,jid)
    if result['patch_sha256']!=expected:raise ValueError('Changes changed after review; inspect them again')
    if not result['changes']:raise ValueError('No changes to export')
    path=job/('review-'+expected[:16]+'.patch')
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as f:f.write(patch)
    except FileExistsError:
        if read_regular(path,MAX_GIT_OUTPUT)!=patch:raise ValueError('Patch artifact identity changed') from None
    return {'path':str(path),'sha256':expected,'bytes':len(patch),'changes':len(result['changes']),'merged':False}

def apply_preview(storage,jid,expected):
    record,_,_=load(storage,jid);result,patch=review_snapshot(storage,jid);source=Path(record['plan']['manifest']['repository'])
    if result['patch_sha256']!=expected:raise ValueError('Changes changed after review; inspect them again')
    if not result['changes']:raise ValueError('No changes to check')
    current_commit=git(source,'rev-parse','HEAD').decode().strip()
    if current_commit!=result['base']:
        return {'ready':False,'reason':'source_commit_changed','base':result['base'],
                'current_commit':current_commit,'merged':False}
    if git(source,'status','--porcelain=v1','--untracked-files=normal'):
        return {'ready':False,'reason':'source_checkout_dirty','merged':False}
    # Git also compares file times, so an unchanged file saved again looks modified
    # until the index is refreshed. Do that on a copy: a preview changes nothing.
    index=source/git(source,'rev-parse','--git-path','index').decode().strip()
    try:
        with tempfile.TemporaryDirectory(prefix='agentdesk-index-') as tmp:
            copy=Path(tmp)/'index';shutil.copyfile(index,copy)
            git(source,'update-index','-q','--refresh',index=copy,allowed_codes=(0,1))
            git(source,'apply','--check','--index','-',input_bytes=patch,index=copy)
    except (ValueError,OSError):return {'ready':False,'reason':'patch_conflict','merged':False}
    return {'ready':True,'reason':'patch_check_passed','sha256':expected,'base':result['base'],'merged':False}



def main(argv=None):
    parser=argparse.ArgumentParser(description='Agentenda isolated workspace tools')
    parser.add_argument('--storage',type=Path,default=default_root())
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('preview');p.add_argument('repository')
    p=sub.add_parser('prepare');p.add_argument('repository');p.add_argument('--approve',required=True)
    for name in ('inspect','status','cancel','export','apply-preview'):
        p=sub.add_parser(name);p.add_argument('id')
        if name in ('export','apply-preview'):p.add_argument('--reviewed-sha256',required=True)
    for name in ('run-preview','run'):
        p=sub.add_parser(name);p.add_argument('id');p.add_argument('--task',required=True);p.add_argument('--timeout',type=int,default=300)
        if name=='run':p.add_argument('--approve',required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=='preview':result=preview(args.repository)
        elif args.command=='prepare':result=prepare(args.repository,args.approve,args.storage)
        elif args.command=='inspect':result=inspect(args.storage,args.id)
        elif args.command=='export':result=export_patch(args.storage,args.id,args.reviewed_sha256)
        elif args.command=='apply-preview':result=apply_preview(args.storage,args.id,args.reviewed_sha256)
        else:
            from .worktree_runner import preview_run,execute,status,cancel
            if args.command=='status':result=status(args.storage,args.id)
            elif args.command=='cancel':result=cancel(args.storage,args.id)
            elif args.command=='run-preview':result=preview_run(args.storage,args.id,args.task,args.timeout)
            else:result=execute(args.storage,args.id,args.task,args.approve,args.timeout)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (ValueError,OSError,UnicodeError,KeyError) as e:parser.exit(1,f'Agentenda: {e}\n')

if __name__=='__main__':main()
