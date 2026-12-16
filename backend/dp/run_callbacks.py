"""Collect only model call counts and reported usage, never message content."""
from langchain_core.callbacks import AsyncCallbackHandler


class ModelActivity(AsyncCallbackHandler):
    def __init__(self, record):
        self.record = record

    async def on_chat_model_start(self, serialized, messages, **kwargs):
        self.record.calls += 1
        self.record.event("stage", name="generating")

    async def on_llm_end(self, response, **kwargs):
        for batch in response.generations:
            for generation in batch:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
                if usage and all(isinstance(usage.get(k), int) for k in ("input_tokens", "output_tokens")):
                    self.record.usage.append({k: usage[k] for k in ("input_tokens", "output_tokens")})
                    return
