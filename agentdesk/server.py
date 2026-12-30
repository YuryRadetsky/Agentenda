"""Loopback HTTP adapter. No shell, model execution, file serving outside assets."""
from __future__ import annotations
import errno
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from .store import Store
from . import workspace
from .execution import Simulator
from .local_execution import LocalWorker
from .provider_execution import ProviderWorker
from .worktree_web import WorktreeWeb
from .system_stats import SystemMonitor
from .discovery import Discovery

STATIC=Path(__file__).parent/"static"
MAX_BODY=20_000

def strict_pairs(items):
    out={}
    for key,value in items:
        if key in out:raise ValueError("Duplicate JSON key")
        out[key]=value
    return out

def reject_constant(value):raise ValueError("Non-finite JSON number")

DYNAMIC_ROUTE=re.compile(r"^/api/tasks/([a-f0-9]{16})/dynamic/(propose|suggest)$")
DYNAMIC_ACTION=re.compile(r"^/api/dynamic/([a-f0-9]{16})/action$")
HANDOFF_ROUTE=re.compile(r"^/api/tasks/([a-f0-9]{16})/handoff$")
HANDOFF_READ=re.compile(r"^/api/handoffs/([a-f0-9]{16})$")
MCP_CONFIG=re.compile(r"^/api/tasks/([a-f0-9]{16})/mcp/config$")
EXEC_PLAN=re.compile(r"^/api/tasks/([a-f0-9]{16})/execution/plan$")
EXEC_ACTION=re.compile(r"^/api/execution/([a-f0-9]{16})/action$")
LOCAL_PLAN=re.compile(r"^/api/tasks/([a-f0-9]{16})/local/plan$")
LOCAL_ACTION=re.compile(r"^/api/local/([a-f0-9]{16})/action$")
LOCAL_ADOPT=re.compile(r"^/api/local/([a-f0-9]{16})/adopt$")
LOCAL_DETAIL=re.compile(r"^/api/local/([a-f0-9]{16})/detail$")
PROVIDER_PLAN=re.compile(r"^/api/tasks/([a-f0-9]{16})/provider/plan$")
PROVIDER_JOB=re.compile(r"^/api/provider/([a-f0-9]{16})/(detail|action|adopt)$")
AUTO_PROVIDER_ROUTE=re.compile(r"^/api/runs/([a-f0-9]{16})/auto-provider/(preview|start|action)$")
DISPATCH_ROUTE=re.compile(r"^/api/runs/([a-f0-9]{16})/dispatch/(start|action)$")
TASK_ROUTE=re.compile(r"^/api/tasks/([a-f0-9]{16})/transition$")

class AppServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,store,port):
        self.store=store
        self.simulator=Simulator(store.execution)
        self.local_worker=LocalWorker(store.local_execution,scheduler=store.dispatcher)
        self.provider_worker=ProviderWorker(store.provider_execution)
        self.worktree_web=WorktreeWeb(store)
        self.system_monitor=SystemMonitor(enabled=store.workspace_settings().get("system_monitor",False))
        self.discovery=Discovery(store)
        self.token=secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1",port),Handler)
        port=self.server_address[1]
        self.hosts={f"127.0.0.1:{port}",f"localhost:{port}"}
        self.origins={"http://"+host for host in self.hosts}
    def launch_url(self):
        # Every local account can reach this port, so pages never contain the
        # token. Browsers do not send the fragment in requests.
        return f"http://127.0.0.1:{self.server_address[1]}/#key={self.token}"

class Handler(BaseHTTPRequestHandler):
    server_version="Agentenda"
    def setup(self):
        super().setup();self.connection.settimeout(10)
    def log_message(self,*args):pass
    def send(self,status,data,mime="application/json; charset=utf-8"):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False).encode()
        elif isinstance(data,str):data=data.encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers();self.wfile.write(data)
    def local(self):
        if len(self.headers.get_all("Host",[]))!=1 or self.headers.get("Host","") not in self.server.hosts:
            self.send(403,{"error":"Loopback host required"});return False
        return True
    def authorized(self, *, write=False):
        tokens=self.headers.get_all("X-AgentDesk-Token",[])
        origins=self.headers.get_all("Origin",[])
        site=self.headers.get("Sec-Fetch-Site","")
        valid=(len(tokens)==1 and tokens[0].isascii() and secrets.compare_digest(tokens[0],self.server.token)
               and len(origins)<=1 and (origins[0] in self.server.origins if origins else not write)
               and site not in ("cross-site","same-site"))
        if not valid:self.send(403,{"error":"Session required; open the link Agentenda printed at startup"})
        return valid
    def do_GET(self):
        if not self.local():return
        if self.path.startswith("/api/") and not self.authorized():return
        if self.path=="/":
            self.send(200,(STATIC/"index.html").read_text(),"text/html; charset=utf-8")
        elif self.path=="/worktrees":
            self.send(200,(STATIC/"worktrees.html").read_text(),"text/html; charset=utf-8")
        elif self.path=="/adaptive":
            self.send(200,(STATIC/"adaptive.html").read_text(),"text/html; charset=utf-8")
        elif self.path in ("/app.css","/navigation.css","/app.js","/worktrees.css","/worktrees.js","/managed.css","/session.js","/i18n.js","/i18n-en.js","/adaptive.js","/adaptive.css"):
            path=STATIC/self.path[1:]
            self.send(200,path.read_bytes(),"text/css; charset=utf-8" if path.suffix==".css" else "text/javascript; charset=utf-8")
        elif self.path=="/api/state":self.send(200,{**self.server.store.state(),"project_discovery":self.server.discovery.snapshot()})
        elif self.path=="/api/lifecycle":self.send(200,self.server.store.lifecycle_snapshot())
        elif self.path=="/api/system":self.send(200,self.server.system_monitor.snapshot())
        elif self.path=="/api/registry/preview":self.send(200,self.server.store.registry_preview())
        elif (match:=HANDOFF_READ.fullmatch(self.path)):
            try:self.send(200,self.server.store.handoff(match[1]))
            except ValueError as exc:self.send(404,{"error":str(exc)})
        elif self.path=="/health":self.send(200,{"status":"ok","mode":"manual"})
        else:self.send(404,{"error":"Unknown endpoint"})
    def do_POST(self):
        if not self.local():return
        if not self.authorized(write=True):return
        if len(self.headers.get_all("Content-Type",[]))!=1 or self.headers.get("Content-Type","").split(";")[0]!="application/json" or self.headers.get_all("Transfer-Encoding",[]):
            self.send(415,{"error":"JSON Content-Length requests only"});return
        try:
            lengths=self.headers.get_all("Content-Length",[])
            if len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdigit():raise ValueError("Exactly one numeric Content-Length required")
            length=int(lengths[0])
            if not 0<length<=MAX_BODY:raise ValueError("Invalid request size")
            raw=self.rfile.read(length)
            if len(raw)!=length:raise ValueError("Incomplete request body")
            body=json.loads(raw.decode("utf-8"),object_pairs_hook=strict_pairs,parse_constant=reject_constant)
            if not isinstance(body,dict):raise ValueError("JSON object required")
            if self.path.startswith("/api/worktrees/"):
                result=self.server.worktree_web.action(self.path.removeprefix("/api/worktrees/"),body)
            elif self.path=="/api/projects/discover" and not body:
                result=self.server.discovery.scan(manual=True)
            elif self.path=="/api/workspace/root" and set(body)=={"path","auto"}:
                result=workspace.add_root(self.server.store,body["path"],body["auto"])
            elif self.path=="/api/workspace/project" and set(body)=={"path"}:
                result=workspace.add_single(self.server.store,body["path"])
            elif self.path=="/api/workspace/root/action" and {"root_id","action"}<=set(body)<={"root_id","action","auto"}:
                result=workspace.root_action(self.server.store,body["root_id"],body["action"],body.get("auto"))
            elif self.path=="/api/workspace/monitors" and set(body)=={"claude","codex"}:
                result=workspace.update_monitors(self.server.store,body["claude"],body["codex"])
            elif self.path=="/api/workspace/lifecycle" and set(body)=={"provider","enabled"}:
                result=workspace.update_lifecycle_capture(self.server.store,body["provider"],body["enabled"])
            elif self.path=="/api/workspace/lifecycle/preview" and set(body)=={"provider"}:
                from .lifecycle import config_preview
                result=config_preview(self.server.store.path,body["provider"])
            elif self.path=="/api/workspace/system-monitor" and set(body)=={"enabled"}:
                result=workspace.update_system_monitor(self.server.store,body["enabled"])
                self.server.system_monitor.set_enabled(result["system_monitor"])
            elif self.path=="/api/workspace/project/monitor" and set(body)=={"project_id","enabled"}:
                result=workspace.set_project_monitor(self.server.store,body["project_id"],body["enabled"])
            elif self.path=="/api/workspace/finish" and not body:
                result=workspace.finish(self.server.store)
            elif self.path=="/api/workspace/agent-source/preview" and set(body)=={"path","provider","project_id"}:
                from .source_catalog import preview
                result=preview(self.server.store,**body)[0]
            elif self.path=="/api/workspace/agent-source/apply" and set(body)=={"path","provider","project_id","expected"}:
                from .source_catalog import apply
                result=apply(self.server.store,**body)
            elif self.path=="/api/live/label" and set(body)=={"agent_id","turn_id","title"}:
                result=self.server.store.label_turn(**body)
            elif self.path=="/api/history/graph" and set(body)=={"run_id"}:
                from .history import run_graph
                result=run_graph(self.server.store,body['run_id'],self.server.worktree_web.storage,active_route=getattr(self.server.worktree_web,'route_active',None))
            elif self.path.startswith('/api/adaptive/'):
                from . import adaptive
                route=self.path.removeprefix('/api/adaptive/')
                store=self.server.store
                if route=='preview' and set(body)=={'project_id','task','budget','request_id'}:result=adaptive.web_preview(store,**body)
                elif route=='confirm' and set(body)=={'plan','approval'}:result=adaptive.confirm_web(store,**body)
                elif route=='status' and set(body)=={'run_id'}:result=adaptive.route_status(store,body['run_id'])
                elif route=='cancel' and set(body)=={'run_id'}:result=adaptive.cancel_route(store,body['run_id'])
                elif route=='list' and not body:result=adaptive.list_routes(store)
                else:raise ValueError('Invalid adaptive route request')
            elif self.path=="/api/history" and not body:
                from .history import snapshot
                result=snapshot(self.server.store,self.server.worktree_web.storage)
            elif self.path=="/api/managed-live" and not body:
                from .managed_live import snapshot
                result=snapshot(self.server.store,self.server.worktree_web.storage,
                                active_route=getattr(self.server.worktree_web,'route_active',None))
            elif self.path=="/api/sessions" or self.path.startswith("/api/sessions/"):
                from .session_transfer import web
                result=web(self.server.store,self.path.removeprefix("/api/sessions"),body)
            elif self.path=="/api/live" and not body:
                result=self.server.store.live_snapshot()
                result["system"]=self.server.system_monitor.snapshot()
            elif self.path=="/api/projects" and set(body)=={"name"}:
                result={"project_id":self.server.store.add_project(body["name"])}
            elif self.path=="/api/runs" and set(body)=={"project_id","workflow_id","title"}:
                result={"run_id":self.server.store.start_run(body["project_id"],body["workflow_id"],body["title"])}
            elif self.path=="/api/orchestration/preview" and set(body)=={"project_id","goal","kind","provider","constraints"}:
                from .orchestration import preview
                result=preview(self.server.store,**body)
            elif self.path=="/api/orchestration/create" and set(body)=={"project_id","goal","kind","provider","constraints","expected"}:
                from .orchestration import create
                result=create(self.server.store,**body)
            elif self.path=="/api/registry/refresh" and set(body)=={"fingerprint"}:
                result=self.server.store.refresh_registry(body["fingerprint"])
            elif (dynamic:=DYNAMIC_ROUTE.fullmatch(self.path)):
                common={"parent_role","caps","budget"}
                required=common|({"spec"} if dynamic[2]=="propose" else {"need"})
                if not required<=set(body)<=required|{"parent_id"}:raise ValueError("Invalid temporary role fields")
                payload=dict(body)
                if dynamic[2]=="propose":result=self.server.store.propose_dynamic(dynamic[1],**payload)
                else:result=self.server.store.suggest_dynamic(dynamic[1],**payload)
            elif (dynamic:=DYNAMIC_ACTION.fullmatch(self.path)) and "action" in body and set(body)<={"action","result"}:
                result={"status":self.server.store.dynamic_action(dynamic[1],body["action"],body.get("result",""))}
            elif (match:=HANDOFF_ROUTE.fullmatch(self.path)) and {"provider","role"}<=set(body)<={"provider","role","constraints"}:
                result=self.server.store.prepare_handoff(match[1],body["provider"],body["role"],body.get("constraints",""))
            elif (match:=MCP_CONFIG.fullmatch(self.path)) and set(body)=={"role","allow_reports","allow_specialists"}:
                from .mcp_adapter import config_preview
                result=config_preview(self.server.store.path,match[1],**body)
            elif (match:=EXEC_PLAN.fullmatch(self.path)) and set(body)=={"role","scenario"}:
                result=self.server.store.execution.plan(match[1],**body)
            elif (match:=EXEC_ACTION.fullmatch(self.path)) and set(body)=={"action"}:
                result=self.server.store.execution.action(match[1],body["action"])
            elif (match:=PROVIDER_PLAN.fullmatch(self.path)) and set(body)=={'provider','role','brief','timeout_seconds','include_dependencies'}:
                result=self.server.store.provider_execution.plan(match[1],**body)
            elif (match:=PROVIDER_JOB.fullmatch(self.path)):
                q=self.server.store.provider_execution
                if match[2]=='detail' and not body:result=q.detail(match[1])
                elif match[2]=='action' and 'action' in body and set(body)<={'action','expected'}:result=q.action(match[1],body['action'],body.get('expected',''))
                elif match[2]=='adopt' and {'report','review_note','verdict','expected_attempt'}<=set(body)<={'report','review_note','verdict','expected_attempt','approve_step'}:result=q.adopt(match[1],**body)
                else:raise ValueError('Invalid provider request')
            elif (match:=AUTO_PROVIDER_ROUTE.fullmatch(self.path)):
                auto=self.server.store.provider_auto
                if match[2]=='preview' and set(body)=={'max_calls','timeout'}:result=auto.preview(match[1],**body)
                elif match[2]=='start' and set(body)=={'max_calls','timeout','expected'}:result=auto.start(match[1],**body)
                elif match[2]=='action' and set(body)=={'action'}:result=auto.action(match[1],body['action'])
                else:raise ValueError('Invalid automatic execution grant')
            elif (match:=DISPATCH_ROUTE.fullmatch(self.path)):
                if match[2]=='start' and set(body)=={'brief','max_jobs','max_tokens','timeout_seconds'}:result=self.server.store.dispatcher.start(match[1],**body)
                elif match[2]=='action' and set(body)=={'action'}:result=self.server.store.dispatcher.action(match[1],body['action'])
                else:raise ValueError('Invalid dispatch request')
            elif (match:=LOCAL_PLAN.fullmatch(self.path)) and {"role","brief","max_tokens","timeout_seconds"}<=set(body)<={"role","brief","max_tokens","timeout_seconds","include_dependencies"}:
                result=self.server.store.local_execution.plan(match[1],**body)
            elif (match:=LOCAL_ACTION.fullmatch(self.path)) and set(body)=={"action"}:
                result=self.server.store.local_execution.action(match[1],body["action"])
            elif (match:=LOCAL_ADOPT.fullmatch(self.path)) and {"report","review_note","verdict","expected_attempt"}<=set(body)<={"report","review_note","verdict","expected_attempt","approve_step"}:
                result=self.server.store.local_execution.adopt(match[1],**body)
            elif (match:=LOCAL_DETAIL.fullmatch(self.path)) and not body:
                result=self.server.store.local_execution.detail(match[1])
            elif (match:=TASK_ROUTE.fullmatch(self.path)) and "action" in body and set(body)<={"action","result","artifact","verdict","expected_attempt"}:
                result={"status":self.server.store.transition(match[1],body["action"],body.get("result",""),body.get("artifact",""),body.get("verdict",""),body.get("expected_attempt"))}
            else:self.send(404,{"error":"Unknown endpoint or invalid fields"});return
            self.send(200,result)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,TimeoutError) as exc:self.send(400,{"error":"Invalid or excessively nested request" if isinstance(exc,(RecursionError,TimeoutError)) else str(exc)[:300]})

def serve(store:Store,port,*,open_browser=False):
    if not 0<=port<=65535:raise ValueError("Invalid port")
    try:app=AppServer(store,port)
    except OSError as exc:
        if exc.errno!=errno.EADDRINUSE:raise
        raise ValueError(f"Port {port} is busy. Agentenda is probably already running: open the link printed in its Terminal window. "
                         "To restart it, press Ctrl+C there first. To use another port, add --port or set AGENTENDA_PORT for the launcher.") from None
    print(f"Agentenda · {app.launch_url()} · manual workflow, simulation worker, optional local role planner",flush=True)
    app.simulator.start()
    app.local_worker.start()
    app.provider_worker.start()
    app.system_monitor.start()
    app.discovery.start()
    if open_browser:
        import threading,webbrowser
        threading.Thread(target=lambda:webbrowser.open(app.launch_url()),daemon=True,name="agentdesk-open-browser").start()
    import signal
    def terminate(_signum,_frame):raise KeyboardInterrupt
    prior=signal.signal(signal.SIGTERM,terminate)
    try:app.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        app.discovery.stop()
        app.simulator.stop()
        app.provider_worker.stop()
        app.worktree_web.stop()
        app.local_worker.stop()
        app.system_monitor.stop()
        app.server_close()
        signal.signal(signal.SIGTERM,prior)
