"""Concurrency regression for SQLite deleting the final WAL/SHM sidecars."""
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agentdesk.managed_live import snapshot
from agentdesk.provider_transport import binary_identity
from agentdesk.store import Store


class DatabaseGuardTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/'owner #1?.sqlite'
        self.store=Store(self.db)
        self.shm=Path(str(self.db)+'-shm')

    def fake_stat(self, path, *results):
        original=Path.lstat
        sequence=iter(results)
        def lstat(candidate):
            if candidate==path:
                result=next(sequence,None)
                if result is not None:
                    return result
            return original(candidate)
        return patch.object(Path,'lstat',lstat)

    def metadata(self, links=0, owner=None, mode=stat.S_IFREG|0o600):
        return os.stat_result((mode,10,1,links,os.getuid() if owner is None else owner,1,0,0,0,0))

    def test_unlinked_sidecar_disappears_or_is_replaced(self):
        with self.fake_stat(self.shm,self.metadata()):
            self.store._check_database_files()
        with self.fake_stat(self.shm,self.metadata(),self.metadata(1)):
            self.store._check_database_files()
        for bad in (self.metadata(),self.metadata(2),self.metadata(1,owner=os.getuid()+1),
                    self.metadata(1,mode=stat.S_IFREG|0o644),self.metadata(1,mode=stat.S_IFLNK|0o600)):
            with self.fake_stat(self.shm,self.metadata(),bad):
                with self.assertRaises(ValueError) as failure:
                    self.store._check_database_files()
                self.assertNotIn(str(self.root),str(failure.exception))

    def test_no_retry_of_main_file_or_unsafe_sidecar(self):
        for path,info in [(self.db,self.metadata()),(self.shm,self.metadata(2)),
                          (self.shm,self.metadata(0,owner=os.getuid()+1))]:
            with self.fake_stat(path,info), self.assertRaises(ValueError):
                self.store._check_database_files()

    def test_symlink_hardlink_and_broad_permissions_rejected(self):
        self.shm.symlink_to(self.root/'does-not-exist')
        with self.assertRaises(ValueError):
            self.store.state()
        self.shm.unlink()
        self.shm.hardlink_to(self.db)
        with self.assertRaises(ValueError):
            self.store.state()
        self.shm.unlink()
        self.db.chmod(0o644)
        with self.assertRaises(ValueError):
            self.store.state()

    def test_removed_database_is_not_recreated_or_silently_replaced(self):
        self.db.rename(self.root/'original')
        with self.assertRaises(ValueError):
            self.store.state()
        self.assertFalse(self.db.exists())
        Store(self.db)
        with self.assertRaisesRegex(ValueError,'replaced'):
            self.store.state()

    def test_start_run_uses_callers_transaction(self):
        pid=self.store.add_project('Fixture')
        with self.assertRaisesRegex(ValueError,'abort'):
            with self.store.connection(True) as conn:
                rid=self.store.start_run_in(conn,pid,'general-development','Fixture')
                raise ValueError('abort')
        with self.store.connection() as conn:
            self.assertIsNone(conn.execute('SELECT id FROM runs WHERE id=?',(rid,)).fetchone())
            self.assertIsNone(conn.execute('SELECT id FROM tasks WHERE run_id=?',(rid,)).fetchone())

    def test_parallel_live_and_queue(self):
        pid=self.store.add_project('Fixture')
        rid=self.store.start_run(pid,'general-development','Fixture')
        with self.store.connection() as conn:
            row=conn.execute('SELECT id,spec FROM tasks WHERE run_id=? ORDER BY ordinal LIMIT 1',(rid,)).fetchone()
        role=json.loads(row['spec'])['roles'][0]
        queue=self.store.provider_execution
        queue.discovery=lambda p:dict(identity=binary_identity(sys.executable),version='fixture')
        start=threading.Barrier(3)
        def read():
            start.wait(timeout=10)
            for _ in range(60):
                report=snapshot(self.store,self.root/'jobs')
                self.assertNotIn('PRIVATE_BRIEF',json.dumps(report))
        def snapshots():
            from agentdesk.backup import backup
            start.wait(timeout=10)
            for i in range(5):
                result=backup(self.db,self.root/('snapshot-%s.db'%i))
                self.assertEqual(result['integrity'],'ok')
        def write():
            start.wait(timeout=10)
            for _ in range(5):
                job=queue.plan(row['id'],'codex',role,'PRIVATE_BRIEF',30,False)
                queue.action(job['id'],'approve',job['fingerprint'])
                claimed=queue.claim()
                self.assertTrue(queue.finish(job['id'],claimed['fence'],dict(draft='Draft',usage={})))
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs=[pool.submit(fn) for fn in (read,write,snapshots)]
            for job in jobs:
                job.result(timeout=30)

    def test_owner_directory_and_same_db_moved_to_replacement_directory(self):
        # Even if the DB inode itself remains identical, its journal directory
        # must retain the identity verified when this Store was initialized.
        parent=self.root/'workspace'
        parent.mkdir(mode=0o700)
        db=parent/'state.db'
        store=Store(db)
        parent.chmod(0o777)
        try:
            with self.assertRaisesRegex(ValueError,'Database directory'):
                store.state()
            with self.assertRaises(ValueError):
                Store(db)
        finally:parent.chmod(0o700)
        moved=self.root/'moved'
        parent.rename(moved)
        parent.mkdir(mode=0o700)
        (moved/db.name).rename(db)
        with self.assertRaisesRegex(ValueError,'directory replaced') as failure:
            store.state()
        self.assertNotIn(str(self.root),str(failure.exception))

    def test_write_rolled_back_if_permissions_change_during_transaction(self):
        pid=self.store.add_project('Original')
        try:
            with self.assertRaisesRegex(ValueError,'owner-only'):
                with self.store.connection(True) as conn:
                    conn.execute('UPDATE projects SET name=? WHERE id=?',('Uncommitted',pid))
                    self.db.chmod(0o644)
        finally:self.db.chmod(0o600)
        with self.store.connection() as conn:
            self.assertEqual(conn.execute('SELECT name FROM projects WHERE id=?',(pid,)).fetchone()[0],'Original')

    def test_database_diagnostics_do_not_leak_paths_or_sql_values(self):
        import sqlite3
        with patch('agentdesk.store.sqlite3.connect',side_effect=sqlite3.OperationalError('PRIVATE_SECRET '+str(self.root))):
            with self.assertRaises(ValueError) as failure:
                self.store.state()
        self.assertNotIn('PRIVATE_SECRET',str(failure.exception))
        self.assertNotIn(str(self.root),str(failure.exception))
        with self.assertRaises(ValueError) as failure:
            with self.store.connection() as conn:
                conn.execute('SELECT PRIVATE_PROMPT FROM projects')
        self.assertNotIn('PRIVATE_PROMPT',str(failure.exception))

    def test_concurrent_store_initialization_reuses_one_valid_database(self):
        db=self.root/'new.db'
        start=threading.Barrier(6)
        def initialize(i):
            start.wait(timeout=10)
            other=Store(db)
            return other.add_project('Fixture '+str(i))
        with ThreadPoolExecutor(max_workers=6) as pool:
            projects=list(pool.map(initialize,range(6)))
        other=Store(db)
        with other.connection() as conn:
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(len(projects),conn.execute('SELECT count(*) FROM projects').fetchone()[0])

    def test_adaptive_tasks_cannot_be_submitted_or_accepted_through_generic_transitions(self):
        pid=self.store.add_project('Synthetic adaptive')
        rid=self.store.start_run(pid,'general-development','Adaptive fixture')
        with self.store.connection(True) as conn:
            row=conn.execute('SELECT id,spec FROM tasks WHERE run_id=? ORDER BY ordinal LIMIT 1',(rid,)).fetchone()
            spec=json.loads(row['spec'])
            spec['adaptive']='simple'
            conn.execute('UPDATE tasks SET spec=? WHERE id=?',(json.dumps(spec),row['id']))
            conn.execute('INSERT INTO adaptive_routes(run_id,approval,state,budget,reserved,deadline) VALUES (?,?,?,?,?,?)',(rid,'fixture','active',1,0,9999999999))
        # Neither the human generic API nor an unrelated executor's internal
        # transition can circumvent the adaptive route's adoption decision.
        for action in ('start','submit','approve','reject','retry','cancel'):
            with self.assertRaisesRegex(ValueError,'route controls'):
                self.store.transition(row['id'],action,result='Synthetic',expected_attempt=0)
        with self.store.connection(True) as conn:
            with self.assertRaisesRegex(ValueError,'route controls'):
                self.store.transition_in(conn,row['id'],'start',expected_attempt=0)
            self.assertEqual(conn.execute('SELECT status,attempt FROM tasks WHERE id=?',(row['id'],)).fetchone()[:],('pending',0))

    def test_only_transient_wal_lock_is_retried_before_schema_initialization(self):
        import sqlite3
        connect=sqlite3.connect
        calls=[]
        class Connection(sqlite3.Connection):
            def execute(self,sql,*params):
                if sql=='PRAGMA journal_mode=WAL':
                    calls.append(sql)
                    if len(calls)==1:
                        error=sqlite3.OperationalError('PRIVATE_FIXTURE')
                        error.sqlite_errorcode=sqlite3.SQLITE_BUSY
                        raise error
                return super().execute(sql,*params)
        with patch('agentdesk.store.sqlite3.connect',side_effect=lambda *a,**kw:connect(*a,factory=Connection,**kw)):
            initialized=Store(self.root/'busy.db')
        self.assertEqual(len(calls),2)
        with initialized.connection() as conn:
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0],'wal')
        calls.clear()
        class Broken(sqlite3.Connection):
            def execute(self,sql,*params):
                if sql=='PRAGMA journal_mode=WAL':
                    calls.append(sql)
                    error=sqlite3.OperationalError('PRIVATE_FIXTURE')
                    error.sqlite_errorcode=sqlite3.SQLITE_IOERR
                    raise error
                return super().execute(sql,*params)
        with patch('agentdesk.store.sqlite3.connect',side_effect=lambda *a,**kw:connect(*a,factory=Broken,**kw)):
            with self.assertRaises(ValueError) as failure:
                Store(self.root/'ioerror.db')
        self.assertEqual(len(calls),1)
        self.assertNotIn('PRIVATE_FIXTURE',str(failure.exception))

    def test_worker_diagnostic_only_contains_static_failure_message(self):
        from agentdesk.execution import Simulator
        simulator=Simulator(self.store.execution)
        def fail():
            simulator.stop_event.set()
            raise ValueError('PRIVATE_PROMPT '+str(self.root))
        with patch.object(self.store.execution,'claim',side_effect=fail),self.assertLogs(level='WARNING') as logs:
            simulator.worker()
        message=' '.join(logs.output)
        self.assertIn('lease will expire',message)
        self.assertNotIn('Traceback',message)
        self.assertNotIn('PRIVATE_PROMPT',message)
        self.assertNotIn(str(self.root),message)
