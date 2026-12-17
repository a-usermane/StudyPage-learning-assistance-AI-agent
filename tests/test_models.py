"""No paid requests. Exercise actual SDK serializers against local responses."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
import httpx2

from backend.config import ROOT
from backend.dp.database import initialize
from backend.dp.model_storage import ModelStore
from backend.dp.model_gateway import RegisteredModelGateway

from backend.service.run_manager import RunManager
from backend.service.usage import aggregate, measure


class Models(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT/'.cache')
        self.addCleanup(self.tmp.cleanup)
        self.store = ModelStore(initialize(Path(self.tmp.name)))
        self.manager = RunManager()
        self.gateway = RegisteredModelGateway()
        self.gateway.attach(self.manager,self.store,measure)

    def create(self, provider, name, effort='default', **more):
        return self.gateway.create(dict(adapter=provider,model=name,effort=effort,api_key='fake-test-key',
            context_window=16384,output_tokens=2048,base_url='http://127.0.0.1:1/'+provider,
            prices={'input':1,'output':2},**more))

    async def test_course_routes_budget_and_metered_agent(self):
        import io
        import shutil
        from backend.app import create_app
        from backend.domain.agent import AgentRequest
        root = Path(self.tmp.name)
        for folder in ('config','plugins','skills','prompts'):
            shutil.copytree(ROOT/folder,root/folder)
        app = create_app(root,config_root=root)
        sent = []
        async def reply(client,request,**kwargs):
            self.assertEqual(request.url.host,'127.0.0.1')
            body=json.loads(request.content)
            sent.append(body)
            chunk=dict(id='chat',object='chat.completion.chunk',model='local',created=1,
                       choices=[dict(index=0,finish_reason='stop',delta=dict(role='assistant',content='OK'))],
                       usage=dict(prompt_tokens=31,completion_tokens=4,total_tokens=35))
            return httpx2.Response(200,content='data: '+json.dumps(chunk)+'\n\ndata: [DONE]\n\n',
                                   headers={'content-type':'text/event-stream'},request=request)
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver/api/') as client:
            lib=app.state.library
            course=lib.create_course('course')['id']
            lib.import_document(course,'readme.txt','other',io.BytesIO(b'Gradient descent.'))
            result=await client.post('agent/connections',json=dict(name='Test',provider='ark',base_url='http://127.0.0.1:1',
                        api_key='fake-local',models=[dict(model='doubao-seed-2-0-mini'),dict(model='translator',tools=False)]))
            self.assertEqual(result.status_code,200,result.text)
            catalog=await client.get('agent/connections')
            self.assertNotIn('fake-local',catalog.text)
            conn=catalog.json()['connections'][-1]
            main,small=[m['id'] for m in conn['models']]
            url='courses/'+course+'/'
            self.assertEqual((await client.put(url+'model',json=dict(model_id=small))).status_code,409)
            self.assertEqual((await client.put(url+'model',json=dict(model_id=main,effort='medium'))).status_code,200)
            await client.put('agent/model-routes',json={'translate':small})
            manager=app.state.models
            for action,expected in [('translate',small),('ask',main),('explain',main),('explain_detail',main)]:
                snap=manager.route(manager.registry.snapshot(),AgentRequest(course,action=action,persist=False))
                self.assertEqual(snap.profiles[action]['model'],expected)
            budget=await client.post(url+'context',json=dict(question='Hello'))
            self.assertEqual(budget.status_code,200,budget.text)
            self.assertGreater(budget.json()['used'],100)
            with patch.object(httpx2.AsyncClient,'send',reply):
                answer=await client.post(url+'agent/runs',json=dict(question='Hello',mode='live'))
            self.assertIn('event: done',answer.text)
            self.assertEqual(len(sent),1)
            self.assertEqual(sent[0]['reasoning_effort'],'medium')
            result=await client.get('usage/summary',params=dict(course_id=course))
            self.assertEqual(result.json()['tokens'],35)
            self.assertEqual(result.json()['calls'],1)

    async def test_native_protocols(self):
        bodies = []
        async def reply(client,request,**kw):
            body = json.loads(request.content)
            bodies.append(body)
            if 'anthropic' in request.url.path:
                data = dict(type='message',id='msg',role='assistant',model='claude-sonnet-4-6',
                            content=[{'type':'text','text':'OK'}],stop_reason='end_turn',
                            usage=dict(input_tokens=10,output_tokens=2))
            elif 'gemini' in request.url.path:
                data = dict(candidates=[dict(content=dict(parts=[dict(text='OK')],role='model'),finishReason='STOP')],
                            usageMetadata=dict(promptTokenCount=10,candidatesTokenCount=2,totalTokenCount=12))
            else:
                data = dict(id='chat',object='chat.completion',model=body['model'],created=1,
                            choices=[dict(index=0,finish_reason='stop',message=dict(role='assistant',content='OK'))],
                            usage=dict(prompt_tokens=10,completion_tokens=2,total_tokens=12))
            transport = httpx2 if isinstance(request,httpx2.Request) else httpx
            return transport.Response(200,json=data,request=request)
        with patch.object(httpx.AsyncClient,'send',reply), patch.object(httpx2.AsyncClient,'send',reply):
            for provider,name,effort in [('ark','doubao-seed-2-0-mini','medium'),('deepseek','deepseek-v4-flash','high'),
                ('openai','gpt-5.2','low'),('openai_compatible','custom','default'),
                ('anthropic','claude-sonnet-4-6','medium'),('gemini','gemini-3-flash-preview','low')]:
                with self.subTest(provider=provider):
                    msg = await self.create(provider,name,effort).ainvoke('Hello')
                    self.assertIn('OK',str(msg.content))
        self.assertEqual(bodies[0]['reasoning_effort'],'medium')
        self.assertEqual(bodies[1]['thinking']['type'],'enabled')
        self.assertEqual(bodies[2]['reasoning_effort'],'low')
        self.assertNotIn('reasoning_effort',bodies[3])
        self.assertEqual(bodies[4]['output_config']['effort'],'medium')
        thinking=bodies[5]['generationConfig']['thinkingConfig']
        self.assertEqual(str(thinking.get('thinkingLevel',thinking.get('thinking_level'))).lower(),'low',thinking)
        data = aggregate(self.store.query({}))['summary']
        self.assertEqual((data['calls'],data['tokens']),(6,72))
        self.assertAlmostEqual(data['costs']['CNY'],84/1000000)

    async def test_stream_compatibility_and_usage(self):
        sent = []
        async def reply(client,request,**kw):
            body = json.loads(request.content)
            sent.append(body)
            if 'stream_options' in body:
                return httpx2.Response(400,json={'error':{'message':'unsupported stream_options'}},request=request)
            result = dict(id='chat',object='chat.completion.chunk',model='demo',created=1,
                          choices=[dict(index=0,finish_reason='stop',delta=dict(role='assistant',content='OK'))])
            usage = dict(prompt_tokens=10,completion_tokens=2,total_tokens=12)
            lines = [result,dict(result,choices=[],usage=usage),dict(result,choices=[],usage=usage)]
            return httpx2.Response(200,content=''.join('data: '+json.dumps(r)+'\n\n' for r in lines)+'data: [DONE]\n\n',
                                  headers={'content-type':'text/event-stream'},request=request)
        with patch.object(httpx2.AsyncClient,'send',reply):
            model = self.create('ark','demo')
            result = ''.join([m.content async for m in model.astream('test')])
        self.assertEqual(result,'OK')
        self.assertEqual(len(sent),2)
        rows=list(self.store.query({}))
        self.assertEqual(len(rows),2)
        self.assertEqual(aggregate(rows)['summary']['tokens'],12)
        self.assertFalse(sum(self.manager.counts.values()))

    def test_v8_backup_and_history_deduplication(self):
        from backend.dp.sqlite_connection import connection
        root=Path(self.tmp.name)
        with connection(self.store.path) as db:
            db.execute("INSERT INTO courses VALUES ('one','Historical','ready','2026-01-01')")
            db.execute("INSERT INTO runs VALUES ('old','one','chat','complete','a','2026-01-01','2026-01-01')")
            db.execute("""INSERT INTO agent_results(run_id,course_id,mode,content,question,action,citations,version,run_summary)
                       VALUES ('old','one','live','A','Q','ask','[]','a',?)""",
                       (json.dumps(dict(model='test',input_tokens=17,output_tokens=4,model_calls=2)),))
            db.execute('PRAGMA user_version=8')
        initialize(root)
        initialize(root)
        backup=root/'backups/models-v9/library.db'
        self.assertTrue(backup.exists())
        with connection(backup) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],8)
        report=aggregate(self.store.query({}))['summary']
        self.assertEqual((report['tokens'],report['calls'],report['unpriced']),(21,2,2))

    async def test_cancel_and_priority(self):
        manager = self.manager
        manager.configure(2,{'a':1})
        order=[]
        async def run(key,background):
            async with manager.slot(key,background):
                order.append((key,background))
        async with manager.slot('a'):
            queued=[asyncio.create_task(run(*args)) for args in [('a',True),('a',False),('b',False),('a',False)]]
            await asyncio.sleep(0)
            self.assertEqual(order,[('b',False)])
            queued[-1].cancel()
            await asyncio.gather(queued[-1],return_exceptions=True)
        await asyncio.gather(*queued[:-1])
        self.assertEqual(order,[('b',False),('a',False),('a',True)])
        self.assertFalse(manager.waiting or sum(manager.counts.values()))

    def test_subsets_missing_cost_and_currency(self):
        cfg={'prices':{'input':2,'output':4,'cache_read':1}}
        usage={'input_tokens':100,'output_tokens':50,'input_token_details':{'cache_read':40},
               'output_token_details':{'reasoning':20}}
        self.assertEqual(measure(cfg,usage,{},0,0,True)['cost'],360/1000000)
        self.assertIsNone(measure({},usage,{},0,0,True)['cost'])
        self.assertEqual(measure(cfg,usage,{'cost':1.25,'currency':'USD'},0,0,True)['currency'],'USD')
        self.assertIsNone(measure(cfg,{}, {},10,3,False)['cost'])
