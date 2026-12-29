"""Bounded watcher for direct project folders in the explicitly imported root."""
from __future__ import annotations
import os
import threading
from pathlib import Path

MAX_PROJECTS=200
MAX_ENTRIES=1000
INTERVAL_SECONDS=10

def scan_root(root):
    root=Path(root)
    if not root.is_absolute() or root.is_symlink() or root.resolve(strict=True)!=root or not root.is_dir():
        raise ValueError("Configured project root is missing or aliased")
    rows=[]
    with os.scandir(root) as iterator:
        for i,entry in enumerate(iterator):
            if i>=MAX_ENTRIES:raise ValueError("Project root entry limit reached; no changes applied")
            if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False):continue
            if len(rows)>=MAX_PROJECTS:raise ValueError("Project folder limit reached; no changes applied")
            if not 0<len(entry.name)<=120 or not all(c.isprintable() for c in entry.name):continue
            rows.append({"name":entry.name,"path":str(root/entry.name)})
    return sorted(rows,key=lambda x:x["path"])

class Discovery:
    def __init__(self,store):
        self.store=store
        self.lock=threading.Lock()
        self.stopped=threading.Event()
        self.report={"configured":False,"checked_at":None,"new":0,"missing":[],"error":None}
        self.thread=threading.Thread(target=self.worker,name="agentdesk-project-discovery",daemon=True)
    def snapshot(self):
        # Replace the entire report on scan, so readers never see partial state.
        return dict(self.report)
    def scan(self,manual=False):
        from .store import now
        with self.lock:
            try:self.report=self.store.discover_project_folders(manual=manual)
            except (ValueError,OSError) as exc:self.report={"configured":True,"checked_at":now(),"new":0,"missing":[],"error":str(exc)[:180]}
            except Exception:
                self.report={"configured":True,"checked_at":now(),"new":0,"missing":[],"error":"Local catalog check failed"}
            return self.snapshot()
    def worker(self):
        while not self.stopped.is_set():
            self.scan()
            self.stopped.wait(INTERVAL_SECONDS)
    def start(self):self.thread.start()
    def stop(self):
        self.stopped.set()
        if self.thread.is_alive():self.thread.join(timeout=2)
