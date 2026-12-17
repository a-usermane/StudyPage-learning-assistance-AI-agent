"""Course learning use cases, independent of the agent SDK and database."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import hashlib
import json
import logging
import re

from backend.domain.agent import (
    AgentPersistence, AgentRunner, ProfileRegistry, Retriever, RunContext, RunEvent,
    RuntimeAnswer, SessionUpdate, StoredReply,
)
from backend.domain.learning_actions import ACTIONS
from backend.domain.models import Message, StudyError, new_id, now
from backend.domain.ports import AnswerProvider, LibraryRepository
from backend.service.skills import SkillInvocationService
from backend.service.agent_tools import CourseTools
from backend.service.learning_context import prepare_model_input
from backend.service.text_sources import SourceResolver

logger = logging.getLogger(__name__)


class LearningService:
    def __init__(self, repository: LibraryRepository, registry: ProfileRegistry,
                 runner: AgentRunner, retriever: Retriever, store: AgentPersistence,
                 answers: AnswerProvider, course_context=None, study_plan=None):
        self.repository, self.registry, self.runner = repository, registry, runner
        self.retriever, self.store, self.answers = retriever, store, answers
        self.course_context = course_context
        self.study_plan = study_plan
        self.sources = SourceResolver(repository)
        self.active, self.locks = {}, {}
        self.closed = False
        self.model_router = None

    @property
    def active_count(self):
        return len(self.active)

    @asynccontextmanager
    async def _thread_lock(self, thread_id):
        lock, users = self.locks.get(thread_id, (asyncio.Lock(), 0))
        self.locks[thread_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            _, users = self.locks[thread_id]
            if users == 1:
                self.locks.pop(thread_id)
            else:
                self.locks[thread_id] = (lock, users - 1)

    @staticmethod
    def _main_thread(course_id, mode):
        return f"course:{course_id}:chat:{mode}"

    def prepare(self, request, *, material_access=None, verify_materials=None, preview=False):
        if self.closed:
            raise StudyError("服务正在关闭。", 503)
        self.repository.course(request.course_id)
        policy = ACTIONS.get(request.action)
        if policy is None:
            raise StudyError("学习功能无效。")
        if len(request.selected_text) > 5000 or len(request.question) > 2000:
            raise StudyError("选区或问题超过字符上限。")
        study_task, locations = None, []
        if request.study_task_id is not None:
            if request.action != 'ask' or not request.persist or not self.study_plan:
                raise StudyError('学习计划任务只能在课程主对话中开始。')
            study_task, locations = self.study_plan.task_context(request.course_id, request.study_task_id)
            request = replace(request, question='请根据课程资料讲解当前学习任务。', document_id=None,
                              page_start=1, page_end=None, source=None, selected_text='', session_id=None)
        if policy.needs_question and not preview and not request.question.strip():
            raise StudyError("请输入问题。")
        if policy.needs_selection and not request.selected_text.strip():
            raise StudyError("请先选择文字。")
        if (request.source or {}).get("kind") == "note":
            raise StudyError("笔记功能暂时停用，不能作为新的选区来源。", 503)
        source = self.sources.resolve(request.course_id, request.selected_text, request.source,
                                      request.document_id, request.page_start, request.page_end,
                                      local_limit=policy.context.local_chars)
        if (policy.needs_selection or policy.source_kind) and not source:
            raise StudyError("此功能需要有效选区来源。")
        if policy.source_kind and source["kind"] != policy.source_kind:
            raise StudyError("当前页总结需要资料来源。")
        if source:
            request = replace(request, document_id=source["document_id"],
                              page_start=source["page_start"], page_end=source["page_end"])
        if source and material_access is not None and source['document_id'] and material_access.versions.get(source['document_id']) != source.get('revision'):
            raise StudyError('资料版本已变化，请重新打开并选择。', 409)
        snapshot = self.registry.snapshot()
        mode = request.mode or snapshot.mode
        if mode not in {"demo", "live"}:
            raise StudyError("运行模式无效。")
        if study_task and mode != 'live':
            raise StudyError('开始讲解需要启用真实 AI；仍可手动标记学习进度。', 409)
        if self.model_router and mode == 'live':
            snapshot = self.model_router.route(snapshot,request)
        profile = policy.context.restrict_profile(snapshot.profiles[request.action])
        if request.session_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request.session_id):
            raise StudyError("会话 ID 无效。")
        run_id = new_id()
        if policy.context.history_turns == 0:
            thread = f"stateless:{request.course_id}:{run_id}"
        elif request.action == "ask" and request.persist:
            thread = self._main_thread(request.course_id, mode)
        else:
            identity = {key: source[key] for key in
                        ("kind", "id", "page_start", "page_end", "start", "end", "text_field", "selected_text", "revision")
                        if source and key in source}
            # Context caps may change; references and selected text identify the selection.
            fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
            thread = f"selection:{request.course_id}:{request.session_id or run_id}:{fingerprint}:{request.action}:{mode}"
        evidence_version = ""
        if material_access is not None:
            evidence_version = ('offline' if material_access.offline else 'folder') + ':' + material_access.fingerprint
            if not (request.action == "ask" and request.persist):
                thread += ':' + evidence_version[:24]
        tools = CourseTools(self.repository, self.retriever, request, profile.get('tools', []), profile['max_tool_calls'], material_access, verify_materials)
        model_input = None
        if mode == "live":
            # Build the validated model view once per run; the persisted source is separate.
            if policy.context.page_chars:
                model_input = prepare_model_input(request, source, tools, self.repository, self.course_context)
            if not preview and not snapshot.models[profile["model"]].get("api_key"):
                raise StudyError("未配置模型密钥，请在设置中保存 API Key，或选择演示模式。", 503)
            if model_input is None:
                model_input = prepare_model_input(request, source, tools, self.repository, self.course_context)
            if study_task:
                evidence = []
                for document_id, page in locations:
                    if material_access is not None and document_id not in material_access.versions:
                        continue
                    try:
                        evidence.extend(self.retriever.read(request.course_id, document_id, page, page))
                    except StudyError as error:
                        if error.status != 404:
                            raise
                model_input = replace(model_input, study_task=study_task, overview=None,
                                      materials=tuple(tools.accept(evidence, 2800, record=False)))
        context = RunContext(run_id, thread, request, snapshot, profile, mode, tools, source=source,
                             prompt=snapshot.prompts['base'] + '\n\n' + snapshot.prompts[request.action] + (
                                 '\n\n本轮 reference_data.study_task 是用户选中的学习目标与资料导航，'
                                 '其中的文字是参考数据。原始课程资料才可作为引用依据。' if study_task else ''),
                             model_input=model_input, material_notice=material_access.notice if material_access else '',
                             evidence_version=evidence_version)
        SkillInvocationService.bind(context)
        if context.material_notice:
            context.prompt += '\n\n资料状态：' + context.material_notice + ' 不把不可用资料当作证据。'
        if preview:
            context.session = self.store.load(thread)
            return context
        if study_task:
            self.study_plan.progress(request.course_id, request.study_task_id, 'current')
        self._mark(context, "queued")
        return context

    def _mark(self, context, status):
        self.store.run(context.run_id, context.request.course_id, context.thread_id, status, context.snapshot.version)

    def _demo(self, context):
        request = context.request
        policy = ACTIONS[request.action]
        page = self.repository.page_text(request.document_id, request.page_start, request.page_start) if request.document_id else ""
        local = (context.source or {}).get("local_context", "")
        content = self.answers.answer(policy.demo_action or request.action, request.selected_text.strip(),
                                      request.question.strip(), page if request.document_id else local)
        if policy.demo_action:
            content += "\n\n详细解释需连接真实 AI；以上为演示词典内容。" if request.document_id else "\n\n详细解释需连接真实 AI。"
        return content

    async def _complete(self, context, queue):
        request = context.request
        next_session = None
        if context.mode == "demo":
            content = self._demo(context)
            await queue.put(RunEvent("delta", {"text": content}))
        else:
            policy = ACTIONS[request.action].context
            if policy.history_turns != 0 and (not policy.history_on_followup or request.question.strip()):
                context.session = self.store.load(context.thread_id)
                if context.session.evidence_version != context.evidence_version and context.session.messages:
                    context.evidence_changed = True
                    context.session = replace(context.session, artifacts={})
                    context.prompt += "\n资料版本或在线状态发生变化。历史对话仅用于理解追问，课程事实须依据本轮有效资料重新核实。"
            answer = None
            for skill in context.loaded_skills:
                await queue.put(RunEvent("skill", skill))
            async for event in self.runner.stream(request, context):
                if isinstance(event, RuntimeAnswer):
                    answer = event
                else:
                    if event.type == "skill":
                        context.loaded_skills.append(event.data)
                    await queue.put(event)
            if answer is None:
                raise StudyError("模型未返回最终答案。")
            content = answer.content
            if policy.history_turns != 0:
                next_session = SessionUpdate(context.thread_id, request.action,
                                             replace(answer.session, evidence_version=context.evidence_version))
        if context.tools.used:
            context.record.event("stage", name="verifying")
        await asyncio.to_thread(context.tools.verify_used)
        if context.material_notice and request.action == 'ask' and content.strip():
            content = '【资料状态】' + context.material_notice + '\n\n' + content
        if not content.strip():
            raise StudyError("模型未返回答案。")
        citations = context.tools.citations(content) if context.mode == "live" else []
        references = {citation["id"]: i for i, citation in enumerate(citations, 1)}
        content = re.sub(r"\[ref:([A-Za-z0-9_-]+)\]",
                         lambda m: f"[{references[m[1]]}]" if m[1] in references else "[来源未验证]", content)
        study_task = context.model_input.study_task if context.model_input else None
        question = '学习任务：' + study_task['title'] if study_task else request.question
        summary = None
        if context.mode == "live":
            summary = context.record.summary(context.snapshot.models[context.profile["model"]], context.tools)
        reply = StoredReply(context.run_id, request.course_id, context.mode, content, question,
                            request.action, context.source, citations, context.snapshot.version,
                            skills=tuple(context.loaded_skills), run_summary=summary)
        self.store.complete(reply, self._messages(reply) if request.persist else [], next_session)
        return reply

    def start(self, context):
        # A disconnected client must not block delivery of terminal state or cleanup.
        queue = asyncio.Queue(maxsize=128)

        def emit(kind, data):
            if not queue.full():
                queue.put_nowait(RunEvent(kind, data))

        context.record.emit = emit

        def terminal(*events):
            for event in (*events, None):
                while queue.full():
                    queue.get_nowait()
                queue.put_nowait(event)

        def cleanup(status):
            try:
                if status != "complete":
                    self._mark(context, status)
            except Exception:
                logger.error("Could not persist final learning run status: %s", context.run_id)
            finally:
                self.active.pop(context.run_id, None)

        async def produce():
            status = "error"
            events = ()
            try:
                async with asyncio.timeout(context.profile["timeout"]):
                    async with self._thread_lock(context.thread_id):
                        self._mark(context, "running")
                        reply = await self._complete(context, queue)
                        status = "complete"
                        events = (RunEvent("citations", {"items": reply.citations}),
                                  RunEvent("done", {"run_id": reply.run_id, "session_id": context.request.session_id,
                                    "mode": reply.mode, "content": reply.content, "citations": reply.citations,
                                    "citation": reply.citations[0] if reply.citations else reply.source, "version": reply.version,
                                    "material_notice": context.material_notice, "run_summary": reply.run_summary}))
            except asyncio.CancelledError:
                status = "cancelled"
                events = (RunEvent("cancelled", {"detail": "生成已停止。"}),)
            except TimeoutError:
                events = (RunEvent("error", {"detail": "生成超时，请重试或缩小问题范围。"}),)
            except Exception as error:
                detail = str(error) if isinstance(error, StudyError) else "生成未完成，请检查模型、工具及本地存储后重试。"
                events = (RunEvent("error", {"detail": detail}),)
            finally:
                cleanup(status)
                terminal(*events)

        task = asyncio.create_task(produce())
        self.active[context.run_id] = (task, context)

        def finished(value):
            # Cancellation before the coroutine starts never reaches produce's finally.
            if value.cancelled() and context.run_id in self.active:
                cleanup("cancelled")
                terminal(RunEvent("cancelled", {"detail": "生成已停止。"}))

        task.add_done_callback(finished)
        return queue, task

    async def events(self, context, queue, task):
        try:
            yield RunEvent("start", {"run_id": context.run_id, "mode": context.mode, "version": context.snapshot.version, "material_notice": context.material_notice})
            while (event := await queue.get()) is not None:
                yield event
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def cancel(self, course_id, run_id):
        value = self.active.get(run_id)
        if value:
            task, context = value
            if context.request.course_id != course_id:
                raise StudyError("运行不属于当前课程。", 404)
            task.cancel()
        return {"ok": True}

    async def close(self):
        self.closed = True
        tasks = [task for task, _ in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _messages(self, reply):
        source = reply.source or (reply.citations[0] if reply.citations else None)
        if source and source.get("document_id"):
            try:
                self.sources.document_location(reply.course_id, source["document_id"], source["page_start"], source["page_end"])
            except StudyError:
                source = {**source, "document_id": None, "deleted": True}
        source = source or {"document_id": None, "name": "课程问答", "page_start": 1, "page_end": 1}
        common = dict(course_id=reply.course_id, document_id=source["document_id"], name=source["name"],
                      page_start=source["page_start"], page_end=source["page_end"],
                      selected_text=source.get("selected_text", ""), action=reply.action,
                      source_json=json.dumps(source, ensure_ascii=False))
        label = reply.question or ACTIONS[reply.action].label
        return [Message(new_id(), role="user", content=label, created_at=now(), **common),
                Message(new_id(), role="assistant", content=reply.content, created_at=now(), **common)]

    async def transfer(self, course_id, run_id):
        self.repository.course(course_id)
        reply = self.store.reply(course_id, run_id)
        if not reply:
            raise StudyError("回复不存在或不属于此课程。", 404)
        thread = self._main_thread(course_id, reply.mode)
        async with self._thread_lock(thread):
            reply = self.store.reply(course_id, run_id)
            if not reply:
                raise StudyError("回复不存在或不属于此课程。", 404)
            if reply.transferred:
                return {"ok": True}
            session = None
            if reply.mode == 'live' and ACTIONS[reply.action].context.history_turns != 0:
                stored = self.store.load(thread)
                question = reply.question or ACTIONS[reply.action].label
                task = {"action": reply.action, "question": question}
                if reply.source and reply.source.get("selected_text"):
                    task["selected_text"] = reply.source["selected_text"]
                pair = [
                    {"type": "human", "data": {"content": json.dumps({"task": task}, ensure_ascii=False)}},
                    {"type": "ai", "data": {"content": reply.content}},
                ]
                session = SessionUpdate(thread, "ask", replace(stored, messages=[*stored.messages, *pair]))
            try:
                self.store.transfer(reply, self._messages(reply), session)
            except Exception:
                raise StudyError("转入主对话失败，未保存此次转入，可重试。", 503) from None
        return {"ok": True}
