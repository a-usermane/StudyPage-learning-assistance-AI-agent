"""Unified learning HTTP/SSE transport."""
import asyncio
from functools import partial
import json
from typing import Literal
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from backend.domain.models import StudyError
from backend.domain.agent import AgentRequest
from backend.service.run_manager import RunLease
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
    state = request.app.state
    if state.models:
        ref = state.models.catalog()['default']
        cfg = state.models.resolve(ref,state.models.registry.snapshot())
        try:
            async with asyncio.timeout(15):
                return await state.agent_settings.diagnostics.check(cfg)
        except TimeoutError:
            raise StudyError('测试连接超时。',504) from None
    return await state.agent_settings.diagnose()

async def prepare(course_id, payload, request, preview=False):
    learning = request.app.state.learning
    folders = request.app.state.folders
    lease = RunLease(folders,course_id)
    release = lambda: lease.release()
    try:
        doc_id = payload.source.id if payload.source and payload.source.kind == 'document' else payload.document_id
        if doc_id and folders and folders.binding(course_id):
            doc = request.app.state.library.repository.document(doc_id)
            if doc['course_id'] != course_id:
                raise StudyError('资料不属于当前课程。', 404)
        async def check():
            return await run_in_threadpool(folders.evidence,course_id,payload.offline_snapshot,
                document_id=doc_id,only_current=bool(doc_id and (preview or payload.action!='ask')))
        access = await check() if folders else None
        if payload.offline_snapshot and access is None:
            raise StudyError('该课程不支持离线资料快照。', 409)
        value = AgentRequest(course_id=course_id, **payload.model_dump())
        options = {'preview':True} if preview else {}
        if access is not None:
            options.update(material_access=access,verify_materials=partial(folders.verify_versions,course_id)
                           if not access.offline else None)
        context = learning.prepare(value,**options)
        if access is not None and not preview:
            async def validate():
                current = await check()
                if not current or current.fingerprint!=access.fingerprint:
                    raise StudyError('排队期间课程资料发生变化，请重新提问。',409)
            lease.validate = validate
            context.snapshot.models[context.profile['model']]['_lease'] = lease
        return context, release
    except BaseException:
        release()
        raise


@router.post("/courses/{course_id}/context")
async def budget(course_id:str,payload:RunRequest,request:Request):
    ctx, release = await prepare(course_id,payload.model_copy(update=dict(action=LearningAction.ASK,persist=True,
                    question=payload.question or ' ',mode='live',study_task_id=None)),request,True)
    try:
        return await run_in_threadpool(request.app.state.budget,ctx)
    finally:
        release()


@router.post("/courses/{course_id}/agent/runs")
async def run(course_id: str, payload: RunRequest, request: Request):
    manager = request.app.state.runs
    learning = request.app.state.learning
    free = manager.reserve(course_id,payload)
    release = lambda: None
    try:
        context,release = await prepare(course_id,payload,request)
        queue,task = learning.start(context)
    except BaseException:
        release()
        free()
        raise
    task.add_done_callback(lambda _: (release(),free()))
    events = learning.events(context,queue,task)
    if payload.persist:
        events = manager.publish(context,events).subscribe()
    return response(events)


@router.get('/agent/runs/active')
async def active(request:Request):
    state = request.app.state
    rows = state.runs.active()
    for name in ('overview','study_plan'):
        for course,(_,row) in getattr(getattr(state,name,None),'active',{}).items():
            rows.append(dict(course_id=course,action=name,run_id=row['run_id'],stage=row['status']))
    return rows


@router.get('/agent/runs/{run_id}/events')
async def subscribe(run_id:str,course_id:str,request:Request,after:int=0):
    return response(request.app.state.runs.find(run_id,course_id).subscribe(after))


def response(events):
    async def stream():
        async for event in events:
            yield f"event: {event.type}\ndata: {json.dumps(event.data,ensure_ascii=False)}\n\n"
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no","Cache-Control":"no-cache"})

@router.post("/courses/{course_id}/agent/runs/{run_id}/cancel")
async def cancel(course_id: str, run_id: str, request: Request):
    return request.app.state.learning.cancel(course_id,run_id)

@router.post("/courses/{course_id}/agent/runs/{run_id}/transfer")
async def transfer(course_id: str, run_id: str, request: Request):
    return await request.app.state.learning.transfer(course_id,run_id)
