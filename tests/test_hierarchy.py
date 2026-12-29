import unittest
from agentdesk.registry import delegation_status

class HierarchyTests(unittest.TestCase):
    def test_explicit_deny_overrides_allow(self):
        self.assertEqual(delegation_status("claude","tools: Read, Agent; disallowedTools: Agent"),"blocked")
    def test_executor_and_restricted_agent(self):
        self.assertEqual(delegation_status("claude","tools: Read, Grep, Glob, Bash"),"blocked")
        self.assertEqual(delegation_status("claude","tools: Read, Agent(reviewer)"),"declared")
    def test_inheritance_and_unknown(self):
        self.assertEqual(delegation_status("claude",""),"inherited")
        self.assertEqual(delegation_status("codex","tools: Agent"),"unverified")
        self.assertEqual(delegation_status("claude","tools: *"),"unverified")
