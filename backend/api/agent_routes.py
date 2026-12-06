"""Unified learning HTTP/SSE transport."""
import json
from typing import Literal
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr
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
    prompt_id: LearningAction | Literal["base", "course_overview", "study_plan"]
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
    context = learning.prepare(AgentRequest(course_id=course_id,**payload.model_dump()))
    queue,task = learning.start(context)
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
