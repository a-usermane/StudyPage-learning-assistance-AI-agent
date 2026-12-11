"""Read-only course material snapshots for course-wide generation."""
import asyncio
from dataclasses import dataclass
from backend.domain.models import StudyError, material_fingerprint
from typing import Protocol


class MaterialQueries(Protocol):
    def documents(self, course_id: str) -> list[dict]: ...
    def page_text(self, document_id: str, start: int, end: int) -> str: ...


@dataclass(frozen=True)
class MaterialSnapshot:
    documents: tuple[dict, ...]
    fingerprint: str


@dataclass(frozen=True)
class MaterialText:
    pages: list[dict]
    coverage: dict


class CourseMaterials:
    def __init__(self, queries: MaterialQueries):
        self.queries = queries

    def snapshot(self, course_id):
        documents = tuple(self.queries.documents(course_id))
        return MaterialSnapshot(documents, material_fingerprint(documents))

    @staticmethod
    async def verify_folder(folders, course_id, snapshot):
        if folders:
            access = await asyncio.to_thread(folders.evidence, course_id, strict=True)
            if access and access.fingerprint != snapshot.fingerprint:
                raise StudyError('资料版本已变化，请重新生成。', 409)

    async def read(self, snapshot: MaterialSnapshot) -> MaterialText:
        pages, unread = [], []
        total = 0
        for doc in snapshot.documents:
            for number in range(1, doc["pages"] + 1):
                text = self.queries.page_text(doc["id"], number, number)
                source = dict(document_id=doc["id"], name=doc["name"], page=number)
                if doc.get('revision'):
                    source['revision'] = doc['revision']
                if text.strip():
                    pages.append({**source, "text": text})
                else:
                    unread.append(source)
                total += 1
                if total % 20 == 0:
                    await asyncio.sleep(0)
        return MaterialText(pages, dict(read_pages=len(pages), total_pages=total, unread_pages=unread, user_only=not pages))
