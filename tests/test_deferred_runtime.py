"""First use may overlap desktop warmup or be cancelled before the SDK loads."""
import asyncio
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from backend.dp.deferred_runtime import DeferredLearningRuntime


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_during_warmup_then_retry(self):
        entered, release = Event(), Event()
        sent = []

        async def stream(request, context):
            sent.append(request)
            yield "ok"

        def load(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Warmup blocked")
            return SimpleNamespace(stream=stream)

        runner = DeferredLearningRuntime(None, None, None)
        context = SimpleNamespace(record=Mock())
        with patch("backend.dp.agent_runtime.LearningRuntime", side_effect=load) as factory:
            warmup = asyncio.create_task(asyncio.to_thread(runner.warmup))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                first = asyncio.create_task(anext(runner.stream("cancel", context)))
                await asyncio.sleep(0)
                context.record.event.assert_called_once_with("stage", name="initializing")
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
            finally:
                release.set()
                await warmup
            self.assertEqual([s async for s in runner.stream("retry", context)], ["ok"])
            factory.assert_called_once()
            self.assertEqual(sent, ["retry"])
