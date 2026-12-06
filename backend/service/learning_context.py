from backend.domain.agent import LearningInput, PageInput
from backend.domain.learning_actions import ACTIONS
from backend.domain.models import StudyError


def prepare_model_input(request, source, tools, repository, course_context):
    policy = ACTIONS[request.action].context
    if policy.page_chars:
        text = repository.page_text(request.document_id, request.page_start, request.page_start)
        if not text.strip():
            raise StudyError("本页没有可提取正文，无法总结；扫描 PDF 首版不支持 OCR。")
        return LearningInput(request.action, page=PageInput(request.page_start, text[:policy.page_chars], len(text)))

    origin = None
    if source and policy.include_source:
        origin = {key: source[key] for key in ("kind", "name", "page_start", "page_end") if key in source}
        if source["kind"] == "document":
            origin["document_id"] = source["document_id"]
        elif source.get("related_document_id"):
            origin["related_document_id"] = source["related_document_id"]
    overview = course_context(request.course_id) if policy.include_overview and course_context else None
    if overview:
        overview = {key: overview[key] for key in ("course_name", "fields", "main_content", "stale") if key in overview}
    return LearningInput(
        action=request.action, question=request.question, selected_text=request.selected_text, origin=origin,
        local_context=(source or {}).get("local_context", "")[:policy.local_chars], overview=overview,
        materials=tuple(tools.current(policy.evidence_chars, record=False)) if policy.evidence_chars else (),
    )
