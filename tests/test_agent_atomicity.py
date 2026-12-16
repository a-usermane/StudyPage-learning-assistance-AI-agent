"""Exercise actual SQLite rollback rather than simulating a failed whole transaction."""
import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from backend.config import ROOT
from backend.domain.agent import AgentRequest, RuntimeAnswer, SessionState
from backend.domain.models import Course, StudyError
from backend.dp.agent_storage import SQLiteAgentStore
from backend.dp.database import initialize, SQLiteLibraryRepository
from backend.dp.sqlite_connection import connection
from backend.service.learning import LearningService


class Runner:
    async def stream(self, request, context):
        pair = [{"type": "human", "data": {"content": request.question}},
                {"type": "ai", "data": {"content": "回答"}}]
        yield RuntimeAnswer("回答", SessionState(context.session.messages + pair))


class AgentAtomicityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = ROOT / ".cache/tests"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.path = initialize(self.data)
        self.repo = SQLiteLibraryRepository(self.path)
        self.course = self.repo.create_course(Course.create("事务测试"))["id"]
        self.store = SQLiteAgentStore(self.path)
        snapshot = SimpleNamespace(mode="live", profiles={"ask": {"model": "test", "timeout": 2, "max_tool_calls": 3}},
                                   models={"test": {"api_key": "fake"}}, version="v1", prompts={"base": "", "ask": ""})
        self.service = LearningService(self.repo, SimpleNamespace(snapshot=lambda: snapshot), Runner(), None, self.store, None)
        self.addAsyncCleanup(self.service.close)

    async def run_answer(self, question="测试", persist=True):
        ctx = self.service.prepare(AgentRequest(self.course, question=question, persist=persist))
        queue, task = self.service.start(ctx)
        return ctx, [event.type async for event in self.service.events(ctx, queue, task)]

    def block_session_write(self, operation):
        with connection(self.path) as db:
            db.execute(f"""CREATE TRIGGER fail_session BEFORE {operation} ON sessions BEGIN
                SELECT RAISE(ABORT, 'simulated write failure'); END""")

    def unblock_session_write(self):
        with connection(self.path) as db:
            db.execute("DROP TRIGGER fail_session")

    async def test_failed_completion_does_not_publish_partial_reply(self):
        first, events = await self.run_answer("先前问题")
        self.assertIn("done", events)
        before = self.store.load(first.thread_id)
        self.block_session_write("UPDATE")
        failed, events = await self.run_answer("无法保存的问题")
        self.assertIn("error", events)
        self.assertNotIn("done", events)
        self.assertEqual(len(self.repo.messages(self.course)), 2)
        self.assertIsNone(self.store.reply(self.course, failed.run_id))
        self.assertEqual(self.store.load(first.thread_id), before)
        with connection(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id=?", (failed.run_id,)).fetchone()[0], "error")
        self.unblock_session_write()
        retry, events = await self.run_answer("重新提问")
        self.assertIn("done", events)
        self.assertEqual(len(self.repo.messages(self.course)), 4)
        self.assertEqual(len(self.store.load(retry.thread_id).messages), 4)

    async def test_failed_transfer_rolls_back_claim_and_retry_is_idempotent(self):
        ctx, events = await self.run_answer("选区问题", persist=False)
        self.assertIn("done", events)
        self.block_session_write("INSERT")
        with self.assertRaisesRegex(StudyError, "转入主对话失败"):
            await self.service.transfer(self.course, ctx.run_id)
        self.assertFalse(self.store.reply(self.course, ctx.run_id).transferred)
        self.assertEqual(self.repo.messages(self.course), [])
        main = f"course:{self.course}:chat:live"
        self.assertEqual(self.store.load(main).messages, [])
        self.unblock_session_write()
        await asyncio.gather(*(self.service.transfer(self.course, ctx.run_id) for _ in range(2)))
        self.assertTrue(self.store.reply(self.course, ctx.run_id).transferred)
        self.assertEqual(len(self.repo.messages(self.course)), 2)
        self.assertEqual(len(self.store.load(main).messages), 2)
        self.assertFalse(self.service.locks)

    async def test_v8_keeps_latest_folder_conversation_and_original_rows(self):
        main = f"course:{self.course}:chat:live"
        with connection(self.path) as db:
            for table, column in (("sessions", "evidence_version"), ("agent_messages", "run_summary"),
                                  ("agent_results", "run_summary")):
                db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
            for index, suffix in enumerate(("folder:one", "offline:two")):
                db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                           (main + ":" + suffix, self.course, "ask", "[]", suffix, str(index), '{"old":{}}'))
            db.execute("PRAGMA user_version=7")
        initialize(self.data)
        initialize(self.data)
        self.assertEqual(self.store.load(main).summary, "offline:two")
        self.assertEqual(self.store.load(main).artifacts, {})
        self.assertTrue(self.store.load(main + ":folder:one").artifacts)
        with connection(self.data / "backups/agent-v8/library.db") as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)

    async def test_migration_failure_can_retry_and_preserves_internal_state(self):
        with connection(self.path) as db:
            db.execute("DROP TABLE sessions")
            db.execute("DROP TABLE runs")
            for table in ('study_plan_items', 'study_plan_versions', 'study_plan_progress', 'study_plans', 'study_plan_runs'):
                db.execute('DROP TABLE ' + table)
            db.execute("PRAGMA user_version=3")
        legacy = self.data / "db/agent-sessions.db"
        history = [{"type": "human", "data": {"content": "旧会话"}}]
        with connection(legacy) as db:
            db.executescript("""
                CREATE TABLE sessions(thread_id,course_id,action,messages,summary,updated_at,artifacts);
                CREATE TABLE runs(id);
            """)
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                       ("legacy", self.course, "ask", json.dumps(history), "旧摘要", "date", '{"memo":1}'))
        with self.assertRaises(sqlite3.OperationalError):
            initialize(self.data)
        with connection(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='sessions'").fetchone())
        with connection(legacy) as db:
            db.executescript("DROP TABLE runs; CREATE TABLE runs(id,course_id,thread_id,status,version,created_at,updated_at);")
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", ("old-run", self.course, "legacy", "running", "v0", "date", "date"))
        initialize(self.data)
        initialize(self.data)
        self.store.recover_interrupted()
        self.assertEqual(self.store.load("legacy"), SessionState(history, "旧摘要", {"memo": 1}))
        with connection(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id='old-run'").fetchone()[0], "interrupted")
        self.assertTrue(legacy.exists())
        self.assertTrue((self.data / "backups/agent-sessions-v4/agent-sessions.db").exists())
