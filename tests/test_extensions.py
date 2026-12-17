"""Isolated extension tests. No network or real model."""
import base64
import re
from io import BytesIO
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from backend.config import ROOT
from backend.domain.models import StudyError
from backend.dp.agent_config import LocalProfileRegistry
from backend.dp.extensions import parse_skill
from backend.dp.database import initialize, connection
from backend.dp.mcp_tools import MCPConnections
from backend.dp.skill_imports import GitHubReader, local_import
from backend.service.skill_imports import SkillImportService
from backend.service.skills import SkillManagementService, MCPManagementService

SKILL = b"---\nname: test-skill\ndescription: Learn\n---\nRead references/a.md"


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'.cache/tests').mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT/'.cache/tests')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ('config', 'prompts', 'skills', 'plugins'):
            shutil.copytree(ROOT/name, self.root/name)
        self.registry = LocalProfileRegistry(self.root)
        self.manager = SkillManagementService(self.registry)
        self.github = GitHubReader()
        self.imports = SkillImportService(self.manager, self.root/'cache', local_import, self.github)

    def test_legacy_disabled_plugin_preserves_individual_choices(self):
        import json
        path = self.root / "data/extensions/preferences.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(skills={"course-concepts": "manual"}, files={},
            mcp={"terminology": True}, plugin_enabled={"academic-helper": False})), "utf8")
        snap = LocalProfileRegistry(self.root).snapshot()
        self.assertEqual(snap.skills["course-concepts"]["mode"], "manual")
        self.assertEqual(snap.skills["formula-derivation"]["mode"], "off")
        self.assertTrue(snap.mcp["terminology"]["enabled"])

    def test_upgrade_from_v6(self):
        path = initialize(self.root)
        with connection(path) as db:
            for table in ('agent_messages','agent_results'):
                db.execute(f'ALTER TABLE {table} DROP COLUMN skills')
            db.execute('PRAGMA user_version=6')
        initialize(self.root)
        initialize(self.root)
        with connection(self.root/'backups/skills-v7/library.db') as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 6)
        with connection(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 9)

    def test_override_permissions_reload_and_restore(self):
        name = 'course-concepts'
        original = self.manager.detail(name)
        content = dict(display_name='改名', instructions='新的说明', description='test', references={'docs/a.md':'参考'})
        result = self.manager.save(original['version'], name, operation='edit', mode='manual', content=content)
        self.assertNotIn(name, self.registry.snapshot().profiles['ask']['skills'])
        self.assertNotIn(name, self.registry.snapshot().profiles['explain_detail']['skills'])
        self.assertEqual(LocalProfileRegistry(self.root).snapshot().skills[name]['instructions'], '新的说明')
        with self.assertRaises(StudyError):
            self.manager.save(original['version'], name, operation='edit', mode='auto')
        with self.assertRaises(StudyError):
            self.manager.save(result['version'], name, operation='delete')
        with self.assertRaises(StudyError):
            self.manager.save(result['version'], name, operation='edit',
                              content={**content, 'references':{'../outside.md':'bad'}})
        self.manager.save(result['version'], name, operation='restore')
        self.assertEqual(self.manager.detail(name)['skill']['instructions'], original['skill']['instructions'])
        self.manager.save(self.manager.list()['version'], name, operation='edit', mode='auto')
        mcp = MCPManagementService(self.registry, MCPConnections())
        mcp.toggle('terminology', mcp.list()['version'], False)
        self.assertFalse(LocalProfileRegistry(self.root).snapshot().mcp['terminology']['enabled'])
        path = self.root/'plugins/academic-helper/plugin.yaml'
        path.write_text(path.read_text('utf-8').replace('enabled: true','enabled: false'), 'utf-8')
        self.registry.reload()
        self.assertTrue(self.manager.detail(name)['skill']['available'])
        mcp.toggle('terminology', mcp.list()['version'], True)
        self.assertTrue(self.registry.snapshot().mcp['terminology']['enabled'])

    def test_builtin_folders_import_independently_with_relative_references(self):
        for folder in (self.root/'skills').iterdir():
            with self.subTest(skill=folder.name):
                files = [(p.relative_to(folder.parent).as_posix(), p.read_bytes())
                         for p in folder.rglob('*.md')]
                item, ignored = local_import(files)
                self.assertFalse(ignored)
                self.assertEqual(item['id'], folder.name)
                self.assertTrue(item['display_name'])
                self.assertNotIn('/skills/', item['instructions'])
                for path in re.findall(r'\]\(([^)]+)\)', item['instructions']):
                    self.assertIn(path, item['files'])
                self.assertEqual(parse_skill(item['files'], 'local')['version'], item['version'])

    def test_legacy_skill_can_still_be_opened_by_original_revision(self):
        raw = '---\nname: "old"\ndescription: "learn"\ndisplay_name: "旧资料"\n---\nexample'
        from backend.domain.skills import digest
        item = parse_skill({'SKILL.md':raw}, 'local')
        self.assertEqual(item['version'], digest({'SKILL.md':raw}))
        self.assertEqual(item['display_name'], '旧资料')

    def test_archive_and_folder(self):
        def zipped(other):
            out = BytesIO()
            with ZipFile(out, 'w') as z:
                z.writestr('lesson/SKILL.md', SKILL)
                z.writestr(other, b'hello')
            return [('test.zip', out.getvalue())]
        link = ZipInfo('lesson/link.md')
        link.external_attr = stat.S_IFLNK << 16
        for path in ['lesson/../bad.md', 'lesson/CON.md', 'bad/SKILL.md', link, 'C:/outside.md']:
            with self.assertRaises(StudyError):
                local_import(zipped(path))
        self.assertEqual(local_import(zipped('lesson/test.py'))[1], ['lesson/test.py'])
        payload = [('lesson/SKILL.md', SKILL), ('lesson/references/a.md', b'hello')]
        initial = self.manager.list()
        preview = self.imports.preview(payload, '', '', '')
        self.imports.cancel(preview['token'])
        with self.assertRaises(StudyError):
            self.imports.confirm(preview['token'], preview['version'], 'test-skill')
        self.assertEqual(self.manager.list(), initial)
        for extra in [[('big.md', b'a' * 1048576)], [(f'{i}.md', b'') for i in range(31)]]:
            with self.assertRaises(StudyError):
                local_import(payload + extra)

    def test_github_pinned_preview_and_conflict(self):
        def github(path, *args):
            if path == 'alice/study/commits/main':
                return {'sha':'fixed'}
            if path == 'alice/study/git/trees/fixed?recursive=1':
                return {'tree':[{'path':p, 'type':'blob', 'mode':'100644','sha':p+'-sha','size':len(SKILL)}
                                for p in ('a/SKILL.md','a/run.py','b/SKILL.md')]}
            if path == 'alice/study/git/blobs/a/SKILL.md-sha':
                return {'encoding':'base64','content':base64.b64encode(SKILL)}
            raise AssertionError(path)
        with patch.object(self.github, 'get', side_effect=github) as get:
            with self.assertRaises(StudyError):
                self.imports.preview([], 'https://github.com.evil.invalid/alice/study', '', '')
            get.assert_not_called()
            choices = self.imports.preview([], 'https://github.com/alice/study/tree/main', '', '')
            self.assertEqual(choices['choices'], ['a/','b/'])
            preview = self.imports.preview([], '', choices['token'], 'a/')
            self.assertEqual(preview['ignored'], ['run.py'])
            with self.assertRaises(StudyError):
                self.imports.confirm(preview['token'], preview['version'], 'course-concepts')
            self.imports.confirm(preview['token'], preview['version'], 'renamed')
            self.assertEqual(get.call_count, 3)
        skill = LocalProfileRegistry(self.root).snapshot().skills['renamed']
        self.assertEqual(skill['mode'], 'manual')
        self.assertIn('@fixed', skill['origin'])
        self.assertEqual(set(skill['files']), {'SKILL.md'})
