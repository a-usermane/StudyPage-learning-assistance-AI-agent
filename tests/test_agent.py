"""Real runtime tests with deterministic model, SQLite and local MCP; no paid API."""
import asyncio
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from backend.config import ROOT
from backend.domain.agent import AgentRequest, RuntimeAnswer, SessionState, SessionUpdate
from backend.domain.models import StudyError
from backend.dp.database import initialize, SQLiteLibraryRepository, connection
from backend.dp.files import LocalFileStore
from backend.dp.parsers import LocalDocumentParser
from backend.dp.demo import DemoAnswerProvider
from backend.dp.agent_config import LocalProfileRegistry
from backend.dp.agent_storage import SQLiteAgentStore
from backend.dp.overview_model import OverviewModelGenerator
from backend.dp.overview_store import LocalOverviewStore
from backend.service.course_overview import CourseOverviewService
from backend.dp.retrieval import SQLiteRetriever
from backend.dp.agent_runtime import LearningRuntime
from backend.dp.mcp_tools import MCPConnections
from backend.service.library import LibraryService
from backend.service.learning import LearningService

class TestModel(BaseChatModel):
    bound: list = []
    slow: bool = False
    @property
    def _llm_type(self): return "study-test"
    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"bound":[getattr(t,"name",None) for t in tools]})
    def answer(self, messages):
        user = next((m for m in reversed(messages) if m.type=="human"),None)
        content = str(user.content) if user else ""
        if str(messages[0].content).startswith("压缩为简短会话摘要") or "Context Extraction Assistant" in str(messages[0].content):
            return AIMessage(content="用户正在学习梯度下降，偏好中文解释。")
        after = messages[messages.index(user)+1:] if user else []
        prior_tools = [m for m in after if m.type=="tool"]
        if self.bound and not prior_tools:
            name = "execute" if "bad-tool" in content else "search_documents"
            return AIMessage(content="",tool_calls=[{"name":name,"args":{"query":"gradient descent"},"id":"search1","type":"tool_call"}])
        if "read_file" in self.bound and len(prior_tools)==1 and "skill-test" in content:
            return AIMessage(content="",tool_calls=[{"name":"read_file","args":{"file_path":"/skills/course-concepts/SKILL.md"},"id":"skill1","type":"tool_call"}])
        refs = []
        import re
        for m in prior_tools:
            refs += re.findall(r'"id":\s*"([a-f0-9]{24})"',str(m.content))
        return AIMessage(content="测试模型回答：梯度下降按负梯度更新参数。"+(" [ref:"+refs[0]+"]" if refs else ""))
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self.answer(messages))])
    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.slow: await asyncio.sleep(10)
        answer = self.answer(messages)
        if answer.tool_calls:
            call = answer.tool_calls[0]
            yield ChatGenerationChunk(message=AIMessageChunk(content="",tool_call_chunks=[{"name":call["name"],"args":json.dumps(call["args"]),"id":call["id"],"index":0}]))
        else:
            for part in [answer.content[:8],answer.content[8:]]:
                yield ChatGenerationChunk(message=AIMessageChunk(content=part))

class TestGateway:
    def __init__(self): self.slow = False
    def create(self, config): return TestModel(slow=self.slow)

class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        (ROOT/'.cache/tests').mkdir(parents=True,exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/'.cache/tests')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        repo = SQLiteLibraryRepository(initialize(self.root))
        self.library = LibraryService(repo,LocalFileStore(self.root,self.root/'uploads'),LocalDocumentParser(),DemoAnswerProvider(),20*1024*1024)
        self.course = self.library.create_course("学习")['id']
        self.doc = self.library.import_document(self.course,"lesson.txt","other",io.BytesIO(b"Gradient descent updates parameters along the negative gradient."))['id']
        self.other = self.library.create_course("另一课程")['id']
        self.otherdoc = self.library.import_document(self.other,"secret.txt","other",io.BytesIO(b"secret course content"))['id']
        self.addCleanup(patch.stopall)
        patch.dict(os.environ,{"STUDY_API_KEY":"fake-not-a-real-key"}).start()
        self.registry = LocalProfileRegistry(ROOT, extension_dir=self.root / 'isolated-extensions')
        self.retriever = SQLiteRetriever(repo)
        self.mcp = MCPConnections()
        self.gateway = TestGateway()
        self.runtime = LearningRuntime(self.gateway,self.mcp,self.root/'db/checkpoints.db')
        self.sessions = SQLiteAgentStore(repo.path)
        overview_store = LocalOverviewStore(self.root, self.root / "cache")
        self.overview = CourseOverviewService(repo, self.registry, overview_store,
                                              OverviewModelGenerator(self.gateway, overview_store))
        self.learning = LearningService(repo, self.registry, self.runtime, self.retriever, self.sessions,
                                        self.library.answers, self.overview.context)
        self.addAsyncCleanup(self.learning.close)

    def seed_session(self, context, action, messages):
        with connection(self.sessions.path) as db:
            self.sessions._write_session(db, self.course, SessionUpdate(context.thread_id, action, SessionState(messages)))

    def request(self, **kwargs):
        return AgentRequest(course_id=self.course,document_id=self.doc,question="什么是梯度下降？",mode="live",**kwargs)

    async def collect(self, request):
        context = self.learning.prepare(request)
        queue,task = self.learning.start(context)
        events = [e async for e in self.learning.events(context,queue,task)]
        return context,events

    async def test_deep_agent_tool_search_citation_history(self):
        answers = []
        runtime_stream = self.runtime.stream

        async def observe(*args):
            async for event in runtime_stream(*args):
                if isinstance(event, RuntimeAnswer):
                    answers.append(event)
                yield event

        with patch.object(self.runtime, "stream", observe):
            context,events = await self.collect(self.request())
        errors = [e.data for e in events if e.type=='error']
        self.assertFalse(errors,errors)
        done = next(e.data for e in events if e.type=='done')
        self.assertEqual(done['mode'],'live')
        summary = done['run_summary']
        self.assertEqual(self.library.history(self.course)[-1]['run_summary'], summary)
        self.assertEqual(summary['model_calls'], 2)
        self.assertEqual([e.data["status"] for e in events if e.type == "tool"], ["running", "success"])
        self.assertEqual(summary["steps"][0]["name"], "search_documents")
        self.assertLessEqual(summary["estimated_input"], summary["input_limit"])
        self.assertNotIn("gradient descent", json.dumps(summary))
        self.assertEqual(done['citations'][0]['document_id'],self.doc)
        self.assertTrue(any(e.type=='tool' for e in events))
        self.assertEqual(len(self.library.history(self.course)),2)
        self.assertTrue(self.sessions.load(context.thread_id).messages)
        self.assertFalse(set(answers[0].exposed_tools) & {'execute','task','write_file','delete','search_notes'})

    async def test_translation_explanation_isolated_and_transfer_idempotent(self):
        translated,events = await self.collect(self.request(action='translate',selected_text='Gradient descent',session_id='selection',persist=False))
        self.assertTrue(any(e.type=='done' for e in events),events)
        explained,events = await self.collect(self.request(action='explain',selected_text='Gradient descent',session_id='selection',persist=False))
        self.assertTrue(any(e.type=='done' for e in events),events)
        self.assertNotEqual(translated.thread_id,explained.thread_id)
        self.assertEqual(self.library.history(self.course),[])
        await self.learning.transfer(self.course,translated.run_id)
        await self.learning.transfer(self.course,translated.run_id)
        self.assertEqual(len(self.library.history(self.course)),2)
        resumed = SQLiteAgentStore(self.sessions.path).load(translated.thread_id)
        self.assertEqual(len(resumed.messages),2)

    async def test_detailed_explanation_uses_own_prompt_thread_and_scope(self):
        args=dict(selected_text='Gradient descent',session_id='details',persist=False)
        brief,_ = await self.collect(self.request(action='explain',**args))
        request=AgentRequest(self.course,action='explain_detail',document_id=self.doc,mode='live',**args)
        context,events = await self.collect(request)
        self.assertTrue(any(e.type=='done' for e in events),events)
        self.assertNotEqual(brief.thread_id,context.thread_id)
        self.assertIn('详细解释',context.prompt)
        self.assertIn('小例子',context.prompt)
        self.assertNotEqual(context.prompt,brief.prompt)
        self.assertTrue(self.sessions.load(context.thread_id).messages)
        resumed=self.learning.prepare(request)
        self.assertEqual(resumed.thread_id,context.thread_id)
        with self.assertRaises(StudyError):context.tools.read_pages(self.otherdoc,1)
        extra=self.library.import_document(self.course,'second.txt','other',io.BytesIO(b'Another file.'))['id']
        with self.assertRaises(StudyError):context.tools.search_documents('another',extra,'course')
        with self.assertRaises(StudyError):self.learning.prepare(self.request(action='explain_detail',selected_text=''))
        self.assertEqual(self.library.history(self.course),[])
        await self.learning.transfer(self.course,context.run_id)
        self.assertEqual(self.library.history(self.course)[0]['content'],'详细解释选区')
        _,demo=await self.collect(AgentRequest(self.course,action='explain_detail',document_id=self.doc,selected_text='Gradient descent',mode='demo',persist=False))
        self.assertTrue(any(e.type=='done' and '详细解释需连接真实 AI' in e.data['content'] for e in demo),demo)

    async def test_scope_citation_and_deletion(self):
        with self.assertRaises(StudyError): self.learning.prepare(AgentRequest(self.course,document_id=self.otherdoc,question='x'))
        context = self.learning.prepare(self.request())
        with self.assertRaises(StudyError): context.tools.read_pages(self.otherdoc,1)
        self.assertEqual(context.tools.citations('[ref:fake]'),[])
        rows = context.tools.current()
        self.assertTrue(rows)
        self.library.delete_document(self.doc)
        self.assertEqual(self.retriever.search(self.course,'Gradient'),[])
        self.assertEqual(context.tools.citations('[ref:'+rows[0]['id']+']'),[])

    async def test_cancel_does_not_commit_partial_session(self):
        self.gateway.slow = True
        context = self.learning.prepare(self.request(action='translate',selected_text='Gradient'))
        queue,task = self.learning.start(context)
        await asyncio.sleep(.05)
        self.learning.cancel(self.course,context.run_id)
        events = [e async for e in self.learning.events(context,queue,task)]
        self.assertTrue(any(e.type=='cancelled' for e in events))
        self.assertEqual(self.library.history(self.course),[])
        self.assertEqual(self.sessions.load(context.thread_id).messages,[])

    async def test_skill_loaded_and_mcp_is_real_offline_tool(self):
        context,events = await self.collect(AgentRequest(self.course,question='skill-test',document_id=self.doc,mode='live'))
        self.assertFalse([e.data for e in events if e.type=='error'],events)
        self.assertTrue(any(e.type=='tool' and e.data['name']=='read_file' for e in events))
        self.assertEqual([e.data["id"] for e in events if e.type == "skill"], ["course-concepts"])
        snap = self.registry.snapshot()
        snap.mcp['terminology']['enabled'] = True
        self.mcp.invalidate('terminology')
        with patch.object(self.mcp, '_discover', wraps=self.mcp._discover) as discover:
            tools = await self.mcp.tools(snap,['terminology'])
            again = await self.mcp.tools(snap,['terminology'])
            self.assertIsNot(again[0][1], tools[0][1])
            self.assertEqual(discover.await_count, 1)
            await self.mcp.tools(snap,['terminology'], refresh=True)
            self.assertEqual(discover.await_count, 2)
            snap.mcp['terminology']['tools'] = ['not_allowed']
            self.assertEqual(await self.mcp.tools(snap,['terminology']), [])
            self.assertEqual(discover.await_count, 3)
        self.assertTrue(tools)
        result = await self.mcp.call(tools[0][1],{'term':'gradient descent'})
        self.assertIn('梯度下降',str(result))

    async def test_skill_request_is_ordered_one_turn_only_and_restricted(self):
        from backend.service.skills import SkillManagementService
        registry = LocalProfileRegistry(ROOT, extension_dir=self.root / 'extensions')
        self.learning.registry = registry
        manager = SkillManagementService(registry)
        def save(name, mode, body=None):
            content = None if body is None else dict(display_name='', description='test',
                                                      instructions=body, references={})
            manager.save(manager.list()['version'], name, operation='create' if body else 'edit',
                         mode=mode, content=content)

        save('first', 'manual', 'UNIQUE_FIRST_MARKER')
        save('second', 'manual', 'UNIQUE_SECOND_MARKER')
        observed = []
        original = TestModel.answer
        def spy(model, messages):
            observed.append(str(messages[0].content))
            return original(model, messages)
        with patch.object(TestModel, 'answer', spy):
            ctx, events = await self.collect(self.request(skill_ids=('second','first')))
            self.assertEqual(events[-1].type, 'done', events)
            self.assertEqual([e.data['id'] for e in events if e.type == 'skill'], ['second','first'])
            self.assertTrue(observed)
            for prompt in observed:
                self.assertLess(prompt.index('UNIQUE_SECOND_MARKER'), prompt.index('UNIQUE_FIRST_MARKER'))
                self.assertIn('/skills/course-concepts/SKILL.md', prompt)
                self.assertNotIn('/skills/second/SKILL.md', prompt)
                self.assertEqual(prompt.count('UNIQUE_FIRST_MARKER'), 1)
            self.assertNotIn('UNIQUE_SECOND_MARKER', str(self.sessions.load(ctx.thread_id)))
            observed.clear()
            _, events = await self.collect(self.request())
            self.assertEqual(events[-1].type, 'done')
            self.assertNotIn('UNIQUE_FIRST_MARKER', str(observed))
            self.assertNotIn('/skills/second/', str(observed))
        save('first', 'off')
        for ids in [('first',), ('second','second'), ('missing',)]:
            with self.assertRaises(StudyError):
                self.learning.prepare(self.request(skill_ids=ids))
        with self.assertRaises(StudyError):
            self.learning.prepare(AgentRequest(self.course, question='x', mode='demo', skill_ids=('second',)))
        manager.save(manager.list()['version'], 'second', operation='delete')
        self.assertEqual([s['id'] for s in self.library.history(self.course)[0]['skills']], ['second','first'])
        save('long', 'manual', '示例' * 10000)
        _, events = await self.collect(self.request(skill_ids=('long',)))
        self.assertEqual(events[-1].type, 'error')
        self.assertIn('Skill', events[-1].data['detail'])

    async def test_manual_and_automatic_skills_share_one_turn(self):
        from backend.service.skills import SkillManagementService
        registry = LocalProfileRegistry(ROOT, extension_dir=self.root / 'mixed-skills')
        self.learning.registry = registry
        manager = SkillManagementService(registry)
        def mode(name, value):
            manager.save(manager.list()['version'], name, operation='edit', mode=value)

        mode('course-concepts', 'manual')
        mode('problem-solving', 'off')
        manager.save(manager.list()['version'], 'extra', operation='create', mode='auto',
                     content=dict(display_name='', description='EXTRA_DESCRIPTION',
                                  instructions='EXTRA_BODY', references={}))
        snap = registry.snapshot()
        main = snap.skills['course-concepts']
        math = snap.skills['formula-derivation']
        paths = ['course-concepts/references/learning.md', 'formula-derivation/SKILL.md',
                 'formula-derivation/SKILL.md', 'formula-derivation/references/notation.md',
                 'problem-solving/SKILL.md']
        seen = []
        def read(model, messages):
            seen.append(messages)
            n = len(seen) - 1
            if n == len(paths):
                return AIMessage(content='ok')
            return AIMessage(content='', tool_calls=[dict(name='read_file', id=f'read{n}',
                             type='tool_call', args=dict(file_path='/skills/' + paths[n]))])
        with patch.object(TestModel, 'answer', read):
            ctx, events = await self.collect(self.request(skill_ids=('course-concepts',)))
        self.assertEqual(events[-1].type, 'done', events)
        self.assertEqual([(e.data['id'],e.data['source']) for e in events if e.type=='skill'],
                         [('course-concepts','manual'), ('formula-derivation','auto')])
        system = seen[0][0].content
        self.assertEqual(system.count(main['instructions']), 1)
        self.assertIn(snap.prompts['skill_routing'], system)
        self.assertIn(math['description'], system)
        self.assertNotIn(math['instructions'], system)
        self.assertIn('EXTRA_DESCRIPTION', system)
        self.assertNotIn('EXTRA_BODY', system)
        self.assertNotIn('problem-solving', system)
        results = [m for m in seen[-1] if m.type=='tool']
        self.assertIn(main['files']['references/learning.md'].splitlines()[0], results[0].content)
        self.assertIn(math['instructions'].strip().splitlines()[0], results[1].content)
        self.assertLess(len(results[2].content),len(results[1].content))
        self.assertIn(math['files']['references/notation.md'].splitlines()[0], results[3].content)
        self.assertEqual(results[4].status, 'error')
        history = self.library.history(self.course)
        self.assertEqual([[s['id'] for s in row['skills']] for row in history],
                         [['course-concepts'],['formula-derivation']])
        mode('formula-derivation', 'manual')
        mode('extra', 'off')
        following = self.learning.prepare(self.request())
        self.assertFalse(following.skill_plan.readable_ids)
        self.assertNotIn(snap.prompts['skill_routing'], following.prompt)
        following.session = self.sessions.load(ctx.thread_id)
        self.assertNotIn(math['instructions'].strip().splitlines()[0], str(self.runtime.history(following)))
        self.assertIn('formula-derivation', ctx.skill_plan.discoverable_ids)
        self.assertFalse(self.learning.prepare(self.request(skill_ids=('course-concepts',))).skill_plan.discoverable_ids)

    async def test_skill_routing_snapshot_scope_and_standalone_selection(self):
        from backend.service.skills import SkillManagementService
        from backend.dp.skill_runtime import SkillWorkspace
        for folder in ('config', 'prompts', 'plugins', 'skills'):
            shutil.copytree(ROOT/folder, self.root/folder)
        registry = self.learning.registry = LocalProfileRegistry(self.root)
        manager = SkillManagementService(registry)
        for name in ('formula-derivation', 'problem-solving'):
            manager.save(manager.list()['version'], name, operation='edit', mode='off')
        request = self.request(skill_ids=('course-concepts',))
        old = self.learning.prepare(request)
        marker = 'NEW_ROUTING_RULE'
        registry.save_prompt('skill_routing', marker, old.snapshot.version)
        self.assertNotIn(marker, SkillWorkspace(old).prompt)
        current = self.learning.prepare(request)
        workspace = SkillWorkspace(current)
        self.assertEqual(current.skill_plan.readable_ids, ('course-concepts',))
        self.assertFalse(workspace.automatic)
        self.assertEqual(workspace.prompt.count(marker), 1)
        self.assertIn(current.snapshot.skills['course-concepts']['instructions'], workspace.prompt)
        self.assertFalse(any('/formula-derivation/' in path for path in workspace.files))
        for action in ('translate', 'explain', 'summary'):
            ctx = self.learning.prepare(self.request(action=action, selected_text='Gradient' if action!='summary' else '',persist=False))
            self.assertNotIn(marker, ctx.prompt)
            self.assertFalse(ctx.skill_plan.readable_ids)

    async def test_plugin_prompts_are_per_run_and_not_replayed(self):
        from backend.service.plugins import PluginManagementService
        from backend.dp.plugin_packages import export_zip
        registry = LocalProfileRegistry(ROOT,extension_dir=self.root/'local-plugins')
        self.learning.registry = registry
        plugins = PluginManagementService(registry,export_zip)
        plugins.update(registry.snapshot().version,'create','math',
                       data={'id':'math','version':'1.0.0','prompts':{'ask':'ONLY_THIS_RUN_RULE'}})
        plugins.update(registry.snapshot().version,'toggle','math',enabled=True)
        calls = []
        original = TestModel.answer
        def inspect(model,messages):
            calls.append(str([m.content for m in messages]))
            return original(model,messages)
        with patch.object(TestModel,'answer',inspect):
            _,events = await self.collect(self.request())
            self.assertEqual(events[-1].type,'done')
            self.assertTrue(calls and all(m.count('ONLY_THIS_RUN_RULE')==1 for m in calls))
            calls.clear()
            _,events = await self.collect(self.request(action='translate',selected_text='Gradient descent'))
            self.assertEqual(events[-1].type,'done')
            plugins.update(registry.snapshot().version,'toggle','math',enabled=False)
            _,events = await self.collect(self.request())
            self.assertEqual(events[-1].type,'done')
            self.assertTrue(calls and all('ONLY_THIS_RUN_RULE' not in m for m in calls))

    async def test_config_reload_atomic_plugin_switch_and_secret_hidden(self):
        for name in ('config','prompts','skills','plugins'):
            shutil.copytree(ROOT/name,self.root/name)
        registry = LocalProfileRegistry(self.root)
        version = registry.snapshot().version
        (self.root/'config/agents.yaml').write_text('invalid: true',encoding='utf-8')
        with self.assertRaises(StudyError): registry.reload()
        self.assertEqual(registry.snapshot().version,version)
        self.assertNotIn('fake-not-a-real-key',json.dumps(registry.status()))
        shutil.copyfile(ROOT/'config/agents.yaml',self.root/'config/agents.yaml')
        file = self.root/'plugins/academic-helper/plugin.yaml'
        file.write_text(file.read_text(encoding='utf-8').replace('enabled: true','enabled: false'),encoding='utf-8')
        registry.reload()
        self.assertCountEqual(registry.snapshot().profiles['ask']['skills'],
                              ['course-concepts', 'problem-solving', 'formula-derivation'])
        self.assertFalse(registry.snapshot().mcp['terminology']['enabled'])

    async def test_demo_explicit_and_live_failure_never_demo(self):
        _,events = await self.collect(AgentRequest(self.course,question='x',document_id=self.doc,mode='demo'))
        self.assertTrue(any(e.type=='done' and e.data['mode']=='demo' for e in events))
        class Failing:
            async def stream(self,*args):
                raise RuntimeError('secret key and provider body should not leak')
                yield
        self.learning.runner = Failing()
        _,events = await self.collect(self.request())
        self.assertTrue(any(e.type=='error' for e in events))
        self.assertFalse(any(e.type=='done' for e in events))
        self.assertNotIn('secret key',str(events))

    async def test_forbidden_tool_is_rejected(self):
        _,events = await self.collect(AgentRequest(self.course,question='bad-tool',document_id=self.doc,mode='live'))
        self.assertTrue(any(e.type=='error' for e in events),events)

    async def test_translation_retains_one_turn_and_serial_runs(self):
        from langchain_core.messages import HumanMessage, messages_to_dict
        context = self.learning.prepare(self.request(action='translate',selected_text='Gradient',session_id='long',persist=False))
        history = []
        for number in range(12):
            history.extend([HumanMessage(content='旧问题'+str(number)+'x'*1400),AIMessage(content='旧回答'+'y'*1400)])
        self.seed_session(context, 'translate', messages_to_dict(history))
        queue,task = self.learning.start(context)
        events = [e async for e in self.learning.events(context,queue,task)]
        self.assertFalse([e.data for e in events if e.type=='error'],events)
        stored = self.sessions.load(context.thread_id)
        self.assertFalse(stored.summary)
        self.assertEqual(len(stored.messages),2)
        requests = [self.request(action='translate',selected_text='Gradient',session_id='serial',persist=False) for _ in range(2)]
        await asyncio.gather(*(self.collect(r) for r in requests))
        serial = self.learning.prepare(requests[0])
        self.assertEqual(len(self.sessions.load(serial.thread_id).messages),2)

    async def test_no_file_chat_and_deleted_history_sources(self):
        _,events = await self.collect(AgentRequest(self.course,question='gradient',mode='live'))
        self.assertTrue(any(e.type=='done' for e in events),events)
        self.library.delete_document(self.doc)
        messages = self.library.history(self.course)
        self.assertIsNone(messages[-1]['citations'][0]['document_id'])

    async def test_http_sse_routes_and_missing_key(self):
        import httpx
        from backend.app import create_app
        application = create_app(self.root, service=self.library, learning=self.learning, overview=self.overview,
                         profile_registry=self.registry, model_gateway=self.gateway)
        async with application.router.lifespan_context(application):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application),base_url='http://testserver') as client:
                status = await client.get('/api/agent/status')
                self.assertEqual(status.status_code,200)
                self.assertNotIn('fake-not-a-real-key',status.text)
                diagnostic = (await client.post('/api/agent/diagnose')).json()
                self.assertTrue(diagnostic['reply']['ok'])
                self.assertFalse(diagnostic['tools']['ok'])  # Test model calls a different tool.
                self.assertTrue(diagnostic['stream']['ok'])
                response = await client.post('/api/courses/'+self.course+'/agent/runs',json={'question':'gradient','document_id':self.doc,'mode':'live'})
                self.assertEqual(response.status_code,200)
                self.assertIn('text/event-stream',response.headers['content-type'])
                self.assertIn('event: done',response.text)
                self.assertIn('event: tool',response.text)
                bad = await client.post('/api/courses/'+self.course+'/agent/runs',json={'question':'x','document_id':self.otherdoc})
                self.assertEqual(bad.status_code,400)
                unknown = await client.post('/api/courses/'+self.other+'/agent/runs/unknown/transfer',json={})
                self.assertEqual(unknown.status_code,404)

    async def test_message_source_context_and_transfer_with_notes_paused(self):
        import httpx
        from backend.app import create_app
        from backend.domain.models import Message,new_id,now
        from types import SimpleNamespace
        message_id=new_id();text='🙂 The PDF integrates to one. '+('unrelated history '*300)
        self.library.repository.add_messages([Message(message_id,self.course,None,'课程问答','assistant',text,1,1,'','ask',now())])
        source=dict(kind='message',id=message_id,start=text.index('PDF'),end=text.index('PDF')+3)
        seen=[]
        class CapturingModel:
            async def astream(self,messages):
                seen.append(messages)
                yield AIMessageChunk(content='概率密度函数')
        self.runtime.gateway=SimpleNamespace(create=lambda cfg:CapturingModel())
        app=create_app(self.root, service=self.library, learning=self.learning, overview=self.overview,
                         profile_registry=self.registry, model_gateway=self.gateway)
        async with app.router.lifespan_context(app):
            overview=app.state.overview
            overview.save(self.course,'学习',['概率论'],'连续随机变量与密度','不要发送此补充说明','0')
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                cp='/api/courses/'+self.course
                payload=dict(action='translate',source=source,selected_text='PDF',persist=False,session_id='same',mode='live')
                response=await client.post(cp+'/agent/runs',json=payload)
                self.assertEqual(response.status_code,200,response.text);self.assertIn('event: done',response.text)
                final=json.loads(next(block.split('data: ')[1] for block in response.text.split('\n\n') if block.startswith('event: done')))
                self.assertEqual(final['citation']['kind'],'message');self.assertIsNone(final['citation']['document_id'])
                first = json.loads(seen[-1][-1].content)
                self.assertEqual(first['task'], {'action': 'translate', 'selected_text': 'PDF'})
                self.assertEqual(set(first['reference_data']), {'course_context','local_context'})
                self.assertEqual(set(first['reference_data']['course_context']), {'course_name','fields','main_content','stale'})
                self.assertLessEqual(len(first['reference_data']['local_context']), 800)
                self.assertEqual([m.type for m in seen[-1]], ['system', 'human'])
                self.assertNotIn('不要发送此补充说明',seen[-1][-1].content)
                self.assertNotIn(text,seen[-1][-1].content)
                overview.save(self.course,'学习',['概率论'],'更新后的概况','',overview.get(self.course)['version'])
                for preference in ('保留英文缩写', '改为英文'):
                    reply = await client.post(cp+'/agent/runs',json={**payload, 'question':preference})
                    self.assertIn('event: done',reply.text)
                human=[json.loads(m.content) for m in seen[-1] if m.type=='human']
                self.assertEqual(len(human),2)
                self.assertEqual(human[0], {'previous_translation_preferences': {'question': '保留英文缩写'}})
                self.assertEqual(human[-1]['reference_data']['course_context']['main_content'],'更新后的概况')
                self.assertEqual([m.type for m in seen[-1]], ['system','human','ai','human'])
                again = await client.post(cp+'/agent/runs',json=payload)
                self.assertIn('event: done',again.text)
                self.assertEqual([m.type for m in seen[-1]], ['system','human'])
                wrong=await client.post('/api/courses/'+self.other+'/agent/runs',json=payload)
                self.assertEqual(wrong.status_code,404)
                bad=await client.post(cp+'/agent/runs',json={**payload,'document_id':self.doc})
                self.assertEqual(bad.status_code,400)
                note = self.library.save_note(self.course, source=source, selected_text='PDF', body='以前的笔记',
                                              demo=False, run_id=final['run_id'])
                for method, endpoint, body in (
                    ('GET', cp+'/notes', {}),
                    ('POST', cp+'/notes', {'source':source, 'selected_text':'PDF', 'body':'不应写入'}),
                    ('DELETE', '/api/notes/'+note['id'], {}),
                ):
                    paused = await client.request(method, endpoint, json=body)
                    self.assertEqual(paused.status_code,503,paused.text)
                    self.assertIn('暂时停用',paused.json()['detail'])
                note_source = {'kind':'note','id':note['id'],'start':0,'end':2,'text_field':'body'}
                paused = await client.post(cp+'/agent/runs',json={**payload,'source':note_source,'selected_text':'以前'})
                self.assertEqual(paused.status_code,503,paused.text)
                self.assertEqual(self.library.notes(self.course)[0]['body'],'以前的笔记')
                self.assertEqual(len(self.library.notes(self.course)),1)
                status = (await client.get('/api/agent/status')).json()
                self.assertNotIn('search_notes',status['profiles']['ask']['tools'])
                transfer=await client.post(cp+'/agent/runs/'+final['run_id']+'/transfer')
                self.assertEqual(transfer.status_code,200,transfer.text)
                history=(await client.get(cp+'/messages')).json()
                self.assertEqual(history[-1]['source']['id'],message_id)
                self.assertIsNone(history[-1]['document_id'])

    async def test_overview_http_generation_status_conflict_and_pending(self):
        import httpx
        from backend.app import create_app
        app=create_app(self.root, service=self.library, learning=self.learning, overview=self.overview,
                         profile_registry=self.registry, model_gateway=self.gateway)
        class Generator:
            async def generate(self,snapshot,cid,name,supplement,pages,manifest,progress):
                progress('读取全部资料',1)
                return dict(course_name=name,fields=['计算机科学'],main_content='学习优化算法。')
        async with app.router.lifespan_context(app):
            app.state.overview.generator=Generator()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                path='/api/courses/'+self.course+'/overview'
                value=(await client.get(path)).json();self.assertEqual(value['version'],'0')
                pending=(await client.post(path+'/runs',json={'mode':'demo','initial':True})).json()
                self.assertEqual(pending['status'],'pending')
                payload=dict(course_name='学习',fields=['算法'],main_content='原概况',supplement='说明',expected_version='0')
                saved=await client.put(path,json=payload);self.assertEqual(saved.status_code,200,saved.text)
                self.assertEqual((await client.put(path,json=payload)).status_code,409)
                run=(await client.post(path+'/runs',json={'mode':'live'})).json()
                task=app.state.overview.active.get(self.course)
                if task:await task[0]
                status=(await client.get(path+'/runs/'+run['run_id'])).json()
                self.assertEqual(status['status'],'complete',status)
                self.assertEqual((await client.get(path)).json()['main_content'],'学习优化算法。')
                self.assertEqual((await client.get('/api/courses/'+self.other+'/overview/runs/'+run['run_id'])).status_code,404)
                self.assertEqual((await client.post(path+'/runs/'+run['run_id']+'/cancel')).status_code,200)

    async def test_deep_history_compaction_persists_internal_artifacts(self):
        from langchain_core.messages import HumanMessage, messages_to_dict
        context = self.learning.prepare(self.request())
        history = []
        for number in range(12):
            history.extend([HumanMessage(content='prior question '+str(number)+'x'*600),AIMessage(content='prior answer '+'y'*600)])
        self.seed_session(context, 'ask', messages_to_dict(history))
        queue,task = self.learning.start(context)
        events = [e async for e in self.learning.events(context,queue,task)]
        self.assertFalse([e.data for e in events if e.type=='error'],events)
        stored = self.sessions.load(context.thread_id)
        self.assertLess(len(stored.messages),len(history))
        self.assertTrue(events[-1].data["run_summary"]["compressed"])
        self.assertTrue(any(p.startswith('/conversation_history/') for p in stored.artifacts))
        streamed = ''.join(e.data['text'] for e in events if e.type == 'delta')
        self.assertNotIn('用户正在学习梯度下降，偏好中文解释。', streamed)
        _,resumed = await self.collect(self.request())
        self.assertFalse([e.data for e in resumed if e.type=='error'],resumed)

    async def test_current_page_summary_is_stateless_and_reports_actual_coverage(self):
        from dataclasses import replace
        from langchain_core.messages import HumanMessage, messages_to_dict
        page = "The PDF integrates to one. " + "x" * 3900 + " OUTSIDE_PAGE_LIMIT"
        with connection(self.library.repository.path) as db:
            db.execute('UPDATE pages SET text=? WHERE document_id=?', (page, self.doc))
        main = self.learning.prepare(self.request())
        self.seed_session(main, 'ask', messages_to_dict([HumanMessage(content='private course history'),
                                                         AIMessage(content='private earlier answer')]))
        saved = self.sessions.load(main.thread_id)
        self.learning.course_context = lambda cid: self.fail('summary must not read course overview')
        payloads = []
        class Capture:
            async def astream(self, messages):
                payloads.append(messages)
                yield AIMessageChunk(content='概率密度函数的积分为一。')
        with patch.object(self.gateway, 'create', return_value=Capture()):
            with patch.object(self.sessions, 'load', side_effect=AssertionError('summary must not read any session')):
                context, events = await self.collect(replace(self.request(action='summary'), selected_text='not a task'))
        final = next(e.data for e in events if e.type == 'done')
        self.assertEqual(final['content'], '根据本页已读取片段总结：\n\n概率密度函数的积分为一。')
        self.assertEqual(''.join(e.data['text'] for e in events if e.type == 'delta'), final['content'])
        self.assertEqual([m.type for m in payloads[0]], ['system', 'human'])
        self.assertEqual(json.loads(payloads[0][-1].content), {
            'task': {'action': 'summary'}, 'reference_data': {'page': {
                'number': 1, 'text': page[:3000], 'coverage': 'partial',
                'included_chars': 3000, 'total_chars': len(page)}}})
        self.assertEqual(self.sessions.load(main.thread_id), saved)
        self.assertEqual(self.sessions.load(context.thread_id), SessionState())
        self.assertEqual(self.library.history(self.course)[-1]['content'], final['content'])

    async def test_explanation_payloads_use_separate_bounded_history_and_tools(self):
        from langchain_core.messages import HumanMessage, messages_to_dict
        body = "a" * 2100 + " a = b + c " + "z" * 2300
        with connection(self.library.repository.path) as db:
            db.execute('UPDATE pages SET text=? WHERE document_id=?', (body, self.doc))
        observed = []
        original_answer = TestModel.answer
        def capture(model, messages):
            observed.append((list(model.bound), messages))
            return original_answer(model, messages)

        for action, local_chars, turns in [('explain', 1200, 1), ('explain_detail', 2000, 2)]:
            request = self.request(action=action, selected_text='a = b + c', session_id='explain-policy', persist=False)
            context = self.learning.prepare(request)
            history = [message for i in range(4) for message in
                       (HumanMessage(content=f'OLD_QUERY_{i}'), AIMessage(content=f'OLD_REPLY_{i}'))]
            self.seed_session(context, action, messages_to_dict(history))
            observed.clear()
            with patch.object(TestModel, 'answer', capture):
                _, events = await self.collect(request)
            self.assertTrue(any(e.type == 'done' for e in events), events)
            actual_tools, messages = observed[0]
            self.assertEqual(set(actual_tools) - {'read_file', 'ls', 'glob', 'grep'}, {'search_documents', 'read_pages'})
            system = str(messages[0].content)
            if action == 'explain':
                self.assertEqual(set(actual_tools), {'search_documents', 'read_pages'})
                self.assertNotIn('/skills/course-concepts/', system)
                self.assertNotIn(context.snapshot.prompts['skill_routing'], system)
            else:
                self.assertIn('read_file', actual_tools)
                self.assertIn('course-concepts', system)
                self.assertIn('formula-derivation', system)
                self.assertNotIn('problem-solving', system)
                self.assertIn(context.snapshot.prompts['skill_routing'], system)
            first_humans = [m.content for m in messages if m.type == 'human']
            self.assertEqual(first_humans[:-1], [f'OLD_QUERY_{i}' for i in range(4-turns, 4)])
            data = json.loads(first_humans[-1])['reference_data']
            self.assertEqual(len(data['local_context']), local_chars)
            self.assertNotIn('materials', data)
            self.assertEqual(len(self.sessions.load(context.thread_id).messages), 2 * turns)

    async def test_blank_summary_and_timeout(self):
        with connection(self.library.repository.path) as db:
            db.execute('UPDATE pages SET text=? WHERE document_id=?',('',self.doc))
        with self.assertRaisesRegex(StudyError,'OCR'):
            self.learning.prepare(self.request(action='summary'))
        context = self.learning.prepare(self.request(action='translate',selected_text='Gradient'))
        context.profile['timeout'] = .02
        self.gateway.slow = True
        queue,task = self.learning.start(context)
        events = [e async for e in self.learning.events(context,queue,task)]
        self.assertTrue(any(e.type=='error' and '超时' in e.data['detail'] for e in events))
        self.assertEqual(self.library.history(self.course),[])

    async def test_cancel_before_task_starts_and_subsequent_request(self):
        context = self.learning.prepare(self.request(action='translate',selected_text='Gradient'))
        queue,task = self.learning.start(context)
        self.learning.cancel(self.course,context.run_id)
        async with asyncio.timeout(3):
            events = [e async for e in self.learning.events(context,queue,task)]
        self.assertTrue(any(e.type=='cancelled' for e in events))
        _,resumed = await self.collect(self.request(action='translate',selected_text='Gradient'))
        self.assertTrue(any(e.type=='done' for e in resumed))

if __name__=='__main__': unittest.main()
