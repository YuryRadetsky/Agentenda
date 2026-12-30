"""Opt-in provider lifecycle events; store only bounded status metadata, not prompts."""
from __future__ import annotations
import json
import re
import shlex
import sqlite3
import stat
import time
from pathlib import Path
from uuid import UUID
from .safe_io import isolated_module

MAX_ROWS=5000
MAX_HISTORY=5000
MAX_REPORT=200
FRESH_SECONDS=600
MAX_INPUT=512_000
ID=re.compile(r'[A-Za-z0-9_-]{1,128}\Z')
ROLE=re.compile(r'[A-Za-z0-9_.:-]{1,80}\Z')
EVENTS=('SessionStart','UserPromptSubmit','SubagentStart','SubagentStop','Stop','Interrupt','SessionEnd')
SCHEMA="""CREATE TABLE IF NOT EXISTS lifecycle_observations(
 project_id TEXT NOT NULL REFERENCES projects(id),provider TEXT NOT NULL,session_id TEXT NOT NULL,
 agent_id TEXT NOT NULL,role TEXT NOT NULL,model TEXT NOT NULL,
 state TEXT NOT NULL,last_event TEXT NOT NULL,updated_at REAL NOT NULL,event_count INTEGER NOT NULL DEFAULT 1,
 PRIMARY KEY(project_id,provider,session_id,agent_id));
CREATE INDEX IF NOT EXISTS lifecycle_recent ON lifecycle_observations(updated_at);
CREATE TABLE IF NOT EXISTS lifecycle_history(
 id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT NOT NULL REFERENCES projects(id),provider TEXT NOT NULL,
 session_id TEXT NOT NULL,agent_id TEXT NOT NULL,role TEXT NOT NULL,event TEXT NOT NULL,state TEXT NOT NULL,at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS lifecycle_history_recent ON lifecycle_history(at DESC,id DESC);
CREATE INDEX IF NOT EXISTS lifecycle_history_observation ON lifecycle_history(provider,project_id,session_id,agent_id,at,event);
"""


def tag(value,default='unknown'):
    return value if isinstance(value,str) and ROLE.fullmatch(value) else default


def normalize_session(value):
    if not isinstance(value,str) or not ID.fullmatch(value):return None
    if value.startswith('thr_'):
        try:return str(UUID(value[4:]))
        except ValueError:pass
    return value


def normalize_agent(value):
    if not isinstance(value,str) or not ID.fullmatch(value):return None
    return value[6:] if value.startswith('agent-') and len(value)>6 else value


def project_for(conn,cwd,excluded):
    if not isinstance(cwd,str) or not cwd.startswith('/') or len(cwd)>4096:return None
    raw=Path(cwd)
    if '..' in raw.parts:return None
    try:actual=raw.resolve(strict=True)
    except (OSError,RuntimeError):return None
    candidates=[]
    for p in conn.execute('SELECT id,path FROM projects WHERE path IS NOT NULL'):
        if p['id'] in excluded:continue
        try:root=Path(p['path']).resolve(strict=True);actual.relative_to(root)
        except (ValueError,OSError,RuntimeError):continue
        candidates.append((len(root.parts),p['id']))
    return max(candidates)[1] if candidates else None


def record(conn,provider,payload,clock=time.time):
    """Called in a write transaction. Unknown events or sources are a no-op."""
    from .workspace import load
    if provider not in ('claude','codex') or not isinstance(payload,dict):return False
    ws=load(conn)
    if not ws.get('lifecycle_capture',{}).get(provider) or not ws['monitors'].get(provider):return False
    event=payload.get('hook_event_name');sid=normalize_session(payload.get('session_id'))
    if event not in EVENTS and not(provider=='claude' and event=='Notification'):return False
    if sid is None or event=='SessionStart' and payload.get('source')=='compact':return False
    pid=project_for(conn,payload.get('cwd'),ws.get('excluded_projects',[]))
    if pid is None:return False
    agent=normalize_agent(payload.get('agent_id')) if event in ('SubagentStart','SubagentStop') else ''
    if event in ('SubagentStart','SubagentStop') and not agent:return False
    state={'SessionStart':'idle','UserPromptSubmit':'open','SubagentStart':'open','SubagentStop':'returned','Stop':'returned','Interrupt':'interrupted','SessionEnd':'ended'}.get(event)
    if event=='Notification':
        kind=payload.get('notification_type')
        if kind!='permission_prompt':return False
        state='waiting'
    role=tag(payload.get('agent_type'),'main' if not agent else 'unknown');model=tag(payload.get('model'))
    stamp=clock()
    recorded=conn.execute("""INSERT INTO lifecycle_observations VALUES (?,?,?,?,?,?,?,?,?,1)
      ON CONFLICT(project_id,provider,session_id,agent_id) DO UPDATE SET
      role=CASE WHEN excluded.role='unknown' THEN role ELSE excluded.role END,
      model=CASE WHEN excluded.model='unknown' THEN model ELSE excluded.model END,
      state=excluded.state,last_event=excluded.last_event,updated_at=excluded.updated_at,event_count=event_count+1
      WHERE excluded.updated_at>=updated_at""",(pid,provider,sid,agent,role,model,state,event,stamp))
    # Persist only the same allowlisted lifecycle metadata as the observation.
    # No prompts, commands, results, transcript paths or new permissions.
    if recorded.rowcount:
        conn.execute("INSERT INTO lifecycle_history(project_id,provider,session_id,agent_id,role,event,state,at) VALUES (?,?,?,?,?,?,?,?)",(pid,provider,sid,agent,role,event,state,stamp))
        excess=conn.execute("SELECT id FROM lifecycle_history ORDER BY id DESC LIMIT 1 OFFSET ?",(MAX_HISTORY,)).fetchone()
        if excess:conn.execute("DELETE FROM lifecycle_history WHERE id<=?",(excess[0],))
    if event in ('SessionEnd','Interrupt'):
        # A parent interrupt/close is not proof every background agent finished.
        conn.execute("UPDATE lifecycle_observations SET state='uncertain',last_event=?,updated_at=? WHERE project_id=? AND provider=? AND session_id=? AND agent_id!='' AND state='open' AND updated_at<=?",(event,stamp,pid,provider,sid,stamp))
    conn.execute('DELETE FROM lifecycle_observations WHERE rowid IN (SELECT rowid FROM lifecycle_observations ORDER BY updated_at DESC,rowid DESC LIMIT -1 OFFSET ?)',(MAX_ROWS,))
    return True


def ingest(db,provider,payload):
    """The hook never creates a database, waits on a lock, or prints input."""
    path=Path(db).expanduser().absolute()
    try:
        if path.is_symlink() or path.parent.is_symlink():return False
        st=path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:return False
        for suffix in ('-wal','-shm','-journal'):
            side=Path(str(path)+suffix)
            if side.is_symlink() or side.exists() and (not side.is_file() or side.stat().st_nlink!=1):return False
        conn=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=.15);conn.row_factory=sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys=ON');conn.execute('PRAGMA trusted_schema=OFF');conn.execute('BEGIN IMMEDIATE')
            value=record(conn,provider,payload);conn.commit();return value
        finally:conn.close()
    except (OSError,sqlite3.Error,ValueError,TypeError):return False


def report(conn,clock=time.time):
    from .workspace import load
    from .live import stamp
    ws=load(conn);enabled={p:bool(ws['monitors'].get(p) and ws.get('lifecycle_capture',{}).get(p)) for p in ('claude','codex')}
    excluded=set(ws.get('excluded_projects',[]));now=clock();rows=[]
    providers=[p for p,v in enabled.items() if v]
    query='SELECT o.*,p.name project_name FROM lifecycle_observations o JOIN projects p ON p.id=o.project_id WHERE provider IN ('+','.join('?' for _ in providers)+')'
    values=list(providers)
    if excluded:query+=' AND o.project_id NOT IN ('+','.join('?' for _ in excluded)+')';values+=sorted(excluded)
    query+=" ORDER BY CASE WHEN state IN ('open','waiting') THEN 0 ELSE 1 END,o.updated_at DESC LIMIT ?";values.append(MAX_REPORT+1)
    for r in conn.execute(query,values) if providers else ():
        item=dict(r)
        if item['updated_at']<ws.get('lifecycle_since',{}).get(item['provider'],0):continue
        age=now-item['updated_at'];state=item['state'];item['fresh']=0<=age<=FRESH_SECONDS
        if state in ('open','waiting') and not item['fresh']:item['state']='stale'
        item['updated_at']=stamp(item['updated_at']);rows.append(item)
    local=[dict(r) for r in conn.execute("SELECT j.id,j.role,j.status,j.updated_at,p.name project_name,json_extract(t.spec,'$.title') task FROM local_jobs j JOIN tasks t ON j.task_id=t.id JOIN runs r ON r.id=j.run_id JOIN projects p ON p.id=r.project_id WHERE j.status IN ('running','queued') ORDER BY j.updated_at DESC LIMIT 50")]
    external=[dict(r) for r in conn.execute("SELECT j.id,j.provider,j.role,j.status,j.updated_at,p.id project_id,p.name project_name,json_extract(t.spec,'$.title') task FROM provider_jobs j JOIN tasks t ON j.task_id=t.id JOIN runs r ON r.id=j.run_id JOIN projects p ON p.id=r.project_id WHERE j.status IN ('running','queued') ORDER BY j.updated_at DESC LIMIT 50") if r['project_id'] not in excluded]
    return {'provider_jobs':external,'enabled':enabled,'observations':rows[:MAX_REPORT],'limited':len(rows)>MAX_REPORT,'local_jobs':local,'checked_at':stamp(now)}


def config_preview(db,provider):
    if provider not in ('claude','codex'):raise ValueError('Unknown provider')
    command=shlex.join([*isolated_module('agentdesk.observe_hook'),'--db',str(Path(db).absolute()),'--provider',provider])
    hooks={event:[{'hooks':[{'type':'command','command':command,'timeout':2}]}] for event in EVENTS}
    if provider=='claude':hooks['Notification']=[{'matcher':'permission_prompt','hooks':[{'type':'command','command':command,'timeout':2}]}]
    return {'provider':provider,'config':{'hooks':hooks},'destination':'~/.claude/settings.json' if provider=='claude' else '~/.codex/hooks.json','installed':False,'note':'Merge these hooks into existing configuration; do not overwrite existing hooks. Review/trust through the provider. No configuration modified.'}
