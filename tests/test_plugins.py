"""No external APIs. Only a locally supplied, explicitly reviewed MCP fixture runs."""

import asyncio
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from backend.config import ROOT
from backend.domain.models import StudyError
from backend.domain.plugins import changed_stamp, prompt_stamp
from backend.dp.agent_config import LocalProfileRegistry
from backend.dp.plugin_packages import PackageReader, export_zip
from backend.dp.plugin_security import crypt, inspect_server, PublicTransport
from backend.dp.mcp_tools import MCPConnections
from backend.service.plugins import PluginManagementService, PluginImports, PluginPermissions
from backend.service.skills import SkillManagementService
import httpx


class PluginTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".cache/tests").mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT / ".cache/tests")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("config", "prompts", "skills", "plugins"):
            shutil.copytree(ROOT / name, self.root / name)
        self.registry = LocalProfileRegistry(self.root)
        self.manager = PluginManagementService(self.registry, export_zip)
        self.permissions = PluginPermissions(self.registry, inspect_server, crypt)
        self.reader = PackageReader()
        self.imports = PluginImports(self.manager, self.reader, self.root / "cache")
        self.doc = dict(
            id="math",
            version="1.0.0",
            skill_refs=["course-concepts"],
            mcp_refs=["terminology"],
            skills={
                "derive": dict(
                    description="calc", instructions="derive step by step", references={"ref.md": "notes"}
                )
            },
            prompts={"ask": "ASK_MARK", "study_plan": "PLAN_MARK"},
        )

    def snap(self):
        return self.registry.snapshot()

    def save(self, op, key="math", **kwargs):
        return self.manager.update(self.snap().version, op, key, **kwargs)

    def install(self):
        self.save("create", data=self.doc)
        self.assertFalse(self.snap().skills["derive"]["available"])
        self.save("toggle", enabled=True)

    def test_lifecycle_and_priority(self):
        original = self.snap()
        self.install()
        one = self.snap()
        self.assertEqual(one.skills["derive"]["mode"], "manual")
        self.assertTrue(one.skills["derive"]["available"])
        self.assertEqual(one.prompts["translate"], original.prompts["translate"])
        self.assertIn("ASK_MARK", one.prompts["ask"])
        self.assertNotIn("ASK_MARK", self.registry.prompt_settings()["prompts"]["ask"])
        self.assertTrue(changed_stamp(prompt_stamp(original, "study_plan"), one, "study_plan"))
        self.assertFalse(changed_stamp(prompt_stamp(original, "course_overview"), one, "course_overview"))
        self.save(
            "create",
            "other",
            data=dict(id="other", version="2.0.0", skill_refs=["derive"], prompts={"ask": "SECOND_MARK"}),
        )
        self.save("toggle", "other", enabled=True)
        self.save("order", order=["other", "math", "academic-helper"])
        prompt = self.snap().prompts["ask"]
        self.assertLess(prompt.index("SECOND_MARK"), prompt.index("ASK_MARK"))
        with self.assertRaises(StudyError):
            self.save("delete")
        self.save("toggle", enabled=False)
        self.assertFalse(self.snap().mcp["terminology"]["enabled"])
        self.assertNotIn("SECOND_MARK", self.snap().prompts["ask"])
        self.save("toggle", enabled=True)
        self.save("delete", "other")
        self.save("edit", data={**self.doc, "version": "2.0.0", "prompts": {"ask": "NEW"}})
        self.assertNotIn("ASK_MARK", self.snap().prompts["ask"])
        self.assertIn("ASK_MARK", one.prompts["ask"])
        self.save("rollback")
        self.assertIn("ASK_MARK", LocalProfileRegistry(self.root).snapshot().prompts["ask"])
        self.save("delete")
        self.assertNotIn("derive", self.snap().skills)
        self.assertTrue(self.snap().skills["course-concepts"]["available"])

    def test_conflicts_restore_and_failure(self):
        self.install()
        version = self.snap().version
        for bad in [
            dict(skill_refs=["missing"]),
            dict(skills={"course-concepts": self.doc["skills"]["derive"]}, skill_refs=[]),
            dict(prompts={"base": "override"}),
            dict(prompts={"skill_routing": "override"}),
            dict(prompts={"ask": "x" * 4001}),
        ]:
            with self.assertRaises(StudyError):
                self.save("edit", data={**self.doc, **bad})
            self.assertEqual(self.snap().version, version)
        with self.assertRaises(StudyError):
            SkillManagementService(self.registry).save(version, "derive", operation="delete")
        self.save("toggle", "academic-helper", enabled=False)
        self.assertTrue(self.snap().skills["derive"]["available"])
        self.save("restore", "academic-helper")
        self.assertTrue(self.snap().skills["derive"]["available"])
        old = self.snap().plugin_docs["academic-helper"]
        self.save("edit", "academic-helper", data={**old, "description": "Edited"})
        self.save("restore", "academic-helper")
        self.assertEqual(self.snap().plugin_docs["academic-helper"], old)
        file = next((self.root / "data/extensions/plugins/math/revisions").glob("*.json"))
        file.write_text("{}", "utf-8")
        self.registry.reload()
        self.assertTrue(self.manager.detail("math")["plugin"]["error"])
        self.assertFalse(self.snap().mcp["terminology"]["enabled"])

    def test_package_and_pinned_import(self):
        self.install()
        package = export_zip(self.snap().plugin_docs["math"])
        self.save("delete")
        preview = self.imports.preview([("math.zip", package)])
        self.imports.confirm(preview["token"], preview["version"], "math")
        self.assertEqual(self.snap().skills["derive"]["files"]["ref.md"], "notes")
        bad = BytesIO()
        with ZipFile(bad, "w") as z:
            z.writestr("../bad.md", "bad")
        with self.assertRaises(StudyError):
            self.imports.preview([("a.zip", bad.getvalue())])
        raw = b"---\nname: test-skill\ndescription: demo\n---\nhello"

        def remote(path, *args):
            if path.endswith("/commits/HEAD"):
                return {"sha": "fixed"}
            if path.endswith("trees/fixed?recursive=1"):
                return {
                    "tree": [dict(type="blob", path="new/SKILL.md", mode="100644", sha="blob", size=len(raw))]
                }
            if path.endswith("blobs/blob"):
                return {"encoding": "base64", "content": base64.b64encode(raw)}
            raise AssertionError(path)

        with patch.object(self.reader.github, "get", side_effect=remote) as req:
            preview = self.imports.preview([], url="https://github.com/alice/skills")
            self.imports.confirm(preview["token"], preview["version"], "repo", ["test-skill"])
            self.assertEqual(req.call_count, 3)
        self.assertIn("fixed", self.manager.detail("repo")["plugin"]["origin"])
        with self.assertRaises(StudyError):
            self.imports.confirm(preview["token"], preview["version"], "repo")

    def test_local_grant_and_revocation(self):
        entry = self.root / "test.py"
        shutil.copyfile(ROOT / "examples/terminology_mcp.py", entry)
        self.doc["servers"] = {
            "local": dict(
                transport="stdio", tools=["lookup_term", "other"], command=sys.executable, args=[str(entry)]
            )
        }
        self.install()
        name = "math__local"
        mcp = MCPConnections()
        mcp.registry = self.registry
        self.assertNotIn(name, self.snap().profiles["ask"]["tools"])
        with patch("backend.dp.mcp_tools.MultiServerMCPClient") as client:
            self.assertFalse(asyncio.run(mcp.tools(self.snap(), [name])))
            client.assert_not_called()
        review = self.permissions.review(name)
        self.permissions.update(
            name, self.snap().version, "authorize", tools=["lookup_term"], fingerprint=review["fingerprint"]
        )
        snap = self.snap()
        self.assertIn(name, snap.profiles["ask"]["tools"])
        self.assertNotIn(name, snap.profiles["translate"]["tools"])

        async def run():
            tools = await mcp.tools(snap, [name])
            self.assertEqual(len(tools), 1, mcp.states)
            _, tool = tools[0]
            server = snap.mcp[name]
            result = await mcp.call(tool, {"term": "recursion"}, name, server)
            self.assertIn("递归", str(result))
            entry.write_text("# changed", "utf-8")
            with self.assertRaises(StudyError):
                await mcp.call(tool, {}, name, server)
            shutil.copyfile(ROOT / "examples/terminology_mcp.py", entry)
            self.permissions.update(name, snap.version, "revoke")
            with self.assertRaises(StudyError):
                await mcp.call(tool, {}, name, server)

        asyncio.run(run())

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_token_and_export(self):
        name = "math__remote"
        self.doc["servers"] = {
            "remote": dict(transport="http", url="https://example.com/mcp", auth="bearer", tools=["query"])
        }
        self.install()
        secret = "synthetic-credential"
        self.permissions.update(name, self.snap().version, "credential", token=secret)
        self.assertNotIn(secret, (self.root / "data/extensions/preferences.json").read_text("utf8"))
        self.assertEqual(crypt(self.snap().mcp[name]["credential"], True), secret)
        self.assertNotIn(secret, json.dumps(self.registry.status()))
        self.assertNotIn(secret, json.dumps(self.manager.detail("math")))
        with ZipFile(BytesIO(export_zip(self.snap().plugin_docs["math"]))) as z:
            self.assertNotIn(secret.encode(), z.read("mcp/servers.json"))

    def test_remote_block(self):
        async def run():
            async with httpx.AsyncClient(transport=PublicTransport("https://127.0.0.1/mcp")) as client:
                with self.assertRaises(StudyError):
                    await client.get("https://127.0.0.1/mcp")

        asyncio.run(run())

    def test_template_and_budget_rejection(self):
        folder = ROOT / "examples/plugins/learning-check"
        preview = self.imports.preview(
            [(p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file()]
        )
        self.imports.confirm(preview["token"], preview["version"], "learning-check")
        self.save("toggle", "learning-check", enabled=True)
        self.assertIn("quick-check", self.snap().skills)
        self.assertNotIn("quick-check", self.snap().profiles["ask"]["skills"])
        for key in ["huge-a", "huge-b"]:
            self.save(
                "create", key, data={"id": key, "version": "1.0.0", "prompts": {"translate": "大" * 4000}}
            )
        with self.assertRaises(StudyError):
            self.save("toggle", "huge-a", enabled=True)
            self.save("toggle", "huge-b", enabled=True)
        self.assertNotIn("huge-b", str(self.snap().supplements))

    def test_preview_selection_and_cancel(self):
        files = [
            (f"{key}/SKILL.md", f"---\nname: {key}\ndescription: Example\n---\nTest".encode())
            for key in ("derive", "other")
        ]
        preview = self.imports.preview(files)
        self.imports.cancel(preview["token"])
        with self.assertRaises(StudyError):
            self.imports.confirm(preview["token"], preview["version"], "selection")
        preview = self.imports.preview(files)
        self.imports.confirm(preview["token"], preview["version"], "selection", ["derive"])
        self.assertIn("derive", self.snap().skills)
        self.assertNotIn("other", self.snap().skills)
