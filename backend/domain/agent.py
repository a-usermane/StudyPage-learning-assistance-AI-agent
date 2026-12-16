"""Framework-neutral learning runtime contracts."""
from dataclasses import dataclass, field
from typing import AsyncIterator, NotRequired, Protocol, TypedDict

from .models import Message
from .run_record import RunRecord
from .skills import SkillInvocationPlan
from .text_operations import SourceSnapshot

class Citation(TypedDict):
    id: str
    document_id: str | None
    name: str
    page_start: int
    page_end: int
    line_start: int | None
    line_end: int | None
    revision: NotRequired[str]

class SearchChunk(Citation):
    course_id: str
    text: str

class AgentResult(TypedDict):
    run_id: str
    mode: str
    content: str
    citations: list[Citation]

@dataclass(frozen=True)
class AgentRequest:
    course_id: str
    action: str = "ask"
    question: str = ""
    document_id: str | None = None
    page_start: int = 1
    page_end: int | None = None
    selected_text: str = ""
    session_id: str | None = None
    persist: bool = True
    mode: str | None = None
    source: dict | None = None
    study_task_id: str | None = None
    offline_snapshot: bool = False
    skill_ids: tuple[str, ...] = ()

@dataclass(frozen=True)
class RunEvent:
    type: str
    data: dict = field(default_factory=dict)

@dataclass(frozen=True)
class ConfigSnapshot:
    version: str
    mode: str
    models: dict
    profiles: dict
    prompts: dict
    skills: dict
    mcp: dict
    plugins: tuple
    plugin_docs: dict = field(default_factory=dict)
    supplements: dict = field(default_factory=dict)
    originals: dict = field(default_factory=dict)

class CourseToolAccess(Protocol):
    allowed: set[str]
    def count(self, name: str) -> None: ...
    def current(self, limit: int = 3000, *, record: bool = True) -> list[dict]: ...
    def record_evidence(self, rows: list[dict]) -> None: ...
    def list_documents(self) -> list[dict]: ...
    def search_documents(self, query: str, document_id: str | None = None, scope: str = "current") -> list[dict]: ...
    def read_pages(self, document_id: str, start: int, end: int | None = None) -> list[dict]: ...
    def search_notes(self, query: str) -> list[dict]: ...
    def citations(self, content: str) -> list[Citation]: ...


@dataclass(frozen=True)
class PageInput:
    number: int
    text: str
    total_chars: int


@dataclass(frozen=True)
class LearningInput:
    action: str
    question: str = ""
    selected_text: str = ""
    origin: dict | None = None
    local_context: str = ""
    overview: dict | None = None
    materials: tuple[dict, ...] = ()
    page: PageInput | None = None
    study_task: dict | None = None


@dataclass
class RunContext:
    run_id: str
    thread_id: str
    request: AgentRequest
    snapshot: ConfigSnapshot
    profile: dict
    mode: str
    tools: CourseToolAccess
    source: SourceSnapshot | None = None
    prompt: str = ""
    model_input: LearningInput | None = None
    session: "SessionState" = field(default_factory=lambda: SessionState())
    material_notice: str = ""
    loaded_skills: list[dict] = field(default_factory=list)
    skill_plan: SkillInvocationPlan = field(default_factory=SkillInvocationPlan)
    evidence_version: str = ""
    evidence_changed: bool = False
    record: RunRecord = field(default_factory=RunRecord)


@dataclass(frozen=True)
class SessionState:
    messages: list[dict] = field(default_factory=list)
    summary: str = ""
    artifacts: dict = field(default_factory=dict)
    evidence_version: str = ""


@dataclass(frozen=True)
class RuntimeAnswer:
    content: str
    session: SessionState
    exposed_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class StoredReply:
    run_id: str
    course_id: str
    mode: str
    content: str
    question: str
    action: str
    source: SourceSnapshot | None
    citations: list[Citation]
    version: str
    transferred: bool = False
    skills: tuple[dict, ...] = ()
    run_summary: dict | None = None


@dataclass(frozen=True)
class SessionUpdate:
    thread_id: str
    action: str
    state: SessionState

class AgentRunner(Protocol):
    def stream(self, request: AgentRequest, context: RunContext) -> AsyncIterator[RunEvent | RuntimeAnswer]: ...

class ModelGateway(Protocol):
    def create(self, model: dict): ...

class Retriever(Protocol):
    def search(self, course_id: str, query: str, document_id: str | None = None, limit: int = 6, *, allowed: set[str] | None = None) -> list[dict]: ...
    def read(self, course_id: str, document_id: str, start: int, end: int) -> list[dict]: ...
    def validate(self, course_id: str, chunk_id: str) -> SearchChunk | None: ...

class AgentPersistence(Protocol):
    def load(self, thread_id: str) -> SessionState: ...
    def run(self, run_id: str, course_id: str, thread_id: str, status: str, version: str) -> None: ...
    def complete(self, reply: StoredReply, messages: list[Message], session: SessionUpdate | None) -> None: ...
    def reply(self, course_id: str, run_id: str) -> StoredReply | None: ...
    def transfer(self, reply: StoredReply, messages: list[Message], session: SessionUpdate | None) -> None: ...


class ModelDiagnostics(Protocol):
    async def check(self, model: dict) -> dict: ...

class ProfileRegistry(Protocol):
    def snapshot(self) -> ConfigSnapshot: ...
    def reload(self): ...
    def status(self) -> dict: ...
    def save_api_key(self, model_id: str, api_key: str): ...
    def prompt_settings(self) -> dict: ...
    def save_prompt(self, prompt_id: str, content: str, expected_version: str): ...
