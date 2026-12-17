"""Local model preferences and content-free call accounting."""
import json
from .agent_storage import _backup
from .sqlite_connection import connection
from backend.domain.models import now


def migrate_models(path, data_dir, fresh):
    with connection(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 9:
            return
        if not fresh:
            dest = data_dir / "backups/models-v9/library.db"
            dest.parent.mkdir(parents=True, exist_ok=True)
            _backup(path, dest)
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS model_settings (id TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS model_calls (
          id TEXT PRIMARY KEY, run_id TEXT NOT NULL, course_id TEXT, action TEXT NOT NULL,
          created_at TEXT NOT NULL, connection_id TEXT, model TEXT, payload TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS model_calls_time ON model_calls(created_at);
        CREATE INDEX IF NOT EXISTS model_calls_course ON model_calls(course_id, created_at);
        """)
        for row in db.execute("""SELECT a.*, r.updated_at FROM agent_results a
                                 JOIN runs r ON a.run_id=r.id WHERE a.run_summary IS NOT NULL"""):
            try:
                summary = json.loads(row["run_summary"])
                if not all(isinstance(summary.get(k), int) for k in ('input_tokens','output_tokens')):
                    continue
            except (TypeError, ValueError, AttributeError):
                continue
            payload = dict(status='complete', source='historical', calls=summary.get('model_calls',1),
                           input=summary['input_tokens'], output=summary['output_tokens'], cost=None,
                           duration_ms=summary.get('duration_ms'))
            db.execute("INSERT OR IGNORE INTO model_calls VALUES (?,?,?,?,?,?,?,?)",
                       ('old:'+row['run_id'],row['run_id'],row['course_id'],row['action'],row['updated_at'],
                        'legacy',summary.get('model',''),json.dumps(payload)))
        db.execute("PRAGMA user_version=9")


class ModelStore:
    def __init__(self, path):
        self.path = path
        with connection(path) as db:
            db.execute("""UPDATE model_calls SET payload=json_set(payload,'$.status','interrupted')
                          WHERE json_extract(payload,'$.status')='running'""")

    def get(self, key):
        with connection(self.path) as db:
            item = db.execute('SELECT value FROM model_settings WHERE id=?',(key,)).fetchone()
            return json.loads(item[0]) if item else {}

    def save(self, key, value):
        with connection(self.path) as db:
            db.execute('INSERT OR REPLACE INTO model_settings VALUES (?,?)',(key,json.dumps(value)))

    def record(self, call_id, run_id, course_id, action, config, payload):
        with connection(self.path) as db:
            db.execute("""INSERT INTO model_calls VALUES(?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
                       (call_id,run_id,course_id,action,now(),config.get('connection_id','legacy'),
                        config['model'],json.dumps(payload,allow_nan=False)))

    def query(self, filters, page=None):
        params, where = [], []
        for key in ('course_id','connection_id','model','action'):
            if filters.get(key):
                params.append(filters[key])
                where.append('m.'+key+'=?')
        for key, op in [('start','>='),('end','<=')]:
            if filters.get(key):
                params.append(str(filters[key]))
                where.append("date(m.created_at,'localtime')"+op+"?")
        sql = """SELECT m.*,c.name course,date(m.created_at,'localtime') day
                 FROM model_calls m LEFT JOIN courses c ON m.course_id=c.id"""
        if where:
            sql += ' WHERE '+' AND '.join(where)
        sql += ' ORDER BY m.created_at DESC'
        if page is not None:
            sql += ' LIMIT 51 OFFSET ?'
            params.append((page-1)*50)
        with connection(self.path) as db:
            for row in db.execute(sql,params):
                data = dict(row)
                data.update(json.loads(data.pop("payload")))
                yield data
