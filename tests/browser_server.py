"""Isolated UI fixture. Deterministic model only; never use for normal start."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import io
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.app import create_app
from backend.config import ROOT
from test_agent import TestGateway, TestModel


class MarkdownTestModel(TestModel):
    def answer(self, messages):
        reply = super().answer(messages)
        latest = next((m for m in reversed(messages) if m.type == 'human'), None)
        if not latest or 'markdown-ui-test' not in str(latest.content) or not reply.content:
            return reply
        reply.content = (
            '### Markdown summary\n\n'
            '- **Topic**: 📘 **Gradient descent** reduces loss.\n'
            '- Concepts:\n  1. Direction\n  2. Step size\n\n'
            '| Term | Definition |\n| --- | --- |\n| rate | step size |\n\n'
            '```python\nrate = 0.1\n```\n\n'
            '[Documentation](https://example.com) [Unsafe](javascript:alert%281%29)\n\n'
            '<img src="https://example.com/raw.png" onerror="window.__markdownExecuted = true">\n\n'
            '![Image description](https://example.com/md.png)\n\n'
            + reply.content
        )
        return reply

    async def _astream(self, messages, **kwargs):
        async for part in super()._astream(messages, **kwargs):
            yield part
            if part.message.content.startswith('### Mark'):
                await asyncio.sleep(0.35)


class BrowserGateway(TestGateway):
    def create(self, config):
        return MarkdownTestModel(slow=self.slow)


os.environ['STUDY_API_KEY'] = 'test-only'
folder_fixture = os.environ.get('STUDY_TEST_PICK_FOLDER')
if folder_fixture:
    from backend.config import Settings
    from backend.dp.windows_folder import WindowsFolderAccess

    class FixturePicker(WindowsFolderAccess):
        def select(self):
            return folder_fixture

    test_root = ROOT / '.cache/browser-folder-test'
    application = create_app(settings=Settings(test_root / 'data', test_root / 'cache'),
                             folder_access=FixturePicker())
else:
    application = create_app(ROOT/'.cache/browser-test-data')
original = application.router.lifespan_context

@asynccontextmanager
async def fixture(app):
    async with original(app):
        app.state.learning.runner.gateway = BrowserGateway()
        class OverviewFixture:
            async def generate(self,snapshot,course_id,name,supplement,pages,manifest,progress):
                progress('测试模型正在读取全部资料',1)
                return dict(course_name=name,fields=['计算机科学'],main_content='学习梯度下降、递归与相关算法。')
        app.state.overview.generator = OverviewFixture()
        class PlanFixture:
            async def generate(self, snapshot, name, supplement, pages, progress):
                progress('测试模型生成学习计划', 1)
                return {'exam': [], 'topics': [{'title': '梯度下降', 'description': '沿负梯度更新参数。',
                        'priority': 'high', 'reason': '课程资料包含该内容。', 'source_ids': [1]}],
                        'tasks': [{'title': '学习梯度下降', 'goal': '能说明参数更新方向。', 'topic_ids': [1]},
                                  {'title': '回顾梯度下降', 'goal': '能辨认目标函数。', 'topic_ids': [1]}]}
        app.state.study_plan.generator = PlanFixture()
        registry = app.state.learning.registry
        snapshot = registry.snapshot()
        for model in snapshot.models.values(): model['api_key'] = 'test-only'
        registry.current = replace(snapshot,mode='live')
        library = app.state.library
        courses = library.list_courses()
        if not courses:
            course = library.create_course('Agent 界面验证')
            library.import_document(course['id'],'lesson.txt','other',io.BytesIO(b'Gradient descent updates parameters. Recursion is a function calling itself.'))
        yield

application.router.lifespan_context = fixture
if __name__=='__main__':
    import uvicorn
    uvicorn.run(application,host='127.0.0.1',port=8014 if folder_fixture else 8002,access_log=False)
