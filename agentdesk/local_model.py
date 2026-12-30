"""Installed Ollama models for code tasks: Codex edits the copy, the model runs on this Mac.

A missing, replaced or remote model stops the task; nothing falls back to the cloud.
"""
from __future__ import annotations
from .local_planner import LocalPlanner
from .provider_transport import MODEL_NAME


def models():
    """Verified local models that can call tools, which editing files requires."""
    result=[]
    for m in LocalPlanner().request('/api/tags').get('models') or []:
        if not isinstance(m,dict) or m.get('remote_host') or m.get('remote_model'):continue
        name=m.get('name');digest=m.get('digest');size=m.get('size');can=m.get('capabilities') or []
        if (isinstance(name,str) and MODEL_NAME.fullmatch(name) and isinstance(digest,str) and digest
                and type(size) is int and 'tools' in can and 'completion' in can):
            result.append({'name':name,'digest':digest,'size':size})
    return result


def available():
    try:found=models()
    except (ValueError,OSError):found=[]
    return {'models':[{k:m[k] for k in ('name','size')} for m in found]}


def discovery(base,name):
    """Wrap Codex discovery; every later check pins the model seen first."""
    if name is None:return base
    pinned=[]
    def discover(provider):
        found=next((m for m in models() if m['name']==name),None)
        if found is None:raise ValueError('Chosen local model is not installed or cannot edit files; no cloud fallback')
        if not pinned:pinned.append(found['digest'])
        if pinned[0]!=found['digest']:raise ValueError('Local model changed since approval; review it again')
        return base(provider)|{'local_model':{'name':name,'digest':found['digest']}}
    return discover
