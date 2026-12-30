"""Transactional local workflow state. A status is a human report, not automated execution."""
from __future__ import annotations
import json
import os
import sqlite3
import stat
import time
import uuid
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from . import __version__
from .workflow import validate_workflow
from .registry import delegation_status
from . import workspace
from .execution import Execution, SCHEMA as EXECUTION_SCHEMA, public as public_job
from .local_execution import LocalExecution,SCHEMA as LOCAL_SCHEMA,public as public_local_job,budget as local_budget
from .lifecycle import SCHEMA as LIFECYCLE_SCHEMA,report as lifecycle_report
from .dispatcher import Dispatcher, SCHEMA as DISPATCH_SCHEMA, summary as dispatch_summary
from .provider_execution import ProviderExecution, SCHEMA as PROVIDER_SCHEMA, public as public_provider_job
from .provider_auto import ProviderAuto, SCHEMA as PROVIDER_AUTO_SCHEMA, summary as provider_auto_summary
from .worktree_bindings import SCHEMA as WORKTREE_SCHEMA, invalidate as invalidate_worktree
from .doctor import compare,inspect_sources,fingerprint
from .handoff import build_manifest,prompt_for
from .dynamic import specification,limits,verify_child,MAX_DEPTH,MAX_PER_RUN,MAX_CHILDREN,MAX_RUN_BUDGET,text as dynamic_text

DONE={"done","skipped"}

def now():return datetime.now(timezone.utc).isoformat(timespec="seconds")
def uid():return uuid.uuid4().hex[:16]
def dump(data):return json.dumps(data,ensure_ascii=False,separators=(",",":"))
def short(value,label,limit=250,required=True):
    if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):raise ValueError(f"{label}: expected nonblank text, max {limit} characters")
    return value.strip()

SCHEMA="""
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agents(
 scope TEXT NOT NULL, provider TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL,
 model TEXT NOT NULL, tools TEXT NOT NULL, source_path TEXT NOT NULL, digest TEXT NOT NULL,
 PRIMARY KEY(scope,provider,name)
);
CREATE TABLE IF NOT EXISTS projects(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT UNIQUE, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_labels(
 agent_id TEXT NOT NULL, turn_id TEXT NOT NULL, title TEXT NOT NULL,
 PRIMARY KEY(agent_id,turn_id)
);
CREATE TABLE IF NOT EXISTS workflows(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, definition TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), workflow_id TEXT NOT NULL REFERENCES workflows(id),
 title TEXT NOT NULL, snapshot TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), step_key TEXT NOT NULL, ordinal INTEGER NOT NULL,
 spec TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','running','awaiting_approval','done','failed','cancelled','skipped')),
 result TEXT NOT NULL DEFAULT '', artifact TEXT NOT NULL DEFAULT '', attempt INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
 UNIQUE(run_id,step_key)
);
CREATE TABLE IF NOT EXISTS handoffs(
 id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), role TEXT NOT NULL, provider TEXT NOT NULL,
 manifest TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dynamic_agents(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), task_id TEXT NOT NULL REFERENCES tasks(id),
 epoch INTEGER NOT NULL, parent_id TEXT REFERENCES dynamic_agents(id), parent_role TEXT NOT NULL, depth INTEGER NOT NULL,
 name TEXT NOT NULL, spec TEXT NOT NULL, caps TEXT NOT NULL, budget INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('proposed','approved','rejected','retired','completed')),
 origin TEXT NOT NULL, model_meta TEXT NOT NULL, result TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(run_id,name)
);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id), task_id TEXT REFERENCES tasks(id),
 action TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT NOT NULL, at TEXT NOT NULL
);
"""

BUSY_TIMEOUT=10


class DatabaseBusy(ValueError):
    """Another writer held the database; the same local transaction may be retried."""


class Store:
    def __init__(self,path:Path):
        self.path=path.expanduser().absolute()
        if self.path.is_symlink() or self.path.parent.is_symlink():raise ValueError("Database aliases are not allowed")
        self._database_identity=None
        self._directory_identity=None
        try:self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        except OSError:raise ValueError("Cannot create or verify database directory") from None
        self._check_database_files(creating=True)
        if self._database_identity is None:
            try:fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
            except FileExistsError:pass # Concurrent initialization; open the same verified file below.
            except OSError:raise ValueError("Cannot create database safely") from None
            else:
                try:
                    info=os.fstat(fd)
                    self._database_identity=(info.st_dev,info.st_ino)
                finally:os.close(fd)
        # One transaction for schema migration and workspace initialization.
        # An interrupted upgrade leaves the old schema and its data intact.
        with self.connection() as conn:
            self._enable_wal(conn)
            conn.executescript("BEGIN IMMEDIATE;"+SCHEMA + EXECUTION_SCHEMA + LOCAL_SCHEMA + LIFECYCLE_SCHEMA + DISPATCH_SCHEMA + PROVIDER_SCHEMA + WORKTREE_SCHEMA + PROVIDER_AUTO_SCHEMA)
            workspace.initialize(conn)
            if 'quality_verdict' not in {r[1] for r in conn.execute('PRAGMA table_info(tasks)')}:
                conn.execute("ALTER TABLE tasks ADD COLUMN quality_verdict TEXT NOT NULL DEFAULT ''")
            if 'dependencies' not in {r[1] for r in conn.execute('PRAGMA table_info(local_jobs)')}:
                conn.execute("ALTER TABLE local_jobs ADD COLUMN dependencies TEXT NOT NULL DEFAULT '[]'")
            self._check_database_files()
            conn.commit()
        self.execution=Execution(self)
        self.local_execution=LocalExecution(self)
        self.dispatcher=Dispatcher(self)
        self.provider_execution=ProviderExecution(self)
        self.provider_auto=ProviderAuto(self)
    def _enable_wal(self,conn):
        # SQLite can return SQLITE_BUSY without waiting when two fresh
        # processes try to change the journal mode. Retrying this local,
        # idempotent PRAGMA is safe, unlike replaying a paid provider call.
        # Bound the retry and revalidate the file before every attempt.
        conn.execute("PRAGMA busy_timeout=250")
        deadline=time.monotonic()+3
        try:
            while True:
                self._check_database_files()
                try:
                    mode=conn.execute("PRAGMA journal_mode").fetchone()[0]
                    if mode.lower()=="wal":return
                    mode=conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                    if mode.lower()=="wal":return
                    raise ValueError("Database could not enter WAL mode")
                except sqlite3.OperationalError as exc:
                    code=getattr(exc,"sqlite_errorcode",0)&255
                    if code not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED) or time.monotonic()>=deadline:
                        raise
                    time.sleep(0.025)
        finally:
            conn.execute("PRAGMA busy_timeout=10000")

    def _check_database_directory(self):
        # SQLite creates its journal beside the DB. Do not rely on the DB's
        # mode alone: a writable/replaced directory can substitute its names.
        # System aliases in ancestors (macOS /var) are permitted but pinned.
        try:
            parent=self.path.parent
            info=parent.lstat()
            canonical=parent.resolve(strict=True)
        except (OSError,RuntimeError):
            raise ValueError("Cannot verify database directory") from None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o022:
            raise ValueError("Database directory must be owned by you and not writable by other users")
        identity=(info.st_dev,info.st_ino,canonical)
        if self._directory_identity is not None and identity!=self._directory_identity:
            raise ValueError("Database directory replaced; reopen the workspace")
        self._directory_identity=identity

    def _check_database_files(self, *, creating=False):
        self._check_database_directory()
        for suffix in ("","-wal","-shm","-journal"):
            path=Path(str(self.path)+suffix)
            for attempt in range(2):
                try:
                    info=path.lstat()
                except FileNotFoundError:
                    if not suffix and not creating:
                        raise ValueError("Database disappeared; reopen the workspace") from None
                    break
                except OSError:
                    raise ValueError("Cannot verify database file metadata") from None
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                    raise ValueError("Database and sidecars must be regular owner-only files; check permissions before opening")
                # macOS can return a zero-link inode as the last SQLite connection
                # unlinks a sidecar. Recheck that name once and validate any replacement.
                if suffix and info.st_nlink==0 and attempt==0:
                    continue
                if info.st_nlink!=1:
                    raise ValueError("Database and sidecars must have exactly one link")
                if not suffix:
                    identity=(info.st_dev,info.st_ino)
                    if self._database_identity is not None and identity!=self._database_identity:
                        raise ValueError("Database replaced; reopen the workspace")
                    self._database_identity=identity
                break

    @contextmanager
    def connection(self,write=False):
        self._check_database_files()
        try:conn=sqlite3.connect(self.path.as_uri()+"?mode=rw",timeout=BUSY_TIMEOUT,uri=True)
        except sqlite3.Error:
            raise ValueError("Cannot open verified database; check integrity and permissions") from None
        try:
            self._check_database_files()
            conn.row_factory=sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            if write:conn.execute("BEGIN IMMEDIATE")
            yield conn
            self._check_database_files()
            if write:conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            if getattr(exc,"sqlite_errorcode",0)&255 in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                raise DatabaseBusy("Database is busy; try again") from None
            # Do not expose SQL, prompt values, local paths or tracebacks
            # through the database error text used by API/worker diagnostics.
            raise ValueError("Database operation failed; check integrity and concurrent access") from None
        except BaseException:
            conn.rollback();raise
        finally:conn.close()

    def _write_inventory(self,conn,definitions,projects,workflow,config=None):
        validate_workflow(workflow["steps"])
        conn.execute("DELETE FROM agents")
        for row in definitions:
            conn.execute("INSERT INTO agents VALUES (:scope,:provider,:name,:description,:model,:tools,:source_path,:digest)",row)
        for project in projects:
            conn.execute("INSERT INTO projects VALUES (?,?,?,?) ON CONFLICT(path) DO UPDATE SET name=excluded.name",
                         (uid(),project["name"],project["path"],now()))
        conn.execute("INSERT INTO workflows VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,definition=excluded.definition",
                     (workflow["id"],workflow["name"],dump(workflow)))
        if config is not None:
            conn.execute("INSERT INTO settings VALUES ('inventory',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(dump(config),))
            workspace.seed_legacy(conn,config)
        return {"agents":len(definitions),"projects":len(projects),"workflow_steps":len(workflow["steps"])}

    def import_inventory(self,definitions,projects,workflow,config=None):
        with self.connection(True) as conn:return self._write_inventory(conn,definitions,projects,workflow,config)

    def _registry(self,conn):
        config=conn.execute("SELECT value FROM settings WHERE key='inventory'").fetchone()
        if not config:return None,None,None
        config=json.loads(config["value"])
        agents=[dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY scope,provider,name")]
        projects=[dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY name,id")]
        return config,agents,projects

    def registry_preview(self):
        with self.connection() as conn:
            config,agents,projects=self._registry(conn)
            if config is None:return {"configured":False,"blocked":True,"warnings":["Import inventory with source paths first"],"entries":[],"changes":[],"fingerprint":None,"provider_tools":{}}
            report,bundle=compare(agents,projects,config)
            workflow=conn.execute("SELECT definition FROM workflows WHERE id='app-release'").fetchone()
            report["workflow_changed"]=bool(bundle and (workflow is None or json.loads(workflow["definition"])["source_hash"]!=bundle["workflow"]["source_hash"]))
            return report

    def refresh_registry(self,expected):
        expected=short(expected,"Preview fingerprint",64)
        with self.connection(True) as conn:
            config,agents,projects=self._registry(conn)
            if config is None:raise ValueError("Registry sources not configured")
            report,bundle=compare(agents,projects,config)
            if report["blocked"] or bundle is None:raise ValueError("Registry refresh blocked; review diagnostics")
            if fingerprint(bundle)!=expected:raise ValueError("Sources changed since preview; inspect again")
            return self._write_inventory(conn,bundle["definitions"],bundle["projects"],bundle["workflow"],config)

    def prepare_handoff(self,task_id,provider,role,constraints=""):
        provider=short(provider,"Provider",32);role=short(role,"Role",64);constraints=short(constraints,"Constraints",2000,required=False)
        with self.connection(True) as conn:
            task=conn.execute("SELECT * FROM tasks WHERE id=?",(task_id,)).fetchone()
            if task is None:raise ValueError("Unknown task")
            all_tasks=conn.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal",(task["run_id"],)).fetchall()
            ready,blockers=self.readiness(task,all_tasks)
            if not ready or task["status"] not in ("pending","running"):raise ValueError("Only ready/running tasks can have a handoff")
            run=conn.execute("SELECT * FROM runs WHERE id=?",(task["run_id"],)).fetchone()
            project=conn.execute("SELECT * FROM projects WHERE id=?",(run["project_id"],)).fetchone()
            if provider=="manual":
                config={};agents=[];bundle={"definitions":[]}
            else:
                config,agents,_=self._registry(conn)
                if config is None:raise ValueError("Registry sources not configured")
                bundle=inspect_sources(config)
                if bundle["warnings"]:raise ValueError("Registry scan has warnings; refresh/repair before preparing")
                if project["path"] is not None and not any(p["path"]==project["path"] for p in bundle["projects"]):raise ValueError("Project folder missing from current inventory")
            spec=json.loads(task["spec"])
            dependencies=[t for t in all_tasks if t["step_key"] in spec["dependencies"]]
            epoch=task["attempt"]+(1 if task["status"]=="pending" else 0)
            extra=[dict(r) for r in conn.execute("SELECT name,result FROM dynamic_agents WHERE task_id=? AND epoch=? AND status='completed' ORDER BY created_at,id",(task_id,epoch))]
            manifest=build_manifest(task,run,project,dependencies,agents,bundle["definitions"],config,provider,role,constraints,extra)
            hid=uid();created=now()
            conn.execute("INSERT INTO handoffs VALUES (?,?,?,?,?,?)",(hid,task_id,role,provider,dump(manifest),created))
            self.event(conn,run["id"],task_id,"handoff_prepared",{"handoff_id":hid,"role":role,"provider":provider})
            return {"id":hid,"manifest":manifest,"prompt":prompt_for(manifest),"created_at":created}

    def handoff(self,hid):
        with self.connection() as conn:
            row=conn.execute("SELECT * FROM handoffs WHERE id=?",(hid,)).fetchone()
            if row is None:raise ValueError("Unknown handoff")
            manifest=json.loads(row["manifest"])
            task=conn.execute("SELECT status,attempt FROM tasks WHERE id=?",(row["task_id"],)).fetchone()
            return {"id":hid,"manifest":manifest,"prompt":prompt_for(manifest),"created_at":row["created_at"],
                    "attempt_changed":task["attempt"]!=manifest["task_attempt"],"task_status":task["status"]}

    def discover_project_folders(self,manual=False):
        return workspace.discover(self,manual)

    def workspace_settings(self):
        with self.connection() as conn:return workspace.load(conn)

    def add_project(self,name):
        name=short(name,"Project name",120)
        with self.connection(True) as conn:
            if conn.execute("SELECT 1 FROM projects WHERE name=? AND path IS NULL",(name,)).fetchone():raise ValueError("Project already exists")
            project_id=uid()
            conn.execute("INSERT INTO projects VALUES (?,?,NULL,?)",(project_id,name,now()))
        return project_id

    def start_run(self,project_id,workflow_id,title):
        with self.connection(True) as conn:
            return self.start_run_in(conn,project_id,workflow_id,title)

    def start_run_in(self,conn,project_id,workflow_id,title):
        title=short(title,"Run title",180)
        project_id=short(project_id,"Project ID",64)
        workflow_id=short(workflow_id,"Workflow ID",64)
        if not conn.execute("SELECT 1 FROM projects WHERE id=?",(project_id,)).fetchone():raise ValueError("Unknown project")
        workflow=conn.execute("SELECT definition FROM workflows WHERE id=?",(workflow_id,)).fetchone()
        if not workflow:raise ValueError("Unknown workflow")
        snapshot=json.loads(workflow["definition"]);validate_workflow(snapshot["steps"])
        rid=uid();created=now()
        conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)",(rid,project_id,workflow_id,title,dump(snapshot),created))
        for ordinal,step in enumerate(snapshot["steps"]):
            conn.execute("INSERT INTO tasks(id,run_id,step_key,ordinal,spec,status,updated_at) VALUES (?,?,?,?,?,'pending',?)",
                         (uid(),rid,step["key"],ordinal,dump(step),created))
        self.event(conn,rid,None,"run_created",{"title":title})
        return rid

    def event(self,conn,run_id,task_id,action,detail,actor="local-owner"):
        conn.execute("INSERT INTO events(run_id,task_id,action,actor,detail,at) VALUES (?,?,?,?,?,?)",
                     (run_id,task_id,action,actor,dump(detail),now()))

    @staticmethod
    def readiness(task,all_tasks):
        spec=json.loads(task["spec"])
        states={t["step_key"]:t["status"] for t in all_tasks}
        blockers=[key for key in spec["dependencies"] if states.get(key) not in DONE]
        if spec.get("quality_gate"):
            for sibling in all_tasks:
                if sibling['id']==task['id'] or sibling['quality_verdict']!='changes_required':continue
                other=json.loads(sibling['spec'])
                if other.get('rework_target')==spec.get('rework_target'):blockers.append(sibling['step_key']+' (rework required)')
        return not blockers,blockers

    @staticmethod
    def _active_epoch(conn,task_id):
        task=conn.execute("SELECT * FROM tasks WHERE id=?",(task_id,)).fetchone()
        if task is None:raise ValueError("Unknown task")
        all_tasks=conn.execute("SELECT * FROM tasks WHERE run_id=?",(task["run_id"],)).fetchall()
        ready,_=Store.readiness(task,all_tasks)
        if not ready or task["status"] not in ("pending","running"):raise ValueError("Temporary roles require a ready/running task")
        return task,task["attempt"]+(1 if task["status"]=="pending" else 0)

    @staticmethod
    def _dynamic_boundaries(conn,task_id,parent_role,parent_id,caps,budget):
        task,epoch=Store._active_epoch(conn,task_id);scope=json.loads(task["spec"])
        count,total=conn.execute("SELECT COUNT(*),COALESCE(SUM(budget),0) FROM dynamic_agents WHERE run_id=?",(task["run_id"],)).fetchone()
        if count>=MAX_PER_RUN or total+budget>MAX_RUN_BUDGET:raise ValueError("Run proposal count or aggregate nominal budget exhausted")
        depth=1
        if parent_id:
            parent=conn.execute("SELECT * FROM dynamic_agents WHERE id=?",(parent_id,)).fetchone()
            if parent is None or parent["run_id"]!=task["run_id"] or parent["task_id"]!=task_id or parent["epoch"]!=epoch or parent["status"]!="approved":
                raise ValueError("Parent must be an approved temporary role for the same task attempt")
            if parent_role!=parent["name"]:raise ValueError("Parent role mismatch")
            verify_child(json.loads(parent["caps"]),caps)
            depth=parent["depth"]+1
            children,total_child=conn.execute("SELECT COUNT(*),COALESCE(SUM(budget),0) FROM dynamic_agents WHERE parent_id=?",(parent_id,)).fetchone()
            if depth>MAX_DEPTH or children>=MAX_CHILDREN or total_child+budget>parent["budget"]:
                raise ValueError("Child depth, count or allocation exceeded")
        elif parent_role not in scope["roles"] or parent_role in ("owner","main-session"):
            raise ValueError("Root proposer must be an assigned agent role")
        return task,epoch,depth

    def propose_dynamic(self,task_id,parent_role,spec,caps,budget,parent_id=None,*,origin="manual",model_meta=None,expected_epoch=None):
        parent_role=short(parent_role,"Parent role",64)
        if parent_id is not None:parent_id=short(parent_id,"Parent ID",64)
        if origin not in ("manual","local_planner","mcp"):raise ValueError("Invalid origin")
        spec=specification(spec);caps,budget=limits(caps,budget)
        with self.connection(True) as conn:
            task,epoch,depth=self._dynamic_boundaries(conn,task_id,parent_role,parent_id,caps,budget)
            if expected_epoch is not None and epoch!=expected_epoch:raise ValueError("Task attempt changed during local planning")
            if conn.execute("SELECT 1 FROM agents WHERE name=?",(spec["name"],)).fetchone() or conn.execute("SELECT 1 FROM dynamic_agents WHERE run_id=? AND name=?",(task["run_id"],spec["name"])).fetchone():
                raise ValueError("Role name already exists; use the existing role or a distinct temporary name")
            ident=uid();created=now()
            conn.execute("INSERT INTO dynamic_agents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ident,task["run_id"],task_id,epoch,parent_id,parent_role,depth,spec["name"],dump(spec),dump(caps),budget,"proposed",origin,dump(model_meta or {}),"",created,created))
            self.event(conn,task["run_id"],task_id,"dynamic_proposed",{"agent_id":ident,"name":spec["name"],"origin":origin,"budget":budget,"depth":depth},actor="mcp:"+parent_role if origin=="mcp" else "local-owner")
            return {"id":ident,"status":"proposed","name":spec["name"],"depth":depth,"budget":budget}

    def suggest_dynamic(self,task_id,parent_role,need,caps,budget,parent_id=None):
        from .local_planner import LocalPlanner
        parent_role=short(parent_role,"Parent role",64)
        if parent_id is not None:parent_id=short(parent_id,"Parent ID",64)
        need=dynamic_text(need,"Unmet competence",500)
        caps,budget=limits(caps,budget)
        # Preflight before invoking the local model; no write lock during inference.
        with self.connection() as conn:
            task,epoch,_=self._dynamic_boundaries(conn,task_id,parent_role,parent_id,caps,budget)
            roles=[r[0] for r in conn.execute("SELECT DISTINCT name FROM agents ORDER BY name")]
            roles.extend(r[0] for r in conn.execute("SELECT name FROM dynamic_agents WHERE run_id=?",(task["run_id"],)))
        spec,meta=LocalPlanner().propose(need,roles)
        # Revalidate after inference; do not silently attach to a new attempt.
        return self.propose_dynamic(task_id,parent_role,spec,caps,budget,parent_id,origin="local_planner",model_meta=meta,expected_epoch=epoch)

    def _retire_dynamic(self,conn,task_id,agent_id=None,reason="task closed"):
        rows=conn.execute("SELECT id,parent_id,run_id,status FROM dynamic_agents WHERE task_id=?",(task_id,)).fetchall()
        targets={r["id"] for r in rows} if agent_id is None else {agent_id}
        while True:
            expanded=targets|{r["id"] for r in rows if r["parent_id"] in targets}
            if expanded==targets:break
            targets=expanded
        for row in rows:
            if row["id"] in targets and row["status"] in ("proposed","approved"):
                conn.execute("UPDATE dynamic_agents SET status='retired',updated_at=? WHERE id=?",(now(),row["id"]))
                self.event(conn,row["run_id"],task_id,"dynamic_retired",{"agent_id":row["id"],"reason":reason})

    def dynamic_action(self,agent_id,action,result=""):
        if action not in ("approve","reject","retire","complete"):raise ValueError("Unknown temporary role action")
        result=short(result,"Reason or result",2000,required=action in ("reject","retire","complete"))
        with self.connection(True) as conn:
            row=conn.execute("SELECT * FROM dynamic_agents WHERE id=?",(agent_id,)).fetchone()
            if row is None:raise ValueError("Unknown temporary agent")
            if action=="retire" and row["status"] in ("proposed","approved"):
                self._retire_dynamic(conn,row["task_id"],agent_id,result)
                return "retired"
            elif action=="approve" and row["status"]=="proposed":
                _,epoch=self._active_epoch(conn,row["task_id"])
                if epoch!=row["epoch"]:raise ValueError("Task attempt changed")
                if row["parent_id"]:
                    parent=conn.execute("SELECT status FROM dynamic_agents WHERE id=?",(row["parent_id"],)).fetchone()
                    if parent is None or parent["status"]!="approved":raise ValueError("Parent no longer approved")
                status="approved"
            elif action=="reject" and row["status"]=="proposed":status="rejected"
            elif action=="complete" and row["status"]=="approved":
                _,epoch=self._active_epoch(conn,row["task_id"])
                if epoch!=row["epoch"]:raise ValueError("Task attempt changed")
                status="completed"
            else:raise ValueError("Temporary role transition not allowed")
            conn.execute("UPDATE dynamic_agents SET status=?,result=?,updated_at=? WHERE id=?",
                         (status,result if action=="complete" else row["result"],now(),agent_id))
            self.event(conn,row["run_id"],row["task_id"],"dynamic_"+status,{"agent_id":agent_id,"note":result})
            if action=="complete":self._retire_dynamic(conn,row["task_id"],agent_id,"parent completed")
            return status

    def transition(self,task_id,action,result="",artifact="",verdict="",expected_attempt=None):
        with self.connection(True) as conn:
            return self.transition_in(conn,task_id,action,result,artifact,verdict,expected_attempt)

    def transition_in(self,conn,task_id,action,result="",artifact="",verdict="",expected_attempt=None,*,authority=None):
        if action not in ("start","submit","approve","reject","fail","retry","cancel","skip","rework"):raise ValueError("Unknown action")
        result=short(result,"Result/reason",4000,required=action in ("submit","reject","fail","cancel","skip","rework"))
        artifact=short(artifact,"Artifact reference",500,required=False)
        task=conn.execute("SELECT * FROM tasks WHERE id=?",(task_id,)).fetchone()
        if not task:raise ValueError("Unknown task")
        all_tasks=conn.execute("SELECT * FROM tasks WHERE run_id=?",(task["run_id"],)).fetchall()
        is_ready,blockers=self.readiness(task,all_tasks)
        spec=json.loads(task["spec"]);old=task["status"];new=None;attempt=task["attempt"]
        if (spec.get("adaptive") or conn.execute("SELECT 1 FROM adaptive_routes WHERE run_id=?",(task["run_id"],)).fetchone()) and authority!="adaptive-provider":
            raise ValueError("Adaptive tasks require route controls and checked provider adoption")
        new_result=task["result"];new_artifact=task["artifact"];quality=task["quality_verdict"]
        if (spec.get("assignment") or expected_attempt is not None) and (type(expected_attempt) is not int or expected_attempt!=attempt):raise ValueError("Task attempt changed; refresh the current task before updating")
        if verdict and (action!="submit" or not spec.get("quality_gate")):raise ValueError("Verdict applies only to a quality-gate report")
        if action=="rework":
            if old!="failed" or quality!="changes_required" or not spec.get("quality_gate"):raise ValueError("Rework requires a rejected quality gate")
            target=spec.get("rework_target"); affected={target}
            if not target or target not in {t['step_key'] for t in all_tasks}:raise ValueError("Missing rework target")
            while True:
                descendants={t['step_key'] for t in all_tasks if set(json.loads(t['spec'])['dependencies'])&affected}
                if descendants<=affected:break
                affected|=descendants
            if task['step_key'] not in affected or any(t['step_key'] in affected and t['status']=='done' and json.loads(t['spec']).get('roles')==['owner'] for t in all_tasks):raise ValueError("Cannot rework accepted result")
            for t in all_tasks:
                if t['step_key'] not in affected:continue
                # Bump every epoch, even a not-yet-started parallel sibling, so a
                # prepared MCP connection cannot become valid again after rework.
                conn.execute("UPDATE tasks SET status='pending',result='',artifact='',quality_verdict='',attempt=attempt+1,updated_at=? WHERE id=?",(now(),t['id']))
                self.execution.invalidate_task(conn,t['id']);self.local_execution.invalidate_task(conn,t['id']);self.provider_execution.invalidate_task(conn,t['id']);invalidate_worktree(conn,t['id']);self._retire_dynamic(conn,t['id'],reason='rework')
                self.event(conn,t['run_id'],t['id'],'rework_reset',{'from':t['status'],'previous_attempt':t['attempt'],'note':result,'previous_verdict':t['quality_verdict']})
            self.event(conn,task['run_id'],task_id,'rework',{'target':target,'reset_steps':sorted(affected),'note':result})
            return 'pending'
        if action=="start" and old=="pending" and is_ready:new="running";attempt+=1
        elif action=="submit" and old=="running":
            if spec.get("quality_gate"):
                if not is_ready:raise ValueError("Quality review blocked: another check requires rework")
                if verdict not in ("pass","changes_required"):raise ValueError("Quality-gate report requires pass or changes_required")
                quality=verdict
                new="done" if verdict=="pass" else "failed"
            else:new="awaiting_approval" if spec["approval"] else "done"
            new_result=result;new_artifact=artifact
        elif action=="approve" and old=="awaiting_approval":new="done"
        elif action=="reject" and old=="awaiting_approval":new="failed"
        elif action=="fail" and old=="running":new="failed"
        elif action=="retry" and old in ("failed","cancelled"):
            if quality=="changes_required":raise ValueError("Rejected quality gate requires rework of the result")
            new="pending";new_result="";new_artifact="";quality=""
        elif action=="cancel" and old in ("pending","running","awaiting_approval"):new="cancelled"
        elif action=="skip" and old=="pending" and is_ready and spec["optional"]:
            new="skipped";new_result=result
        if new is None:raise ValueError("Transition is not allowed"+(": unfinished dependencies "+", ".join(blockers) if blockers else ""))
        conn.execute("UPDATE tasks SET status=?,result=?,artifact=?,attempt=?,quality_verdict=?,updated_at=? WHERE id=?",
                     (new,new_result,new_artifact,attempt,quality,now(),task_id))
        self.execution.invalidate_task(conn,task_id)
        self.local_execution.invalidate_task(conn,task_id)
        self.provider_execution.invalidate_task(conn,task_id)
        invalidate_worktree(conn,task_id)
        self.event(conn,task["run_id"],task_id,action,{"from":old,"to":new,"note":result,"artifact":artifact,"attempt":attempt,"verdict":quality})
        if new in ("done","awaiting_approval","failed","cancelled","skipped"):self._retire_dynamic(conn,task_id,reason="parent task "+new)
        return new

    def lifecycle_snapshot(self):
        with self.connection() as conn:return lifecycle_report(conn)

    def label_turn(self,agent_id,turn_id,title):
        from .codex_monitor import uuid_or_none
        if not uuid_or_none(agent_id) or not uuid_or_none(turn_id):
            raise ValueError("Некорректный идентификатор запуска")
        if not isinstance(title,str) or len(title)>180 or not title.isprintable():
            raise ValueError("Введите до 180 символов в одну строку")
        with self.connection(True) as conn:
            if title.strip():
                conn.execute("INSERT OR REPLACE INTO monitor_labels VALUES (?,?,?)",(agent_id,turn_id,title.strip()))
            else:
                conn.execute("DELETE FROM monitor_labels WHERE agent_id=? AND turn_id=?",(agent_id,turn_id))
        return {"saved":bool(title.strip())}

    def live_snapshot(self):
        from .live import snapshot
        with self.connection() as conn:
            projects=[dict(r) for r in conn.execute("SELECT id,name,path FROM projects WHERE path IS NOT NULL ORDER BY name")]
            settings=workspace.load(conn)
            monitors=settings["monitors"]
        tracked=[p for p in projects if p["id"] not in settings["excluded_projects"]]
        result=snapshot(tracked,include_claude=monitors["claude"],include_codex=monitors["codex"])
        if monitors["codex"]:
            with self.connection() as conn:
                for project in result.get("projects",[]):
                    for session in project["sessions"]:
                        if session["provider"]!="Codex":continue
                        for agent in session["agents"]:
                            if not agent.get("turn_id"):continue
                            row=conn.execute("SELECT title FROM monitor_labels WHERE agent_id=? AND turn_id=?",
                                             (agent["id"],agent["turn_id"])).fetchone()
                            if row:agent["task_label"]=row[0]
        result["registered_projects"]=len(projects)
        result["excluded_projects"]=len(projects)-len(tracked)
        return result

    def state(self):
        with self.connection() as conn:
            conn.execute("BEGIN")
            settings=workspace.load(conn)
            from .source_catalog import rows as source_rows
            agent_sources,workspace_agents=source_rows(conn)
            agents=[dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY scope,provider,name")]
            for a in agents+workspace_agents:
                a["delegation"]=delegation_status(a["provider"],a.get("tools", ""))
            projects=[dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY name,id")]
            workflows=[json.loads(r["definition"]) for r in conn.execute("SELECT definition FROM workflows ORDER BY name")]
            runs=[]
            for row in conn.execute("SELECT id,project_id,workflow_id,title,created_at,snapshot FROM runs ORDER BY created_at DESC,id"):
                run=dict(row);run["orchestration"]=json.loads(run.pop("snapshot")).get("orchestration");tasks=[]
                all_tasks=conn.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal",(run["id"],)).fetchall()
                for task in all_tasks:
                    t=dict(task);t["spec"]=json.loads(t["spec"])
                    t["ready"],t["blockers"]=self.readiness(task,all_tasks)
                    tasks.append(t)
                run["tasks"]=tasks
                run["complete"]=sum(t["status"] in DONE for t in tasks)
                run["total"]=len(tasks);run["local_budget"]=local_budget(conn,run["id"]);run["dispatcher"]=dispatch_summary(conn,run["id"]);run["provider_auto"]=provider_auto_summary(conn,run["id"]);runs.append(run)
            events=[]
            for row in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 100"):
                event=dict(row);event["detail"]=json.loads(event["detail"]);events.append(event)
            dynamic_agents=[]
            for row in conn.execute("SELECT * FROM dynamic_agents ORDER BY created_at,id"):
                r=dict(row)
                for k in ("spec","caps","model_meta"):r[k]=json.loads(r[k])
                dynamic_agents.append(r)
            handoffs=[dict(r) for r in conn.execute("SELECT id,task_id,role,provider,created_at FROM handoffs ORDER BY created_at DESC,id LIMIT 200")]
            jobs=[public_job(r) for r in conn.execute("SELECT * FROM execution_jobs ORDER BY created_at DESC,id LIMIT 200")]
            provider_jobs=[public_provider_job(r) for r in conn.execute("SELECT * FROM provider_jobs ORDER BY created_at DESC,id LIMIT 200")]
            worktree_bindings=[dict(r) for r in conn.execute("SELECT id,task_id,run_id,role,status,task_epoch FROM worktree_bindings ORDER BY created_at DESC,id LIMIT 200")]
            local_jobs=[public_local_job(r) for r in conn.execute("SELECT j.*,a.created_at adopted_at FROM local_jobs j LEFT JOIN local_adoptions a ON a.job_id=j.id ORDER BY j.created_at DESC,j.id LIMIT 200")]
            conn.rollback()
        return {"workspace":settings,"builtin_roles":workspace.BUILTIN_ROLES,"agent_sources":agent_sources,"workspace_agents":workspace_agents,"execution_jobs":jobs,"local_jobs":local_jobs,"provider_jobs":provider_jobs,"worktree_bindings":worktree_bindings,"dynamic_agents":dynamic_agents,"handoffs":handoffs,"agents":agents,"projects":projects,"workflows":workflows,"runs":runs,"events":events,
                "mode":"manual","usage":None,"version":__version__.replace("a","-alpha.",1)}
