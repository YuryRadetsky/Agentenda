"""Read-only inventory of explicitly selected configuration folders."""
from __future__ import annotations
import hashlib
import os
import re
import stat
import tomllib
from pathlib import Path
from dataclasses import dataclass,asdict

MAX_FILE=64*1024
IDENT=re.compile(r"^[a-z][a-z0-9_-]{0,63}$")

@dataclass(frozen=True)
class Definition:
    scope:str
    provider:str
    name:str
    description:str
    model:str
    tools:str
    source_path:str
    digest:str
    def as_dict(self): return asdict(self)

def delegation_status(provider, tools):
    """Interpret only declared Claude tool metadata, never runtime authority."""
    if provider != "claude":
        return "unverified"
    fields = dict(part.split(": ", 1) for part in tools.split("; ") if ": " in part)
    def contains_agent(value):
        return bool(re.search(r"(?:^|[,\s\[])\s*(?:Agent|Task)(?:\s*\(|[,\s\]]|$)", value))
    if contains_agent(fields.get("disallowedTools", "")):
        return "blocked"
    if "tools" not in fields:
        return "inherited"
    allowed = fields["tools"]
    if contains_agent(allowed):
        return "declared"
    # Ambiguous YAML/serialized values aren't a reliable allowlist.
    if re.fullmatch(r"[A-Za-z0-9_,. \[\]*-]+", allowed) and "*" not in allowed:
        return "blocked"
    return "unverified"


def read_config(path:Path):
    # Explicit file inventory only; don't follow aliases or read credentials.
    meta=path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_size>MAX_FILE:
        raise ValueError(f"Unsupported definition file: {path.name}")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        meta=os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_size>MAX_FILE:raise ValueError("Definition changed or exceeds size cap")
        raw=stream.read(MAX_FILE+1)
    if len(raw)>MAX_FILE:raise ValueError("Definition exceeds size cap")
    return raw.decode("utf-8"),hashlib.sha256(raw).hexdigest()

def frontmatter(text):
    lines=text.splitlines()
    if not lines or lines[0].strip()!="---":raise ValueError("Missing YAML frontmatter")
    fields={}
    for line in lines[1:]:
        if line.strip()=="---":return fields
        if not line or line.startswith((" ","\t","#")) or ":" not in line:continue
        key,value=line.split(":",1)
        if key in ("name","description","model","tools","disallowedTools","permissionMode"):
            if key in fields:raise ValueError("Duplicate metadata field")
            fields[key]=value.strip().strip('"').strip("'")
    raise ValueError("Unclosed frontmatter")

def parse_definition(path:Path,provider,scope):
    text,digest=read_config(path)
    if provider=="claude": fields=frontmatter(text)
    elif provider=="codex":fields=tomllib.loads(text)
    else: raise ValueError("Unknown provider")
    name=fields.get("name",path.stem)
    if not isinstance(name,str) or not IDENT.fullmatch(name) or name!=path.stem:
        raise ValueError(f"Invalid or mismatched agent name: {path.name}")
    description=fields.get("description","")
    model=fields.get("model","inherit")
    if not isinstance(description,str) or len(description)>3000:raise ValueError("Unsupported description")
    if not isinstance(model,str) or len(model)>128:raise ValueError("Unsupported model")
    tools=[]
    for key in ("tools","disallowedTools","permissionMode","sandbox_mode"):
        if key in fields:
            value=fields[key]
            if isinstance(value,list) and all(isinstance(item,str) for item in value): value=", ".join(value)
            if isinstance(value,str):tools.append(f"{key}: {value[:500]}")
    return Definition(scope,provider,name,description,model,"; ".join(tools),str(path),digest)

def inventory(team:Path,projects_root:Path,codex_global:Path|None=None):
    team=team.expanduser().resolve(strict=True)
    projects_root=projects_root.expanduser().resolve(strict=True)
    if not team.is_dir() or not projects_root.is_dir():raise ValueError("Expected directories")
    definitions=[];projects=[];warnings=[]
    def load(folder,scope,provider,suffix):
        if not folder.exists():return
        if folder.is_symlink() or not folder.is_dir():warnings.append(f"Skipped alias: {folder.name}");return
        files=sorted(folder.glob("*"+suffix))
        if len(files)>200:raise ValueError("Too many definitions")
        for path in files:
            try:definitions.append(parse_definition(path,provider,scope).as_dict())
            except (ValueError,OSError,UnicodeError) as exc:warnings.append(f"{scope or 'global'}/{path.name}: {exc}")
    load(team,"","claude",".md")
    if codex_global is not None:load(codex_global.expanduser(),"","codex",".toml")
    folders=sorted(p for p in projects_root.iterdir() if not p.name.startswith(".") and p.is_dir() and not p.is_symlink())
    if len(folders)>200:raise ValueError("Too many project folders")
    for folder in folders:
        path=str(folder.resolve())
        projects.append({"name":folder.name,"path":path})
        for provider,suffix in (("claude",".md"),("codex",".toml")):
            config=folder/("."+provider)
            if config.is_symlink():warnings.append(f"{folder.name}: skipped linked configuration");continue
            load(config/"agents",path,provider,suffix)
    return definitions,projects,warnings
