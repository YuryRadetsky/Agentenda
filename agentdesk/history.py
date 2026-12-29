"""One read-only, bounded timeline. Never infer events from current state.

Workflow events are durable. Receipt timestamps describe when a record was
written; external monitor records are explicitly observations, not proof of
execution or completion. No prompts, reports, diffs, paths or usage are returned.
"""
from datetime import datetime, timezone
import re
import time
from . import managed_live, workspace
from .lifecycle import tag
from .live import stamp

LIMIT = 300
VALID_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')
WORKFLOW_ACTIONS = {'run_created','orchestration_created','start','submit','approve','reject','fail','retry','cancel','skip','rework','rework_reset','handoff_prepared','mcp_reported'}


def _date(value):
    if not isinstance(value, str):return None
    try:
        d=datetime.fromisoformat(value)
        if d.tzinfo is None:return None
        return d.astimezone(timezone.utc).isoformat(timespec='milliseconds')
    except (ValueError,TypeError,OverflowError):return None


def _stamp(value):
    try:return datetime.fromtimestamp(value,timezone.utc).isoformat(timespec="milliseconds")
    except (ValueError,TypeError,OverflowError,OSError):return None


def _id(value):return value if isinstance(value,str) and VALID_ID.fullmatch(value) else None


def _row(*,ident,source,at,project_id,project_name,action,provider='manual',role='',title='',run_id=None,task_id=None,job_id=None,job_kind=None,**details):
    at=_date(at)
    if at is None:return None
    return {'id':ident,'source':source,'at':at,'project_id':_id(project_id),'project_name':managed_live._label(project_name,'Проект не определен'),
            'action':action,'provider':provider if provider in ('manual','codex','claude','local') else 'manual',
            'role':managed_live._label(role,'') if role else '', 'title':managed_live._label(title,'') if title else '',
            'run_id':_id(run_id),'task_id':_id(task_id),'job_id':_id(job_id),'job_kind':job_kind,**details}


def _add(rows, **kwargs):
    row=_row(**kwargs)
    if row:rows.append(row)


def _workflow(conn,rows):
    events=conn.execute('''SELECT e.id,e.action,e.at,e.run_id,e.task_id,p.id project_id,p.name project_name,r.title run_title,
        json_extract(t.spec,'$.title') task_title,json_extract(e.detail,'$.provider') provider,
        json_extract(e.detail,'$.role') role,json_extract(e.detail,'$.job_id') job_id,
        j.provider job_provider,j.role job_role,l.role local_role,w.role worktree_role
        FROM events e JOIN runs r ON r.id=e.run_id JOIN projects p ON p.id=r.project_id
        LEFT JOIN tasks t ON t.id=e.task_id
        LEFT JOIN provider_jobs j ON j.id=json_extract(e.detail,'$.job_id')
        LEFT JOIN local_jobs l ON l.id=json_extract(e.detail,'$.job_id')
        LEFT JOIN worktree_bindings w ON w.id=json_extract(e.detail,'$.job_id')
        ORDER BY e.id DESC LIMIT ?''',(LIMIT+1,)).fetchall()
    for e in events[:LIMIT]:
        action=e['action'];kind=None;provider='manual'
        if action.startswith('worktree_'):kind='worktree';provider='codex'
        elif action.startswith('provider_'):kind='provider';provider=e['job_provider'] or e['provider'] or 'manual'
        elif action.startswith('local_'):kind='local';provider='local'
        elif action.startswith('execution_'):kind='simulation';provider='local'
        elif action.startswith('dispatch_'):provider='local'
        elif action.startswith('auto_provider_'):
            if e['job_id']:kind='provider';provider=e['job_provider'] or e['provider'] or 'manual'
        elif action not in WORKFLOW_ACTIONS and not action.startswith('dynamic_'):action='workflow_event'
        # Never pass free-form event notes or job content to this overview.
        _add(rows,ident='event:'+str(e['id']),source='workflow',at=e['at'],project_id=e['project_id'],project_name=e['project_name'],
             action=action,provider=provider,role=e['job_role'] or e['local_role'] or e['worktree_role'] or e['role'],
             title=e['task_title'] or e['run_title'],run_id=e['run_id'],task_id=e['task_id'],job_id=e['job_id'],job_kind=kind)
    return len(events)>LIMIT


def _hooks(conn,rows,settings):
    # Match the existing lifecycle visibility and opt-in boundaries. Turning
    # capture off hides the provider's history, and re-enabling starts a new window.
    providers=[p for p in ('claude','codex') if settings['monitors'].get(p) and settings.get('lifecycle_capture',{}).get(p)]
    excluded=set(settings.get('excluded_projects',[]));since=settings.get('lifecycle_since',{});limited=False
    for p in providers:
        vals=[p,since.get(p,0)];where='provider=? AND at>=?'
        if excluded:where+=' AND project_id NOT IN ('+','.join('?' for _ in excluded)+')';vals+=sorted(excluded)
        query='SELECT h.*,p.name project_name FROM lifecycle_history h JOIN projects p ON p.id=h.project_id WHERE '+where+' ORDER BY at DESC,h.id DESC LIMIT ?'
        # project_id/provider appear only in h, so no ambiguity.
        events=conn.execute(query,(*vals,LIMIT+1)).fetchall();limited|=len(events)>LIMIT
        for e in events[:LIMIT]:
            _add(rows,ident='hook:'+str(e['id']),source='hook',at=_stamp(e['at']),project_id=e['project_id'],project_name=e['project_name'],
                 action='hook_'+e['event'],provider=p,role=tag(e['role']),session_id=_id(e['session_id']),agent_id=_id(e['agent_id']),title='',state=e['state'])
        # Legacy latest observations predate the journal. Keep explicitly as an
        # observation; do not make up earlier start/finish records.
        query='''SELECT o.*,p.name project_name FROM lifecycle_observations o JOIN projects p ON p.id=o.project_id
           WHERE o.provider=? AND o.updated_at>=? AND NOT EXISTS (SELECT 1 FROM lifecycle_history h WHERE h.project_id=o.project_id AND h.provider=o.provider AND h.session_id=o.session_id AND h.agent_id=o.agent_id AND h.at=o.updated_at AND h.event=o.last_event)'''
        if excluded:query+=' AND o.project_id NOT IN ('+','.join('?' for _ in excluded)+')'
        old=conn.execute(query+' ORDER BY o.updated_at DESC LIMIT ?',(*vals,LIMIT+1)).fetchall();limited|=len(old)>LIMIT
        for e in old[:LIMIT]:
            _add(rows,ident='legacy:'+e['provider']+':'+e['project_id']+':'+e['session_id']+':'+e['agent_id'],source='observed',at=_stamp(e['updated_at']),project_id=e['project_id'],project_name=e['project_name'],action='hook_'+e['last_event'],provider=p,role=tag(e['role']),session_id=_id(e['session_id']),agent_id=_id(e['agent_id']),state=e['state'])
    return limited


def snapshot(store,storage=None,*,clock=time.time, external=None):
    rows=[];now=clock()
    with store.connection() as conn:
        settings=workspace.load(conn)
        limited=_workflow(conn,rows)
        limited|=_hooks(conn,rows,settings)
    managed=managed_live.snapshot(store,storage,clock=clock,history=True);limited|=managed['truncated']
    for j in managed['jobs']:
        if j['kind']!='worktree':continue
        for i,r in enumerate(j.get('receipt_history',[])):
            if not r['at'] or (j['run_id'] and r['stage'] in ('prepared','implementation')):continue
            _add(rows,ident='receipt:'+j['id']+':'+str(i),source='receipt',at=r['at'],project_id=j['project_id'],project_name=j['project_name'],
                 title=j['task_title'] or 'Отдельная рабочая копия',role=j['role'],action='receipt_'+r['stage'],
                 provider='codex' if r['stage'] in ('prepared','implementation','reviewer') else 'local',run_id=j['run_id'],task_id=j['task_id'],job_id=j['id'],job_kind='worktree',status=r['status'],
                 freshness=r.get('freshness'),verified=r.get('verified',False),test_kind=r.get('test_kind'))
    # Use the same opted-in, bounded metadata source as Live. Only the latest
    # session observation is represented (not a fabricated task timeline).
    missing=[]
    if any(settings['monitors'].values()):
        try:report=external() if external else store.live_snapshot()
        except (OSError,ValueError):report=None
        if report is None:missing.append('external')
        else:
            limited|=bool(report.get('limited'))
            if settings['monitors'].get('codex') and not report.get('codex_supported'):missing.append('codex')
            if settings['monitors'].get('claude') and not report.get('claude_available'):missing.append('claude')
            for p in report.get('projects',[]):
                if p['project_id'] in settings.get('excluded_projects',[]):continue
                for s in p['sessions']:
                    provider={'Codex':'codex','Claude Code':'claude'}.get(s.get('provider'))
                    sid=_id(s.get('session_id'))
                    if not sid or not provider or not settings['monitors'].get(provider):continue
                    _add(rows,ident='session:'+p['project_id']+':'+provider+':'+sid,source='observed',at=s.get('updated_at') or s.get('status_updated_at'),project_id=p['project_id'],project_name=p['name'],
                         action='session_observed',provider=provider,role='main',session_id=sid,state=s.get('observation') if s.get('observation') in ('working','recorded','attention','stale','idle','unknown') else 'unknown')
    # Sort normalized UTC times, never rely on SQL insertion order alone.
    rows.sort(key=lambda e:(e['at'],e['id'].split(':')[0],int(e['id'].split(':')[1]) if e['id'].startswith(('event:','hook:')) else 0,e['id']),reverse=True)
    return {'events':rows[:LIMIT],'truncated':limited or len(rows)>LIMIT,'limit':LIMIT,'missing_sources':missing,'checked_at':stamp(now),'hook_history_limit':5000}
