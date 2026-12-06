"""Focused checks for the model payload and budget boundary."""
import json
import unittest

from backend.domain.agent import LearningInput, PageInput
from backend.domain.models import StudyError
from backend.dp.learning_messages import input_message, reduce_input


class LearningPayloadTests(unittest.TestCase):
    def test_budget_removes_background_before_evidence_and_never_clips_task(self):
        evidence = ({"id": "doc-1", "text": "x" * 70, "truncated": False},
                    {"id": "doc-2", "text": "y" * 80, "truncated": False})
        task = {"action": "ask", "question": "Why?", "selected_text": "完整，不能截断"}
        value = LearningInput(**task, local_context="z" * 120, overview={"course_name": "c" * 200},
                              materials=evidence)
        without_extras = LearningInput(**task, materials=evidence)
        cap = len(input_message(without_extras, 'run').content)
        fits = lambda candidate: len(input_message(candidate, 'run').content) <= cap
        fitted = reduce_input(value, fits)
        self.assertFalse(fitted.local_context or fitted.overview)
        self.assertEqual(fitted.materials, evidence)
        cap -= 40
        reduced = json.loads(input_message(reduce_input(value, fits), 'run').content)
        self.assertEqual(reduced["task"], task)
        last = reduced["reference_data"]["materials"][-1]
        self.assertEqual(last["id"], "doc-2")
        self.assertTrue(last["truncated"])
        self.assertGreater(len(last["text"]), 0)
        self.assertLess(len(last["text"]), 80)
        with self.assertRaisesRegex(StudyError, '缩小问题或选区'):
            reduce_input(value, lambda _: False)

    def test_page_coverage_is_based_on_final_fitted_text(self):
        value = LearningInput("summary", page=PageInput(7, "x" * 400, 400))
        cap = 270
        fitted = reduce_input(value, lambda candidate: len(input_message(candidate, 'run').content) <= cap)
        page = json.loads(input_message(fitted, 'run').content)["reference_data"]["page"]
        self.assertEqual((page["number"], page["coverage"], page["total_chars"]), (7, "partial", 400))
        self.assertEqual(page["included_chars"], len(page["text"]))
        self.assertGreater(page["included_chars"], 0)
