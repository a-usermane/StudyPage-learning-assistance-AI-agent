"""Load the local Agent SDK off the request loop, once per application."""
import asyncio
import logging
from threading import Lock

from backend.domain.models import StudyError


class DeferredLearningRuntime:
    def __init__(self, gateway, mcp, checkpoint_path):
        self.gateway, self.mcp, self.checkpoint_path = gateway, mcp, checkpoint_path
        self._lock = Lock()
        self._runtime = None

    def _load(self):
        # A cancelled first request must not cancel initialization for other users.
        with self._lock:
            if self._runtime is None:
                from .agent_runtime import LearningRuntime
                self._runtime = LearningRuntime(self.gateway, self.mcp, self.checkpoint_path)
            return self._runtime

    def warmup(self):
        try:
            self._load()
        except Exception:
            logging.exception("Agent warmup failed; will retry on first use")

    async def stream(self, request, context):
        runtime = self._runtime
        if runtime is None:
            context.record.event("stage", name="initializing")
            try:
                runtime = await asyncio.to_thread(self._load)
            except Exception:
                logging.exception("Agent initialization failed")
                raise StudyError("AI 组件加载失败，请运行 setup.cmd 后重启。", 503) from None
        async for event in runtime.stream(request, context):
            yield event
