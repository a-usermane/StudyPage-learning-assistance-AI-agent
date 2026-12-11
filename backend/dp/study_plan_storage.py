"""SQLite repository; version publication and progress use the same write lock."""
import json
from pathlib import Path

from backend.domain.models import StudyError, material_fingerprint, now
from backend.domain.study_plan import progress_for, reconcile
from .sqlite_connection import connection

SCHEMA = """
CREATE TABLE study_plans (
 course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
 supplement TEXT NOT NULL DEFAULT '', supplement_version INTEGER NOT NULL DEFAULT 0,
 active_id TEXT, draft_id TEXT, current_task_id TEXT);
CREATE TABLE study_plan_versions (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES study_plans(course_id) ON DELETE CASCADE,
 base_id TEXT, fingerprint TEXT NOT NULL, supplement_version INTEGER NOT NULL,
 prompt_version TEXT NOT NULL, coverage TEXT NOT NULL, created_at TEXT NOT NULL, draft_json TEXT);
CREATE TABLE study_plan_items (
 version_id TEXT NOT NULL REFERENCES study_plan_versions(id) ON DELETE CASCADE,
 kind TEXT NOT NULL, position INTEGER NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(version_id,kind,position));
CREATE TABLE study_plan_progress (
 course_id TEXT NOT NULL REFERENCES study_plans(course_id) ON DELETE CASCADE,
 task_id TEXT NOT NULL, PRIMARY KEY(course_id,task_id));
CREATE TABLE study_plan_runs (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
 status TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX study_plan_runs_course ON study_plan_runs(course_id);
"""


def migrate_study_plans(path, data_dir, fresh=False):
    from .agent_storage import _backup

    with connection(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 5:
            return
    if not fresh:
        backup = Path(data_dir) / "backups/study-plan-v5/library.db"
        backup.parent.mkdir(parents=True, exist_ok=True)
        _backup(path, backup)
    with connection(path) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('PRAGMA user_version').fetchone()[0] < 5:
            for statement in SCHEMA.strip().rstrip(';').split(';'):
                db.execute(statement)
            db.execute('PRAGMA user_version=5')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class SQLitePlanStore:
    def __init__(self, path):
        self.path = path

    @staticmethod
    def _state(db, course_id):
        row = db.execute("SELECT * FROM study_plans WHERE course_id=?", (course_id,)).fetchone()
        return dict(row) if row else dict(active_id=None, draft_id=None, supplement="", supplement_version=0,
                                          current_task_id=None)

    @staticmethod
    def _fingerprint(db, course_id):
        return material_fingerprint(db.execute("SELECT d.id,d.sha256 FROM documents d LEFT JOIN folder_documents f ON f.document_id=d.id WHERE d.course_id=? AND (f.state IS NULL OR f.state='ready')", (course_id,)))

    @staticmethod
    def _version(db, version_id):
        if not version_id:
            return None
        row = dict(db.execute("SELECT * FROM study_plan_versions WHERE id=?", (version_id,)).fetchone())
        draft = row.pop("draft_json")
        row["coverage"] = json.loads(row["coverage"])
        if draft is not None:
            row.update(json.loads(draft))
        else:
            for key in ("exam", "topics", "tasks"):
                row[key] = [json.loads(item["payload"]) for item in db.execute(
                    "SELECT payload FROM study_plan_items WHERE version_id=? AND kind=? ORDER BY position",
                    (version_id, key))]
        return row

    @staticmethod
    def _init(db, course_id):
        db.execute("INSERT OR IGNORE INTO study_plans(course_id) VALUES (?)", (course_id,))

    @staticmethod
    def _current_input(db, course_id, state, draft):
        return (draft["base_id"] == state["active_id"] and
                draft["supplement_version"] == state["supplement_version"] and
                draft["fingerprint"] == SQLitePlanStore._fingerprint(db, course_id))

    def read(self, course_id):
        with connection(self.path) as db:
            db.execute("BEGIN")
            state = self._state(db, course_id)
            active = self._version(db, state["active_id"])
            draft = self._version(db, state["draft_id"])
            completed = [row[0] for row in db.execute(
                "SELECT task_id FROM study_plan_progress WHERE course_id=?", (course_id,))]
            run = db.execute("SELECT payload FROM study_plan_runs WHERE course_id=? ORDER BY rowid DESC LIMIT 1",
                             (course_id,)).fetchone()
            if draft:
                draft["stale"] = not self._current_input(db, course_id, state, draft)
                keep = {item["id"] for item in draft["tasks"]}
                draft["kept_progress"] = sum(task_id in keep for task_id in completed)
                draft["lost_progress"] = sum(task_id not in keep for task_id in completed)
            return {"active": active, "draft": draft, "supplement": state["supplement"],
                    "supplement_version": state["supplement_version"],
                    "stale": bool(active and (active["fingerprint"] != self._fingerprint(db, course_id) or
                                             active["supplement_version"] != state["supplement_version"])),
                    "progress": progress_for(active["tasks"] if active else [], completed, state["current_task_id"]),
                    "run": json.loads(run[0]) if run else None}

    def save_supplement(self, course_id, text, expected):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            self._init(db, course_id)
            state = self._state(db, course_id)
            if state["supplement_version"] != expected:
                raise StudyError("考纲补充已变更，请重新打开学习进度后再保存。", 409)
            if state["supplement"] != text:
                db.execute("UPDATE study_plans SET supplement=?,supplement_version=supplement_version+1 WHERE course_id=?",
                           (text, course_id))

    def stage(self, course_id, draft, run):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            self._init(db, course_id)
            state = self._state(db, course_id)
            if not self._current_input(db, course_id, state, draft):
                raise StudyError("生成期间资料、考纲补充或生效计划已变更，请重新生成。", 409)
            active = self._version(db, state["active_id"])
            payload = draft["content"]
            payload["changes"] = reconcile(active, payload)
            payload['outline_changed'] = {kind: not active or active[kind] != payload[kind] for kind in ('exam', 'topics')}
            db.execute("INSERT INTO study_plan_versions VALUES (?,?,?,?,?,?,?,?,?)",
                       (draft["id"], course_id, draft["base_id"], draft["fingerprint"], draft["supplement_version"],
                        draft["prompt_version"], encode(draft["coverage"]), now(), encode(payload)))
            db.execute("UPDATE study_plans SET draft_id=? WHERE course_id=?", (draft["id"], course_id))
            if state["draft_id"]:
                db.execute("DELETE FROM study_plan_versions WHERE id=?", (state["draft_id"],))
            self._write_run(db, course_id, run)

    def publish(self, course_id, draft_id):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._state(db, course_id)
            if state["active_id"] == draft_id:
                return
            if state["draft_id"] != draft_id:
                raise StudyError("草稿已被替换，请重新查看。", 409)
            draft = self._version(db, draft_id)
            if not self._current_input(db, course_id, state, draft):
                raise StudyError("资料、考纲补充或生效计划已变更，请重新生成。", 409)
            db.executemany("INSERT INTO study_plan_items VALUES (?,?,?,?)",
                           [(draft_id, kind, index, encode(item)) for kind in ("exam", "topics", "tasks")
                            for index, item in enumerate(draft[kind])])
            keep = {item["id"] for item in draft["tasks"]}
            for row in list(db.execute("SELECT task_id FROM study_plan_progress WHERE course_id=?", (course_id,))):
                if row[0] not in keep:
                    db.execute("DELETE FROM study_plan_progress WHERE course_id=? AND task_id=?", (course_id, row[0]))
            current = state["current_task_id"] if state["current_task_id"] in keep else None
            db.execute("UPDATE study_plans SET active_id=?,draft_id=NULL,current_task_id=? WHERE course_id=?",
                       (draft_id, current, course_id))
            db.execute("UPDATE study_plan_versions SET draft_json=NULL WHERE id=?", (draft_id,))

    def change_progress(self, course_id, task_id, status):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._state(db, course_id)
            plan = self._version(db, state["active_id"])
            if not plan or not any(task["id"] == task_id for task in plan["tasks"]):
                raise StudyError("该任务不在本课程的生效计划中。", 404)
            if status == "current":
                if not db.execute("SELECT 1 FROM study_plan_progress WHERE course_id=? AND task_id=?",
                                  (course_id, task_id)).fetchone():
                    db.execute("UPDATE study_plans SET current_task_id=? WHERE course_id=?", (task_id, course_id))
            elif status == "completed":
                db.execute("INSERT OR IGNORE INTO study_plan_progress VALUES (?,?)", (course_id, task_id))
                db.execute("UPDATE study_plans SET current_task_id=NULL WHERE course_id=? AND current_task_id=?",
                           (course_id, task_id))
            elif status == "pending":
                db.execute("DELETE FROM study_plan_progress WHERE course_id=? AND task_id=?", (course_id, task_id))

    @staticmethod
    def _write_run(db, course_id, run):
        db.execute("INSERT INTO study_plan_runs VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,"
                   "payload=excluded.payload", (run["run_id"], course_id, run["status"], encode(run)))

    def save_run(self, course_id, run):
        with connection(self.path) as db:
            self._write_run(db, course_id, run)

    def get_run(self, course_id, run_id):
        with connection(self.path) as db:
            row = db.execute("SELECT payload FROM study_plan_runs WHERE id=? AND course_id=?", (run_id, course_id)).fetchone()
            return json.loads(row[0]) if row else None

    def recover(self):
        with connection(self.path) as db:
            for row in list(db.execute("SELECT course_id,payload FROM study_plan_runs WHERE status IN ('queued','running')")):
                run = json.loads(row["payload"])
                run.update(status="interrupted", detail="服务已重启，生成中断；可重新生成。")
                self._write_run(db, row["course_id"], run)
