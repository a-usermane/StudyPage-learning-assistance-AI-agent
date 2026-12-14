"""Local plugin API. All writes target the caller's reviewed revision."""

from fastapi import APIRouter, Request, Response, Form, File, UploadFile
from pydantic import Field, SecretStr

from backend.api.extensions import Revision, Toggle
from backend.domain.models import StudyError

router = APIRouter(prefix="/api/agent")


class Content(Revision):
    content: dict


class Order(Revision):
    order: list[str]


class Install(Revision):
    token: str
    id: str
    selected: list[str] | None = None
    rename: dict[str, str] = Field(default_factory=dict)


class Grant(Revision):
    fingerprint: str
    tools: list[str]


class Credential(Revision):
    token: SecretStr


@router.get("/plugins")
def catalog(request: Request):
    return request.app.state.plugins.list()


@router.get("/plugins/{key}")
def detail(key: str, request: Request):
    return request.app.state.plugins.detail(key)


@router.post("/plugins")
def create(payload: Content, request: Request):
    return request.app.state.plugins.update(
        payload.expected_version, "create", payload.content.get("id"), data=payload.content
    )


@router.put("/plugins/{key}")
def edit(key: str, payload: Content, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "edit", key, data=payload.content)


@router.put("/plugins/{key}/enabled")
def enable(key: str, payload: Toggle, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "toggle", key, enabled=payload.enabled)


@router.put("/plugin-order")
def priority(payload: Order, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "order", order=payload.order)


@router.post("/plugins/{key}/restore")
def restore(key: str, payload: Revision, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "restore", key)


@router.post("/plugins/{key}/rollback")
def rollback(key: str, payload: Revision, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "rollback", key)


@router.delete("/plugins/{key}")
def uninstall(key: str, payload: Revision, request: Request):
    return request.app.state.plugins.update(payload.expected_version, "delete", key)


@router.get("/plugins/{key}/export")
def export(key: str, request: Request):
    service = request.app.state.plugins
    content = service.detail(key)["content"]
    if not content:
        raise StudyError("插件内容损坏。", 409)
    return Response(
        service.export(content),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{key}.zip"'},
    )


@router.post("/plugin-imports/preview")
def preview(
    request: Request,
    files: list[UploadFile] = File(default=[]),
    paths: list[str] = Form(default=[]),
    url: str = Form("", max_length=2048),
    token: str = Form(""),
    root: str | None = Form(None),
    target: str | None = Form(None),
):
    if len(files) != len(paths) or len(files) > 512 or sum(map(bool, (files, url, token))) != 1:
        raise StudyError("请提供一种导入来源，最多 512 个文件。")
    return request.app.state.plugin_imports.preview(
        [(p, f.file.read()) for p, f in zip(paths, files)], url, token, root, target
    )


@router.post("/plugin-imports/confirm")
def confirm(payload: Install, request: Request):
    return request.app.state.plugin_imports.confirm(
        payload.token, payload.expected_version, payload.id, payload.selected, payload.rename
    )


@router.delete("/plugin-imports/{token}")
def cancel(token: str, request: Request):
    return request.app.state.plugin_imports.cancel(token)


@router.post("/plugins/{key}/check-update")
def check(key: str, request: Request):
    return request.app.state.plugin_imports.check(key)


@router.get("/mcp/{name}/review")
def review(name: str, request: Request):
    return request.app.state.plugin_permissions.review(name)


@router.post("/mcp/{name}/authorize")
def authorize(name: str, payload: Grant, request: Request):
    return request.app.state.plugin_permissions.update(
        name, payload.expected_version, "authorize", tools=payload.tools, fingerprint=payload.fingerprint
    )


@router.delete("/mcp/{name}/authorize")
def revoke(name: str, payload: Revision, request: Request):
    return request.app.state.plugin_permissions.update(name, payload.expected_version, "revoke")


@router.put("/mcp/{name}/credential")
def credential(name: str, payload: Credential, request: Request):
    return request.app.state.plugin_permissions.update(
        name, payload.expected_version, "credential", token=payload.token.get_secret_value()
    )
