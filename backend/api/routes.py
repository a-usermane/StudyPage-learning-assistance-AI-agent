"""HTTP transport and serialization only; all use cases delegate to the service."""
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from backend.config import ROOT
from backend.domain.models import StudyError
from .schemas import AnswerRequest, CourseRequest, DemoRequest

router = APIRouter(prefix="/api")

def library(request):
    return request.app.state.library

@router.get("/health")
def health(request: Request):
    settings = request.app.state.settings
    return {"app": "study-local", "mode": request.app.state.agent_settings.mode(), "data_dir": str(settings.data_dir),
            "schema_version": request.app.state.schema_version, "upload_limit": settings.upload_limit}

@router.get("/courses")
def courses(request: Request):
    return library(request).list_courses()

@router.post("/courses", status_code=201)
def create_course(payload: CourseRequest, request: Request):
    return library(request).create_course(payload.name)

@router.get("/courses/{course_id}")
def course(course_id: str, request: Request):
    return library(request).get_course(course_id)

@router.delete("/courses/{course_id}/pending")
def cancel_course(course_id: str, request: Request):
    library(request).cancel_course(course_id)
    return {"ok": True}

@router.get("/courses/{course_id}/documents")
def documents(course_id: str, request: Request):
    return library(request).list_documents(course_id)

@router.post("/courses/{course_id}/documents", status_code=201)
async def upload(course_id: str, request: Request, file: UploadFile = File(...), category: str = Form("other")):
    try:
        return await run_in_threadpool(library(request).import_document, course_id,
                                      file.filename, category, file.file)
    finally:
        await file.close()

@router.get("/documents/{document_id}/pages/{number}")
def page(document_id: str, number: int, request: Request, revision: str | None = None, offline: bool = False):
    service = library(request)
    doc = service.repository.document(document_id)
    if doc.get('storage') == 'folder':
        folders = request.app.state.folders
        with folders.hold(doc['course_id']):
            doc = service.repository.document(document_id)
            folders.read_document(doc['course_id'], doc, revision, offline=offline)
            return service.read_page(document_id, number, verified=True)
    return service.read_page(document_id, number)

@router.get("/documents/{document_id}/original")
def original(document_id: str, request: Request, revision: str | None = None):
    service = library(request)
    doc = service.repository.document(document_id)
    if doc.get('storage') == 'folder':
        folders = request.app.state.folders
        with folders.hold(doc['course_id']):
            doc = service.repository.document(document_id)
            raw = folders.read_document(doc['course_id'], doc, revision, original=True)
        # Stream only the verified byte snapshot, never reopen the path through FileResponse.
        media = 'application/pdf' if doc['extension'] == '.pdf' else 'application/octet-stream'
        return Response(raw, media_type=media, headers={'Cache-Control': 'no-store',
                         'Content-Disposition': 'inline' if media == 'application/pdf' else 'attachment'})
    doc, path = service.original(document_id)
    pdf = doc["extension"] == ".pdf"
    return FileResponse(path, media_type="application/pdf" if pdf else "application/octet-stream",
                        filename=doc["name"], content_disposition_type="inline" if pdf else "attachment")

@router.delete("/documents/{document_id}")
def delete_document(document_id: str, request: Request):
    library(request).delete_document(document_id)
    return {"ok": True}

@router.post("/demo")
def demo(payload: DemoRequest, request: Request):
    return library(request).answer(**payload.model_dump())

@router.get("/courses/{course_id}/messages")
def messages(course_id: str, request: Request):
    return library(request).history(course_id)

@router.post("/courses/{course_id}/messages", status_code=201)
def send_message(course_id: str, payload: AnswerRequest, request: Request):
    return library(request).answer(course_id=course_id, persist=True, **payload.model_dump())

def _notes_paused():
    raise StudyError("笔记功能暂时停用。", 503)


@router.api_route("/courses/{course_id}/notes", methods=["GET", "POST"], include_in_schema=False)
def course_notes_paused(course_id: str):
    _notes_paused()


@router.delete("/notes/{note_id}", include_in_schema=False)
def delete_note_paused(note_id: str):
    _notes_paused()


@router.get("/samples")
def samples():
    return [{"name": path.name, "url": "/samples/" + path.name}
            for path in sorted((ROOT / "samples").glob("*")) if path.is_file()]
