"""Codex desktop persisted metadata adapter; never opens rollout or item bodies."""
from __future__ import annotations
import json
import sqlite3
import stat
import time
from pathlib import Path
from contextlib import contextmanager
from uuid import UUID

MAX_THREADS=100
FRESH_SECONDS=600

@contextmanager
def metadata_db(path):
    if path.parent.is_symlink():raise ValueError("Aliased Codex directory")
    for suffix in ("","-wal","-shm","-journal"):
        p=Path(str(path)+suffix)
        if p.is_symlink():raise ValueError("Aliased metadata database")
        if p.exists():
            s=p.stat()
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:raise ValueError("Unsafe metadata database")
    if not path.is_file():raise ValueError("Metadata database not found")
    c=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.5)
    c.row_factory=sqlite3.Row
    try:
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA trusted_schema=OFF")
        yield c
    finally:c.close()

def uuid_or_none(value):
    try:return str(UUID(value)) if str(UUID(value))==value else None
    except (ValueError,TypeError,AttributeError):return None

def label(value,limit=120):
    if isinstance(value,str) and len(value)<=limit and value.isprintable():
        return value.strip() or None

def identity(row):
    from .live import plain_tag
    try:
        spawn=json.loads(row["source"])["subagent"]["thread_spawn"]
        if not isinstance(spawn,dict):spawn={}
    except (ValueError,TypeError,KeyError,RecursionError):
        spawn={}
    path=label(row["agent_path"]) or label(spawn.get("agent_path")) or ""
    nickname=label(row["agent_nickname"],64) or label(spawn.get("agent_nickname"),64)
    role=plain_tag(row["agent_role"])
    if role=="unknown":role=plain_tag(spawn.get("agent_role"))
    if role=="unknown" and path.startswith("/root/"):role=plain_tag(path.rsplit("/",1)[-1])
    return nickname,role

# Only expose known event kinds, never commands, messages or tool arguments.
ACTIVITIES={"commandExecution":"Командная строка","fileChange":"Изменение файлов",
            "webSearch":"Поиск в интернете","agentMessage":"Ответ агента",
            "mcpToolCall":"Вызов инструмента","reasoning":"Анализ",
            "collabAgentToolCall":"Координация команды","imageGeneration":"Создание изображения"}

def read_snapshot(roots,home=None,clock=time.time):
    from .live import stamp,plain_tag,normalize_tree
    home=Path(home or Path.home()/".codex")
    result={"available":False,"limited":False,"source":"Persisted Codex turn status; process liveness not verified.","event_metadata":False}
    try:
        with metadata_db(home/"state_5.sqlite") as db,metadata_db(home/"thread_history_1.sqlite") as hist:
            columns={r[1] for r in db.execute("PRAGMA table_info(threads)")}
            optional=", ".join(f"substr({key},1,181) AS {key}" if key in columns else f"NULL AS {key}"
                               for key in ("agent_nickname","agent_path","name"))
            turn_columns={r[1] for r in hist.execute("PRAGMA table_info(thread_turns)")}
            item_columns={r[1] for r in hist.execute("PRAGMA table_info(thread_items)")}
            events="turn_id" in turn_columns and {"thread_id","turn_id","rollout_ordinal","created_at_ms","started_at_ms","completed_at_ms"}<=item_columns
            result["event_metadata"]=events
            scoped={}
            for group,root in roots:
                associations=[r[0] for r in db.execute("SELECT DISTINCT project_id FROM project_roots WHERE path=? LIMIT 32",(str(root),))]
                criteria="cwd=?"
                params=[str(root)]
                if associations:
                    criteria+=" OR project_id IN ("+",".join("?" for _ in associations)+")"
                    params+=associations
                rows=db.execute(f"""SELECT {optional},id,substr(title,1,180) title,substr(model,1,80) model,
                      substr(agent_role,1,80) agent_role,created_at,updated_at,updated_at_ms,attached_thread_parent_id,
                      cwd,project_id,thread_source,substr(source,1,4096) source
                    FROM threads WHERE archived=0 AND COALESCE(thread_source,'')!='guardian_review' AND ("""+criteria+""") ORDER BY updated_at_ms DESC,id LIMIT ?""",
                    (*params,MAX_THREADS+1)).fetchall()
                if len(rows)>MAX_THREADS:result["limited"]=True
                for row in rows[:MAX_THREADS]:
                    sid=uuid_or_none(row["id"])
                    if sid is None:continue
                    # Exact CWD takes precedence over project association. Avoid
                    # duplicate thread claims when a Codex project has two roots.
                    direct=row["cwd"]==str(root)
                    if sid in scoped and (scoped[sid][2] or not direct):continue
                    scoped[sid]=(group,row,direct)
            if len(scoped)>MAX_THREADS:result["limited"]=True
            scoped=dict(sorted(scoped.items(),key=lambda x:x[1][1]["updated_at_ms"] or 0,reverse=True)[:MAX_THREADS])
            records={}
            for sid,(group,row,direct) in scoped.items():
                turn=hist.execute("SELECT status,started_at,completed_at"+(" ,turn_id" if events else "")+" FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1",(sid,)).fetchone()
                status=turn["status"] if turn else None
                updated=(row["updated_at_ms"]/1000) if type(row["updated_at_ms"]) in (int,float) and row["updated_at_ms"]>0 else row["updated_at"]
                activity=max([x for x in (updated,turn["started_at"] if turn else None,turn["completed_at"] if turn else None) if type(x) in (float,int)],default=0)
                now=clock()
                started=turn["started_at"] if turn and type(turn["started_at"]) in (int,float) else 0
                closed=turn["completed_at"] if turn and type(turn["completed_at"]) in (int,float) else 0
                event_at=0
                action=None
                if events and turn and status=="inProgress":
                    # No item body is selected. Limit to recent ordinals of this exact turn.
                    kind="item_type" if "item_type" in item_columns else "NULL"
                    items=hist.execute(f"SELECT created_at_ms,started_at_ms,completed_at_ms,{kind} FROM thread_items WHERE thread_id=? AND turn_id=? ORDER BY rollout_ordinal DESC LIMIT 16",(sid,turn["turn_id"]))
                    for item in items:
                        when=max((v/1000 for v in item[:3] if type(v) in (int,float) and started<=v/1000<=now),default=0)
                        if when>event_at:
                            event_at=when
                            action=ACTIVITIES.get(item[3])
                evidence_at=max(started,closed,event_at)
                if status=="inProgress":
                    freshness=0<=now-evidence_at<=FRESH_SECONDS
                    state="recorded_in_progress" if freshness else "recorded_stale"
                elif status=="completed":state="recorded_completed"
                elif status=="interrupted":state="recorded_interrupted"
                elif status=="failed":state="recorded_failed"
                else:state="unknown"
                observation="recorded" if state=="recorded_in_progress" else "stale" if state=="recorded_stale" else "attention" if state=="recorded_failed" and 0<=now-evidence_at<=FRESH_SECONDS else "idle" if state in ("recorded_completed","recorded_interrupted","recorded_failed") else "unverified"
                nickname,role=identity(row)
                task=label(row["name"],180) or label(row["title"],180)
                title=task or "Сессия Codex"
                if not isinstance(title,str) or not all(c.isprintable() for c in title):title="Codex thread"
                records[sid]=(group,{"session_id":sid,"provider":"Codex","pid":None,"pid_present":None,
                     "provider_status":state,"status_source":"persisted_turn","process_identity":"unverified","observation":observation,"title":title,
                     "evidence_at":stamp(evidence_at) if evidence_at else None,"evidence_source":"turn_item_time" if event_at>started else "turn_status_time",
                     "worktree":"project root" if direct else "registered Codex project",
                     "started_at":stamp(row["created_at"]),"status_updated_at":stamp(evidence_at) if evidence_at else None,
                     "updated_at":stamp(activity),"model":plain_tag(row["model"]),"role":role,
                     "name":nickname,"task":task,"activity":action,
                     "turn_started_at":stamp(started) if started else None,
                     "completed_at":stamp(closed) if closed and closed>=started else None,
                     "turn_id":turn["turn_id"] if events and turn else None,
                     "agents":[],"agents_limited":False,"agent_note":"No matching persisted child records."})
            parents={}
            if scoped:
                placeholders=",".join("?" for _ in scoped)
                edges=db.execute("SELECT parent_thread_id,child_thread_id FROM thread_spawn_edges WHERE child_thread_id IN ("+placeholders+") LIMIT ?",(*scoped,MAX_THREADS+1)).fetchall()
                if len(edges)>MAX_THREADS:result["limited"]=True
                for e in edges[:MAX_THREADS]:
                    child,parent=e["child_thread_id"],e["parent_thread_id"]
                    if child in records and parent in records and child!=parent and records[child][0] is records[parent][0]:parents[child]=parent
            for sid,(group,row,_) in scoped.items():
                parent=row["attached_thread_parent_id"]
                if row["thread_source"]=="subagent":
                    try:
                        source=json.loads(row["source"])
                        parent=source["subagent"]["thread_spawn"]["parent_thread_id"]
                    except (ValueError,TypeError,KeyError):pass
                if sid not in parents and row["agent_role"] and parent!=sid and parent in records and records[parent][0] is group:
                    parents[sid]=parent
            # Flatten verified same-project child links under root; drop cycles
            # rather than invent a hierarchy. Unlinked subagent records remain tagged.
            for sid,(group,rec) in records.items():
                seen={sid};root=sid
                while root in parents and parents[root] not in seen:
                    root=parents[root];seen.add(root)
                if root in parents:root=sid
                if root==sid:
                    group["sessions"].append(rec)
                    continue
                parent=records[root][1]
                state=rec["provider_status"]
                parent["agents"].append({"id":sid,"name":rec["name"],"task":rec["task"],"activity":rec["activity"],"turn_id":rec["turn_id"],"role":rec["role"],"model":rec["model"],
                    "status":{"recorded_completed":"finished","recorded_in_progress":"recorded","recorded_stale":"stale","recorded_failed":"failed","recorded_interrupted":"stopped"}.get(state,"unknown"),
                    "observation":rec["observation"],"parent_id":parents.get(sid) if parents.get(sid)!=root else None,
                    "started_at":rec["turn_started_at"],"completed_at":rec["completed_at"],
                    "updated_at":rec["evidence_at"] or rec["updated_at"],"depth":len(seen)-1})
            for _,rec in records.values():
                rec["agents"].sort(key=lambda a:a["updated_at"] or "",reverse=True)
                normalize_tree(rec["agents"])
            result["available"]=True
    except (ValueError,sqlite3.Error,OSError,TypeError) as exc:
        # Never pass a database path or raw private data as error text.
        result["source"]="Codex metadata unavailable or schema changed."
    return result
