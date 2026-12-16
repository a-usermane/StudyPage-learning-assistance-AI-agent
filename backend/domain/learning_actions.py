from dataclasses import dataclass
from enum import StrEnum


class LearningAction(StrEnum):
    ASK = "ask"
    TRANSLATE = "translate"
    EXPLAIN = "explain"
    EXPLAIN_DETAIL = "explain_detail"
    SUMMARY = "summary"


@dataclass(frozen=True)
class ContextPolicy:
    local_chars: int = 0
    evidence_chars: int = 0
    page_chars: int = 0
    include_overview: bool = False
    include_source: bool = False
    # None uses the course conversation; 0 is stateless; N retains N selection turns.
    history_turns: int | None = 0
    history_on_followup: bool = False
    # None permits the configured course tools; a set restricts the profile.
    allowed_tools: frozenset[str] | None = frozenset()
    allowed_skills: frozenset[str] | None = frozenset()
    direct: bool = False

    def restrict_profile(self, profile):
        return {
            **profile,
            "tools": [name for name in profile.get("tools", [])
                      if name != "search_notes" and (self.allowed_tools is None or name in self.allowed_tools)],
            "skills": [name for name in profile.get("skills", [])
                       if self.allowed_skills is None or name in self.allowed_skills],
        }


@dataclass(frozen=True)
class ActionPolicy:
    label: str
    context: ContextPolicy
    needs_question: bool = False
    needs_selection: bool = False
    source_kind: str | None = None
    document_tools_only: bool = False
    demo_action: str | None = None


DOCUMENT_TOOLS = frozenset({"search_documents", "read_pages"})
ACTIONS = {
    LearningAction.ASK: ActionPolicy(
        "课程问题",
        ContextPolicy(local_chars=2000, evidence_chars=3000, include_overview=True, include_source=True,
                      history_turns=None, allowed_tools=None, allowed_skills=None),
        needs_question=True,
    ),
    LearningAction.TRANSLATE: ActionPolicy(
        "翻译选区",
        ContextPolicy(local_chars=800, include_overview=True, history_turns=1, history_on_followup=True, direct=True),
        needs_selection=True,
    ),
    LearningAction.EXPLAIN: ActionPolicy(
        "解释选区",
        ContextPolicy(local_chars=1200, include_overview=True, include_source=True, history_turns=1,
                      allowed_tools=DOCUMENT_TOOLS),
        needs_selection=True, document_tools_only=True,
    ),
    LearningAction.EXPLAIN_DETAIL: ActionPolicy(
        "详细解释选区",
        ContextPolicy(local_chars=2000, include_overview=True, include_source=True, history_turns=2,
                      allowed_tools=DOCUMENT_TOOLS, allowed_skills=frozenset({"course-concepts", "formula-derivation"})),
        needs_selection=True, document_tools_only=True, demo_action="explain",
    ),
    LearningAction.SUMMARY: ActionPolicy(
        "总结当前页", ContextPolicy(page_chars=3000, direct=True), source_kind="document",
    ),
}


WORKFLOWS = {
    "ask": "course_qa", "translate": "direct_translation",
    "explain": "contextual_explanation", "explain_detail": "contextual_explanation",
    "summary": "page_summary", "course_overview": "course_overview", "study_plan": "study_plan",
}
COURSE_GENERATORS = frozenset(WORKFLOWS.keys() - ACTIONS.keys())
