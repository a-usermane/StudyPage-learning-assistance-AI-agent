"""Study plan lifecycle and evidence tests; all models are local fakes."""
import asyncio
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from langchain_core.messages import AIMessage

from backend.config import ROOT
from backend.domain.agent import AgentRequest
from backend.domain.models import StudyError
from backend.dp.agent_storage import SQLiteAgentStore
from backend.dp.database import SQLiteLibraryRepository, initialize
from backend.dp.demo import DemoAnswerProvider
from backend.dp.files import LocalFileStore
from backend.dp.learning_messages import input_message, task_only
from backend.dp.parsers import LocalDocumentParser
from backend.dp.retrieval import SQLiteRetriever
from backend.dp.sqlite_connection import connection
from backend.dp.study_plan_model import StudyPlanModel
from backend.dp.study_plan_storage import SQLitePlanStore
from backend.service.library import LibraryService
from backend.service.learning import LearningService
from backend.service.study_plan import StudyPlanService

QUOTE = "Chapter 2 accounts for 30%."
PROPOSAL = {
    "exam": [{"origin": "document", "scope": "Chapter 2", "quote": QUOTE, "weight": "30%", "source_ids": [1]}],
    "topics": [{"title": "条件概率", "description": "给定事件后的概率", "priority": "high", "reason": "课程主要内容", "source_ids": [1]}],
    "tasks": [{"title": "学习条件概率", "goal": "能识别条件事件", "topic_ids": [1]},
              {"title": "复习条件概率", "goal": "能计算条件概率", "topic_ids": [1]}],
}


class FakeGenerator:
    def __init__(self):
        self.output = deepcopy(PROPOSAL)
        self.calls = []
        self.wait = None

    async def generate(self, snapshot, name, supplement, pages, progress):
        self.calls.append((name, supplement, pages))
        progress("模拟生成", 1)
        if self.wait:
            await self.wait.wait()
        return deepcopy(self.output)


class StudyPlanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        (ROOT / ".cache/tests").mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT / ".cache/tests")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        path = initialize(self.root)
        self.repo = SQLiteLibraryRepository(path)
        self.library = LibraryService(self.repo, LocalFileStore(self.root, self.root / "uploads"), LocalDocumentParser(),
                                      DemoAnswerProvider(), 20 * 1024 * 1024)
        self.course = self.library.create_course("Probability")["id"]
        self.other = self.library.create_course("Other course")["id"]
        self.doc = self.add(self.course, "lecture.txt", QUOTE + "\nConditional probability requires a conditioning event.")
        self.other_doc = self.add(self.other, "other.txt", "Other course only")
        self.snapshot = SimpleNamespace(
            profiles={"study_plan": {"model": "fake", "max_model_calls": 30, "timeout": 10},
                      "ask": {"model": "fake", "max_tool_calls": 3, "tools": [], "skills": []}},
            models={"fake": {"api_key": "fake", "context_budget": 5000, "output_tokens": 900}}, version="test", mode="live",
            prompts={"base": "", "ask": "", "study_plan": "Make a plan."})
        self.registry = SimpleNamespace(snapshot=lambda: self.snapshot)
        self.generator = FakeGenerator()
        self.store = SQLitePlanStore(path)
        self.service = StudyPlanService(self.repo, self.store, self.registry, self.generator)
        self.addAsyncCleanup(self.service.close)

    def add(self, course, name, text):
        return self.library.import_document(course, name, "other", io.BytesIO(text.encode()))["id"]

    async def generate(self, course=None):
        course = course or self.course
        run = self.service.start(course, "live")
        active = self.service.active.get(course)
        if active:
            await active[0]
        return self.service.run(course, run["run_id"])

    async def test_publish_diff_keeps_latest_progress_and_archives_version(self):
        self.assertEqual((await self.generate())["status"], "complete")
        staged = self.service.get(self.course)
        self.assertIsNone(staged["active"])
        draft = staged["draft"]
        self.assertEqual(draft["exam"][0]["sources"][0]["document_id"], self.doc)
        active = self.service.publish(self.course, draft["id"])["active"]
        first, changed = [item["id"] for item in active["tasks"]]
        self.service.progress(self.course, changed, "completed")
        self.add(self.course, "followup.txt", "More context.")
        self.assertTrue(self.service.get(self.course)["stale"])
        self.generator.output["tasks"][1]["goal"] = "能解释独立性"
        self.generator.output["tasks"][0]["title"] = "掌握条件事件"
        self.generator.output["tasks"].reverse()
        self.assertEqual((await self.generate())["status"], "complete")
        draft = self.service.get(self.course)["draft"]
        self.assertEqual(draft["tasks"][1]["id"], first)
        self.assertEqual(draft["changes"]["removed"], ["复习条件概率"])
        self.service.progress(self.course, first, "completed")
        fresh = self.service.get(self.course)["draft"]
        self.assertEqual((fresh["kept_progress"], fresh["lost_progress"]), (1, 1))
        published = self.service.publish(self.course, fresh["id"])
        self.assertEqual(published["progress"]["completed_ids"], [first])
        self.assertEqual(published["progress"]["percent"], 50)
        self.assertFalse(published["stale"])
        self.assertEqual(SQLitePlanStore(self.repo.path).read(self.course), published)
        with self.assertRaises(StudyError):
            self.service.progress(self.course, changed, "completed")

    async def test_invalid_evidence_and_stale_drafts_cannot_publish(self):
        await self.generate()
        initial_draft = self.service.get(self.course)["draft"]
        self.generator.output["exam"][0]["quote"] = "Chapter 2 is the entire exam."
        self.assertEqual((await self.generate())["status"], "failed")
        self.assertEqual(self.service.get(self.course)["draft"]["id"], initial_draft["id"])
        self.generator.output = deepcopy(PROPOSAL)
        self.generator.output["topics"][0]["source_ids"] = [2]
        self.assertEqual((await self.generate())["status"], "failed")
        self.service.supplement(self.course, "练习来自用户", 0)
        with self.assertRaises(StudyError) as error:
            self.service.publish(self.course, initial_draft["id"])
        self.assertEqual(error.exception.status, 409)
        with self.assertRaises(StudyError):
            self.service.publish(self.other, initial_draft["id"])

    async def test_single_job_cancel_material_race_and_restart(self):
        self.generator.wait = asyncio.Event()
        first = self.service.start(self.course, "live")
        self.assertEqual(self.service.start(self.course, "live")["run_id"], first["run_id"])
        active = self.service.active[self.course][0]
        await asyncio.sleep(0)
        self.add(self.course, "later.txt", "Another topic.")
        self.generator.wait.set()
        await active
        self.assertIn("已变更", self.service.run(self.course, first["run_id"])["detail"])
        self.generator.wait.clear()
        second = self.service.start(self.course, "live")
        active = self.service.active[self.course][0]
        self.service.cancel(self.course, second["run_id"])
        await asyncio.gather(active, return_exceptions=True)
        self.assertEqual(self.service.run(self.course, second["run_id"])["status"], "cancelled")
        recovered = {**first, "run_id": "interrupted", "status": "running"}
        self.store.save_run(self.course, recovered)
        self.store.recover()
        self.assertEqual(self.service.run(self.course, "interrupted")["status"], "interrupted")

    async def test_missing_body_demo_and_supplement_only(self):
        empty = self.library.create_course("Empty course")["id"]
        self.assertEqual(self.service.start(empty, "demo")["status"], "pending")
        self.snapshot.models["fake"]["api_key"] = ""
        self.assertEqual(self.service.start(empty, "live")["status"], "pending")
        self.snapshot.models["fake"]["api_key"] = "fake"
        self.assertEqual((await self.generate(empty))["status"], "failed")
        self.assertFalse(self.generator.calls)
        self.generator.output["exam"] = []
        self.generator.output["topics"][0]["source_ids"] = []
        self.service.supplement(empty, "学习条件概率。", 0)
        self.assertEqual((await self.generate(empty))["status"], "complete")
        self.assertTrue(self.service.get(empty)["draft"]["coverage"]["user_only"])

    async def test_scan_coverage_timeout_and_stale_publication(self):
        from pypdf import PdfWriter

        pdf = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=120, height=120)
        writer.write(pdf)
        pdf.seek(0)
        scan = self.library.import_document(self.course, 'scan.pdf', 'other', pdf)['id']
        self.assertEqual((await self.generate())['status'], 'complete')
        draft = self.service.get(self.course)['draft']
        self.assertEqual(draft['coverage']['read_pages'], 1)
        self.assertEqual(draft['coverage']['unread_pages'][0]['document_id'], scan)
        self.generator.wait = asyncio.Event()
        self.snapshot.profiles['study_plan']['timeout'] = 0.03
        self.assertIn('超时', (await self.generate())['detail'])
        self.assertEqual(self.service.get(self.course)['draft']['id'], draft['id'])
        self.add(self.course, 'new-note.txt', 'Updated course coverage.')
        with self.assertRaisesRegex(StudyError, '重新生成'):
            self.service.publish(self.course, draft['id'])

    async def test_task_context_ignores_reader_and_is_not_kept_in_prompt_history(self):
        await self.generate()
        draft = self.service.get(self.course)["draft"]
        task = self.service.publish(self.course, draft["id"])["active"]["tasks"][0]
        learning = LearningService(self.repo, self.registry, None, SQLiteRetriever(self.repo),
                                   SQLiteAgentStore(self.repo.path), self.library.answers, study_plan=self.service)
        with self.assertRaises(StudyError):
            learning.prepare(AgentRequest(self.other, study_task_id=task["id"]))
        normal = learning.prepare(AgentRequest(self.course, question="普通问题", document_id=self.doc))
        self.assertNotIn("study_task", json.loads(input_message(normal.model_input, "normal").content)["reference_data"])
        context = learning.prepare(AgentRequest(self.course, document_id=self.other_doc, study_task_id=task["id"]))
        message = input_message(context.model_input, "task")
        reference = json.loads(message.content)["reference_data"]
        self.assertEqual(reference["study_task"]["goal"], task["goal"])
        self.assertEqual({row["document_id"] for row in reference["materials"]}, {self.doc})
        self.assertNotIn("study_task", task_only(message).content)
        self.assertEqual(self.service.get(self.course)["progress"]["current"]["id"], task["id"])
        self.service.progress(self.course, task["id"], "completed")
        self.assertIsNone(self.service.get(self.course)["progress"]["current"])
        self.library.delete_document(self.doc)
        self.assertEqual(self.service.task_context(self.course, task["id"])[1], [])
        self.assertTrue(self.service.get(self.course)["stale"])

    def test_v4_migration_backs_up_and_preserves_existing_course(self):
        path = self.repo.path
        with connection(path) as db:
            for table in ("study_plan_items", "study_plan_versions", "study_plan_progress", "study_plans", "study_plan_runs"):
                db.execute("DROP TABLE " + table)
            db.execute("PRAGMA user_version=4")
        initialize(self.root)
        initialize(self.root)
        with connection(path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        with connection(self.root / "backups/study-plan-v5/library.db") as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 4)
        self.assertEqual(self.repo.course(self.course)["name"], "Probability")

    async def test_real_adapter_batches_all_pages_and_respects_call_cap(self):
        seen = []
        async def ainvoke(messages):
            payload = json.loads(messages[-1].content)
            seen.append(payload)
            value = deepcopy(PROPOSAL)
            value['exam'] = []
            refs = [row['source_id'] if 'source_id' in row else row['topics'][0]['source_ids'][0]
                    for row in payload['sources']]
            value['topics'][0]['source_ids'] = refs[:1]
            if payload['stage'] != 'final':
                value['tasks'] = []
            return AIMessage(content=json.dumps(value, ensure_ascii=False))

        self.snapshot.models["fake"].update(context_budget=2800, output_tokens=900)
        generator = StudyPlanModel(SimpleNamespace(create=lambda _: SimpleNamespace(ainvoke=ainvoke)))
        pages = [{"document_id": "d", "name": "course.txt", "page": index, "text": "a" * 1000}
                 for index in range(1, 5)]
        await generator.generate(self.snapshot, "Probability", "", pages, lambda *_: None)
        self.assertEqual(seen[-1]["stage"], "final")
        for index in range(1, 5):
            chunks = [row["text"] for step in seen if step["stage"] == "extract" for row in step["sources"]
                      if row["source_id"] == index]
            self.assertEqual("".join(chunks), "a" * 1000)
        self.snapshot.profiles["study_plan"]["max_model_calls"] = 1
        with self.assertRaises(StudyError):
            await generator.generate(self.snapshot, "Probability", "", pages, lambda *_: None)
