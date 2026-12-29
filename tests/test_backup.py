import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agentdesk.backup import backup, restore
from agentdesk.store import Store


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.live = self.root / "live.sqlite3"
        self.store = Store(self.live)
        self.snapshot = self.root / "backup.sqlite3"
        self.recovered = self.root / "recovered.sqlite3"
        self.project = self.store.add_project("Synthetic project")
        self.run = self.store.start_run(self.project, "general-development", "Synthetic process")

    def test_committed_wal_and_recovery(self):
        with closing(sqlite3.connect(self.live)) as conn:
            # Keep the writer connection open so the committed transaction is
            # present in the WAL when the independent backup reads it.
            conn.execute("UPDATE runs SET title='Committed in WAL' WHERE id=?", (self.run,))
            conn.commit()
            self.assertTrue(Path(str(self.live) + "-wal").is_file())
            self.assertGreater(Path(str(self.live) + "-wal").stat().st_size, 0)
            conn.execute("UPDATE runs SET title='Uncommitted' WHERE id=?", (self.run,))
            result = backup(self.live, self.snapshot)
            self.assertEqual(result["integrity"], "ok")
            conn.rollback()
        self.assertEqual(0o600, self.snapshot.stat().st_mode & 0o777)
        self.assertFalse(Path(str(self.snapshot) + "-wal").exists())
        self.store.add_project("After snapshot")
        restored = restore(self.snapshot, self.recovered, live_db=self.live)
        self.assertEqual(restored["foreign_keys"], "ok")
        with closing(sqlite3.connect(self.recovered)) as conn:
            self.assertEqual(conn.execute("SELECT title FROM runs WHERE id=?", (self.run,)).fetchone(), ("Committed in WAL",))
            self.assertEqual(conn.execute("SELECT count(*) FROM tasks WHERE run_id=?", (self.run,)).fetchone(), (5,))
            self.assertEqual(conn.execute("SELECT count(*) FROM projects").fetchone(), (1,))
        with closing(sqlite3.connect(self.live)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM projects").fetchone(), (2,))
        self.assertEqual(0o600, self.recovered.stat().st_mode & 0o777)

    def test_recovered_workspace_never_inherits_global_worktree_storage(self):
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktrees import default_root
        backup(self.live,self.snapshot)
        restore(self.snapshot,self.recovered,live_db=self.live)
        self.assertEqual(WorktreeWeb(self.store).storage,default_root())
        recovered=Store(self.recovered)
        svc=WorktreeWeb(recovered)
        self.assertEqual(svc.storage,self.recovered.with_name(self.recovered.name+'.isolated-worktrees'))
        self.assertEqual(svc.jobs(),[])
        self.assertFalse(svc.storage.exists())

    def test_no_overwriting_live_backup_or_sidecar(self):
        backup(self.live, self.snapshot)
        before = self.snapshot.read_bytes()
        for path in (self.snapshot, self.live):
            with self.assertRaises(ValueError):
                backup(self.live, path)
            with self.assertRaises(ValueError):
                restore(self.snapshot, path, live_db=self.live)
        self.assertEqual(before, self.snapshot.read_bytes())
        self.assertEqual(len(self.store.state()["runs"]), 1)
        # Even a nonexistent configured live file is not a restore target.
        with self.assertRaises(ValueError):
            restore(self.snapshot, self.recovered, live_db=self.recovered)
        sidecar = Path(str(self.recovered) + "-wal")
        sidecar.write_bytes(b"not ours")
        with self.assertRaises(ValueError):
            restore(self.snapshot, self.recovered, live_db=self.live)
        self.assertEqual(sidecar.read_bytes(), b"not ours")
        self.assertFalse(self.recovered.exists())

    def test_aliases_and_permissions(self):
        alias = self.root / "alias.sqlite3"
        alias.symlink_to(self.live)
        with self.assertRaises(ValueError):
            backup(alias, self.snapshot)
        alias.unlink()
        alias.symlink_to(self.snapshot)  # Dangling output alias also refused.
        with self.assertRaises(ValueError):
            backup(self.live, alias)
        self.assertTrue(alias.is_symlink())
        alias.unlink()
        os.link(self.live, alias)
        try:
            with self.assertRaises(ValueError):
                backup(self.live, self.snapshot)
        finally:
            alias.unlink()
        self.live.chmod(0o644)
        with self.assertRaises(ValueError):
            backup(self.live, self.snapshot)
        self.live.chmod(0o600)
        folder = self.root / "folder"
        folder.mkdir()
        parent_alias = self.root / "parent-alias"
        parent_alias.symlink_to(folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            backup(self.live, parent_alias / "db.sqlite3")

    def test_invalid_source_leaves_no_output(self):
        with self.assertRaises(ValueError):
            backup(self.root / "missing", self.snapshot)
        corrupt = self.root / "corrupt.sqlite3"
        corrupt.write_bytes(b"not SQLite")
        corrupt.chmod(0o600)
        with self.assertRaises(ValueError):
            restore(corrupt, self.recovered, live_db=self.live)
        other = self.root / "other.sqlite3"
        with closing(sqlite3.connect(other)) as conn:
            conn.execute("CREATE TABLE unrelated (id INTEGER)")
        other.chmod(0o600)
        with self.assertRaises(ValueError):
            backup(other, self.snapshot)
        self.assertFalse(self.snapshot.exists())
        self.assertFalse(self.recovered.exists())
        self.assertEqual(list(self.root.glob(".agentdesk-snapshot-*")), [])

    def test_restore_refuses_backup_sidecars(self):
        backup(self.live, self.snapshot)
        sidecar = Path(str(self.snapshot) + "-shm")
        sidecar.write_bytes(b"fixture")
        sidecar.chmod(0o600)
        with self.assertRaises(ValueError):
            restore(self.snapshot, self.recovered, live_db=self.live)
        self.assertFalse(self.recovered.exists())

    def test_cli_round_trip(self):
        command = [sys.executable, "-m", "agentdesk", "--db", str(self.live)]
        result = subprocess.run(command + ["backup", "--output", str(self.snapshot)], capture_output=True, text=True, timeout=15, check=True)
        self.assertIn('"integrity": "ok"', result.stdout)
        result = subprocess.run(command + ["restore", "--backup", str(self.snapshot), "--target", str(self.recovered)], capture_output=True, text=True, timeout=15, check=True)
        self.assertIn('"integrity": "ok"', result.stdout)
        duplicate = subprocess.run(command + ["restore", "--backup", str(self.snapshot), "--target", str(self.live)], capture_output=True, text=True, timeout=15)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn("Agentenda:", duplicate.stderr)

    def test_recovery_revokes_inherited_execution_and_preserves_history(self):
        import json
        with self.store.connection(True) as conn:
            tasks = [row['id'] for row in conn.execute('SELECT id FROM tasks WHERE run_id=? ORDER BY ordinal', (self.run,))]
            now = '2026-01-01T00:00:00+00:00'
            first, second, third, fourth, fifth = tasks
            conn.execute("UPDATE tasks SET status='running',attempt=2 WHERE id=?", (first,))
            conn.execute("UPDATE tasks SET status='awaiting_approval',result='Review me' WHERE id=?", (fourth,))
            # Keep persisted reports, but cancel active plans/leases in each independent queue.
            conn.execute("INSERT INTO execution_jobs (id,run_id,task_id,task_epoch,task_status,role,scenario,status,fence,lease_until,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", ('sim',self.run,first,2,'running','planner','success','running','obsolete-fence',1000000,now,now))
            for id_, task, status, result in [('local',second,'queued',''),('finished',second,'succeeded','Saved result')]:
                conn.execute("INSERT INTO local_jobs (id,run_id,task_id,task_epoch,task_status,role,deliverable,model,digest,brief,max_tokens,timeout_seconds,status,fence,lease_until,result,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(id_,self.run,task,1,'pending','engineer','summary','fixture','digest','fixture',128,30,status,'old',1000000,result,now,now))
            conn.execute("INSERT INTO provider_jobs (id,run_id,task_id,task_epoch,task_status,provider,role,model,manifest,fingerprint,timeout_seconds,status,fence,lease_until,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",('provider',self.run,third,1,'pending','codex','reviewer','fixture','{}','digest',30,'planned','old',1000000,now,now))
            conn.execute("INSERT INTO auto_runs VALUES (?,?,?,?,?,?,?,?,?,?)",(self.run,'active','fixture','fixture','digest',3,128,30,'authorized',now))
            conn.execute("INSERT INTO provider_auto_grants VALUES (?,?,?,?,?,?,?)",(self.run,'paused','{}','digest',9999999999,'authorized',now))
            conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,?,?,?)",('binding',fifth,self.run,'owner','digest',1,'review_required',now,now))
            conn.execute("INSERT INTO dynamic_agents (id,run_id,task_id,epoch,parent_role,depth,name,spec,caps,budget,status,origin,model_meta,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",('temp',self.run,first,2,'planner',1,'fixture','{}','[]',1,'approved','manual','{}',now,now))
            ws=json.loads(conn.execute("SELECT value FROM settings WHERE key='workspace'").fetchone()[0]);ws['monitors']={'claude':True,'codex':True};ws['lifecycle_capture']={'claude':True,'codex':True};ws['system_monitor']=True;ws['roots']=[{'id':'root','path':str(self.root/'does-not-exist'),'auto':True}]
            conn.execute("UPDATE settings SET value=? WHERE key='workspace'", (json.dumps(ws),))
        backup(self.live,self.snapshot)
        before=self.snapshot.read_bytes()
        report=restore(self.snapshot,self.recovered,live_db=self.live)['recovery_fence']
        self.assertEqual(report['provider_auto_grants'],1)
        self.assertEqual(report['worktree_bindings'],1)
        self.assertEqual(report['task_epochs_invalidated'],4)
        self.assertEqual(before,self.snapshot.read_bytes())
        with closing(sqlite3.connect(self.recovered)) as conn:
            self.assertEqual(conn.execute("SELECT status,fence,lease_until FROM execution_jobs WHERE id='sim'").fetchone(),('cancelled','',0))
            self.assertEqual(conn.execute("SELECT status,fence,lease_until,cancel_requested FROM local_jobs WHERE id='local'").fetchone(),('cancelled','',0,1))
            self.assertEqual(conn.execute("SELECT status,result FROM local_jobs WHERE id='finished'").fetchone(),('succeeded','Saved result'))
            self.assertEqual(conn.execute("SELECT status,fence,lease_until,cancel_requested FROM provider_jobs WHERE id='provider'").fetchone(),('cancelled','',0,1))
            self.assertEqual(conn.execute("SELECT state FROM auto_runs").fetchone(),('stopped',))
            self.assertEqual(conn.execute("SELECT state,expires_at FROM provider_auto_grants").fetchone(),('stopped',0))
            self.assertEqual(conn.execute("SELECT status FROM worktree_bindings").fetchone(),('obsolete',))
            self.assertEqual(conn.execute("SELECT status FROM dynamic_agents").fetchone(),('retired',))
            self.assertEqual(conn.execute("SELECT status,attempt FROM tasks WHERE id=?",(first,)).fetchone(),('failed',3))
            self.assertEqual(conn.execute("SELECT status,attempt FROM tasks WHERE id=?",(second,)).fetchone(),('pending',1))
            self.assertEqual(conn.execute("SELECT status,result FROM tasks WHERE id=?",(fourth,)).fetchone(),('awaiting_approval','Review me'))
            self.assertGreater(conn.execute("SELECT count(*) FROM events WHERE action='recovery_fence'").fetchone()[0],0)
            ws=json.loads(conn.execute("SELECT value FROM settings WHERE key='workspace'").fetchone()[0])
            self.assertFalse(any(ws['monitors'].values()));self.assertFalse(any(ws['lifecycle_capture'].values()));self.assertFalse(ws['system_monitor']);self.assertFalse(ws['roots'][0]['auto'])
        with closing(sqlite3.connect(self.live)) as conn:
            self.assertEqual(conn.execute("SELECT state FROM auto_runs").fetchone(),('active',))
            self.assertEqual(conn.execute("SELECT state FROM provider_auto_grants").fetchone(),('paused',))
            self.assertEqual(conn.execute("SELECT status FROM provider_jobs").fetchone(),('planned',))

    def test_unknown_schema_fails_closed_before_publish(self):
        with self.store.connection(True) as conn:
            conn.execute('CREATE TABLE future_authorizations(id TEXT PRIMARY KEY, status TEXT)')
            conn.execute("INSERT INTO future_authorizations VALUES ('new','active')")
        backup(self.live,self.snapshot)
        with self.assertRaisesRegex(ValueError,'Unrecognized Agentenda recovery schema'):
            restore(self.snapshot,self.recovered,live_db=self.live)
        self.assertFalse(self.recovered.exists())
        self.assertEqual(list(self.root.glob('.agentdesk-snapshot-*')),[])

    def test_optional_monitor_labels_preserved(self):
        with self.store.connection(True) as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS monitor_labels(agent_id TEXT NOT NULL, turn_id TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(agent_id,turn_id))')
            conn.execute("INSERT INTO monitor_labels VALUES ('fixture','turn','My local label')")
        backup(self.live,self.snapshot)
        restore(self.snapshot,self.recovered,live_db=self.live)
        with closing(sqlite3.connect(self.recovered)) as conn:
            self.assertEqual(conn.execute('SELECT title FROM monitor_labels').fetchone(),('My local label',))
