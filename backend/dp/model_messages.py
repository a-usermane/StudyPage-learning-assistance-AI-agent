"""LangChain message helpers shared by model adapters."""
import json

from langchain_core.messages import messages_to_dict


def text_of(message):
    if isinstance(message.content, str):
        return message.content
    return ''.join(block.get("text", "") for block in message.content if isinstance(block,dict) and block.get("type") == "text")

def conservative_tokens(messages):
    # Byte count is intentionally conservative; no online tokenizer download.
    return sum(len(json.dumps(messages_to_dict([m]),ensure_ascii=False).encode('utf-8')) for m in messages)
