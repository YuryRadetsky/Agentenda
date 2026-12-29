"""Read-only Claude session monitor: metadata, never transcript content.

Provider schema is observed locally, not a stable public API. Missing metadata
is reported as unknown, never as proof of running or completion.
"""
from __future__ import annotations
import json
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

MAX_SESSION_FILES=256
MAX_AGENT_FILES=128
MAX_META_BYTES=32_768
CLAUDE_FRESH_SECONDS=900
AGENT_ID=re.compile(r"[a-f0-9]{8,64}\Z")
AGENT_META=re.compile(r"agent-([a-f0-9]{8,64})\.meta\.json\Z")
ROLE=re.compile(r"[A-Za-z0-9_.:-]{1,80}\Z")
PID_FILE=re.compile(r"([1-9][0-9]{0,9})\.json\Z")
PROVIDER_STATUS={"idle","running","busy","working","waiting","waiting_for_input","waiting_for_permission","starting","completed","failed"}

def stamp(value):
    try:return datetime.fromtimestamp(value,timezone.utc).isoformat(timespec="seconds")
    except (ValueError,TypeError,OverflowError,OSError):return None

def provider_time(value):
    if type(value) not in (int,float) or not 1e12<=value<4e12:return None
    return stamp(value/1000)

def plain_tag(value):
    return value if isinstance(value,str) and ROLE.fullmatch(value) else "unknown"

def safe_directory(root,*parts):
    p=root
    for part in parts:
        if not part or part in (".","..") or "/" in part or "\\" in part:raise ValueError("Invalid metadata path")
        p=p/part
        if p.is_symlink() or not p.is_dir():raise ValueError("Metadata directory unavailable")
    return p

def read_meta(path):
    if path.is_symlink():return None
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>MAX_META_BYTES:return None
            raw=os.read(fd,MAX_META_BYTES+1)
            if len(raw)>MAX_META_BYTES:return None
            value=json.loads(raw)
            return (value,st.st_mtime) if isinstance(value,dict) else None
        finally:os.close(fd)
    except (OSError,ValueError,UnicodeError,RecursionError):return None

def present(pid):
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return None
    except OSError:return None

def process_facts(pids):
    """One bounded metadata-only OS probe; no command arguments or environment."""
    if not pids or sys.platform not in ("darwin","linux"):return {}
    try:
        command=["/bin/ps","-ww","-p",",".join(map(str,sorted(set(pids)))),"-o","pid=,lstart=,comm="]
        completed=subprocess.run(command,capture_output=True,text=True,timeout=2,
                                 env={"LC_ALL":"C","TZ":"UTC","PATH":"/usr/bin:/bin"})
    except (OSError,subprocess.TimeoutExpired):return {}
    facts={}
    for line in completed.stdout.splitlines():
        match=re.fullmatch(r"\s*(\d+)\s+(\w{3} \w{3} [ 0-9]\d \d\d:\d\d:\d\d \d{4})\s+(.+)",line)
        if match:
            pid,start,exe=match.groups()
            facts[int(pid)]={"start":" ".join(start.split()),"executable":Path(exe).name.casefold()}
    return facts

def identity(meta,fact,alive):
    if alive is False:return "absent"
    if alive is not True or not fact:return "unverified"
    recorded=meta.get("procStart")
    if meta.get("pidDomain")!=sys.platform or not isinstance(recorded,str):return "unverified"
    if " ".join(recorded.split())!=fact.get("start"):return "mismatch"
    # Node/wrapper processes without a recognizable executable remain unknown.
    if fact.get("executable") not in ("claude","claude-code"):return "unverified"
    return "matched"

def normalize_tree(rows):
    """Keep only same-session links; detach missing parents and cycles."""
    ids={a["id"] for a in rows}
    parents={a["id"]:a.get("parent_id") for a in rows if a.get("parent_id")}
    for a in rows:
        parent=parents.get(a["id"])
        if parent is None:
            a["parent_id"]=None
            a["relationship"]="unlinked" if a.get("depth") not in (None,0,1) else "root"
            continue
        seen={a["id"]}; cursor=parent; valid=True
        while cursor is not None:
            if cursor in seen or cursor not in ids:valid=False;break
            seen.add(cursor);cursor=parents.get(cursor)
        a["parent_id"]=parent if valid else None
        a["relationship"]="linked" if valid else "unlinked"
    return rows

def claude_observation(status,verified,status_updated_at,now):
    """Only explicit status evidence can support a current working/attention claim.

    A matched PID establishes process identity, not agent activity. The session
    metadata file (and generic updatedAt) can change for unrelated reasons.
    """
    if verified!="matched":return "unverified"
    active={"running","busy","working","starting"}
    attention={"waiting_for_input","waiting_for_permission","failed","waiting"}
    if status in active|attention:
        try: age=now-datetime.fromisoformat(status_updated_at).timestamp()
        except (ValueError,TypeError):return "stale"
        if not 0<=age<=CLAUDE_FRESH_SECONDS:return "stale"
        return "working" if status in active else "attention"
    if status in {"idle","completed"}:return "idle"
    return "unverified"

def match_project(cwd,projects):
    if not isinstance(cwd,str) or not cwd.startswith("/") or len(cwd)>4096:return None
    p=Path(cwd)
    if ".." in p.parts:return None
    # Match the configured project itself or a Claude worktree, not arbitrary
    # sibling/descendant names. Refuse aliases and missing directories.
    try:
        actual=p.resolve(strict=True)
    except (OSError,RuntimeError):return None
    for project,root in projects:
        if actual==root:return project,actual,"main"
        try:rel=actual.relative_to(root)
        except ValueError:continue
        if len(rel.parts)==3 and rel.parts[:2]==(".claude","worktrees"):
            return project,actual,rel.parts[2]
    return None

def project_slug(path):
    return re.sub(r"[^a-zA-Z0-9_-]","-",str(path))

def session_agents(home,cwd,sid):
    try:d=safe_directory(home,"projects",project_slug(cwd),sid,"subagents")
    except ValueError:return [],False,"No subagent metadata directory"
    rows=[];limited=False;scanned=0
    try:
        for path in d.iterdir():
            if not AGENT_META.fullmatch(path.name):continue
            scanned+=1
            if scanned>MAX_AGENT_FILES:limited=True;break
            parsed=read_meta(path)
            if not parsed:continue
            m,mtime=parsed
            finished=m.get("finished")
            state="stopped" if m.get("stoppedByUser") is True else "finished" if finished is True else "not_finished" if finished is False else "unknown"
            parent=m.get("parentAgentId")
            if not isinstance(parent,str) or not AGENT_ID.fullmatch(parent):parent=None
            name=m.get("agentName")
            task=m.get("taskTitle")
            rows.append({"name":name if isinstance(name,str) and name.isprintable() and len(name)<=64 else None,
                         "task":task if isinstance(task,str) and task.isprintable() and len(task)<=180 else None,
                         "id":AGENT_META.fullmatch(path.name)[1],"role":plain_tag(m.get("agentType")),
                         "model":plain_tag(m.get("model")),"status":state,"parent_id":parent,
                         "depth":m.get("spawnDepth") if type(m.get("spawnDepth")) is int and 0<=m["spawnDepth"]<=32 else None,
                         "updated_at":stamp(mtime)})
    except OSError:limited=True
    rows.sort(key=lambda x:x["updated_at"] or "",reverse=True)
    return normalize_tree(rows),limited,None

def snapshot(project_rows,home=None,pid_check=present,*,codex_home=None,include_codex=False,include_claude=True,process_probe=process_facts,clock=time.time):
    home=Path(home or Path.home()/".claude")
    observed_now=clock()
    groups=[];roots=[]
    for p in project_rows:
        if not p.get("path"):continue
        group={"project_id":p["id"],"name":p["name"],"sessions":[]}
        groups.append(group)
        try:
            root=Path(p["path"]).resolve(strict=True)
            if root.is_dir():roots.append((group,root))
        except (OSError,RuntimeError):continue
    roots.sort(key=lambda x:len(x[1].parts),reverse=True)
    report={"provider":"Claude Code","checked_at":stamp(observed_now),"projects":groups,
            "limited":False,"note":"Read-only session metadata; no messages, prompts, keys, transcripts or token counts.",
            "claude_available":False,"claude_enabled":include_claude,"codex_enabled":include_codex,"codex_supported":False,"codex_observer":{"available":False}}
    try:
        if not include_claude:raise ValueError("Claude monitor disabled")
        if home.is_symlink():raise ValueError("Aliased Claude home")
        sessions=safe_directory(home,"sessions");report["claude_available"]=True
    except ValueError:
        report["note"]="Claude session metadata not available on this computer.";sessions=None
    checked=0; pending=[]
    try:
        for path in sessions.iterdir() if sessions is not None else ():
            file=PID_FILE.fullmatch(path.name)
            if not file:continue
            checked+=1
            if checked>MAX_SESSION_FILES:report["limited"]=True;break
            parsed=read_meta(path)
            if not parsed:continue
            m,mtime=parsed
            match=match_project(m.get("cwd"),roots)
            if not match:continue
            project,cwd,worktree=match
            pid=m.get("pid")
            if type(pid) is not int or pid!=int(file[1]) or not 1<pid<2**31:continue
            try:
                raw=m["sessionId"];sid=str(UUID(raw))
                if raw!=sid:continue
            except (KeyError,ValueError,TypeError,AttributeError):continue
            pending.append((project,cwd,worktree,pid,sid,m,mtime))
    except OSError:report["limited"]=True
    facts=process_probe([row[3] for row in pending])
    for project,cwd,worktree,pid,sid,m,mtime in pending:
        alive=pid_check(pid)
        verified=identity(m,facts.get(pid),alive)
        status=m.get("status")
        if not isinstance(status,str) or status not in PROVIDER_STATUS:status="unknown"
        agents,limited,note=session_agents(home,cwd,sid)
        name=m.get("name")
        title=name.strip() if isinstance(name,str) and 0<len(name)<=180 and all(c.isprintable() for c in name) else "Claude session"
        updated=provider_time(m.get("updatedAt")) or stamp(mtime)
        status_updated=provider_time(m.get("statusUpdatedAt"))
        project["sessions"].append({"session_id":sid,"provider":"Claude Code","status_source":"provider_session","pid":pid,"pid_present":alive,"process_identity":verified,"provider_status":status,
            "observation":claude_observation(status,verified,status_updated,observed_now),
            "title":title,"worktree":worktree,"started_at":provider_time(m.get("startedAt")),
            "status_updated_at":status_updated,
            "updated_at":updated,
            "agents":agents,"agents_limited":limited,"agent_note":note})
    if include_codex:
        from .codex_monitor import read_snapshot
        report["codex_observer"]=read_snapshot(roots,codex_home,clock=lambda:observed_now)
        report["codex_supported"]=report["codex_observer"]["available"]
        report["limited"]|=report["codex_observer"]["limited"]
    for p in groups:p["sessions"].sort(key=lambda s:s["updated_at"] or "",reverse=True)
    groups.sort(key=lambda p:(not bool(p["sessions"]),p["name"].casefold()))
    return report
