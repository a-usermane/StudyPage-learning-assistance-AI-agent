"""Full-text index schema and writes within the caller's transaction."""
import hashlib

from backend.domain.models import CODE_EXTENSIONS

INDEX_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 page_start INTEGER NOT NULL, page_end INTEGER NOT NULL, line_start INTEGER, line_end INTEGER, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chunks_course ON chunks(course_id,document_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_words USING fts5(id UNINDEXED,text,tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_grams USING fts5(id UNINDEXED,text,tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS chunks_insert AFTER INSERT ON chunks BEGIN
 INSERT INTO chunks_words(id,text) VALUES(new.id,new.text);
 INSERT INTO chunks_grams(id,text) VALUES(new.id,new.text); END;
CREATE TRIGGER IF NOT EXISTS chunks_delete AFTER DELETE ON chunks BEGIN
 DELETE FROM chunks_words WHERE id=old.id; DELETE FROM chunks_grams WHERE id=old.id; END;
"""

def index_document(db, document_id):
    doc = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    db.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
    for page in db.execute("SELECT number,text FROM pages WHERE document_id=? ORDER BY number", (document_id,)).fetchall():
        text = page["text"]
        for start in range(0, len(text), 1800):
            part = text[start:start+2000]
            if not part.strip():
                continue
            key = hashlib.sha256(f"{document_id}:{page['number']}:{start}:{part}".encode()).hexdigest()[:24]
            line_start = text[:start].count('\n') + 1 if doc["extension"] in CODE_EXTENSIONS else None
            line_end = line_start + part.count('\n') if line_start else None
            db.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?,?,?)", (key,doc["course_id"],document_id,page["number"],page["number"],line_start,line_end,part))
