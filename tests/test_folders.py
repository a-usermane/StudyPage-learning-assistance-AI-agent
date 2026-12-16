"""Real Windows read boundaries and folder-course API against isolated data."""
import asyncio
from contextlib import ExitStack
from dataclasses import replace
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import httpx

from backend.app import create_app
from backend.config import ROOT
from backend.domain.models import StudyError
from backend.dp.database import SCHEMA_VERSION, initialize
from backend.dp.sqlite_connection import connection
from backend.config import Settings
from backend.dp.windows_folder import WindowsFolderAccess
from test_agent import TestGateway


class FixturePicker(WindowsFolderAccess):
    picked = None
    def select(self):
        return str(self.picked) if self.picked else None


def inventory(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


@unittest.skipUnless(sys.platform == 'win32', 'Windows handle and directory-picker integration')
class FolderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.source = Path(self.stack.enter_context(TemporaryDirectory(prefix='study-folder-test-', dir=ROOT)))
        self.local = Path(self.stack.enter_context(TemporaryDirectory(prefix='folder-db-', dir=ROOT / '.cache')))
        self.picker = FixturePicker((self.local,))
        self.picker.picked = self.source
        self.app = create_app(settings=Settings(self.local / 'data', self.local / 'cache'),
                              folder_access=self.picker)
        self.lifespan = self.app.router.lifespan_context(self.app)
        await self.lifespan.__aenter__()
        self.app.state.learning.runner.gateway = TestGateway()
        self.addAsyncCleanup(self.lifespan.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://testserver',
                                        headers={'Origin': 'http://testserver', 'X-Study-UI': 'folder'})
        self.addAsyncCleanup(self.client.aclose)
        self.app.state.overview.start = Mock(wraps=self.app.state.overview.start)

    def make_file(self, name, text):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    async def preview(self, action='open', course=None):
        return (await self.client.post('/api/folders/previews', json={'action': action, 'course_id': course})).json()

    async def confirm(self, preview, names):
        return await self.client.post('/api/folders/previews/' + preview['token'] + '/confirm',
              json={'files': [item['id'] for item in preview['files'] if item['relative'] in names], 'mode': 'demo'})

    async def documents(self, course):
        return (await self.client.get(f'/api/courses/{course}/documents')).json()

    async def run_course(self, course, **kwargs):
        return await self.client.post(f'/api/courses/{course}/agent/runs', json={'mode': 'demo', **kwargs})

    async def test_preview_and_sync_preserve_originals_and_source_versions(self):
        file = self.make_file('slides/intro.txt', 'the original gradient material')
        self.make_file('exam.txt', 'known examinable topic')
        self.make_file('.env', 'private')
        self.make_file('api_key.json', 'private')
        initial = inventory(self.source)
        first = await self.preview()
        self.assertEqual({f['relative'] for f in first['files']}, {'slides/intro.txt', 'exam.txt'})
        self.assertEqual((await self.client.get('/api/courses')).json(), [])
        self.assertEqual((await self.client.delete('/api/folders/previews/' + first['token'])).status_code, 200)
        self.assertEqual((await self.confirm(first, ['exam.txt'])).status_code, 409)
        self.assertEqual(inventory(self.source), initial)
        first = await self.preview()
        value = (await self.confirm(first, ['slides/intro.txt'])).json()
        course = value['course_id']
        self.assertEqual(value['indexed'], 1)
        self.app.state.overview.start.assert_called_once_with(course, mode='demo', initial=True)
        self.assertEqual((await self.preview())['existing_course_id'], course)
        doc, = await self.documents(course)
        uri = '/api/documents/' + doc['id']
        revision = doc['revision']
        ref = {'kind': 'document', 'id': doc['id'], 'revision': revision}
        self.assertEqual((await self.client.get(uri+'/original', params={'revision': revision})).content, file.read_bytes())
        self.assertEqual((await self.client.delete(uri)).status_code, 409)
        good = await self.run_course(course, action='summary', source=ref)
        self.assertIn('the original gradient material', good.text)
        self.make_file('slides/intro.txt', 'updated gradient science')
        self.assertEqual((await self.client.get(uri+'/original', params={'revision': revision})).status_code, 409)
        self.assertEqual((await self.run_course(course, action='summary', source=ref)).status_code, 409)
        self.assertEqual((await self.client.get(uri+'/pages/1', params={'revision': revision})).status_code, 409)
        result = (await self.confirm(await self.preview('sync', course), [])).json()
        self.assertEqual(result['indexed'], 1)
        latest, = await self.documents(course)
        self.assertEqual(latest['id'], doc['id'])
        self.assertNotEqual(latest['revision'], revision)
        old = (await self.client.get(f'/api/courses/{course}/messages')).json()
        self.assertEqual(old[-1]['source']['source_state'], 'old')
        self.assertIn('updated gradient science', (await self.run_course(course, action='summary',
                      source={**ref, 'revision': latest['revision']})).text)
        retriever = self.app.state.learning.retriever
        rows = retriever.search(course, 'updated', allowed={doc['id']})
        self.assertEqual(rows[0]['revision'], latest['revision'])
        self.assertEqual(retriever.search(course, 'original', allowed={doc['id']}), [])
        before_hide = inventory(self.source)
        self.assertEqual((await self.client.post(f'/api/courses/{course}/folder/hidden/{doc["id"]}')).status_code, 200)
        self.assertEqual(await self.documents(course), [])
        self.assertEqual(retriever.search(course, 'updated'), [])
        self.assertEqual({row['relative'] for row in (await self.preview('sync', course))['files']}, {'exam.txt'})
        self.assertEqual(inventory(self.source), before_hide)
        self.app.state.overview.start.assert_called_once()
        self.assertFalse((self.local / 'data' / 'courses' / course / 'materials').exists())

    async def test_offline_snapshot_rebind_and_reject_untrusted_choices(self):
        original = self.make_file('reference.txt', 'a reference explaining gradient descent')
        first = await self.preview()
        unknown = await self.client.post('/api/folders/previews/' + first['token'] + '/confirm',
                                         json={'files': ['../reference.txt']})
        self.assertEqual(unknown.status_code, 403)
        self.assertEqual((await self.client.post('/api/folders/previews', json={'action': 'open', 'path': str(self.source)})).status_code, 422)
        self.assertEqual((await self.client.post('/api/folders/previews', headers={'Origin': 'http://somewhere.invalid'},
                                                json={'action': 'open'})).status_code, 403)
        second = await self.preview()
        value = (await self.confirm(second, ['reference.txt'])).json()
        course = value['course_id']
        doc, = await self.documents(course)
        ref = {'kind': 'document', 'id': doc['id'], 'revision': doc['revision']}
        # Simulate a root identity check failing, without renaming anything outside this fixture.
        with unittest.mock.patch.object(self.picker, '_root', side_effect=FileNotFoundError):
            self.assertFalse((await self.client.get(f'/api/courses/{course}/folder')).json()['online'])
            self.assertEqual((await self.run_course(course, action='summary', source=ref)).status_code, 409)
            snapshot = await self.run_course(course, action='summary', source=ref, offline_snapshot=True)
            self.assertIn('上次同步的资料快照', snapshot.text)
            self.assertIn('gradient descent', snapshot.text)
            uri = f'/api/documents/{doc["id"]}'
            self.assertEqual((await self.client.get(uri+'/pages/1', params={'revision': doc['revision'], 'offline': True})).status_code, 200)
            self.assertEqual((await self.client.get(uri+'/original', params={'revision': doc['revision']})).status_code, 409)
        other = await self.client.post('/api/courses', json={'name': 'other'})
        self.assertEqual((await self.run_course(other.json()['id'], action='summary', source=ref)).status_code, 400)
        destination = Path(self.stack.enter_context(TemporaryDirectory(prefix='study-rebind-test-', dir=ROOT)))
        (destination/'reference.txt').write_bytes(original.read_bytes())
        self.picker.picked = destination
        value = (await self.confirm(await self.preview('rebind', course), [])).json()
        self.assertEqual(value['unchanged'], 1)
        self.assertEqual((await self.documents(course))[0]['id'], doc['id'])
        self.assertEqual(len((await self.client.get(f'/api/courses/{course}/messages')).json()), 2)

    async def test_changed_after_preview(self):
        self.make_file('course.txt', 'before preview')
        preview = await self.preview()
        self.make_file('course.txt', 'after preview with a different size')
        value = (await self.confirm(preview, ['course.txt'])).json()
        self.assertIsNone(value['course_id'])
        self.assertEqual(len(value['failures']), 1)
        self.assertEqual((await self.client.get('/api/courses')).json(), [])
    async def test_windows_reparse_directory(self):
        # The workspace can be on exFAT; create the junction on the Windows system volume.
        system_temp = Path(os.environ['USERPROFILE']) / 'Documents'
        root = Path(self.stack.enter_context(TemporaryDirectory(prefix='study-junction-test-', dir=system_temp)))
        other = Path(self.stack.enter_context(TemporaryDirectory(prefix='study-outside-test-', dir=system_temp)))
        (other / 'private.txt').write_text('outside', encoding='utf-8')
        link = root/'linked'
        result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(other)],
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.stack.callback(link.rmdir)
        identity = self.picker.root_identity(root)
        self.assertNotIn('linked/private.txt', self.picker.scan(root, identity))
        for entry in ('linked/private.txt', '../private.txt'):
            with self.assertRaises(StudyError):
                self.picker.read(root, identity, entry, 1024)

    async def test_read_only_acl_does_not_block_normal_course_operations(self):
        system_dir = Path(os.environ['USERPROFILE']) / 'Documents'
        root = Path(self.stack.enter_context(TemporaryDirectory(prefix='study-acl-test-', dir=system_dir)))
        path = root / 'readonly.txt'
        path.write_text('Gradient descent follows the negative gradient.', encoding='utf-8')
        user = subprocess.check_output(['whoami.exe'], text=True).strip()
        for target in (root, path):
            # Generic W includes SYNCHRONIZE, which also prevents normal read handles.
            subprocess.run(['icacls.exe', str(target), '/deny', f'{user}:(WD,AD,WEA,WA,DC,DE)'],
                           capture_output=True, check=True)
            self.stack.callback(subprocess.run, ['icacls.exe', str(target), '/remove:d', user],
                                capture_output=True, check=True)
        with self.assertRaises(PermissionError):
            path.open('ab').close()
        before = inventory(root)
        self.picker.picked = root
        preview = await self.preview()
        self.assertIn('token', preview, preview)
        created = (await self.confirm(preview, ['readonly.txt'])).json()
        course = created['course_id']
        doc, = await self.documents(course)
        sync = (await self.confirm(await self.preview('sync', course), [])).json()
        self.assertEqual(sync['unchanged'], 1)
        ref = {'kind': 'document', 'id': doc['id'], 'revision': doc['revision']}
        self.assertEqual((await self.client.get(f'/api/documents/{doc["id"]}/original',
                                               params={'revision': doc['revision']})).content, path.read_bytes())
        answer = await self.run_course(course, action='ask', question='What is a gradient?', source=ref)
        self.assertIn('negative gradient', answer.text)
        self.assertEqual((await self.client.post(f'/api/courses/{course}/folder/hidden/{doc["id"]}')).status_code, 200)
        self.assertEqual(inventory(root), before)

    async def test_v5_backup_and_restart(self):
        library = self.app.state.library
        course = library.create_course('已有上传课程')['id']
        document = library.import_document(course, 'managed.txt', 'other', io.BytesIO(b'uploaded text'))
        db_path = self.app.state.library.repository.path
        with connection(db_path) as db:
            db.execute('DROP TABLE folder_documents')
            db.execute('DROP TABLE course_folders')
            db.execute('PRAGMA user_version=5')
        initialize(self.local / 'data')
        initialize(self.local / 'data')
        backup = self.local / 'data/backups/folders-v6/library.db'
        with connection(backup) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertEqual(db.execute('SELECT id FROM documents').fetchone()[0], document['id'])
        with connection(db_path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
        self.assertEqual(library.get_course(course)['storage'], 'managed')
        uri = '/api/documents/' + document['id'] + '/original'
        self.assertEqual((await self.client.get(uri)).content, b'uploaded text')
        added = await self.client.post(f'/api/courses/{course}/documents',
                                       files={'file': ('second.txt', b'new upload')})
        self.assertEqual(added.status_code, 201)

    async def test_pdf_replacement_checks_bytes_pages_and_explicit_snapshot(self):
        original = self.source / 'lecture.pdf'
        first_bytes = (ROOT / 'samples/optimization.pdf').read_bytes()
        original.write_bytes(first_bytes)
        created = (await self.confirm(await self.preview(), ['lecture.pdf'])).json()
        course = created['course_id']
        doc, = await self.documents(course)
        path = '/api/documents/' + doc['id']
        params = {'revision': doc['revision']}
        self.assertEqual((await self.client.get(path + '/original', params=params)).content, first_bytes)
        first_page = (await self.client.get(path + '/pages/1', params=params)).json()['text']
        self.assertTrue(first_page.strip())
        with unittest.mock.patch.object(self.picker, '_root', side_effect=FileNotFoundError):
            page = await self.client.get(path + '/pages/1', params={**params, 'offline': True})
            self.assertEqual(page.json()['text'], first_page)
            self.assertEqual((await self.client.get(path + '/original', params=params)).status_code, 409)
        replacement = (ROOT / 'samples/scan-no-ocr.pdf').read_bytes()
        original.write_bytes(replacement)
        self.assertEqual((await self.client.get(path + '/original', params=params)).status_code, 409)
        self.assertEqual((await self.client.get(path + '/pages/1', params=params)).status_code, 409)
        sync = (await self.confirm(await self.preview('sync', course), [])).json()
        self.assertEqual(sync['indexed'], 1)
        updated, = await self.documents(course)
        self.assertEqual(updated['id'], doc['id'])
        new_params = {'revision': updated['revision']}
        self.assertEqual((await self.client.get(path + '/original', params=new_params)).content, replacement)
        self.assertFalse((await self.client.get(path + '/pages/1', params=new_params)).json()['text'].strip())

    async def test_live_sync_keeps_conversation_but_discards_previous_evidence(self):
        from test_agent import TestModel
        self.make_file("first.txt", "gradient descent OLD_EVIDENCE")
        course = (await self.confirm(await self.preview(), ["first.txt"])).json()["course_id"]
        registry = self.app.state.learning.registry
        snap = registry.snapshot()
        registry.current = replace(snap, models={k: dict(v, api_key="test") for k, v in snap.models.items()})
        seen = []
        original = TestModel.answer
        def observe(model, messages):
            seen.append(str([m for m in messages if m.type != 'system']))
            return original(model, messages)

        first = await self.run_course(course, mode="live", action="ask", question="FIRST_QUESTION")
        self.assertIn("event: done", first.text)
        self.make_file("first.txt", "gradient descent NEW_EVIDENCE")
        self.make_file("second.txt", "gradient descent SECOND_PAGE")
        sync = await self.confirm(await self.preview("sync", course), ["first.txt", "second.txt"])
        self.assertEqual(sync.status_code, 200, sync.text)
        with unittest.mock.patch.object(TestModel, "answer", observe):
            second = await self.run_course(course, mode="live", action="ask", question="请继续")
        self.assertIn("event: done", second.text)
        self.assertIn("FIRST_QUESTION", seen[0])
        self.assertNotIn("OLD_EVIDENCE", str(seen))
        self.assertNotIn("[ref:", seen[0])
        self.assertIn("NEW_EVIDENCE", seen[-1])

    async def test_live_retrieval_excludes_unsynced_documents_and_keeps_plan_progress(self):
        self.make_file('reading-a.txt', 'gradient descent in the lecture')
        changed = self.make_file('reading-b.txt', 'gradient descent in the exercises')
        created = (await self.confirm(await self.preview(), ['reading-a.txt', 'reading-b.txt'])).json()
        course = created['course_id']
        base = f'/api/courses/{course}'
        documents = {doc['name']: doc for doc in await self.documents(course)}
        registry = self.app.state.learning.registry
        snapshot = registry.snapshot()
        registry.current = replace(snapshot, models={key: {**model, 'api_key': 'test-only'}
                                                    for key, model in snapshot.models.items()})

        class LocalPlan:
            async def generate(self, snapshot, name, supplement, pages, update):
                return {'exam': [], 'topics': [{'title': '梯度下降', 'description': '沿负梯度更新。',
                         'priority': 'high', 'reason': '课程资料包含该内容。', 'source_ids': [1, 2]}],
                        'tasks': [{'title': '学习梯度下降', 'goal': '能说明参数更新方向。', 'topic_ids': [1]}]}

        self.app.state.study_plan.generator = LocalPlan()

        async def generate(path):
            response = await self.client.post(base + path + '/runs', json={'mode': 'live'})
            self.assertIn(response.status_code, {200, 202}, response.text)
            run_id = response.json()['run_id']
            for _ in range(100):
                row = (await self.client.get(base + path + '/runs/' + run_id)).json()
                if row['status'] not in {'queued', 'running'}:
                    return row
                await asyncio.sleep(.02)
            self.fail('generation still running')

        row = await generate('/study-plan')
        self.assertEqual(row['status'], 'complete', row)
        draft = (await self.client.get(base + '/study-plan')).json()['draft']
        published = await self.client.post(base + '/study-plan/publish', json={'draft_id': draft['id']})
        self.assertEqual(published.status_code, 200, published.text)
        task = published.json()['active']['tasks'][0]['id']

        changed.unlink()
        answer = await self.client.post(base + '/agent/runs', json={
            'mode': 'live', 'action': 'ask', 'question': 'What is gradient descent?'})
        self.assertIn('测试模型回答', answer.text)
        self.assertIn('部分资料缺失', answer.text)
        self.assertIn(documents['reading-a.txt']['revision'], answer.text)
        self.assertNotIn(documents['reading-b.txt']['revision'], answer.text)
        with unittest.mock.patch.object(self.picker, '_root', side_effect=FileNotFoundError):
            self.assertEqual((await generate('/overview'))['status'], 'failed')
            self.assertEqual((await generate('/study-plan'))['status'], 'failed')
            lesson = await self.client.post(base + '/agent/runs', json={
                'mode': 'live', 'action': 'ask', 'study_task_id': task, 'offline_snapshot': True})
            self.assertIn('测试模型回答', lesson.text)
            self.assertIn('上次同步的资料快照', lesson.text)
        progress = await self.client.patch(base + f'/study-plan/tasks/{task}/progress',
                                           json={'status': 'completed'})
        sync = (await self.confirm(await self.preview('sync', course), [])).json()
        self.assertEqual(sync['course_id'], course)
        after = (await self.client.get(base + '/study-plan')).json()
        self.assertEqual(after['progress'], progress.json())
        self.assertTrue(after['stale'])
