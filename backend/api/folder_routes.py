"""Native selection, capability-based confirmation and snapshot status."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from backend.domain.models import StudyError

router = APIRouter(prefix="/api")


class FolderPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    action: Literal["open", "sync", "rebind"]


class FolderConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=100)
    files: list[str] = Field(max_length=400)
    mode: Literal["live", "demo"] | None = None


def folders(request):
    service = request.app.state.folders
    if service is None:
        raise StudyError("本应用实例未启用文件夹课程。", 503)
    return service


def local_ui(request):
    # Native picker and confirmation require a same-origin browser action.
    expected = str(request.base_url).rstrip("/")
    if request.headers.get("origin") != expected or request.headers.get("x-study-ui") != "folder":
        raise StudyError("请从 StudyPage 页面操作文件夹。", 403)


@router.post("/folders/previews")
def preview(payload: FolderPreview, request: Request):
    local_ui(request)
    if (payload.action == "open") != (payload.course_id is None):
        raise StudyError("目录操作与课程不匹配。")
    return folders(request).preview(payload.course_id, select=payload.action != "sync")


@router.delete("/folders/previews/{token}")
def cancel(token: str, request: Request):
    local_ui(request)
    folders(request).cancel(token)
    return {"ok": True}


@router.post("/folders/previews/{token}/confirm")
async def confirm(token: str, payload: FolderConfirm, request: Request):
    local_ui(request)
    value = await run_in_threadpool(folders(request).confirm, token, payload.name, payload.files)
    if value["created"]:
        try:
            request.app.state.overview.start(value["course_id"], mode=payload.mode, initial=True)
        except StudyError as error:
            value["overview_notice"] = str(error)
    return value


@router.get("/courses/{course_id}/folder")
def status(course_id: str, request: Request):
    value = folders(request).status(course_id)
    if value is None:
        raise StudyError("该课程不是文件夹课程。", 404)
    return value


@router.post("/courses/{course_id}/folder/hidden/{document_id}")
def hide(course_id: str, document_id: str, request: Request):
    local_ui(request)
    folders(request).hide(course_id, document_id)
    return {"ok": True}
