"""Portable workspace settings, separate from legacy agent registry imports."""
from __future__ import annotations
import json
import os
import sys
import time
from pathlib import Path
from .workflow import validate_workflow
from .discovery import scan_root

MAX_ROOTS=12
MAX_TOTAL_PROJECTS=500

BUILTIN_ROLES=[
    {"name":"planner","title":"Планировщик","description":"Декомпозиция цели, риски, критерии приемки."},
    {"name":"engineer","title":"Инженер","description":"Предлагает реализацию и фиксирует проверяемые результаты."},
    {"name":"reviewer","title":"Ревьюер","description":"Проверяет результат и выявляет ошибки."},
    {"name":"tester","title":"Тестировщик","description":"Проверяет сценарии и документирует результаты."}
]

def builtin_workflow():
    steps=[]
    def add(key,stage,title,roles,result,deps,approval=False):
        steps.append({"key":key,"stage":stage,"title":title,"roles":roles,"deliverable":result,
                      "artifact":"","dependencies":deps,"approval":approval,"optional":False})
    add("plan",1,"План задачи",["planner"],"Цель, план, ограничения и критерии приемки",[],True)
    add("implement",2,"Реализация",["engineer"],"Результат и список изменений",["plan"])
    add("review",3,"Независимое ревью",["reviewer"],"Замечания и проверенные риски",["implement"])
    add("test",3,"Проверка результата",["tester"],"Проверки, их результаты и ограничения",["implement"])
    add("accept",4,"Приемка владельцем",["owner"],"Решение владельца; никакой автоматической публикации",["review","test"],True)
    return {"id":"general-development","name":"Универсальная задача","source_path":None,"source_hash":"builtin-v1","stages":4,"steps":validate_workflow(steps)}

def storage_home():
    """Keep installed legacy data in place; new installations use Agentenda."""
    if sys.platform=="darwin":
        parent=Path.home()/"Library/Application Support"
        legacy,new=parent/"AgentDesk",parent/"Agentenda"
    elif os.name=="nt":
        parent=Path(os.environ.get("LOCALAPPDATA",Path.home()/"AppData/Local"))
        legacy,new=parent/"AgentDesk",parent/"Agentenda"
    else:
        parent=Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local/share"))
        legacy,new=parent/"agentdesk",parent/"agentenda"
    # Preserve the old root when it has persisted state, even if the new
    # directory exists. A symlink is deliberately not followed as a migration.
    if legacy.is_symlink() or any((legacy/name).exists() or (legacy/name).is_symlink()
                                 for name in ("agentdesk.sqlite3","current","runtime","isolated-worktrees")):
        return legacy
    return new


def default_db():
    # Keep an existing source-checkout DB intact; installed users get a
    # standard per-user data directory independent of working directory.
    checkout=Path(__file__).resolve().parent.parent
    legacy=checkout/"data"/"agentdesk.sqlite3"
    if (checkout/"pyproject.toml").is_file() and legacy.is_file():return legacy
    return storage_home()/"agentdesk.sqlite3"

def directory(value,root=False):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or not value.strip() or "\x00" in value:raise ValueError("Enter an absolute local folder path")
    path=Path(value.strip()).expanduser()
    if not path.is_absolute():raise ValueError("Select an absolute folder path")
    if path.is_symlink():raise ValueError("Choose the original folder, not a symbolic link")
    path=path.resolve(strict=True)
    if not path.is_dir():raise ValueError("A directory is required")
    if root and (path==Path(path.anchor) or path==Path.home().resolve()):
        raise ValueError("Select a dedicated projects folder, not the entire disk or home folder")
    return path

def blank():
    return {"version":1,"initialized":False,"roots":[],"monitors":{"claude":False,"codex":False},"excluded_projects":[],"system_monitor":False,"lifecycle_capture":{"claude":False,"codex":False},"lifecycle_since":{}}

def load(conn):
    row=conn.execute("SELECT value FROM settings WHERE key='workspace'").fetchone()
    value=json.loads(row["value"]) if row else blank()
    value.setdefault("excluded_projects",[])
    value.setdefault("system_monitor",False)
    value.setdefault("lifecycle_capture",{"claude":False,"codex":False})
    value.setdefault("lifecycle_since",{})
    return value

def save(conn,value):
    from .store import dump
    conn.execute("INSERT INTO settings VALUES ('workspace',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(dump(value),))

def seed_legacy(conn,config):
    from .store import uid
    ws=load(conn)
    if ws["initialized"] or ws["roots"]:return
    ws["initialized"]=True
    ws["roots"]=[{"id":uid(),"path":config["projects_root"],"auto":True}]
    ws["monitors"]={"claude":True,"codex":True}
    save(conn,ws)

def initialize(conn):
    from .store import dump
    from .source_catalog import initialize as initialize_catalog
    initialize_catalog(conn)
    if conn.execute("SELECT 1 FROM settings WHERE key='workspace'").fetchone() is None:
        save(conn,blank())
        old=conn.execute("SELECT value FROM settings WHERE key='inventory'").fetchone()
        if old:seed_legacy(conn,json.loads(old["value"]))
    w=builtin_workflow()
    conn.execute("INSERT OR IGNORE INTO workflows VALUES (?,?,?)",(w["id"],w["name"],dump(w)))

def add_rows(conn,rows):
    from .store import now,uid
    existing={r["path"] for r in conn.execute("SELECT path FROM projects WHERE path IS NOT NULL")}
    new=[r for r in rows if r["path"] not in existing]
    if len(existing)+len(new)>MAX_TOTAL_PROJECTS:raise ValueError("Workspace project limit reached")
    for p in new:
        conn.execute("INSERT INTO projects VALUES (?,?,?,?)",(uid(),p["name"],p["path"],now()))
    return len(new)

def add_root(store,path,auto):
    from .store import uid
    if type(auto) is not bool:raise ValueError("Invalid auto-discovery setting")
    root=directory(path,root=True)
    rows=scan_root(root)
    with store.connection(True) as c:
        ws=load(c)
        if len(ws["roots"])>=MAX_ROOTS:raise ValueError("Workspace root limit reached")
        if any(Path(r["path"])==root for r in ws["roots"]):raise ValueError("Folder is already registered as a root")
        # Overlap is valid for explicit projects but confusing for root scans.
        if any(root.is_relative_to(Path(r["path"])) or Path(r["path"]).is_relative_to(root) for r in ws["roots"]):
            raise ValueError("Choose non-overlapping project roots")
        added=add_rows(c,rows)
        ws["roots"].append({"id":uid(),"path":str(root),"auto":auto})
        save(c,ws)
        return {"workspace":ws,"added":added}

def add_single(store,path):
    folder=directory(path)
    name=folder.name
    if not name or len(name)>120 or not all(c.isprintable() for c in name):raise ValueError("Unsupported project folder name")
    with store.connection(True) as c:
        added=add_rows(c,[{"name":name,"path":str(folder)}])
        row=c.execute("SELECT id FROM projects WHERE path=?",(str(folder),)).fetchone()
        return {"project_id":row["id"],"added":bool(added)}

def root_action(store,root_id,action,auto=None):
    if action not in ("remove","set_auto"):raise ValueError("Unknown root action")
    if action=="set_auto" and type(auto) is not bool:raise ValueError("Invalid auto-discovery setting")
    with store.connection(True) as c:
        ws=load(c)
        root=next((r for r in ws["roots"] if r["id"]==root_id),None)
        if root is None:raise ValueError("Unknown project root")
        if action=="remove":ws["roots"].remove(root)
        else:root["auto"]=auto
        save(c,ws)
        return ws

def update_monitors(store,claude,codex):
    if type(claude) is not bool or type(codex) is not bool:raise ValueError("Choose valid provider settings")
    with store.connection(True) as c:
        ws=load(c);ws["monitors"]={"claude":claude,"codex":codex};save(c,ws);return ws

def update_lifecycle_capture(store,provider,enabled):
    if provider not in ("claude","codex") or type(enabled) is not bool:raise ValueError("Invalid lifecycle capture setting")
    with store.connection(True) as c:
        ws=load(c)
        if enabled and not ws["lifecycle_capture"].get(provider):ws["lifecycle_since"][provider]=time.time()
        ws["lifecycle_capture"][provider]=enabled;save(c,ws)
        return ws

def update_system_monitor(store,enabled):
    if type(enabled) is not bool:raise ValueError("Invalid system monitor setting")
    with store.connection(True) as c:
        ws=load(c);ws["system_monitor"]=enabled;save(c,ws);return ws

def set_project_monitor(store,project_id,enabled):
    if type(enabled) is not bool:raise ValueError("Invalid project monitor setting")
    with store.connection(True) as c:
        p=c.execute("SELECT id,path FROM projects WHERE id=?",(project_id,)).fetchone()
        if p is None or not p["path"]:raise ValueError("Choose a registered folder-backed project")
        ws=load(c)
        excluded=set(ws["excluded_projects"])
        if enabled:excluded.discard(project_id)
        else:excluded.add(project_id)
        ws["excluded_projects"]=sorted(excluded)
        save(c,ws)
        return ws

def finish(store):
    with store.connection(True) as c:
        ws=load(c);ws["initialized"]=True;save(c,ws);return ws

def discover(store,manual=False):
    from .store import now,dump
    with store.connection() as c:
        ws=load(c)
        captured=dump(ws)
    selected=[r for r in ws["roots"] if manual or r["auto"]]
    scanned=[];errors=[]
    for root in selected:
        try:scanned.append((root,scan_root(root["path"])))
        except (ValueError,OSError) as exc:errors.append({"id":root["id"],"error":str(exc)[:160]})
    with store.connection(True) as c:
        if dump(load(c))!=captured:raise ValueError("Workspace settings changed; retry discovery")
        prior=[dict(r) for r in c.execute("SELECT id,path,name FROM projects WHERE path IS NOT NULL")]
        merged={r["path"]:r for _,rows in scanned for r in rows}
        added=add_rows(c,list(merged.values()))
        missing=[]
        for root,rows in scanned:
            found={p["path"] for p in rows}
            missing.extend({"id":p["id"],"name":p["name"]} for p in prior
                           if Path(p["path"]).parent==Path(root["path"]) and p["path"] not in found)
    return {"configured":bool(ws["roots"]),"checked_at":now(),"root":ws["roots"][0]["path"] if len(ws["roots"])==1 else None,
            "roots":len(ws["roots"]),"auto_roots":sum(r["auto"] for r in ws["roots"]),"scanned":len(scanned),"new":added,
            "missing":missing,"found":len(merged),"error":errors[0]["error"] if errors else None}
