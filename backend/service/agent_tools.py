"""Course-bound tools and per-run evidence ledger, independent of the agent SDK."""
from backend.domain.models import StudyError
from backend.domain.learning_actions import ACTIONS

class CourseTools:
    def __init__(self, repository, retriever, request, allowed, max_calls, material_access=None, verify_materials=None):
        self.repository, self.retriever, self.request = repository, retriever, request
        self.allowed, self.max_calls = set(allowed), max_calls
        self.calls = 0
        self.material_access = material_access
        self.verify_materials = verify_materials
        self.used = {}
        if verify_materials and request.document_id:
            self.used[request.document_id] = material_access.versions[request.document_id]
        self.evidence = {}

    def count(self, name):
        if name not in self.allowed:
            raise StudyError("此功能未开放该工具。")
        self.calls += 1
        if self.calls > self.max_calls:
            raise StudyError("本次工具调用已达到限制，请缩小问题范围。")

    def record_evidence(self, rows):
        for row in rows:
            self.evidence[row["id"]] = row

    def verify_used(self):
        if self.verify_materials:
            self.verify_materials(dict(self.used))

    def accept(self, rows, limit=6000, *, record=True):
        result, used, seen = [], 0, set()
        for row in rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            if used >= limit:
                break
            row = dict(row)
            if self.material_access is not None and self.material_access.versions.get(row['document_id']) != row.get('revision'):
                continue
            if row.get('revision') is None:
                row.pop('revision', None)
            original_length = len(row['text'])
            row["text"] = row["text"][:min(2000,limit-used)]
            row['truncated'] = len(row['text']) < original_length
            used += len(row["text"])
            result.append(row)
        if self.verify_materials:
            versions = {row['document_id']: row['revision'] for row in result}
            if versions:
                self.verify_materials(versions)
                self.used.update(versions)
        if record:
            self.record_evidence(result)
        return result

    def current(self, limit=3000, *, record=True):
        r = self.request
        return self.accept(self.retriever.read(r.course_id, r.document_id, r.page_start, r.page_start),
                           limit, record=record) if r.document_id else []

    def list_documents(self):
        return [{key: doc[key] for key in ("id", "name", "category", "pages")} for doc in self.repository.documents(self.request.course_id)
                if self.material_access is None or doc['id'] in self.material_access.versions][:100]

    def search_documents(self, query, document_id=None, scope="current"):
        r = self.request
        if ACTIONS[r.action].document_tools_only and r.document_id:
            if document_id and document_id != r.document_id:
                raise StudyError("解释仅允许搜索当前文件。")
            document_id = r.document_id
        elif not document_id and scope != "course":
            document_id = r.document_id
        if document_id and self.material_access is not None and document_id not in self.material_access.versions:
            return []
        scope = {} if self.material_access is None else {'allowed': set(self.material_access.versions)}
        return self.accept(self.retriever.search(r.course_id,query,document_id,6,**scope))

    def read_pages(self, document_id, start, end=None):
        r = self.request
        if ACTIONS[r.action].document_tools_only and r.document_id and document_id != r.document_id:
            raise StudyError("解释仅允许读取当前文件。")
        if self.material_access is not None and document_id not in self.material_access.versions:
            raise StudyError('资料不在本轮已验证的课程范围内。', 404)
        return self.accept(self.retriever.read(r.course_id,document_id,start,end or start))

    def search_notes(self, query):
        return [{"id": note["id"], "body": note["body"][:1200], "name": note["name"], "kind": "user_note"}
                for note in self.repository.notes(self.request.course_id)
                if query.lower() in (note["body"]+' '+note["selected_text"]).lower()][:6]

    def citations(self, content):
        import re
        ids = list(dict.fromkeys(re.findall(r"\[ref:([a-zA-Z0-9_-]+)\]",content)))
        citations = []
        for key in ids:
            if key not in self.evidence:
                continue
            row = self.retriever.validate(self.request.course_id,key)
            if row and (self.material_access is None or self.material_access.versions.get(row['document_id']) == row.get('revision')):
                citations.append({k:row[k] for k in ('id','document_id','name','page_start','page_end','line_start','line_end','revision') if row.get(k) is not None or k in ('line_start','line_end')})
        return citations
