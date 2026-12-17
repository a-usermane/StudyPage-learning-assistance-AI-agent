"""LangChain message helpers shared by model adapters."""
import json


def text_of(message):
    if isinstance(message.content, str):
        return message.content
    return ''.join(block.get("text", "") for block in message.content if isinstance(block,dict) and block.get("type") == "text" and not block.get("thought"))


def estimate(text):
    ascii_chars = sum(char.isascii() for char in text)
    return (ascii_chars + 2) // 3 + 2 * (len(text) - ascii_chars)


def model_cost(messages, tools=()):
    from langchain_core.messages import messages_to_dict
    from langchain_core.utils.function_calling import convert_to_openai_tool

    payload = {"messages": messages_to_dict(messages), "tools": [convert_to_openai_tool(t) for t in tools]}
    return estimate(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))) + 16 * len(messages)


def conservative_tokens(messages):
    return model_cost(messages)


def preview_budget(context):
    """Local estimate only. Do not initialize MCP, create runs, or call a model."""
    from langchain_core.messages import SystemMessage
    from .learning_messages import input_message, prior_messages
    from .skill_runtime import SkillWorkspace
    from .tool_registry import ToolRegistry

    config = context.snapshot.models[context.profile['model']]
    workspace = SkillWorkspace(context)
    history = prior_messages(context.session,None)
    tools = ToolRegistry().create(context)
    used = model_cost([SystemMessage(content=workspace.prompt),*history,
                       input_message(context.model_input,context.run_id)],tools)
    external = sum(len(server.get('tools',[])) for name,server in context.snapshot.mcp.items()
                   if server.get('enabled') and name in context.profile['tools'])
    used += 120 * (4 + external)
    return dict(used=used,limit=config['context_budget']-config['output_tokens'],
                budget=config['context_budget'],window=config['context_window'],
                output=config['output_tokens'],compressed=bool(context.session.summary or any(
                    m.additional_kwargs.get('lc_source')=='summarization' for m in history)),estimated=True)
