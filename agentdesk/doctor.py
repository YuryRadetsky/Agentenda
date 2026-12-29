"""Registry diagnostics over explicit import roots. Never execute provider CLIs."""
from __future__ import annotations
import hashlib
import json
import shutil
from pathlib import Path
from .registry import inventory
from .workflow import import_flow

PROVIDERS=("claude","codex")

def config_paths(team,projects_root,flow,claude_global,codex_global):
    # The source directories are selected by the local operator; the UI
    # cannot supply arbitrary paths. Preserve the installation paths for
    # symlink diagnostics, but canonicalize the expected source checkout.
    return {"team":str(Path(team).expanduser().resolve(strict=True)),
        "projects_root":str(Path(projects_root).expanduser().resolve(strict=True)),
        "flow":str(Path(flow).expanduser().resolve(strict=True)),
        "claude_global":str(Path(claude_global).expanduser().absolute()),
        "codex_global":str(Path(codex_global).expanduser().absolute())}

def key(agent):return (agent["scope"],agent["provider"],agent["name"])
def fingerprint(bundle):
    raw=json.dumps(bundle,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()

def inspect_sources(config):
    definitions,projects,warnings=inventory(Path(config["team"]),Path(config["projects_root"]),Path(config["codex_global"]))
    workflow=import_flow(Path(config["flow"]))
    # The digest covers complete definition files, but no prompt body is stored.
    return {"definitions":definitions,"projects":projects,"workflow":workflow,"warnings":warnings}

def registration(agent,config):
    expected=Path(agent["source_path"])
    if agent["scope"]:
        target=Path(agent["scope"])/("."+agent["provider"])/"agents"/expected.name
    elif agent["provider"]=="claude":
        target=Path(config["claude_global"])/expected.name
    else:target=Path(config["codex_global"])/expected.name
    try:
        # Never read a different registration target; only compare its path.
        if not target.exists():
            return "broken_link" if target.is_symlink() else "missing"
        return "registered" if target.resolve(strict=True)==expected.resolve(strict=True) and target.is_file() else "different_target"
    except (OSError,RuntimeError):return "unverified"

def compare(old_agents,old_projects,config):
    try:bundle=inspect_sources(config)
    except (ValueError,OSError) as exc:
        return {"configured":True,"blocked":True,"warnings":[str(exc)[:300]],"entries":[],"changes":[],"fingerprint":None,"provider_tools":{p:bool(shutil.which(p)) for p in PROVIDERS}},None
    current={key(r):r for r in bundle["definitions"]};old={key(r):r for r in old_agents}
    entries=[];changes=[]
    for k,row in sorted(old.items()):
        latest=current.get(k)
        status="missing" if latest is None else "current" if row==latest else "changed"
        reg=registration(row,config) if latest is not None else "unverified"
        entry={"scope":row["scope"],"provider":row["provider"],"name":row["name"],
            "status":status,"registration":reg,"model":row["model"]}
        entries.append(entry)
        if status!="current":changes.append(entry)
    for k,row in sorted(current.items()):
        if k not in old:changes.append({"scope":row["scope"],"provider":row["provider"],"name":row["name"],"status":"added","registration":registration(row,config)})
    prior_paths={r["path"] for r in old_projects if r["path"]}
    new_paths={r["path"] for r in bundle["projects"]}
    project_changes={"added":sorted(new_paths-prior_paths),"missing":sorted(prior_paths-new_paths)}
    return {"configured":True,"blocked":bool(bundle["warnings"]),"warnings":bundle["warnings"],"entries":entries,
        "changes":changes,"project_changes":project_changes,"fingerprint":None if bundle["warnings"] else fingerprint(bundle),
        "provider_tools":{p:bool(shutil.which(p)) for p in PROVIDERS}},bundle

def effective(agents,scope,provider,role):
    if provider not in PROVIDERS:raise ValueError("Unknown provider")
    matching=[a for a in agents if a["provider"]==provider and a["name"]==role]
    override=next((a for a in matching if scope and a["scope"]==scope),None)
    return override or next((a for a in matching if not a["scope"]),None)
