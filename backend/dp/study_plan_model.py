"""Budgeted, direct map/reduce generation. No framework tools are installed."""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from backend.domain.models import StudyError
from backend.domain.study_plan import verify_plan
from .model_gateway import schema_rejected
from .model_messages import conservative_tokens, text_of


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Exam(Output):
    origin: Literal["document", "user"]
    quote: str
    scope: str
    weight: str
    source_ids: list[int]


class Topic(Output):
    title: str
    description: str
    priority: Literal["high", "medium", "low"]
    reason: str
    source_ids: list[int]


class Task(Output):
    title: str
    goal: str
    topic_ids: list[int]


class Proposal(Output):
    exam: list[Exam]
    topics: list[Topic]
    tasks: list[Task]


def pack(rows, fits):
    groups, batch = [], []
    for row in rows:
        if batch and not fits([*batch, row]):
            groups.append(batch)
            batch = []
        if not fits([row]):
            raise StudyError("单个学习计划批次超过模型预算，请提高预算或缩短提示词。")
        batch.append(row)
    if batch:
        groups.append(batch)
    return groups


class StudyPlanModel:
    def __init__(self, gateway):
        self.gateway = gateway

    async def generate(self, snapshot, name, supplement, pages, progress):
        from langchain_core.messages import HumanMessage, SystemMessage

        profile = snapshot.profiles["study_plan"]
        config = snapshot.models[profile["model"]]
        from .model_gateway import create_model
        model = await create_model(self.gateway,config)
        structured = config.get("structured_output") == "json_schema"
        system = SystemMessage(content=snapshot.prompts["study_plan"])
        limit = config["context_budget"] - config["output_tokens"]
        # Leave room for provider request metadata and the JSON schema.
        overhead = (len(json.dumps(Proposal.model_json_schema()).encode()) if structured else 0) + 128
        calls = 0
        exam_evidence = {}

        def messages(stage, rows, retry=False):
            value = dict(stage=stage, course_name=name, user_supplement=supplement, sources=rows)
            if retry:
                value["format_reminder"] = "请检查 JSON 结构、引用编号和引文原文，只返回修订的 JSON。"
            return [system, HumanMessage(content=json.dumps(value, ensure_ascii=False))]

        def fits(stage, rows):
            return conservative_tokens(messages(stage, rows, True)) + overhead <= limit

        async def call(stage, rows):
            nonlocal structured
            if not fits(stage, rows):
                raise StudyError("学习计划输入超过模型预算，请提高预算或缩短考纲补充。")
            allowed_ids = set()
            for row in rows:
                if 'source_id' in row:
                    allowed_ids.add(row['source_id'])
                else:
                    allowed_ids.update(i for kind in ('exam', 'topics') for item in row[kind] for i in item['source_ids'])
            for attempt in range(2):
                if calls >= call_limit:
                    raise StudyError("学习计划达到模型调用上限，没有发布不完整结果。")
                register_call(stage)
                try:
                    request = messages(stage, rows, bool(attempt))
                    if structured:
                        try:
                            result = await model.with_structured_output(Proposal,method='json_schema').ainvoke(request)
                        except Exception as exc:
                            if attempt or not schema_rejected(exc):
                                raise
                            structured = False
                            continue
                        output = (result if isinstance(result, Proposal) else Proposal.model_validate(result)).model_dump()
                    else:
                        response = await model.ainvoke(request)
                        output = Proposal.model_validate_json(text_of(response)).model_dump()
                    verify_plan(output, pages, supplement, partial=stage != 'final', allowed_ids=allowed_ids)
                except (ValidationError, ValueError, TypeError, StudyError):
                    if attempt:
                        raise StudyError('模型未返回有效的学习计划结构或出处，草稿未保存。') from None
                    continue
                for item in output['exam']:
                    # Keep verified quotes even when later synthesis condenses the outline.
                    key = (item['origin'], ' '.join(item['quote'].split()))
                    previous = exam_evidence.get(key)
                    if not previous or (item['weight'] and not previous['weight']):
                        exam_evidence[key] = item
                if stage == 'final':
                    output['exam'] = list(exam_evidence.values())
                return output

        def register_call(stage):
            nonlocal calls
            calls += 1
            progress({"extract": "正在提取考纲和知识点", "merge": "正在合并知识点",
                      "final": "正在整理学习计划"}[stage], calls)

        call_limit = profile.get("max_model_calls", 30)
        chunk_size = min(4000, max(0, (limit - overhead - conservative_tokens(messages("extract", [], True)) - 450) // 4))
        if chunk_size < 128 and pages:
            raise StudyError("模型输入预算不足以读取正文，请提高预算或缩短考纲补充。")
        rows = [dict(source_id=index, file=page["name"], page=page["page"], text=page["text"][offset:offset+chunk_size])
                for index, page in enumerate(pages, 1) for offset in range(0, len(page["text"]), chunk_size)]
        if fits("final", rows):
            return await call("final", rows)
        groups = pack(rows, lambda items: fits("extract", items))
        if len(groups) >= call_limit:
            raise StudyError("课程资料超出本次模型调用上限，请先提高学习计划调用预算。")
        summaries = [await call("extract", batch) for batch in groups]
        # Tasks in intermediate output are deliberately not sent back to the model.
        summaries = [{k: item[k] for k in ("exam", "topics")} for item in summaries]
        while not fits("final", summaries):
            packed = pack(summaries, lambda items: fits("merge", items))
            if len(packed) >= len(summaries):
                raise StudyError("模型预算不足以合并知识点；没有生成部分计划。")
            summaries = [await call("merge", batch) for batch in packed]
            summaries = [{k: item[k] for k in ("exam", "topics")} for item in summaries]
        return await call("final", summaries)
