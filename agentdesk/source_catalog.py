"""Portable, explicit metadata-only agent catalog independent of FLOW imports."""
from __future__ import annotations
from pathlib import Path
import os
from .workspace import directory
from .registry import parse_definition
from .doctor import fingerprint

MAX_SOURCES=12
MAX_DEFINITIONS=100
SCHEMA_SOURCES="""CREATE TABLE IF NOT EXISTS workspace_agent_sources(
 id TEXT PRIMARY KEY,provider TEXT NOT NULL,folder TEXT NOT NULL,scope TEXT NOT NULL,
 updated_at TEXT NOT NULL, UNIQUE(provider,folder,scope))"""
SCHEMA_ENTRIES="""CREATE TABLE IF NOT EXISTS workspace_agent_entries(
 source_id TEXT NOT NULL REFERENCES workspace_agent_sources(id), name TEXT NOT NULL,
 scope TEXT NOT NULL,provider TEXT NOT NULL,description TEXT NOT NULL,model TEXT NOT NULL,
 tools TEXT NOT NULL,source_path TEXT NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(source_id,name))"""

def initialize(conn):
    conn.execute(SCHEMA_SOURCES)
    conn.execute(SCHEMA_ENTRIES)

def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM workspace_agent_sources ORDER BY provider,folder")], [dict(r) for r in conn.execute("SELECT * FROM workspace_agent_entries ORDER BY provider,scope,name")]

def preview(store,path,provider,project_id=""):
    if provider not in ("claude","codex"):raise ValueError("Choose Claude Code or Codex")
    root=directory(path)
    if root==Path(root.anchor) or root==Path.home().resolve():raise ValueError("Select a dedicated agent definitions folder")
    scope=""
    if project_id:
        with store.connection() as conn:
            p=conn.execute("SELECT path FROM projects WHERE id=?",(project_id,)).fetchone()
        if p is None or not p["path"]:raise ValueError("Select a registered folder-backed project")
        scope=p["path"]
    suffix=".md" if provider=="claude" else ".toml"
    entries=[];errors=[];count=0
    with os.scandir(root) as iterator:
        for index,e in enumerate(iterator):
            if index>=1000:raise ValueError("Source folder entry limit reached")
            if e.name.startswith(".") or not e.name.endswith(suffix):continue
            count+=1
            if count>MAX_DEFINITIONS:raise ValueError("Source definition limit reached")
            if not e.is_file(follow_symlinks=False):
                errors.append(e.name+": choose original file; aliases are not imported")
                continue
            try:entries.append(parse_definition(root/e.name,provider,scope).as_dict())
            except (ValueError,OSError,UnicodeError) as exc:errors.append(e.name+": "+str(exc)[:160])
    entries.sort(key=lambda r:r["name"])
    bundle={"path":str(root),"provider":provider,"project_id":project_id,"scope":scope,"definitions":entries}
    return {"path":str(root),"provider":provider,"project_id":project_id,"scope":scope,
            "count":len(entries),"names":[r["name"] for r in entries],"warnings":errors,
            "fingerprint":fingerprint(bundle) if entries and not errors else None},bundle

def apply(store,path,provider,project_id,expected):
    from .store import now,uid
    report,bundle=preview(store,path,provider,project_id)
    if not report["fingerprint"] or report["fingerprint"]!=expected:raise ValueError("Source preview changed or invalid; inspect again")
    with store.connection(True) as conn:
        old=conn.execute("SELECT id FROM workspace_agent_sources WHERE provider=? AND folder=? AND scope=?",(provider,bundle["path"],bundle["scope"])).fetchone()
        if old is not None:sid=old["id"]
        else:
            if conn.execute("SELECT count(*) FROM workspace_agent_sources").fetchone()[0]>=MAX_SOURCES:raise ValueError("Agent source limit reached")
            sid=uid()
            conn.execute("INSERT INTO workspace_agent_sources VALUES (?,?,?,?,?)",(sid,provider,bundle["path"],bundle["scope"],now()))
        conn.execute("DELETE FROM workspace_agent_entries WHERE source_id=?",(sid,))
        for r in bundle["definitions"]:
            conn.execute("INSERT INTO workspace_agent_entries VALUES (?,?,?,?,?,?,?,?,?)",(sid,r["name"],r["scope"],r["provider"],r["description"],r["model"],r["tools"],r["source_path"],r["digest"]))
        conn.execute("UPDATE workspace_agent_sources SET updated_at=? WHERE id=?",(now(),sid))
        return {"source_id":sid,"definitions":len(bundle["definitions"]),"registered":False}
