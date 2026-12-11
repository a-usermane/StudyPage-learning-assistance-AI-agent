"""Rules and ports for a learner-owned course plan."""
import re
import unicodedata
from collections import Counter
from typing import Protocol

from .models import StudyError, new_id


def goal_key(task):
    return " ".join(unicodedata.normalize("NFKC", task["goal"]).casefold().split())


def reconcile(active, draft):
    """Only unambiguous, unchanged goals retain identity and progress."""
    old = active['tasks'] if active else []
    proposed = draft['tasks']
    previous = {goal_key(task): (index, task) for index, task in enumerate(old)}
    old_counts = Counter(map(goal_key, old))
    new_counts = Counter(map(goal_key, proposed))

    def details(plan, task):
        return (task['title'], task['goal'], [plan['topics'][index - 1] for index in task['topic_ids']])
    changes = {"added": [], "changed": [], "removed": [], "retained": []}
    matched = set()
    for position, task in enumerate(proposed):
        key = goal_key(task)
        if old_counts[key] == new_counts[key] == 1:
            old_position, existing = previous[key]
            task["id"] = existing["id"]
            matched.add(task["id"])
            unchanged = old_position == position and details(active, existing) == details(draft, task)
            changes['retained' if unchanged else 'changed'].append(task['title'])
        else:
            task["id"] = new_id()
            changes["added"].append(task["title"])
    changes["removed"] = [task["title"] for task in old if task["id"] not in matched]
    return changes


def progress_for(tasks, completed, current):
    complete = set(completed)
    count = sum(task["id"] in complete for task in tasks)
    current = next((task for task in tasks if task["id"] == current and current not in complete), None)
    upcoming = next((task for task in tasks if task["id"] not in complete and
                     (not current or task["id"] != current["id"])), None)
    return {"completed_ids": [task["id"] for task in tasks if task["id"] in complete],
            "completed": count, "total": len(tasks), "percent": round(100 * count / len(tasks)) if tasks else None,
            "current": current, "next": upcoming}


def source_label(page):
    return {"kind": "document", "document_id": page["document_id"], "name": page["name"],
            "page_start": page["page"], "page_end": page["page"],
            **({'revision': page['revision']} if page.get('revision') else {})}


def verify_plan(raw, pages, supplement, *, partial=False, allowed_ids=None):
    """Convert model-local references into trusted library locations."""
    page_map = {index: page for index, page in enumerate(pages, 1)}

    def text(value, max_chars):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_chars:
            raise ValueError()
        return value.strip()

    def rows(key, maximum, minimum=0):
        result = raw[key]
        if not isinstance(result, list) or not minimum <= len(result) <= maximum:
            raise ValueError()
        return result

    def sources(ids):
        if not isinstance(ids, list) or len(ids) > 8:
            raise ValueError()
        if any(type(item) is not int or item not in page_map or (allowed_ids is not None and item not in allowed_ids) for item in ids):
            raise ValueError()
        return [source_label(page_map[item]) for item in dict.fromkeys(ids)]

    def has_quote(quote, texts):
        needle = " ".join(quote.split())
        return bool(needle and any(needle in " ".join(value.split()) for value in texts))

    try:
        if not isinstance(raw, dict) or set(raw) != {"exam", "topics", "tasks"}:
            raise ValueError()
        exam, topics, tasks = [], [], []
        for item in rows("exam", 60):
            quote = text(item["quote"], 450)
            refs = sources(item["source_ids"])
            origin = item["origin"]
            if origin == "document" and refs:
                # Every linked page must actually support the quoted statement.
                if not all(has_quote(quote, [page_map[i]["text"]]) for i in item["source_ids"]):
                    raise ValueError()
            elif origin == "user" and not refs and has_quote(quote, [supplement]):
                pass
            else:
                raise ValueError()
            weight = item.get("weight") or ""
            if weight:
                weight = text(weight, 55)
                normalized = unicodedata.normalize('NFKC', quote)
                candidates = re.findall(r'\d+(?:\.\d+)?\s*(?:%|分(?!钟)|points?\b)', normalized, re.I)
                compact = lambda value: re.sub(r'\s+', '', unicodedata.normalize('NFKC', value).casefold())
                if compact(weight) not in {compact(value) for value in candidates}:
                    raise ValueError()
            exam.append({"quote": quote, "sources": refs, "origin": origin, "weight": weight,
                         "scope": text(item["scope"], 150)})
        for item in rows("topics", 100, 0 if partial else 1):
            refs = sources(item["source_ids"])
            if not refs and (pages or not supplement):
                raise ValueError()
            priority = item["priority"]
            if priority not in {"high", "medium", "low"}:
                raise ValueError()
            topics.append({"title": text(item["title"], 130), "description": text(item["description"], 650),
                           "priority": priority, "reason": text(item["reason"], 260), "sources": refs})
        for item in rows("tasks", 80, 0 if partial else 1):
            ids = item["topic_ids"]
            if not isinstance(ids, list) or not 1 <= len(ids) <= 12 or any(
                    type(i) is not int or not 1 <= i <= len(topics) for i in ids):
                raise ValueError()
            tasks.append({"title": text(item["title"], 130), "goal": text(item["goal"], 300),
                          "topic_ids": list(dict.fromkeys(ids))})
        return {"exam": exam, "topics": topics, "tasks": tasks}
    except (IndexError, KeyError, TypeError, ValueError):
        raise StudyError("学习计划草稿结构或来源无效，请重试或检查提示词。") from None


class PlanStore(Protocol):
    def read(self, course_id): ...
    def save_supplement(self, course_id, text, expected): ...
    def stage(self, course_id, draft, run): ...
    def publish(self, course_id, draft_id): ...
    def change_progress(self, course_id, task_id, status): ...
    def save_run(self, course_id, run): ...
    def get_run(self, course_id, run_id): ...


class PlanGenerator(Protocol):
    async def generate(self, snapshot, name, supplement, pages, progress): ...
