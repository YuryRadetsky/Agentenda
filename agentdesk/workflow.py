"""Explicit, validated normalization of the existing 13-stage app workflow."""
from __future__ import annotations
import hashlib
import re
from pathlib import Path
from .registry import read_config

# FLOW.md is source material, not executable instructions. The dependency
# mapping is intentional and code-reviewed; unknown rows fail closed.
DEPENDENCIES={
 1:[],2:[],3:["1"],4:["2","3"],5:["4"],6:["5"],7:["6"],
 8:["7"],9:["8-review","8-test"],10:["9"],11:["10"],12:["11"],13:["12-release"]
}
APPROVALS={4,5,13}

def validate_workflow(steps):
    if not isinstance(steps,list) or not 1<=len(steps)<=100:raise ValueError("Invalid workflow size")
    seen=set()
    for step in steps:
        key=step["key"]
        if not isinstance(key,str) or not re.fullmatch(r"[a-z0-9-]{1,32}",key) or key in seen:
            raise ValueError("Duplicate/invalid step key")
        seen.add(key)
        if not isinstance(step["dependencies"],list) or len(set(step["dependencies"]))!=len(step["dependencies"]):raise ValueError("Invalid dependencies")
        if type(step["approval"]) is not bool or type(step["optional"]) is not bool:raise ValueError("Invalid flags")
        if step["approval"] and step["optional"]:raise ValueError("Approval step cannot be skipped")
    for step in steps:
        if not set(step["dependencies"])<=seen or step["key"] in step["dependencies"]:raise ValueError("Unknown/self dependency")
    done=set()
    while len(done)<len(steps):
        ready={s["key"] for s in steps if s["key"] not in done and set(s["dependencies"])<=done}
        if not ready:raise ValueError("Cyclic workflow")
        done|=ready
    return steps

def import_flow(path:Path):
    text,digest=read_config(path.expanduser().resolve(strict=True))
    rows={}
    for line in text.splitlines():
        if not re.match(r"^\|\s*\d+\.\s",line):continue
        cells=[c.strip() for c in line.strip("|").split("|")]
        if len(cells)!=4:raise ValueError("Invalid FLOW table")
        match=re.fullmatch(r"(\d+)\.\s*(.+)",cells[0])
        if not match:raise ValueError("Invalid step")
        number=int(match[1])
        if number in rows:raise ValueError("Duplicate stage")
        roles=re.findall(r"`([a-z][a-z0-9_-]+)`",cells[1])
        if number==7:roles=["main-session",*roles]
        if not roles:raise ValueError("Missing roles")
        rows[number]=(match[2],roles,cells[2].replace("**",""),cells[3].strip("`"))
    if set(rows)!=set(DEPENDENCIES):raise ValueError("Expected exactly the known 13 FLOW stages; review dependency mapping")
    steps=[]
    def add(key,stage,title,roles,deliverable,artifact,deps,approval=False,optional=False):
        steps.append({"key":key,"stage":stage,"title":title,"roles":roles,"deliverable":deliverable,"artifact":artifact,
                      "dependencies":deps,"approval":approval,"optional":optional})
    for n in range(1,14):
        title,roles,deliverable,artifact=rows[n]
        if n==8:
            if set(roles)!={"code-reviewer","app-tester"}:raise ValueError("Unexpected review roles")
            for key,role,label in (("8-review","code-reviewer","Ревью кода"),("8-test","app-tester","Проверка приложения")):
                add(key,n,label,[role],deliverable,"",DEPENDENCIES[n])
        else:add(str(n),n,title,roles,deliverable,artifact,DEPENDENCIES[n],n in APPROVALS,n==6)
        if n==12:add("12-release",12,"Подтверждение выпуска",["owner"],"Владелец вручную подтверждает, что выпуск состоялся. Agentenda ничего не публикует.","",["12"],True)
    validate_workflow(steps)
    return {"id":"app-release","name":"От идеи до App Store","source_path":str(path.resolve()),"source_hash":digest,
            "stages":13,"steps":steps}
