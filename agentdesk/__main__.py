from __future__ import annotations
import argparse
import json
from pathlib import Path
from . import __version__
from .registry import inventory
from .workflow import import_flow
from .store import Store
from .workspace import default_db
from .doctor import config_paths,inspect_sources

def main(argv=None):
    cli=argparse.ArgumentParser(description="Agentenda local workflow workspace")
    cli.add_argument("--version",action="version",version=f"Agentenda {__version__}")
    cli.add_argument("--db",type=Path,default=default_db())
    sub=cli.add_subparsers(dest="command",required=True)
    imp=sub.add_parser("import-inventory",help="Read metadata, no agent execution or project edits")
    imp.add_argument("--team",required=True,type=Path)
    imp.add_argument("--projects",required=True,type=Path)
    imp.add_argument("--flow",required=True,type=Path)
    imp.add_argument("--claude-global",type=Path,default=Path.home()/".claude"/"agents")
    imp.add_argument("--codex-global",type=Path,default=Path.home()/".codex"/"agents")
    sub.add_parser("doctor")
    handoff=sub.add_parser("handoff");handoff.add_argument("task_id");handoff.add_argument("--provider",required=True,choices=["claude","codex","manual"]);handoff.add_argument("--role",required=True);handoff.add_argument("--constraints",default="")
    serve=sub.add_parser("serve");serve.add_argument("--port",type=int,default=8765);serve.add_argument("--open",action="store_true",help="Open the local dashboard in the default browser")
    sub.add_parser("state")
    backup=sub.add_parser("backup",help="Verify and save a consistent snapshot to a new file")
    backup.add_argument("--output",required=True,type=Path)
    restore=sub.add_parser("restore",help="Verify a standalone backup and recover to a separate new file")
    restore.add_argument("--backup",required=True,type=Path)
    restore.add_argument("--target",required=True,type=Path)
    mcp=sub.add_parser("mcp",help="Scoped local MCP; read-only unless explicitly enabled")
    mcp.add_argument("--task",required=True);mcp.add_argument("--role",required=True);mcp.add_argument("--epoch",type=int)
    mcp.add_argument("--allow-reports",action="store_true");mcp.add_argument("--allow-specialists",action="store_true")
    demo=sub.add_parser("demo");demo.add_argument("--name",default="Demo · fictional project");demo.add_argument("--workflow",default="general-development")
    args=cli.parse_args(argv)
    try:
        if args.command=="import-inventory":
            config=config_paths(args.team,args.projects,args.flow,args.claude_global,args.codex_global)
            bundle=inspect_sources(config)
            if bundle["warnings"]:raise ValueError("Inventory not imported; review warnings: "+"; ".join(bundle["warnings"]))
            result=Store(args.db).import_inventory(bundle["definitions"],bundle["projects"],bundle["workflow"],config)
            print(json.dumps({**result,"warnings":bundle["warnings"]},ensure_ascii=False,indent=2))
        elif args.command=="doctor":print(json.dumps(Store(args.db).registry_preview(),ensure_ascii=False,indent=2))
        elif args.command=="handoff":print(json.dumps(Store(args.db).prepare_handoff(args.task_id,args.provider,args.role,args.constraints),ensure_ascii=False,indent=2))
        elif args.command=="mcp":
            from .mcp_adapter import serve as serve_mcp
            serve_mcp(args.db,args.task,args.role,args.allow_reports,args.allow_specialists,args.epoch)
        elif args.command=="serve":
            from .server import serve
            serve(Store(args.db),args.port,open_browser=args.open)
        elif args.command=="state":print(json.dumps(Store(args.db).state(),ensure_ascii=False,indent=2))
        elif args.command in ("backup","restore"):
            from .backup import backup,restore
            result=backup(args.db,args.output) if args.command=="backup" else restore(args.backup,args.target,live_db=args.db)
            print(json.dumps(result,ensure_ascii=False,indent=2))
        elif args.command=="demo":
            store=Store(args.db);pid=store.add_project(args.name)
            print(json.dumps({"project_id":pid,"run_id":store.start_run(pid,args.workflow,"Demo · Sample workflow")},ensure_ascii=False))
        return 0
    except (ValueError,OSError,ImportError) as exc:cli.exit(1,f"Agentenda: {exc}\n")

if __name__=="__main__":main()
