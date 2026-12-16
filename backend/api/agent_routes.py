"""Unified learning HTTP/SSE transport."""
from functools import partial
import json
from typing import Literal
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from backend.domain.models import StudyError
from backend.domain.agent import AgentRequest
from .schemas import TextSourceRequest
from backend.domain.learning_actions import LearningAction

router = APIRouter(prefix="/api")

class RunRequest(BaseModel):
    action: LearningAction = LearningAction.ASK
    question: str = Field(default="",max_length=2000)
    source: TextSourceRequest | None = None
    document_id: str | None = None
    page_start: int = Field(default=1,ge=1)
    page_end: int | None = Field(default=None,ge=1)
    selected_text: str = Field(default="",max_length=5000)
    session_id: str | None = Field(default=None,max_length=64)
    study_task_id: str | None = Field(default=None,min_length=1,max_length=64)
    persist: bool = True
    offline_snapshot: bool = False
    skill_ids: tuple[str, ...] = Field(default=(), max_length=128)
    mode: Literal["demo","live"] | None = None

@router.get("/agent/status")
def status(request: Request):
    return request.app.state.agent_settings.status()

@router.post("/agent/config/reload")
def reload_config(request: Request):
    return request.app.state.agent_settings.reload()

class CredentialRequest(BaseModel):
    model_id: str
    api_key: SecretStr

@router.post("/agent/credentials")
def save_credentials(payload: CredentialRequest, request: Request):
    return request.app.state.agent_settings.save_api_key(payload.model_id, payload.api_key.get_secret_value())

class PromptRequest(BaseModel):
    prompt_id: LearningAction | Literal["base", "skill_routing", "course_overview", "study_plan"]
    content: str = Field(max_length=20000)
    expected_version: str

@router.get("/agent/prompts")
def prompt_settings(request: Request):
    return request.app.state.agent_settings.prompt_settings()

@router.post("/agent/prompts")
def save_prompt(payload: PromptRequest, request: Request):
    return request.app.state.agent_settings.save_prompt(**payload.model_dump())

@router.post("/agent/diagnose")
async def diagnose(request: Request):
    return await request.app.state.agent_settings.diagnose()

@router.post("/courses/{course_id}/agent/runs")
async def run(course_id: str, payload: RunRequest, request: Request):
    learning = request.app.state.learning
    folders = request.app.state.folders
    release = folders.lease(course_id) if folders else lambda: None
    try:
        doc_id = payload.source.id if payload.source and payload.source.kind == 'document' else payload.document_id
        if doc_id and folders and folders.binding(course_id):
            doc = request.app.state.library.repository.document(doc_id)
            if doc['course_id'] != course_id:
                raise StudyError('资料不属于当前课程。', 404)
        access = await run_in_threadpool(folders.evidence, course_id, payload.offline_snapshot,
                                         document_id=doc_id, only_current=bool(doc_id and payload.action != 'ask')) if folders else None
        if payload.offline_snapshot and access is None:
            raise StudyError('该课程不支持离线资料快照。', 409)
        value = AgentRequest(course_id=course_id, **payload.model_dump())
        context = learning.prepare(value, material_access=access,
                                   verify_materials=partial(folders.verify_versions, course_id) if not access.offline else None) if access is not None else learning.prepare(value)
        queue,task = learning.start(context)
    except BaseException:
        release()
        raise
    task.add_done_callback(lambda _: release())
    async def stream():
        async for event in learning.events(context,queue,task):
            yield f"event: {event.type}\ndata: {json.dumps(event.data,ensure_ascii=False)}\n\n"
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no","Cache-Control":"no-cache"})

@router.post("/courses/{course_id}/agent/runs/{run_id}/cancel")
async def cancel(course_id: str, run_id: str, request: Request):
    return request.app.state.learning.cancel(course_id,run_id)

@router.post("/courses/{course_id}/agent/runs/{run_id}/transfer")
async def transfer(course_id: str, run_id: str, request: Request):
    return await request.app.state.learning.transfer(course_id,run_id)
