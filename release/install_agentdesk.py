#!/usr/bin/env python3
"""Install the bundled wheel without downloads, sudo or changing user settings."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

VERSION = re.compile(r'\d+\.\d+\.\d+(?:a\d+|b\d+|rc\d+)?\Z')


def sha256(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def bundle(path):
    if path.is_symlink() or not path.is_dir():raise ValueError('Extract the release into an ordinary folder first.')
    manifest=path/'release.json'
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size>8192:raise ValueError('Invalid release manifest.')
    meta=json.loads(manifest.read_text(encoding='utf-8'));version=meta['version']
    if not isinstance(version,str) or not VERSION.fullmatch(version):raise ValueError('Invalid release version.')
    name=f'agentenda-{version}-py3-none-any.whl'
    if meta['wheel']!=name or not re.fullmatch(r'[0-9a-f]{64}',meta['sha256']):raise ValueError('Invalid release manifest.')
    wheel=path/name
    if wheel.is_symlink() or not wheel.is_file() or sha256(wheel)!=meta['sha256']:raise ValueError('Release file is missing or its checksum differs. Extract a fresh trusted copy.')
    return version,wheel,meta['sha256']


def private_directory(path, *, existing_parent=False):
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & (0o022 if existing_parent else 0o077):
        raise ValueError(f'Installation directory must be owned by you and not writable by others: {path.name}')
    return path


def safe_file(path):
    if path.exists() or path.is_symlink():
        i=path.lstat()
        if not stat.S_ISREG(i.st_mode) or i.st_uid!=os.getuid() or i.st_nlink!=1:raise ValueError(f'Unsafe installation file: {path.name}')


def atomic_text(path,text,mode=0o600):
    safe_file(path)
    fd,tmp=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(text);f.flush();os.fsync(f.fileno())
        os.chmod(tmp,mode);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


LAUNCHER='''#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
root="$PWD"
if [[ ! -f "$root/current" || -L "$root/current" ]]; then echo "Agentenda is not installed. Run Install Agentenda.command again."; exit 1; fi
IFS= read -r version < "$root/current"
if [[ ! "$version" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+(a[0-9]+|b[0-9]+|rc[0-9]+)?$ ]]; then echo "Invalid installed version."; exit 1; fi
runtime="$root/runtime/$version/bin/python"
if [[ ! -x "$runtime" ]]; then echo "Agentenda runtime unavailable. Run the installer again."; exit 1; fi
exec "$runtime" -I -m agentdesk --db "$root/agentdesk.sqlite3" serve --port "${AGENTENDA_PORT:-${AGENTDESK_PORT:-8765}}" --open
'''


def verify_runtime(python,version):
    env={**os.environ,'PYTHONNOUSERSITE':'1','PYTHONUTF8':'1'}
    result=subprocess.run([str(python),'-I','-m','agentenda','--version'],cwd=python.parent,env=env,capture_output=True,text=True,timeout=15,check=True)
    if result.stdout.strip()!=f'Agentenda {version}':raise ValueError('Installed runtime version does not match the release.')
    code="""
from pathlib import Path
import sqlite3
import agentenda, agentdesk
import agentdesk.adaptive, agentdesk.benchmark, agentdesk.model_routing, agentdesk.managed_live
assert agentenda.__version__==agentdesk.__version__
static=Path(agentdesk.__file__).parent/'static'
assert all((static/name).is_file() for name in (
    'index.html','app.js','app.css','navigation.css','managed.css',
    'worktrees.html','worktrees.js','worktrees.css','i18n-en.js','i18n.js'))
assert '/app.js' in (static/'index.html').read_text(encoding='utf-8')
graph=(static/'app.js').read_text(encoding='utf-8')
assert '#graph' in graph and 'adaptiveChart' in graph
assert sqlite3.connect(':memory:').execute("select json_extract('{}','$.x')").fetchone()==(None,)
"""
    subprocess.run([str(python),'-I','-c',code],cwd=python.parent,env=env,check=True,timeout=15)


def default_root():
    parent=Path.home()/'Library'/'Application Support'
    legacy=parent/'AgentDesk'
    if legacy.is_symlink() or any((legacy/name).exists() or (legacy/name).is_symlink()
                                 for name in ('agentdesk.sqlite3','current','runtime','isolated-worktrees')):
        return legacy
    return parent/'Agentenda'


def install(bundle_dir,root=None):
    if sys.version_info<(3,11):raise ValueError('Python 3.11 or newer is required.')
    version,wheel,digest=bundle(bundle_dir)
    root=Path(root) if root is not None else default_root()
    if not root.is_absolute():raise ValueError('Installation path must be absolute.')
    root=private_directory(root,existing_parent=True);runtime=private_directory(root/'runtime')
    lock=root/'.install.lock';safe_file(lock)
    fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'r+') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('Another Agentenda installation is already running.') from None
        target=runtime/version;marker=target/'.release-sha256';python=target/'bin'/'python'
        if target.exists() or target.is_symlink():
            info=target.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:raise ValueError('Unsafe existing runtime directory.')
            safe_file(marker)
            if not marker.is_file() or marker.read_text().strip()!=digest:raise ValueError('This version already has a different or incomplete installation. Preserve it and install a new version.')
            verify_runtime(python,version)
        else:
            target.mkdir(mode=0o700)
            try:
                # Build in its final location: venv shebangs use absolute paths.
                venv.EnvBuilder(with_pip=True,symlinks=True).create(target)
                env={k:v for k,v in os.environ.items() if not k.startswith(('PIP_','PYTHON'))}
                env.update(PIP_CONFIG_FILE=os.devnull,PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',PYTHONNOUSERSITE='1')
                subprocess.run([str(python),'-I','-m','pip','install','--no-index','--no-deps','--no-cache-dir',str(wheel)],cwd=target,env=env,check=True,timeout=120)
                verify_runtime(python,version)
                atomic_text(marker,digest+'\n')
            except BaseException:
                # Delete only the newly created incomplete runtime, never the
                # previous installation or database.
                shutil.rmtree(target,ignore_errors=True);raise
        launcher=root/'Start Agentenda.command';atomic_text(launcher,LAUNCHER,0o700)
        atomic_text(root/'Start AgentDesk.command',LAUNCHER,0o700)
        atomic_text(root/'current',version+'\n')
    return launcher


def main():
    os.umask(0o077)
    try:
        launcher=install(Path(__file__).absolute().parent)
        print(f'\nAgentenda installed.\nOpen: {launcher}\nNo model requests or provider setup were made.')
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError) as exc:
        print(f'Agentenda installation stopped: {exc}',file=sys.stderr);return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
