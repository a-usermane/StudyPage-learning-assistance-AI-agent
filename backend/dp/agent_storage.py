"""SQLite schema, session migration, and atomic learning writes."""
from dataclasses import asdict
from contextlib import closing
import json
import sqlite3
from backend.dp.sqlite_connection import connection
from backend.dp.indexing import INDEX_SCHEMA
from backend.domain.agent import SessionState, StoredReply
from backend.domain.models import now

AGENT_SCHEMA = '''
CREATE TABLE IF NOT EXISTS agent_results (
 run_id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
 message_id TEXT, mode TEXT NOT NULL, content TEXT NOT NULL, question TEXT NOT NULL, action TEXT NOT NULL,
 source TEXT, citations TEXT NOT NULL, version TEXT NOT NULL, transferred INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS agent_messages (
 message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, mode TEXT NOT NULL, citations TEXT NOT NULL);
'''

def migrate_agent_schema(path, data_dir):
    with connection(path) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version >= 2:
            return
        backup = data_dir / "backups/agent-v2/library.db"
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            with closing(sqlite3.connect(backup)) as dest:
                db.backup(dest)
        db.executescript("BEGIN IMMEDIATE;" + INDEX_SCHEMA + AGENT_SCHEMA + "PRAGMA user_version=2; COMMIT;")


def _backup(source, target):
    if target.exists():
        return
    staged = target.with_suffix(".tmp")
    staged.unlink(missing_ok=True)
    with connection(source) as db, closing(sqlite3.connect(staged)) as copy:
        db.backup(copy)
    staged.replace(target)


def migrate_skill_history(path, data_dir, fresh):
    with connection(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 7:
            return
    if not fresh:
        backup = data_dir / "backups/skills-v7/library.db"
        backup.parent.mkdir(parents=True, exist_ok=True)
        _backup(path, backup)
    with connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        for table in ("agent_messages", "agent_results"):
            if "skills" not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN skills TEXT NOT NULL DEFAULT '[]'")
        db.execute("PRAGMA user_version=7")


def migrate_agent_sessions(path, data_dir):
    """Preserve old session data; publishing the schema and copies is one transaction."""
    with connection(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 4:
            return
    old = data_dir / "db/agent-sessions.db"
    has_old_sessions = old.exists()
    if has_old_sessions:
        backup = data_dir / "backups/agent-sessions-v4"
        backup.mkdir(parents=True, exist_ok=True)
        _backup(path, backup / "library.db")
        _backup(old, backup / "agent-sessions.db")
    with connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] >= 4:
            return
        db.execute("""CREATE TABLE sessions(
            thread_id TEXT PRIMARY KEY, course_id TEXT NOT NULL, action TEXT NOT NULL,
            messages TEXT NOT NULL, summary TEXT NOT NULL, updated_at TEXT NOT NULL,
            artifacts TEXT NOT NULL DEFAULT '{}')""")
        db.execute("""CREATE TABLE runs(
            id TEXT PRIMARY KEY, course_id TEXT NOT NULL, thread_id TEXT NOT NULL,
            status TEXT NOT NULL, version TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        if has_old_sessions:
            with connection(old) as previous:
                tables = {r[0] for r in previous.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "sessions" in tables:
                    columns = {r["name"] for r in previous.execute("PRAGMA table_info(sessions)")}
                    artifacts = "artifacts" if "artifacts" in columns else "'{}'"
                    db.executemany(
                        "INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                        previous.execute(f"SELECT thread_id,course_id,action,messages,summary,updated_at,{artifacts} FROM sessions"),
                    )
                if "runs" in tables:
                    db.executemany(
                        "INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                        previous.execute("SELECT id,course_id,thread_id,status,version,created_at,updated_at FROM runs"),
                    )
        db.execute("PRAGMA user_version=4")


class SQLiteAgentStore:
    def __init__(self, path):
        self.path = path

    def recover_interrupted(self):
        with connection(self.path) as db:
            db.execute("UPDATE runs SET status='interrupted',updated_at=? WHERE status IN ('queued','running')", (now(),))

    def load(self, thread_id):
        with connection(self.path) as db:
            row = db.execute("SELECT * FROM sessions WHERE thread_id=?", (thread_id,)).fetchone()
        return SessionState(json.loads(row["messages"]), row["summary"], json.loads(row["artifacts"])) if row else SessionState()

    @staticmethod
    def _write_session(db, course_id, session):
        state = session.state
        db.execute(
            """INSERT INTO sessions (thread_id,course_id,action,messages,summary,updated_at,artifacts)
               VALUES (?,?,?,?,?,?,?) ON CONFLICT(thread_id) DO UPDATE SET
               action=excluded.action,messages=excluded.messages,summary=excluded.summary,
               updated_at=excluded.updated_at,artifacts=excluded.artifacts""",
            (session.thread_id, course_id, session.action, json.dumps(state.messages, ensure_ascii=False),
             state.summary, now(), json.dumps(state.artifacts, ensure_ascii=False)),
        )

    def run(self, run_id, course_id, thread_id, status, version):
        with connection(self.path) as db:
            db.execute(
                """INSERT INTO runs VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   status=excluded.status,updated_at=excluded.updated_at""",
                (run_id, course_id, thread_id, status, version, now(), now()),
            )

    @staticmethod
    def _write_messages(db, messages, mode, citations, skills=()):
        encoded = json.dumps(citations, ensure_ascii=False)
        for message in messages:
            record = asdict(message)
            db.execute(f"INSERT INTO messages({','.join(record)}) VALUES ({','.join('?' for _ in record)})", tuple(record.values()))
            source = "manual" if message.role == "user" else "auto"
            tags = [s for s in skills if s["source"] == source]
            db.execute("INSERT INTO agent_messages(message_id,mode,citations,skills) VALUES (?,?,?,?)",
                       (message.id, mode, encoded, json.dumps(tags, ensure_ascii=False)))

    def complete(self, reply, messages, session):
        with connection(self.path) as db:
            self._write_messages(db, messages, reply.mode, reply.citations, reply.skills)
            db.execute(
                """INSERT INTO agent_results
                   (run_id,course_id,message_id,mode,content,question,action,source,citations,version,transferred,skills)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (reply.run_id, reply.course_id, messages[-1].id if messages else None, reply.mode,
                 reply.content, reply.question, reply.action, json.dumps(reply.source, ensure_ascii=False),
                 json.dumps(reply.citations, ensure_ascii=False), reply.version, int(bool(messages)), json.dumps(reply.skills, ensure_ascii=False)),
            )
            if session is not None:
                self._write_session(db, reply.course_id, session)
            db.execute("UPDATE runs SET status='complete',updated_at=? WHERE id=?", (now(), reply.run_id))

    def reply(self, course_id, run_id):
        with connection(self.path) as db:
            row = db.execute("SELECT * FROM agent_results WHERE course_id=? AND run_id=?", (course_id, run_id)).fetchone()
        if not row:
            return None
        return StoredReply(
            row["run_id"], row["course_id"], row["mode"], row["content"], row["question"], row["action"],
            json.loads(row["source"] or "null"), json.loads(row["citations"]), row["version"], bool(row["transferred"]), tuple(json.loads(row["skills"])),
        )

    def transfer(self, reply, messages, session):
        with connection(self.path) as db:
            # Claim and all dependent writes roll back together.
            changed = db.execute(
                "UPDATE agent_results SET transferred=1 WHERE run_id=? AND course_id=? AND transferred=0",
                (reply.run_id, reply.course_id),
            ).rowcount
            if not changed:
                return
            self._write_messages(db, messages, reply.mode, reply.citations, reply.skills)
            if session is not None:
                self._write_session(db, reply.course_id, session)
