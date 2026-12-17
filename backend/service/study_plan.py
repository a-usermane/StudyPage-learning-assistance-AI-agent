"""Course-scoped jobs, publication and task reference assembly."""
import asyncio
from backend.service.run_manager import RunLease
from backend.domain.plugins import changed_stamp, prompt_stamp
from collections import defaultdict

from backend.domain.agent import ProfileRegistry
from backend.domain.models import StudyError, new_id, now
from backend.domain.study_plan import PlanGenerator, PlanStore, verify_plan
from .course_materials import CourseMaterials


class StudyPlanService:
    def __init__(self, repository, store: PlanStore, registry: ProfileRegistry, generator: PlanGenerator, *, folders=None):
        self.repository, self.store, self.registry, self.generator = repository, store, registry, generator
        self.materials = CourseMaterials(repository)
        self.active = {}
        self.closed = False
        self.folders = folders

    def get(self, course_id):
        self.repository.course(course_id)
        result = self.store.read(course_id)
        for key in ('active', 'draft'):
            plan = result.get(key)
            if plan and changed_stamp(plan.get('prompt_version'),self.registry.snapshot(),'study_plan'):
                (result if key=='active' else plan)['stale'] = True
        return result

    def supplement(self, course_id, text, expected_version):
        self.repository.course(course_id)
        self.store.save_supplement(course_id, text.strip(), expected_version)
        return self.get(course_id)

    def publish(self, course_id, draft_id):
        self.repository.course(course_id)
        draft = self.store.read(course_id).get('draft')
        if draft and changed_stamp(draft.get('prompt_version'), self.registry.snapshot(), 'study_plan'):
            raise StudyError('插件提示词已变化，请重新生成学习计划。',409)
        if self.folders:
            with self.folders.hold(course_id):
                self.folders.evidence(course_id, strict=True)
                self.store.publish(course_id, draft_id)
        else:
            self.store.publish(course_id, draft_id)
        return self.get(course_id)

    def progress(self, course_id, task_id, status):
        self.repository.course(course_id)
        self.store.change_progress(course_id, task_id, status)
        return self.get(course_id)["progress"]

    def start(self, course_id, mode):
        course = self.repository.course(course_id)
        if self.closed:
            raise StudyError("服务正在关闭。", 503)
        if course_id in self.active:
            return dict(self.active[course_id][1])
        state = self.store.read(course_id)
        snapshot = self.registry.snapshot()
        profile = snapshot.profiles.get("study_plan")
        row = dict(run_id=new_id(), status="queued", detail="等待生成", created_at=now(), coverage={}, calls=0)
        if getattr(self,'model_router',None):
            snapshot = self.model_router.generator(snapshot,'study_plan',course_id,row['run_id'])
        if (mode or snapshot.mode) != "live":
            row.update(status="pending", detail="演示模式无法生成学习计划，请启用真实 AI 后重试。")
        elif not profile:
            row.update(status="pending", detail="缺少 study_plan 配置。")
        elif not snapshot.models[profile["model"]].get("api_key"):
            row.update(status="pending", detail="请先在设置中配置模型密钥。")
        if row["status"] == "queued":
            lease = RunLease(self.folders,course_id)
            release = lambda: lease.release()
            try:
                materials = self.materials.snapshot(course_id)
                if self.folders:
                    lease.validate = lambda: self.materials.verify_folder(self.folders,course_id,materials)
                    snapshot.models[snapshot.profiles['study_plan']['model']]['_lease'] = lease
                self.store.save_run(course_id, row)
                task = asyncio.create_task(self._generate(course_id, course['name'], state, snapshot, row, materials))
            except BaseException:
                release()
                raise
            task.add_done_callback(lambda _: release())
            self.active[course_id] = task, row

            def after(done):
                if done.cancelled() and self.active.get(course_id, (None,))[0] is done:
                    row.update(status="cancelled", detail="已停止生成，原计划与草稿保留。")
                    self.active.pop(course_id, None)
                    self.store.save_run(course_id, row)
            task.add_done_callback(after)
        else:
            self.store.save_run(course_id, row)
        return dict(row)

    async def _generate(self, course_id, name, state, snapshot, row, materials):
        def update(detail, calls):
            row.update(status="running", detail=detail, calls=calls)
            self.store.save_run(course_id, row)

        try:
            async with asyncio.timeout(snapshot.profiles["study_plan"].get("timeout", 300)):
                update("正在读取课程资料", 0)
                await self.materials.verify_folder(self.folders, course_id, materials)
                content = await self.materials.read(materials)
                row["coverage"] = content.coverage
                if not content.pages and not state["supplement"]:
                    raise StudyError("没有可提取的课程正文或考纲补充，未调用模型。")
                proposal = await self.generator.generate(snapshot, name, state["supplement"], content.pages, update)
                payload = verify_plan(proposal, content.pages, state["supplement"])
                await self.materials.verify_folder(self.folders, course_id, materials)
                draft = dict(id=new_id(), base_id=state["active"]["id"] if state["active"] else None,
                             fingerprint=materials.fingerprint, supplement_version=state["supplement_version"],
                             prompt_version=prompt_stamp(snapshot,'study_plan'), coverage=content.coverage, content=payload)
                complete = {**row, "status": "complete", "detail": "草稿已生成，请查看后发布。"}
                self.store.stage(course_id, draft, complete)
                row.update(complete)
        except asyncio.CancelledError:
            row.update(status="cancelled", detail="已停止生成，原计划与草稿保留。")
        except TimeoutError:
            row.update(status="failed", detail="生成超时，原计划与草稿保留。")
        except Exception as error:
            row.update(status="failed", detail=str(error) if isinstance(error, StudyError) else
                       "模型请求失败，请检查模型配置或网络后重试。")
        finally:
            self.active.pop(course_id, None)
            if row["status"] != "complete":
                self.store.save_run(course_id, row)

    def run(self, course_id, run_id):
        self.repository.course(course_id)
        row = self.store.get_run(course_id, run_id)
        if row is None:
            raise StudyError("计划生成任务不存在。", 404)
        return row

    def cancel(self, course_id, run_id):
        current = self.run(course_id, run_id)
        active = self.active.get(course_id)
        if active and active[1]["run_id"] == run_id:
            active[0].cancel()
        return current

    async def close(self):
        self.closed = True
        tasks = [task for task, _ in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def task_context(self, course_id, task_id):
        state = self.get(course_id)
        plan = state["active"]
        task = next((item for item in plan["tasks"] if item["id"] == task_id), None) if plan else None
        if not task:
            raise StudyError("该任务不在本课程的生效计划中。", 404)
        docs = {doc["id"]: doc for doc in self.repository.documents(course_id)}
        references = defaultdict(set)
        topics = []
        for index in task["topic_ids"]:
            topic = plan["topics"][index - 1]
            if len(topics) < 6:
                topics.append({"title": topic["title"], "description": topic["description"][:180]})
            for source in topic["sources"]:
                doc = docs.get(source["document_id"])
                if (doc and 1 <= source['page_start'] <= doc['pages']
                        and (not doc.get('revision') or source.get('revision') == doc['revision'])):
                    references[doc["id"]].add(source["page_start"])
        locations = [(identity, page) for identity, pages in references.items() for page in sorted(pages)]
        return {"title": task["title"], "goal": task["goal"], "topics": topics}, locations[:3]
