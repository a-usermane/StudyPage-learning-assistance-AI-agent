"""SQLite ownership and atomic index updates for linked folders."""
from pathlib import Path

from backend.domain.models import StudyError, now
from .indexing import index_document
from .sqlite_connection import connection


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS course_folders (
        course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
        root TEXT NOT NULL, identity TEXT NOT NULL UNIQUE, label TEXT NOT NULL,
        generation INTEGER NOT NULL, synced_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS folder_documents (
        document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
        course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
        relative TEXT NOT NULL, path_key TEXT NOT NULL, state TEXT NOT NULL
        CHECK(state IN ('ready','missing','hidden','failed')),
        UNIQUE(course_id,path_key))""",
)


def migrate_folders(path, data_dir, fresh):
    with connection(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 6:
            return
    if not fresh:
        from .agent_storage import _backup
        backup = Path(data_dir) / "backups/folders-v6/library.db"
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            _backup(path, backup)
    with connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        for sql in SCHEMA:
            db.execute(sql)
        db.execute("PRAGMA user_version=6")


class FolderStore:
    def __init__(self, path):
        self.path = path

    def binding(self, course_id):
        with connection(self.path) as db:
            row = db.execute("SELECT * FROM course_folders WHERE course_id=?", (course_id,)).fetchone()
            return dict(row) if row else None

    def owner(self, identity):
        with connection(self.path) as db:
            row = db.execute("SELECT course_id FROM course_folders WHERE identity=?", (identity,)).fetchone()
            return row["course_id"] if row else None

    def entries(self, course_id):
        with connection(self.path) as db:
            rows = db.execute("""SELECT d.*, f.relative, f.path_key, f.state FROM documents d
                              JOIN folder_documents f ON f.document_id=d.id WHERE f.course_id=?""", (course_id,))
            return {row["path_key"]: dict(row) for row in rows}

    def apply(self, *, course, create, root, identity, label, generation, changes, statuses):
        course_id = course.id if create else course
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT course_id FROM course_folders WHERE identity=?", (identity,)).fetchone()
            if owner and owner["course_id"] != course_id:
                raise StudyError("该目录已绑定其他课程。", 409)
            if create:
                db.execute("INSERT INTO courses VALUES (?,?,?,?)", (course_id, course.name, "ready", course.created_at))
                db.execute("INSERT INTO course_folders VALUES (?,?,?,?,?,?)", (course_id, root, identity, label, 1, now()))
            elif not db.execute("""UPDATE course_folders SET root=?, identity=?, label=?,
                    generation=generation+1, synced_at=? WHERE course_id=? AND generation=?""",
                    (root, identity, label, now(), course_id, generation)).rowcount:
                raise StudyError("目录记录已变化，请重新打开预览。", 409)
            for old, relative, doc, pages in changes:
                if old:
                    db.execute("""UPDATE documents SET name=?,extension=?,size=?,sha256=?,pages=?,warning=? WHERE id=?""",
                               (doc.name, doc.extension, doc.size, doc.sha256, doc.pages, doc.warning, doc.id))
                    db.execute("UPDATE folder_documents SET state='ready', relative=? WHERE document_id=?", (relative, doc.id))
                else:
                    db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?)", (doc.id, doc.course_id, doc.name,
                               doc.extension, doc.category, doc.size, doc.sha256, doc.pages, doc.warning, doc.created_at))
                    db.execute("INSERT INTO folder_documents VALUES (?,?,?,?, 'ready')", (doc.id, course_id, relative, relative.casefold()))
                if pages is not None:
                    db.execute("DELETE FROM pages WHERE document_id=?", (doc.id,))
                    db.executemany("INSERT INTO pages VALUES (?,?,?)", [(doc.id, index, text) for index, text in enumerate(pages, 1)])
                    index_document(db, doc.id)
            for identity, state in statuses.items():
                db.execute("UPDATE folder_documents SET state=? WHERE document_id=? AND state!='hidden'", (state, identity))

    def hide(self, course_id, document_id):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("UPDATE folder_documents SET state='hidden' WHERE course_id=? AND document_id=?",
                              (course_id, document_id)).rowcount:
                raise StudyError("文件夹资料不存在。", 404)
            db.execute("UPDATE course_folders SET generation=generation+1 WHERE course_id=?", (course_id,))
