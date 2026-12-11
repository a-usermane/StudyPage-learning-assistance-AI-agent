"""Local lexical retrieval with stable page/line provenance."""
import re
from backend.dp.sqlite_connection import connection
from backend.dp.indexing import index_document
from backend.domain.models import Source, StudyError

class SQLiteRetriever:
    def __init__(self, repository):
        self.repository = repository
        self.path = repository.path

    def rebuild(self):
        with connection(self.path) as db:
            for row in db.execute("SELECT id FROM documents WHERE NOT EXISTS(SELECT 1 FROM chunks WHERE document_id=documents.id)").fetchall():
                index_document(db,row["id"])

    def _scope(self, course_id, document_id):
        self.repository.course(course_id)
        if document_id:
            Source(document_id,1,1).validate(self.repository.document(document_id),course_id)

    def search(self, course_id, query, document_id=None, limit=6, *, allowed=None):
        self._scope(course_id,document_id)
        limit = max(1,min(int(limit),6))
        terms = re.findall(r"[\w]+", query[:500])[:12]
        if not terms or (allowed is not None and not allowed):
            return []
        restriction = " AND NOT EXISTS(SELECT 1 FROM folder_documents x WHERE x.document_id=d.id AND x.state!='ready')"
        bound = ()
        if allowed is not None:
            bound = tuple(allowed)
            restriction += ' AND d.id IN (' + ','.join('?' for _ in bound) + ')'
        found = {}
        with connection(self.path) as db:
            for table, usable in (("chunks_words",terms),("chunks_grams",[t for t in terms if len(t)>=3])):
                if not usable:
                    continue
                match = ' OR '.join('"' + term.replace('"','""') + '"' for term in usable)
                sql = f"SELECT c.*,d.name,CASE WHEN EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id) THEN d.sha256 END AS revision FROM {table} f JOIN chunks c ON c.id=f.id JOIN documents d ON d.id=c.document_id WHERE {table} MATCH ? AND c.course_id=?"
                sql += restriction
                params = [match,course_id,*bound]
                if document_id:
                    sql += " AND c.document_id=?"; params.append(document_id)
                for row in db.execute(sql+f" ORDER BY bm25({table}) LIMIT ?", (*params,limit)):
                    found.setdefault(row["id"],dict(row))
            if not found:
                for term in terms[:4]:
                    sql = "SELECT c.*,d.name,CASE WHEN EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id) THEN d.sha256 END AS revision FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.course_id=? AND instr(lower(c.text),lower(?))>0"
                    sql += restriction
                    params = [course_id,term,*bound]
                    if document_id:
                        sql += " AND c.document_id=?"; params.append(document_id)
                    for row in db.execute(sql+" LIMIT ?",(*params,limit)):
                        found.setdefault(row["id"],dict(row))
        return list(found.values())[:limit]

    def read(self, course_id, document_id, start, end):
        doc = self.repository.document(document_id)
        Source(document_id,start,end).validate(doc,course_id)
        if end-start >= 3:
            raise StudyError("每次最多读取 3 页。")
        with connection(self.path) as db:
            return [dict(row) for row in db.execute("SELECT c.*,d.name,CASE WHEN EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id) THEN d.sha256 END AS revision FROM chunks c JOIN documents d ON d.id=c.document_id WHERE NOT EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id AND fd.state!='ready') AND c.document_id=? AND c.page_start BETWEEN ? AND ? ORDER BY c.page_start,c.line_start,c.rowid LIMIT 12",(document_id,start,end))]

    def validate(self, course_id, chunk_id):
        with connection(self.path) as db:
            row = db.execute("SELECT c.*,d.name,CASE WHEN EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id) THEN d.sha256 END AS revision FROM chunks c JOIN documents d ON d.id=c.document_id WHERE NOT EXISTS(SELECT 1 FROM folder_documents fd WHERE fd.document_id=d.id AND fd.state!='ready') AND c.id=? AND c.course_id=?",(chunk_id,course_id)).fetchone()
            return dict(row) if row else None
