"""Bounded temporary agent specifications; not execution authority."""
from __future__ import annotations
import re
from .handoff import CREDENTIAL

ALLOWED={"read_context","propose_result","propose_child"}
MAX_DEPTH=2
MAX_PER_RUN=6
MAX_CHILDREN=2
MAX_AGENT_BUDGET=2000
MAX_RUN_BUDGET=6000
NAME=re.compile(r"^[a-z][a-z0-9-]{2,47}$")

def text(value,label,limit):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:
        raise ValueError(f"{label}: expected nonblank text, max {limit}")
    if CREDENTIAL.search(value):raise ValueError("Possible credential; remove it from the proposal")
    return value.strip()

def specification(value):
    required={"name","description","instructions","expected_result"}
    if not isinstance(value,dict) or set(value)!=required:raise ValueError("Invalid proposed agent fields")
    name=value["name"]
    if not isinstance(name,str) or not NAME.fullmatch(name) or CREDENTIAL.search(name):raise ValueError("Temporary agent name must be a short kebab-case name")
    return {"name":name,"description":text(value["description"],"Description",600),
            "instructions":text(value["instructions"],"Instructions",2000),
            "expected_result":text(value["expected_result"],"Expected result",600)}

def limits(caps,budget):
    if not isinstance(caps,list) or not caps or not all(isinstance(s,str) and s in ALLOWED for s in caps) or len(set(caps))!=len(caps):
        raise ValueError("Invalid capabilities; no shell, edits, external actions or spending")
    if type(budget) is not int or not 1<=budget<=MAX_AGENT_BUDGET:
        raise ValueError(f"Planning budget must be 1..{MAX_AGENT_BUDGET} nominal tokens")
    return sorted(caps),budget

def verify_child(parent_caps,child_caps):
    if "propose_child" not in parent_caps or not set(child_caps)<=set(parent_caps):
        raise ValueError("Child cannot expand parent capabilities")
