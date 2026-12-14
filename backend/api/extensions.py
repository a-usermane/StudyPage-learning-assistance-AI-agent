"""Local extension management. No endpoint accepts a server-side filesystem path."""
from fastapi import APIRouter, File, Form, Request, UploadFile
from pydantic import BaseModel, Field

from backend.domain.skills import SkillMode
from backend.domain.models import StudyError

router = APIRouter(prefix="/api/agent")


class Revision(BaseModel):
    expected_version: str


class SkillContent(BaseModel):
    display_name: str = ""
    description: str
    instructions: str
    references: dict[str, str] = Field(default_factory=dict)


class Change(Revision):
    mode: SkillMode | None = None
    content: SkillContent | None = None


class NewSkill(Change):
    id: str
    mode: SkillMode = SkillMode.MANUAL
    content: SkillContent


class ImportConfirmation(Revision):
    id: str
    token: str


class Toggle(Revision):
    enabled: bool


@router.get("/skills")
def skills(request: Request):
    return request.app.state.skills.list()


@router.get("/skills/{name}")
def detail(name: str, request: Request):
    return request.app.state.skills.detail(name)


@router.post("/skills")
def create(payload: NewSkill, request: Request):
    return request.app.state.skills.save(payload.expected_version, payload.id, operation="create",
                                         mode=payload.mode, content=payload.content.model_dump())


@router.put("/skills/{name}")
def edit(name: str, payload: Change, request: Request):
    return request.app.state.skills.save(payload.expected_version, name, operation="edit",
                                         mode=payload.mode, content=payload.content and payload.content.model_dump())


@router.delete("/skills/{name}")
def remove(name: str, payload: Revision, request: Request):
    return request.app.state.skills.save(payload.expected_version, name, operation="delete")


@router.post("/skills/{name}/restore")
def restore(name: str, payload: Revision, request: Request):
    return request.app.state.skills.save(payload.expected_version, name, operation="restore")


@router.post("/skill-imports/preview")
def preview(request: Request, files: list[UploadFile] = File(default=[]), paths: list[str] = Form(default=[]),
            url: str = Form("", max_length=2048), token: str = Form(""), root: str = Form("")):
    if len(files) != len(paths) or len(files) > 512 or sum(map(bool, (files, url, token))) != 1:
        raise StudyError("请提供一种有效导入来源，最多 512 个文件。")
    entries = [(path, file.file.read()) for path, file in zip(paths, files)]
    return request.app.state.skill_imports.preview(entries, url, token, root)


@router.post("/skill-imports/confirm")
def confirm(payload: ImportConfirmation, request: Request):
    return request.app.state.skill_imports.confirm(payload.token, payload.expected_version, payload.id)


@router.delete("/skill-imports/{token}")
def cancel(token: str, request: Request):
    return request.app.state.skill_imports.cancel(token)


@router.get("/mcp")
def services(request: Request):
    return request.app.state.mcp.list()


@router.put("/mcp/{name}")
def toggle(name: str, payload: Toggle, request: Request):
    return request.app.state.mcp.toggle(name, payload.expected_version, payload.enabled)


@router.post("/mcp/{name}/test")
async def test(name: str, request: Request):
    return await request.app.state.mcp.test(name)
