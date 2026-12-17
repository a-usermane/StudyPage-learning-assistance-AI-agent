"""One event-loop scheduler per app. Never hold a permit between model calls."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from time import monotonic

from backend.domain.models import StudyError
from backend.domain.agent import RunEvent


class RunLease:
    def __init__(self, folders, course_id):
        self.folders, self.course_id = folders, course_id
        self.release = folders.lease(course_id) if folders else lambda: None
        self.validate = None

    async def resume(self):
        if self.folders:
            self.release = self.folders.lease(self.course_id)
            if self.validate:
                await self.validate()


class RunManager:
    def __init__(self):
        self.limit = 3
        self.limits = {}
        self.counts = Counter()
        self.waiting = {}
        self.broadcasts = {}
        self.reserved = set()

    def configure(self, total, limits):
        self.limit, self.limits = total, limits
        self._wake()

    def _wake(self):
        while sum(self.counts.values()) < self.limit:
            eligible = ((rank, f, key) for f,(rank,key) in self.waiting.items()
                        if not f.done() and self.counts[key] < self.limits.get(key,3))
            choice = min(eligible, key=lambda item:item[0], default=None)
            if not choice:
                break
            _, future, key = choice
            self.counts[key] += 1
            self.waiting.pop(future)
            future.set_result(None)

    @asynccontextmanager
    async def slot(self, key, background=False, notify=None, lease=None):
        f = asyncio.get_running_loop().create_future()
        # A background job waiting 15s takes precedence over a new interactive call.
        self.waiting[f] = (monotonic() + (15 if background else 0), key)
        self._wake()
        try:
            queued = not f.done()
            if queued:
                if notify:
                    notify('stage', name='queued')
                if lease:
                    lease.release()
            await f
            if queued and lease:
                await lease.resume()
            if notify:
                notify('stage', name='generating')
            yield
        finally:
            if self.waiting.pop(f,None) is None:
                self.counts[key] -= 1
            self._wake()

    def reserve(self, course_id, request):
        if request.persist:
            key = ('chat',course_id)
        elif request.session_id:
            key = ('selection',course_id,request.session_id,request.action)
        else:
            return lambda: None
        if key in self.reserved:
            raise StudyError("此会话已有任务，请等待完成或先停止。",409)
        self.reserved.add(key)
        return lambda: self.reserved.discard(key)

    def publish(self, context, events):
        stream = Broadcast(context)
        self.broadcasts[context.run_id] = stream

        async def collect():
            try:
                async for event in events:
                    stream.push(event)
            finally:
                stream.finish()
                asyncio.get_running_loop().call_later(90,self.broadcasts.pop,context.run_id,None)
        stream.task = asyncio.create_task(collect())
        return stream

    def active(self):
        return [s.info() for s in self.broadcasts.values() if not s.closed]

    def find(self, run_id, course_id):
        stream = self.broadcasts.get(run_id)
        if not stream or stream.course_id != course_id:
            raise StudyError("任务已结束或不属于本课程。",404)
        return stream


class Broadcast:
    """Keep a bounded replay window, plus the current partial answer for late readers."""
    def __init__(self, context):
        self.course_id = context.request.course_id
        self.run_id = context.run_id
        self.request = asdict(context.request)
        self.skills = list(context.loaded_skills)
        self.closed = False
        self.changed = asyncio.Event()
        self.events = []
        self.seq = 0
        self.text = ''
        self.stage = 'queued'
        self.first = {}
        self.terminal = None

    def info(self):
        return dict(course_id=self.course_id,run_id=self.run_id,request=self.request,
                    stage=self.stage,skills=self.skills,seq=self.seq)

    def push(self, event):
        self.seq += 1
        event = RunEvent(event.type,dict(event.data,seq=self.seq))
        self.events.append(event)
        if len(self.events)>512:
            del self.events[:256]
        if event.type=='start':
            self.first = event.data
        elif event.type=='delta':
            self.text += event.data['text']
        elif event.type=='stage':
            self.stage = event.data['name']
        elif event.type=='skill' and event.data not in self.skills:
            self.skills.append(event.data)
        elif event.type in ('error','cancelled','done'):
            self.terminal = event
        self.changed.set()
        self.changed = asyncio.Event()

    def finish(self):
        self.closed = True
        self.changed.set()

    async def subscribe(self, after=0):
        while True:
            wake = self.changed
            if self.events and after < self.events[0].data['seq']-1:
                after = self.seq
                yield RunEvent('start',self.first)
                yield RunEvent('snapshot',dict(text=self.text,skills=self.skills,stage=self.stage,seq=after))
                if self.terminal:
                    yield self.terminal
            else:
                for event in list(self.events):
                    if event.data['seq']>after:
                        after = event.data['seq']
                        yield event
            if self.closed and after >= self.seq:
                return
            await wake.wait()
