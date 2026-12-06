"""HTTP transport for the course-owned plan."""
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from backend.domain.models import StudyError


router = APIRouter(prefix="/api/courses/{course_id}/study-plan")


class Supplement(BaseModel):
    text: str = Field(max_length=2000)
    expected_version: int = Field(ge=0)


class Generate(BaseModel):
    mode: Literal["demo", "live"] | None = None


class Publish(BaseModel):
    draft_id: str = Field(min_length=1, max_length=64)


class Progress(BaseModel):
    status: Literal["completed", "pending"]


def service(request):
    value = request.app.state.study_plan
    if value is None:
        raise StudyError('本应用实例未启用学习计划。', 503)
    return value


@router.get("")
def get(course_id: str, request: Request):
    return service(request).get(course_id)


@router.put("/supplement")
def supplement(course_id: str, value: Supplement, request: Request):
    return service(request).supplement(course_id, value.text, value.expected_version)


@router.post("/runs", status_code=202)
async def generate(course_id: str, value: Generate, request: Request):
    return service(request).start(course_id, value.mode)


@router.get("/runs/{run_id}")
def run(course_id: str, run_id: str, request: Request):
    return service(request).run(course_id, run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel(course_id: str, run_id: str, request: Request):
    return service(request).cancel(course_id, run_id)


@router.post("/publish")
def publish(course_id: str, value: Publish, request: Request):
    return service(request).publish(course_id, value.draft_id)


@router.patch("/tasks/{task_id}/progress")
def progress(course_id: str, task_id: str, value: Progress, request: Request):
    return service(request).progress(course_id, task_id, value.status)
