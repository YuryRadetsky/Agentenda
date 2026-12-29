"""Bounded owner-local file reads. Reject aliases, special files and hardlinks."""
from __future__ import annotations
import json
import os
import stat
from pathlib import Path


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
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError("Duplicate record key")
            out[k]=v
        return out
    def reject(value):raise ValueError("Non-finite record number")
    try:value=json.loads(data,object_pairs_hook=pairs,parse_constant=reject)
    except (ValueError,TypeError,UnicodeError,RecursionError):raise ValueError('Invalid local JSON record') from None
    if not isinstance(value,dict):raise ValueError('Invalid local JSON record')
    return value
