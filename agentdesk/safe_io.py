"""Bounded owner-local file reads. Reject aliases, special files and hardlinks."""
from __future__ import annotations
import json
import math
import os
import stat
import sys
from pathlib import Path

# -I hides a source checkout from the interpreter. Import only our own package
# from its known location, then drop that path so it cannot shadow the stdlib.
_LAUNCH=("import runpy,sys;root,module=sys.argv[1:3];del sys.argv[1:3];sys.path.insert(0,root);"
         "import agentdesk;sys.path.pop(0);runpy.run_module(module,run_name='__main__',alter_sys=True)")


def isolated_module(module):
    """Command prefix running an agentdesk module in isolated mode, installed or not."""
    return [sys.executable,'-I','-c',_LAUNCH,str(Path(__file__).resolve().parent.parent),module]


def strict_json(text):
    """Parse JSON, rejecting duplicate keys and non-finite numbers."""
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError("Duplicate record key")
            out[k]=v
        return out
    def reject(value):raise ValueError("Non-finite record number")
    def finite(value):
        number=float(value)
        if not math.isfinite(number):reject(value)
        return number
    return json.loads(text,object_pairs_hook=pairs,parse_constant=reject,parse_float=finite)


def _regular(info,limit):
    return stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1 and 0<=info.st_size<=limit


def read_regular(path,limit,*,optional=False):
    path=Path(path)
    try:before=path.lstat()
    except FileNotFoundError:
        if optional:return None
        raise ValueError('Required file is missing') from None
    except OSError:raise ValueError('Local file metadata unavailable') from None
    if not _regular(before,limit):raise ValueError('Unsafe or oversized local file')
    try:fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except OSError:raise ValueError('Local file could not be opened safely') from None
    with os.fdopen(fd,'rb') as f:
        after=os.fstat(f.fileno())
        if not _regular(after,limit) or (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino):raise ValueError('Local file identity changed')
        data=f.read(limit+1)
    if len(data)>limit:raise ValueError('Local file exceeds the read limit')
    return data


def read_object(path,limit=64_000,*,optional=False):
    data=read_regular(path,limit,optional=optional)
    if data is None:return None
    try:value=strict_json(data)
    except (ValueError,TypeError,UnicodeError,RecursionError):raise ValueError('Invalid local JSON record') from None
    if not isinstance(value,dict):raise ValueError('Invalid local JSON record')
    return value
