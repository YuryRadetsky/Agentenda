#!/usr/bin/env python3
"""Build an offline release ZIP from a clean Git tree, never the live checkout."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def build(tree='HEAD',out=None):
    out=Path(out or ROOT/'dist').absolute();out.mkdir(parents=True,exist_ok=True)
    revision=subprocess.check_output(['git','rev-parse','--verify',tree+'^{tree}'],cwd=ROOT,text=True).strip()
    with tempfile.TemporaryDirectory(prefix='agentdesk-release-') as name:
        scratch=Path(name);source=scratch/'source';source.mkdir();archive=scratch/'source.zip'
        with archive.open('wb') as f:subprocess.run(['git','archive','--format=zip',revision,'agentdesk','agentenda','pyproject.toml','release','LICENSE','NOTICE'],cwd=ROOT,stdout=f,check=True)
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                p=PurePosixPath(i.filename)
                if p.is_absolute() or '..' in p.parts:raise ValueError('Invalid archive path')
            z.extractall(source)
        version=tomllib.loads((source/'pyproject.toml').read_text())['project']['version']
        wheel_dir=scratch/'wheel';wheel_dir.mkdir()
        subprocess.run([sys.executable,'-m','pip','wheel','--no-build-isolation','--no-index','--no-deps','--no-cache-dir','--wheel-dir',str(wheel_dir),str(source)],check=True)
        wheel=wheel_dir/f'agentenda-{version}-py3-none-any.whl'
        if not wheel.is_file():raise ValueError('Expected universal wheel was not produced')
        with zipfile.ZipFile(wheel) as z:
            files=set(z.namelist());required={f'agentdesk/static/{f}' for f in ('index.html','app.js','app.css','navigation.css','managed.css','worktrees.html','worktrees.js','worktrees.css','i18n-en.js','i18n.js')}
            required.update(('agentenda/__init__.py','agentenda/__main__.py'))
            if not required<=files or any(x.startswith(('data/','.git/','.venv/')) for x in files):raise ValueError('Wheel assets missing or unexpected private content')
            metadata=next(f for f in files if f.endswith('.dist-info/METADATA'))
            if 'License-Expression: Apache-2.0' not in z.read(metadata).decode().splitlines():raise ValueError('Wheel license metadata missing')
            for name in ('LICENSE','NOTICE'):
                license_path=metadata.rsplit('/',1)[0]+'/licenses/'+name
                if license_path not in files or z.read(license_path)!=(source/name).read_bytes():raise ValueError(f'Wheel {name} missing or mismatched')
            if z.testzip() is not None:raise ValueError('Damaged wheel')
        digest=hashlib.sha256(wheel.read_bytes()).hexdigest();manifest={'version':version,'wheel':wheel.name,'sha256':digest,'source_tree':revision}
        dest=out/f'Agentenda-{version}-macOS.zip'
        if dest.exists():raise FileExistsError(f'Release exists: {dest.name}')
        folder=f'Agentenda-{version}'
        with zipfile.ZipFile(dest,'x',compression=zipfile.ZIP_DEFLATED) as z:
            z.write(wheel,f'{folder}/{wheel.name}')
            z.writestr(f'{folder}/release.json',json.dumps(manifest,indent=2)+'\n')
            for name in ('LICENSE','NOTICE'):z.write(source/name,f'{folder}/{name}')
            for f in ('Install Agentenda.command','install_agentdesk.py','QUICK_START.md'):
                path=source/'release'/f
                if f.endswith('.command'):path.chmod(0o755)
                z.write(path,f'{folder}/{f}')
        with zipfile.ZipFile(dest) as z:
            if z.testzip() is not None:raise ValueError('Damaged release ZIP')
        print(f'Release: {dest}\nSHA-256: {hashlib.sha256(dest.read_bytes()).hexdigest()}')
        return dest

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--tree',default='HEAD');parser.add_argument('--output',type=Path);args=parser.parse_args();build(args.tree,args.output)
