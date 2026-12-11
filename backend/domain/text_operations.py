"""Framework-neutral text source contracts."""
from dataclasses import dataclass
from typing import Literal, NotRequired, Protocol, TypedDict

SourceKind = Literal["document", "message", "note"]


class SourceSnapshot(TypedDict):
    kind: SourceKind
    id: str
    document_id: str | None
    name: str
    page_start: int
    page_end: int
    selected_text: str
    local_context: str
    start: NotRequired[int]
    end: NotRequired[int]
    text_field: NotRequired[str]
    related_document_id: NotRequired[str | None]
    citations: NotRequired[list[dict]]
    revision: NotRequired[str]


@dataclass(frozen=True)
class SourceText:
    course_id: str
    text: str
    document_id: str | None
    citations: list[dict]


class SourceQueries(Protocol):
    def document(self, document_id: str) -> dict: ...
    def page_text(self, document_id: str, start: int, end: int) -> str: ...
    def source_text(self, kind: SourceKind, identity: str, field: str) -> SourceText: ...

@dataclass(frozen=True)
class TextOperationSource:
    kind: SourceKind
    id: str
    page_start: int = 1
    page_end: int | None = None
    start: int | None = None
    end: int | None = None
    text_field: str = 'body'
    revision: str | None = None

class OverviewStore(Protocol):
    def load(self, course_id: str) -> dict | None: ...
    def save(self, course_id: str, value: dict, expected_version: str) -> dict: ...
    def run(self, course_id: str, run_id: str, value: dict | None = None) -> dict | None: ...
    def latest(self, course_id: str) -> dict | None: ...
    def cached(self, course_id: str, key: str, value: dict | None = None) -> dict | None: ...

class OverviewGenerator(Protocol):
    async def generate(self, snapshot, course_id, course_name, supplement, pages, manifest, progress) -> dict: ...
