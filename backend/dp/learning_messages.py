"""Serialize learning data and fit model requests without clipping user tasks."""
from dataclasses import replace
import json

from langchain_core.messages import HumanMessage, messages_from_dict, messages_to_dict
from langchain_core.utils.function_calling import convert_to_openai_tool

from backend.domain.models import StudyError


PARTIAL_PAGE_NOTICE = "根据本页已读取片段总结"
BUDGET_ERROR = "本次上下文超过预算，请缩小问题或选区，或提高模型预算。"
SUMMARY_SOURCE = "summarization"


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def input_message(value, message_id):
    task = {"action": value.action}
    if value.question:
        task["question"] = value.question
    if value.selected_text:
        task["selected_text"] = value.selected_text
    data = {}
    if value.origin:
        data["source"] = value.origin
    if value.local_context:
        data["local_context"] = value.local_context
    if value.overview:
        data["course_context"] = value.overview
    if value.study_task:
        data['study_task'] = value.study_task
    if value.materials:
        data["materials"] = list(value.materials)
    if value.page:
        page = value.page
        data["page"] = {"number": page.number, "text": page.text,
                        "coverage": "partial" if len(page.text) < page.total_chars else "complete",
                        "included_chars": len(page.text), "total_chars": page.total_chars}
    return HumanMessage(id=message_id, content=encode({"task": task, "reference_data": data}))


def compact_summary(message):
    if message.additional_kwargs.get("lc_source") != SUMMARY_SOURCE:
        return message
    content = str(message.content)
    if "<summary>" in content and "</summary>" in content:
        content = content.partition("<summary>")[2].rpartition("</summary>")[0].strip()
    elif content.startswith("Here is a summary of the conversation to date:"):
        content = content.partition("\n\n")[2]
    try:
        decoded = json.loads(content)
        if isinstance(decoded, dict) and "history_summary" in decoded:
            return message
    except ValueError:
        pass
    # Preserve the SDK's history marker but remove its offload path and directions.
    return message.model_copy(update={"content": encode({"history_summary": content})})


def task_only(message, *, preference=False):
    content = str(message.content)
    try:
        envelope = json.loads(content)
    except ValueError:
        envelope = None
    if isinstance(envelope, dict) and isinstance(envelope.get("task"), dict):
        task = {key: val for key, val in envelope["task"].items() if key in {"action", "question", "selected_text"}}
    elif isinstance(envelope, dict) and isinstance(envelope.get("previous_translation_preferences"), dict):
        task = {"question": envelope["previous_translation_preferences"].get("question", "")}
    else:
        # Read sessions written before structured inputs were introduced.
        content = content.split("\n\n<operation_context>", 1)[0].split("\n\n<materials>", 1)[0]
        content = content.split("\n选区来源：", 1)[0].split("\n当前来源：", 1)[0]
        if not preference:
            return message.model_copy(update={"content": content})
        task = {"question": content.split("\n选区：", 1)[0].removeprefix("问题：")}
    if preference:
        task = {"question": task["question"]} if task.get("question") else {}
        return message.model_copy(update={"content": encode({"previous_translation_preferences": task})})
    return message.model_copy(update={"content": encode({"task": task})})


def conversation_turns(messages):
    """Drop history only at a user-turn boundary, keeping tool pairs together."""
    groups = []
    for message in messages:
        if not groups or message.type == "human":
            groups.append([])
        groups[-1].append(message)
    return groups


def prior_messages(session, history_turns, *, preferences=False):
    if history_turns == 0:
        return []
    restored = messages_from_dict(session.messages)
    if history_turns is None:
        result = []
        if session.summary:
            result.append(HumanMessage(content=encode({"history_summary": session.summary})))
        for message in restored:
            if message.type == "system":
                # An old stored system message is never an authority on this run.
                result.append(HumanMessage(content=encode({"history_summary": str(message.content)})))
            elif message.type == "tool":
                result.append(message.model_copy(update={"content": "以前的工具结果已省略；需要时重新查询当前课程。", "artifact": None}))
            elif message.type == "human":
                result.append(compact_summary(message) if message.additional_kwargs.get("lc_source") == SUMMARY_SOURCE
                              else task_only(message))
            else:
                result.append(message)
        return result

    pairs = []
    for group in reversed(conversation_turns(restored)):
        question, answer = group[0], group[-1]
        if (question.type == "human" and question.additional_kwargs.get("lc_source") != SUMMARY_SOURCE
                and answer.type == "ai" and not answer.tool_calls):
            pairs.append([task_only(question, preference=preferences), answer])
            if len(pairs) >= history_turns:
                break
    return [message for pair in reversed(pairs) for message in pair]


def retain_history(messages, turns):
    # Reuse the same turn parser without round-tripping message objects.
    pairs = [pair for pair in conversation_turns(messages)
             if pair[0].type == "human" and pair[-1].type == "ai" and not pair[-1].tool_calls
             and pair[0].additional_kwargs.get("lc_source") != SUMMARY_SOURCE]
    return [message for pair in pairs[-turns:]
            for message in (task_only(pair[0]), pair[-1])]


def model_cost(messages, tools=()):
    # No network tokenizer. Reserve more per non-ASCII character and count
    # the complete tool schemas and message framing as part of the request.
    wire = encode({"messages": messages_to_dict(messages),
                   "tools": [convert_to_openai_tool(tool) for tool in tools]})
    ascii_chars = sum(char.isascii() for char in wire)
    return (ascii_chars + 2) // 3 + 2 * (len(wire) - ascii_chars) + 16 * len(messages)


def trim_evidence(rows, max_chars):
    result = []
    for row in rows:
        if max_chars <= 0:
            break
        text = row["text"][:max_chars]
        max_chars -= len(text)
        result.append({**row, "text": text, "truncated": row.get("truncated", False) or len(text) < len(row["text"])})
    return tuple(result)


def reduce_input(value, fits):
    """Shrink optional data first, then evidence; keep the task exactly as sent."""
    if fits(value):
        return value
    for field, empty in (("overview", None), ("local_context", "")):
        if getattr(value, field):
            value = replace(value, **{field: empty})
            if fits(value):
                return value

    total = len(value.page.text) if value.page else sum(len(row["text"]) for row in value.materials)
    if not total:
        raise StudyError(BUDGET_ERROR)

    def with_chars(size):
        if value.page:
            return replace(value, page=replace(value.page, text=value.page.text[:size]))
        return replace(value, materials=trim_evidence(value.materials, size))

    minimum = 1 if value.page else 0
    best = with_chars(minimum)
    if not fits(best):
        raise StudyError(BUDGET_ERROR)
    lo, hi = minimum + 1, total
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = with_chars(mid)
        if fits(candidate):
            best, lo = candidate, mid + 1
        else:
            hi = mid - 1
    return best
