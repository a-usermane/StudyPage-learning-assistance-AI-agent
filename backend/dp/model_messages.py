"""LangChain message helpers shared by model adapters."""
import json

from langchain_core.messages import messages_to_dict
from langchain_core.utils.function_calling import convert_to_openai_tool


def text_of(message):
    if isinstance(message.content, str):
        return message.content
    return ''.join(block.get("text", "") for block in message.content if isinstance(block,dict) and block.get("type") == "text")


def estimate(text):
    ascii_chars = sum(char.isascii() for char in text)
    return (ascii_chars + 2) // 3 + 2 * (len(text) - ascii_chars)


def model_cost(messages, tools=()):
    payload = {"messages": messages_to_dict(messages), "tools": [convert_to_openai_tool(t) for t in tools]}
    return estimate(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))) + 16 * len(messages)


def conservative_tokens(messages):
    return model_cost(messages)
