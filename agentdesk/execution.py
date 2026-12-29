"""Durable, bounded execution queue. Alpha.4 runs only synthetic jobs.

No user instruction, provider prompt, file path, subprocess or network call is
passed to the simulator. The job result is separate from task completion.
"""
from __future__ import annotations
import json
import logging
import time
import threading
import uuid

MAX_RUNNING = 2
MAX_PER_RUN = 30
MAX_ATTEMPTS = 2
LEASE_SECONDS = 5
SIMULATION_SECONDS = 1.0
ACTIVE = ("planned", "queued", "running")
SCHEMA = """
CREATE TABLE IF NOT EXISTS execution_jobs(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
 task_id TEXT NOT NULL REFERENCES tasks(id), task_epoch INTEGER NOT NULL,
 task_status TEXT NOT NULL, role TEXT NOT NULL, scenario TEXT NOT NULL
 CHECK(scenario IN ('success','fail_once','timeout_once')),
 status TEXT NOT NULL CHECK(status IN ('planned','queued','running','succeeded','failed','cancelled')),
 attempt INTEGER NOT NULL DEFAULT 0, fence TEXT NOT NULL DEFAULT '',
 lease_until REAL NOT NULL DEFAULT 0, not_before REAL NOT NULL DEFAULT 0,
 result TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS execution_task_active ON execution_jobs(task_id)
 WHERE status IN ('planned','queued','running');
CREATE INDEX IF NOT EXISTS execution_queue ON execution_jobs(status,not_before,created_at);
"""

class Execution:
    def __init__(self, store, clock=time.time):
        self.store = store
        self.clock = clock

    def _event(self, conn, job, action, note=""):
        actor="simulator" if action in ("running","retry","failed","succeeded") else "local-owner"
        self.store.event(conn, job["run_id"], job["task_id"], "execution_"+action,
                         {"job_id":job["id"], "attempt":job["attempt"], "note":note, "mode":"simulation"}, actor=actor)

    @staticmethod
    def _row(conn, job_id):
        row = conn.execute("SELECT * FROM execution_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown execution job")
        return row

    def _current(self, conn, job):
        try:
            task, epoch = self.store._active_epoch(conn, job["task_id"])
        except ValueError:
            return False
        return epoch == job["task_epoch"] and task["status"] == job["task_status"]

    def plan(self, task_id, role, scenario="success"):
        from .store import now, uid
        if not isinstance(role,str) or scenario not in ("success","fail_once","timeout_once"):
            raise ValueError("Unknown simulation role or scenario")
        with self.store.connection(True) as conn:
            task, epoch = self.store._active_epoch(conn, task_id)
            if json.loads(task["spec"]).get("adaptive") or conn.execute("SELECT 1 FROM adaptive_routes WHERE run_id=?",(task["run_id"],)).fetchone():raise ValueError("Use the approved adaptive route controls")
            from .provider_execution import active_for
            if active_for(conn,task_id):raise ValueError("Task already has an active provider plan")
            project = conn.execute("SELECT p.path FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?", (task["run_id"],)).fetchone()
            if project["path"] is not None:
                raise ValueError("Simulation is limited to virtual projects; no real project execution")
            if role in ("owner","main-session") or role not in json.loads(task["spec"])["roles"]:
                raise ValueError("Simulation requires an assigned specialist")
            if conn.execute("SELECT 1 FROM local_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchone():raise ValueError("Task already has an active local plan")
            if conn.execute("SELECT 1 FROM execution_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchone():
                raise ValueError("Task already has an active execution plan")
            if conn.execute("SELECT COUNT(*) FROM execution_jobs WHERE run_id=?",(task["run_id"],)).fetchone()[0] >= MAX_PER_RUN:
                raise ValueError("Run simulation plan limit reached")
            job_id=uid()
            conn.execute("""INSERT INTO execution_jobs
                (id,run_id,task_id,task_epoch,task_status,role,scenario,status,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,'planned',?,?)""",
                (job_id,task["run_id"],task_id,epoch,task["status"],role,scenario,now(),now()))
            job=self._row(conn,job_id)
            self._event(conn,job,"planned","Simulation only; separate approval required")
            return public(job)

    def action(self, job_id, action):
        from .store import now
        with self.store.connection(True) as conn:
            job = self._row(conn,job_id)
            if action=="approve" and job["status"]=="planned":
                if not self._current(conn,job):
                    raise ValueError("Task changed since planning")
                from .provider_execution import active_for
                if active_for(conn,job["task_id"]):raise ValueError("Task already has an active provider plan")
                conn.execute("UPDATE execution_jobs SET status='queued',not_before=?,updated_at=? WHERE id=?",
                             (self.clock(),now(),job_id))
                self._event(conn,job,"queued","Owner approved one bounded simulation")
            elif action=="cancel" and job["status"] in ACTIVE:
                self._cancel(conn,job,"Owner cancelled")
            else:
                raise ValueError("Execution transition not allowed")
            return public(self._row(conn,job_id))

    def _cancel(self,conn,job,reason):
        from .store import now
        conn.execute("UPDATE execution_jobs SET status='cancelled',fence='',lease_until=0,result=?,updated_at=? WHERE id=?",
                    (reason,now(),job["id"]))
        self._event(conn,job,"cancelled",reason)

    def invalidate_task(self,conn,task_id):
        for job in conn.execute("SELECT * FROM execution_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchall():
            self._cancel(conn,job,"Manual task state changed; plan is no longer current")

    def _retry_or_fail(self,conn,job,reason):
        from .store import now
        retry = job["attempt"] < MAX_ATTEMPTS
        status = "queued" if retry else "failed"
        conn.execute("""UPDATE execution_jobs SET status=?,fence='',lease_until=0,not_before=?,result=?,updated_at=? WHERE id=?""",
                     (status,self.clock()+0.5,reason,now(),job["id"]))
        self._event(conn,job,"retry" if retry else "failed",reason)

    def claim(self):
        from .store import now
        with self.store.connection(True) as conn:
            stamp=self.clock()
            for job in conn.execute("SELECT * FROM execution_jobs WHERE status='running' AND lease_until<=?",(stamp,)).fetchall():
                if self._current(conn,job):
                    self._retry_or_fail(conn,job,"Lease expired; interrupted/timeout simulation")
                else:
                    self._cancel(conn,job,"Task no longer current")
            if conn.execute("SELECT COUNT(*) FROM execution_jobs WHERE status='running'").fetchone()[0]>=MAX_RUNNING:
                return None
            for job in conn.execute("SELECT * FROM execution_jobs WHERE status='queued' AND not_before<=? ORDER BY created_at,id",(stamp,)).fetchall():
                if not self._current(conn,job):
                    self._cancel(conn,job,"Task no longer current")
                    continue
                fence=uuid.uuid4().hex
                conn.execute("""UPDATE execution_jobs SET status='running',attempt=attempt+1,fence=?,lease_until=?,result='',updated_at=? WHERE id=?""",
                             (fence,stamp+LEASE_SECONDS,now(),job["id"]))
                claimed=self._row(conn,job["id"])
                self._event(conn,claimed,"running","Synthetic worker claimed a lease")
                return dict(claimed)
        return None

    def finish(self,job_id,fence,success):
        from .store import now
        with self.store.connection(True) as conn:
            job=self._row(conn,job_id)
            if job["status"]!="running" or job["fence"]!=fence or job["lease_until"]<=self.clock():
                return False
            if not self._current(conn,job):
                self._cancel(conn,job,"Task no longer current")
                return False
            if not success:
                self._retry_or_fail(conn,job,"Intentional synthetic failure")
                return True
            result="SIMULATION ONLY: queue worker completed; no AI or project work was performed."
            conn.execute("UPDATE execution_jobs SET status='succeeded',fence='',lease_until=0,result=?,updated_at=? WHERE id=?",
                         (result,now(),job_id))
            self._event(conn,job,"succeeded",result)
            return True

    def simulate(self,job,stop):
        if job["scenario"]=="timeout_once" and job["attempt"]==1:
            stop.wait(LEASE_SECONDS+0.1)
            # Recovery is handled by claim(), never by a stale worker.
            return
        if stop.wait(SIMULATION_SECONDS):
            return
        success=not(job["scenario"]=="fail_once" and job["attempt"]==1)
        self.finish(job["id"],job["fence"],success)

def public(row):
    return {k:row[k] for k in row.keys() if k!="fence"} | {"mode":"simulation","max_attempts":MAX_ATTEMPTS}

class Simulator:
    """Two bounded worker threads; database lease arbitrates across processes."""
    def __init__(self,execution):
        self.execution=execution
        self.stop_event=threading.Event()
        self.threads=[threading.Thread(target=self.worker,name=f"agentdesk-sim-{i}",daemon=True) for i in range(MAX_RUNNING)]

    def start(self):
        for thread in self.threads:thread.start()

    def stop(self):
        self.stop_event.set()
        for thread in self.threads:
            if thread.is_alive():thread.join(timeout=2)

    def worker(self):
        while not self.stop_event.is_set():
            try:
                job=self.execution.claim()
                if job:
                    self.execution.simulate(job,self.stop_event)
                else:self.stop_event.wait(0.25)
            except Exception:
                logging.warning("Synthetic worker iteration failed; lease will expire")
                # A database failure leaves an expiring lease. No unbounded tight loop.
                self.stop_event.wait(1)
