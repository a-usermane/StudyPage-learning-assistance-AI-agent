"""Meter the SDK boundary shared by agent, streaming and structured requests."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import logging
from time import monotonic
from backend.domain.models import new_id
from .model_messages import estimate, text_of

purpose = ContextVar("model_purpose", default=None)
nested = ContextVar("model_nested", default=False)


class Call:
    def __init__(self):
        self.usage, self.meta, self.output = {}, {}, 0

    def receive(self, message):
        self.output += estimate(text_of(message) or str(getattr(message,'tool_calls',None) or ''))
        meta = getattr(message,'response_metadata',None)
        if isinstance(meta,dict):
            self.meta.update(meta)
        usage = getattr(message,'usage_metadata',None)
        if isinstance(usage,dict):
            # Providers may send input at start and cumulative output at end.
            for key, val in usage.items():
                if isinstance(val,dict):
                    self.usage.setdefault(key,{}).update(val)
                elif type(val) is int:
                    self.usage[key] = max(val,self.usage.get(key,0))


def measured(base, config, manager, ledger, normalize):
    if not manager:
        return base
    run_id = config.get('_run_id') or new_id()
    course = config.get('_course_id')
    action = config.get('_action','diagnose')
    notify = config.get('_notify')

    @asynccontextmanager
    async def capture(messages, kwargs, retry):
        job = purpose.get() or action
        async with manager.slot(config.get('connection_id','legacy'),action in ('course_overview','study_plan'),notify,config.get('_lease')):
            call_id, started = new_id(), monotonic()
            call = Call()
            info = dict(status='running',source='unknown',provider=config['adapter'],
                        connection=config.get('connection_name'),effort=config.get('effort','default'),
                        retry=retry,cost=None)
            def save():
                try:
                    ledger.record(call_id,run_id,course,job,config,info)
                except Exception:
                    logging.error("Could not save usage for %s",call_id)
            save()
            token = nested.set(True)
            try:
                yield call
                info['status'] = 'complete'
            except (asyncio.CancelledError,GeneratorExit):
                info['status'] = 'cancelled'
                raise
            except BaseException:
                info['status'] = 'failed'
                raise
            finally:
                nested.reset(token)
                info['duration_ms'] = round((monotonic()-started)*1000)
                try:
                    size = estimate(str([m.content for m in messages])+str(kwargs.get('tools','')))+16*len(messages)
                    info.update(normalize(config,call.usage,call.meta,size,call.output,info['status']=='complete'))
                except Exception:
                    logging.warning("Malformed usage metadata for %s",call_id)
                save()

    def fallback(model, exc, sent, attempt, kwargs):
        if sent or attempt or getattr(exc,'status_code',None) not in (400,422):
            return None
        body = str(getattr(exc,'body','')).lower()
        if not any(x in body for x in ('unsupported','not supported','unknown parameter','unrecognized','不支持')):
            return None
        options = {}
        if 'stream_options' in body or 'include_usage' in body:
            options['stream_usage'] = False
            kwargs.pop('stream_options',None)
        elif 'stream' in body and 'stream_options' not in body:
            options['disable_streaming'] = True
        elif any(x in body for x in ('reasoning_effort','thinking','reasoning.effort')):
            options = {k:None for k in ('reasoning_effort','reasoning','thinking','thinking_budget','extra_body')
                       if hasattr(model,k)}
        if not options:
            return None
        if notify:
            notify('stage',name='compatibility')
        return model.model_copy(update=options)

    class Metered(base):
        async def _agenerate(self, messages, *args, **kwargs):
            if nested.get():
                return await super()._agenerate(messages,*args,**kwargs)
            target = self
            for attempt in range(2):
                try:
                    async with capture(messages,kwargs,attempt) as call:
                        result = await super(Metered,target)._agenerate(messages,*args,**kwargs)
                        for g in result.generations:
                            call.receive(g.message)
                        if isinstance(result.llm_output,dict):
                            call.meta.update(result.llm_output)
                        return result
                except Exception as exc:
                    target = fallback(self,exc,False,attempt,kwargs)
                    if target is None:
                        raise

        async def _astream(self, messages, *args, **kwargs):
            if nested.get():
                async for chunk in super()._astream(messages,*args,**kwargs):
                    yield chunk
                return
            from langchain_core.messages import AIMessageChunk
            from langchain_core.outputs import ChatGenerationChunk
            target, sent = self, False
            for attempt in range(2):
                try:
                    async with capture(messages,kwargs,attempt) as call:
                        if target.disable_streaming is True:
                            kwargs.pop('stream',None)
                            result = await super(Metered,target)._agenerate(messages,*args,**kwargs)
                            message = result.generations[0].message
                            call.receive(message)
                            sent = True
                            yield ChatGenerationChunk(message=AIMessageChunk(**message.model_dump(exclude={'type'})))
                            return
                        async for chunk in super(Metered,target)._astream(messages,*args,**kwargs):
                            sent = True
                            call.receive(chunk.message)
                            yield chunk
                    return
                except Exception as exc:
                    target = fallback(self,exc,sent,attempt,kwargs)
                    if target is None:
                        raise
    return Metered
