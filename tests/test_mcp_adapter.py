import tempfile
import unittest
from pathlib import Path
from agentdesk.mcp_adapter import TaskScope
from agentdesk.store import Store
from agentdesk.registry import inventory
from agentdesk.workflow import import_flow
from test_agentdesk import fixture

class ScopedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        t,p,f=fixture(self.root)
        self.store=Store(self.root/"desk.db")
        d,p,_=inventory(t,p)
        self.store.import_inventory(d,p,import_flow(f))
        self.rid=self.store.start_run(self.store.add_project("Synthetic"),"app-release","Synthetic")
        self.task=next(t for r in self.store.state()["runs"] for t in r["tasks"] if t["step_key"]=="1")
        self.scope=TaskScope(self.store.path,self.task["id"],"market-researcher")
    def tearDown(self):self.tmp.cleanup()
    def test_scoped_read_and_disabled_writes(self):
        data=self.scope.context()
        self.assertEqual(data["project"],"Synthetic")
        self.assertEqual(data["role"],"market-researcher")
        self.assertFalse(data["tools"]["report"])
        self.assertNotIn("path",data)
        with self.assertRaises(ValueError):self.scope.report("progress","no")
        with self.assertRaises(ValueError):TaskScope(self.store.path,self.task["id"],"owner")
        with self.assertRaises(ValueError):TaskScope(self.store.path,self.task["id"],"engineer")
    def test_reports_never_complete_task_and_limit(self):
        s=TaskScope(self.store.path,self.task["id"],"market-researcher",True)
        for i in range(12):self.assertTrue(s.report("progress",f"Test {i}")["stored"])
        with self.assertRaises(ValueError):s.report("result","too many")
        state=self.store.state()
        self.assertEqual(next(t for r in state["runs"] for t in r["tasks"] if t["id"]==self.task["id"])["status"],"pending")
        self.assertTrue(all(e["actor"]=="mcp:market-researcher" for e in state["events"] if e["action"]=="mcp_reported"))
    def test_propose_never_approved_and_attempt_invalidates(self):
        s=TaskScope(self.store.path,self.task["id"],"market-researcher",True,True)
        r=s.propose("test-reviewer","Test role","Review synthetic result","List")
        self.assertEqual(r["status"],"proposed")
        self.store.transition(self.task["id"],"start")
        self.store.transition(self.task["id"],"cancel","Synthetic")
        self.store.transition(self.task["id"],"retry")
        with self.assertRaises(ValueError):s.context()
        with self.assertRaises(ValueError):s.report("progress","old attempt")
        with self.assertRaises(ValueError):TaskScope(self.store.path,self.task["id"],"market-researcher",expected_epoch=s.epoch)

    def test_native_mcp_tool_surface(self):
        try:from agentdesk.mcp_adapter import make_server;import mcp
        except ImportError:self.skipTest("MCP extra absent")
        import asyncio
        from mcp.client.stdio import stdio_client
        from mcp import ClientSession,StdioServerParameters
        import sys
        async def run():
            args=["-m","agentdesk","--db",str(self.store.path),"mcp","--task",self.task["id"],"--role","market-researcher","--allow-reports","--allow-specialists"]
            async with stdio_client(StdioServerParameters(command=sys.executable,args=args,env={"PYTHONPATH":str(Path(__file__).resolve().parents[1])})) as (read,write):
                async with ClientSession(read,write) as session:
                    await session.initialize()
                    self.assertEqual({t.name for t in (await session.list_tools()).tools},{"agentdesk_task_context","agentdesk_report_progress","agentdesk_propose_specialist"})
                    result=await session.call_tool("agentdesk_task_context",{})
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent["task_status"],"pending")
                    result=await session.call_tool("agentdesk_report_progress",{"kind":"progress","note":"Protocol test only"})
                    self.assertFalse(result.isError)
                    self.assertTrue(result.structuredContent["stored"])
                    result=await session.call_tool("agentdesk_propose_specialist",{"name":"synthetic-auditor","description":"Test","instructions":"Test only","expected_result":"List"})
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent["status"],"proposed")
        asyncio.run(run())
