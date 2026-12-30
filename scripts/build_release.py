#!/usr/bin/env python3
"""Build a macOS installer from HEAD or an allowlisted snapshot of working files."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LIST = 'release/sources.txt'
REQUIRED = {
    'agentdesk/adaptive.py', 'agentdesk/benchmark.py', 'agentdesk/model_routing.py',
    'agentenda/__init__.py', 'agentenda/__main__.py', 'scripts/build_release.py',
    'agentdesk/static/adaptive.html','agentdesk/static/adaptive.js','agentdesk/static/adaptive.css','tests/test_adaptive_web.py',
    'tests/test_adaptive.py', 'tests/test_benchmark.py', 'tests/test_build_release.py',
    'docs/ADAPTIVE.ru.md', 'docs/DEVELOPMENT_GUIDE.md', LIST,
}
EPOCH = '946684800'  # 2000-01-01. Use the same timestamps in both archives and the wheel.


def snapshot(root, destination):
    """Copy only reviewed inputs. Neither Git nor a writable index is needed."""
    if (root/'release').is_symlink() or (root/LIST).is_symlink():
        raise ValueError('Unsafe source list')
    if not (root/LIST).is_file():
        raise ValueError('Missing release/sources.txt. Use --workspace for an uncommitted preview.')
    paths = (root/LIST).read_text(encoding='utf-8').splitlines()
    if not REQUIRED.issubset(paths) or len(set(paths)) != len(paths):
        raise ValueError('Incomplete or duplicate release inputs')
    for item in paths:
        path = PurePosixPath(item)
        if (not path.parts or path.is_absolute() or '..' in path.parts or str(path) != item
                or any(part.startswith('.') for part in path.parts)
                or path.suffix not in {'.py','.txt','.md','.html','.js','.css','.cjs','.command','.toml','.png'}
                and item not in ('LICENSE','NOTICE','docs/pilot.csv')):
            raise ValueError(f'Invalid source path: {item}')
        file = root/path
        if any((root/parent).is_symlink() for parent in path.parents):
            raise ValueError(f'Symlinked source directory: {item}')
        meta = file.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1:
            raise ValueError(f'Unsafe source input: {item}')
        data = file.read_bytes()
        if data.startswith(b'SQLite format 3\0') or (item=='docs/pilot.csv' and data.strip()!=b'participant,pair,baseline_min,agentenda_min,accepted,friction'):
            raise ValueError(f'Unexpected runtime data: {item}')
        target = destination/path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return sorted(paths)


def write_entry(z, name, data):
    entry = zipfile.ZipInfo(name, (2000,1,1,0,0,0))
    entry.external_attr = (0o100755 if name.endswith('.command') else 0o100644) << 16
    z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)


def smoke_install(archive, folder, scratch):
    """Test the delivered bytes under an empty HOME, outside the source checkout."""
    home = scratch/'clean home'
    home.mkdir(mode=0o700)
    env = {'HOME':str(home), 'PATH':os.environ.get('PATH',os.defpath), 'LANG':'en_US.UTF-8'}
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:
            raise ValueError('Damaged release ZIP')
        z.extractall(home)
    subprocess.run([sys.executable,'-I','install_agentdesk.py'],cwd=home/folder,env=env,check=True,timeout=180)
    root = home/'Library/Application Support/Agentenda'
    if not (root/'Start Agentenda.command').is_file() or (root/'Start AgentDesk.command').exists():
        raise ValueError('Clean installation must create only the Agentenda launcher')
    version = (root/'current').read_text().strip()
    runtime = root/'runtime'/version/'bin/python'
    command = [str(runtime),'-I','-m','agentenda','--db',str(home/'demo.sqlite3')]
    demo = json.loads(subprocess.check_output([*command,'demo'],cwd=home,env=env,timeout=30))
    state = json.loads(subprocess.check_output([*command,'state'],cwd=home,env=env,timeout=30))
    if not any(row['id']==demo['run_id'] for row in state['runs']):
        raise ValueError('Demo was not persisted')
    # Import the newly delivered modules and exercise the persistent graph
    # through the installed interpreter, rather than importing the checkout.
    subprocess.run([str(runtime), '-I', '-c',
        "import sys; from pathlib import Path; from importlib.resources import files; "
        "from agentdesk import adaptive, benchmark, model_routing, history; "
        "from agentdesk.store import Store; "
        "graph=history.run_graph(Store(Path(sys.argv[1])),sys.argv[2]); "
        "assert graph['run_id']==sys.argv[2]; "
        "assert all(files('agentdesk').joinpath('static', name).is_file() "
        "for name in ('app.js','app.css','index.html'))",str(home/'demo.sqlite3'),demo['run_id']],
        cwd=home,env=env,check=True,timeout=30)
    # Exercise the installed HTTP entry point without starting any provider
    # worker. The request uses the same local origin and CSRF checks as the UI.
    subprocess.run([str(runtime), '-I', '-c', """
import json,sys,threading,urllib.request
from pathlib import Path
from agentdesk.server import AppServer
from agentdesk.store import Store
app=AppServer(Store(Path(sys.argv[1])),0)
t=threading.Thread(target=app.serve_forever,daemon=True);t.start()
base='http://127.0.0.1:'+str(app.server_port)
try:
    for path in ('/adaptive','/adaptive.js','/adaptive.css'):
        with urllib.request.urlopen(base+path,timeout=5) as response:
            assert response.status==200 and response.read()
    headers={'Origin':base,'X-AgentDesk-Token':app.token,'Content-Type':'application/json'}
    def post(path,data):
        req=urllib.request.Request(base+path,json.dumps(data).encode(),headers=headers)
        with urllib.request.urlopen(req,timeout=5) as response:return json.load(response)
    assert post('/api/history/graph',{'run_id':sys.argv[2]})['run_id']==sys.argv[2]
    assert post('/api/adaptive/list',{})['routes']==[]
finally:
    app.shutdown();app.server_close();t.join(timeout=3)
""",str(home/'demo.sqlite3'),demo['run_id']],cwd=home,env=env,check=True,timeout=30)
    print('Clean installation, adaptive imports, local web entry and persistent offline graph verified.')


def build(tree='HEAD', out=None, *, workspace=False):
    out = Path(out or ROOT/'dist').absolute()
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='agentenda-build-') as name:
        scratch = Path(name)
        source = scratch/'source'
        root = ROOT
        if not workspace:
            root = scratch/'committed'
            revision = subprocess.check_output(['git','rev-parse','--verify',tree+'^{tree}'],cwd=ROOT,text=True).strip()
            archive = scratch/'git.zip'
            with archive.open('wb') as f:
                subprocess.run(['git','archive','--format=zip',revision],cwd=ROOT,stdout=f,check=True)
            with zipfile.ZipFile(archive) as z:
                for i in z.infolist():
                    p = PurePosixPath(i.filename)
                    if p.is_absolute() or '..' in p.parts or stat.S_ISLNK(i.external_attr>>16):
                        raise ValueError('Unsafe Git archive entry')
                z.extractall(root)
        paths = snapshot(root,source)
        version = tomllib.loads((source/'pyproject.toml').read_text())['project']['version']
        folder = f'Agentenda-{version}'
        package = scratch/f'{folder}-macOS.zip'
        sources = scratch/f'{folder}-source.zip'
        for artifact in (package,sources):
            if (out/artifact.name).exists():
                raise FileExistsError(f'Release exists: {artifact.name}')
        with zipfile.ZipFile(sources,'x') as z:
            for path in paths:
                write_entry(z,f'{folder}/{path}',(source/path).read_bytes())
        source_hash = hashlib.sha256(sources.read_bytes()).hexdigest()
        wheel_dir = scratch/'wheel'
        wheel_dir.mkdir()
        env = dict(os.environ,SOURCE_DATE_EPOCH=EPOCH,PIP_CONFIG_FILE=os.devnull,PIP_DISABLE_PIP_VERSION_CHECK='1')
        subprocess.run([sys.executable,'-m','pip','wheel','--no-build-isolation','--no-index','--no-deps','--no-cache-dir','--wheel-dir',str(wheel_dir),str(source)],env=env,check=True)
        wheel = wheel_dir/f'agentenda-{version}-py3-none-any.whl'
        with zipfile.ZipFile(wheel) as z:
            files = set(z.namelist())
            required = {p for p in paths if p.startswith(('agentdesk/','agentenda/'))}
            installed = {f for f in files if not f.startswith(f'agentenda-{version}.dist-info/')}
            if installed!=required or any(z.read(p)!=(source/p).read_bytes() for p in required):
                raise ValueError('Wheel package files differ from reviewed sources')
            metadata = next(f for f in files if f.endswith('.dist-info/METADATA'))
            if 'License-Expression: Apache-2.0' not in z.read(metadata).decode().splitlines():
                raise ValueError('Wheel license metadata missing')
            for item in ('LICENSE','NOTICE'):
                license_path = metadata.rsplit('/',1)[0]+'/licenses/'+item
                if license_path not in files or z.read(license_path)!=(source/item).read_bytes():
                    raise ValueError(f'Wheel {item} missing or mismatched')
            if z.testzip() is not None:
                raise ValueError('Damaged wheel')
        manifest = {'version':version,'wheel':wheel.name,'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest(),
                    'source_tree':None if workspace else revision,'source_zip_sha256':source_hash}
        with zipfile.ZipFile(package,'x') as z:
            write_entry(z,f'{folder}/{wheel.name}',wheel.read_bytes())
            write_entry(z,f'{folder}/release.json',(json.dumps(manifest,indent=2)+'\n').encode())
            for path in ('LICENSE','NOTICE','release/Install Agentenda.command','release/install_agentdesk.py','release/QUICK_START.md'):
                write_entry(z,f'{folder}/{Path(path).name}',(source/path).read_bytes())
        smoke_install(package,folder,scratch)
        for artifact in (sources,package):
            dest = out/artifact.name
            with artifact.open('rb') as src, dest.open('xb') as target:
                shutil.copyfileobj(src,target)
            print(f'Release: {dest}\nSHA-256: {hashlib.sha256(dest.read_bytes()).hexdigest()}')
        return out/package.name


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--tree',default='HEAD')
    mode.add_argument('--workspace',action='store_true',help='Use only files listed in release/sources.txt')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    build(args.tree,args.output,workspace=args.workspace)
