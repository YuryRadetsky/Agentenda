"""Local-only security regression fixtures. No real projects or providers."""
from pathlib import Path
import http.client
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from urllib.request import build_opener,ProxyHandler,Request
from urllib.error import HTTPError
from agentdesk.server import AppServer,serve
from agentdesk.store import Store
from agentdesk import worktrees,worktree_runner,worktree_reviewer,worktree_tests,worktree_adoption
from agentdesk.safe_io import read_regular,read_object

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.store=Store(self.root/'desk.sqlite');self.server=AppServer(self.store,0);self.addCleanup(self.server.server_close);thread=threading.Thread(target=self.server.serve_forever,daemon=True);thread.start();self.addCleanup(self.server.shutdown);self.base=f'http://127.0.0.1:{self.server.server_port}';self.opener=build_opener(ProxyHandler({}))
    def request(self,path,body=None,headers=None):return self.opener.open(Request(self.base+path,data=body,headers=headers or {}),timeout=3)
    def reject(self,code,path,body=None,headers=None):
        with self.assertRaises(HTTPError) as error:self.request(path,body,headers)
        self.assertEqual(error.exception.code,code)
    def test_busy_port_explains_what_to_do(self):
        # A second double-click used to end with only "[Errno 48] Address already in use".
        with self.assertRaisesRegex(ValueError,'already running.*link.*--port'):
            serve(self.store,self.server.server_address[1])

    def test_double_click_opens_the_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher=shutil.copy(Path(__file__).parents[1]/'Start Agentenda.command',tmp)
            python=Path(tmp)/'.venv/bin/python';python.parent.mkdir(parents=True)
            python.write_text('#!/bin/sh\necho "$@"\n');python.chmod(0o700)
            out=subprocess.run(['/bin/bash',launcher],capture_output=True,text=True,timeout=10,check=True).stdout
        self.assertIn('serve --port',out);self.assertTrue(out.rstrip().endswith('--open'),out)

    def test_protected_read_api_and_cross_origin(self):
        self.assertEqual(self.request('/').status,200)
        for path in ('/api/state','/api/lifecycle','/api/system','/api/registry/preview','/api/handoffs/'+'a'*16):self.reject(403,path)
        auth={'X-AgentDesk-Token':self.server.token};self.assertEqual(self.request('/api/state',headers=auth).status,200)
        self.reject(403,'/api/state',headers=auth|{'Origin':'https://example.invalid'})
        self.reject(403,'/api/state',headers=auth|{'Sec-Fetch-Site':'cross-site'})
        self.reject(403,'/api/state',headers=auth|{'Sec-Fetch-Site':'same-site'})
        self.reject(403,'/api/state',headers=auth|{'Host':'example.invalid'})
        self.assertEqual(self.request('/health').status,200)
    def test_token_is_never_served_to_other_local_clients(self):
        for path in ('/','/worktrees','/adaptive','/session.js','/app.js','/worktrees.js','/adaptive.js','/health'):
            self.assertNotIn(self.server.token.encode(),self.request(path).read(),path)
        for path in ('/','/worktrees','/adaptive'):self.assertIn(b'src="/session.js"',self.request(path).read(),path)
        self.assertEqual(self.server.launch_url(),self.base+'/#key='+self.server.token)
    def test_duplicate_and_nonfinite_payloads_rejected(self):
        headers={'Origin':self.base,'X-AgentDesk-Token':self.server.token,'Content-Type':'application/json'}
        for invalid in (b'{"name":"one","name":"two"}',b'{"name":NaN}',b'{"name":Infinity}',b'{"name":-Infinity}',b'['*1100+b']'*1100):self.reject(400,'/api/projects',invalid,headers)
        self.assertEqual(self.store.state()['projects'],[])
        # Raw local HTTP requests allow duplicate framing headers that urllib
        # normally deduplicates. No data should be mutated.
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        try:
            body=b'{"name":"test"}';conn.putrequest('POST','/api/projects');
            for k,v in headers.items():conn.putheader(k,v)
            conn.putheader('Content-Length',str(len(body)));conn.putheader('Content-Length',str(len(body)));conn.endheaders(body)
            res=conn.getresponse();self.assertEqual(res.status,400);res.read()
        finally:conn.close()
        self.assertEqual(self.store.state()['projects'],[])
    def test_db_owner_only_and_trusted_schema_disabled(self):
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode),0o600)
        with self.store.connection() as c:self.assertEqual(c.execute('pragma trusted_schema').fetchone()[0],0)
        self.store.path.chmod(0o644)
        self.assertRaises(ValueError,Store,self.store.path)
        with self.assertRaises(ValueError):
            with self.store.connection():pass
        self.store.path.chmod(0o600)
    def test_bounded_file_reads_special_aliases_and_swapped_receipts(self):
        p=self.root/'safe';p.write_text('{"status":"running"}');self.assertEqual(read_object(p)['status'],'running')
        for name,kind in [('fifo','fifo'),('alias','symlink'),('hard','hardlink')]:
            target=self.root/name
            if kind=='fifo':os.mkfifo(target)
            elif kind=='symlink':target.symlink_to(p)
            else:os.link(p,target)
            self.assertRaises(ValueError,read_regular,target,1000)
        self.assertRaises(ValueError,read_regular,p,2)
        dangling=self.root/'dangling';dangling.symlink_to(self.root/'missing');self.assertRaises(ValueError,read_regular,dangling,1000,optional=True)
    def make_worktree(self):
        source=self.root/'project';source.mkdir();worktrees.git(source,'init','--template=');worktrees.git(source,'config','user.name','Fixture');worktrees.git(source,'config','user.email','fixture@example.invalid');(source/'file.py').write_text('x=1\n');worktrees.git(source,'add','.');worktrees.git(source,'commit','-m','Synthetic');storage=self.root/'job-storage';p=worktrees.preview(str(source));j=worktrees.prepare(str(source),p['fingerprint'],storage);return source,storage,j
    def test_filters_and_linked_result_blocked_before_git_staging(self):
        source,storage,j=self.make_worktree();work=Path(j['workspace']);marker=self.root/'filter-marker'
        # Harmless fixture command: should never be executed by status/review.
        worktrees.git(work,'config','filter.fixture.clean',f'touch {marker}; cat');(work/'.gitattributes').write_text('*.py filter=fixture\n');(work/'file.py').write_text('x=2\n')
        self.assertRaises(ValueError,worktrees.inspect,storage,j['id']);self.assertFalse(marker.exists());worktrees.git(work,'config','--unset','filter.fixture.clean')
        private=self.root/'synthetic-data';private.write_text('fictional');os.link(private,work/'linked.txt');self.assertRaises(ValueError,worktrees.inspect,storage,j['id']);self.assertEqual(private.read_text(),'fictional')
        worktrees.git(source,'config','include.path',str(self.root/'not-a-real-config'));self.assertRaises(ValueError,worktrees.preview,str(source))
    def test_malformed_and_fifo_receipts_fail_closed(self):
        _,storage,j=self.make_worktree();job=storage/j['id'];sha='a'*64
        os.mkfifo(job/'execution.json');self.assertRaises(ValueError,worktree_runner.status,storage,j['id']);(job/'execution.json').unlink()
        (job/f'reviewer-{sha}.json').write_text(json.dumps({'status':'reviewed','patch_sha256':'b'*64}));self.assertRaises(ValueError,worktree_reviewer.status,storage,j['id'],sha)
        (job/f'test-python-unittest-{sha}.json').write_text(json.dumps({'status':'passed','patch_sha256':'b'*64,'kind':'python-unittest','verified':True}));self.assertRaises(ValueError,worktree_tests.status,storage,j['id'],sha,'python-unittest')
        os.mkfifo(job/'adoption.json');self.assertRaises(ValueError,worktree_adoption.status,storage,j['id'])
