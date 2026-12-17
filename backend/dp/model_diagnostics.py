"""Provider-specific connectivity probes; only called by the diagnostics route."""
import asyncio

from backend.domain.agent import ModelGateway
from backend.dp.model_messages import text_of


class LangChainDiagnostics:
    def __init__(self, gateway: ModelGateway):
        self.gateway = gateway

    async def check(self, config):
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import tool

        from .model_gateway import create_model
        model = await create_model(self.gateway,config)
        @tool
        def diagnostic_ping(value: str) -> str:
            """Echo a test value. Call this tool once for connectivity testing."""
            return value
        result = {}
        for name in ("reply", "tools", "stream"):
            try:
                async with asyncio.timeout(30):
                    if name == "reply":
                        response = await model.ainvoke([HumanMessage(content="Reply with OK.")])
                        result[name] = {"ok": bool(text_of(response))}
                    elif name == "tools":
                        response = await model.bind_tools(
                            [diagnostic_ping], tool_choice="diagnostic_ping",
                        ).ainvoke([HumanMessage(content="Call diagnostic_ping with value OK.")])
                        result[name] = {"ok": any(call.get("name") == "diagnostic_ping" for call in response.tool_calls)}
                    else:
                        count = 0
                        reported = False
                        async for chunk in model.astream([HumanMessage(content="Reply with OK.")]):
                            count += bool(text_of(chunk))
                            reported |= bool(getattr(chunk,'usage_metadata',None))
                        result['usage'] = {'ok':reported}
                        result[name] = {"ok": count > 0 and config.get('stream') is not False, "chunks": count}
            except Exception:
                result[name] = {"ok": False, "detail": "检查接口、模型能力、密钥和网络。"}
        return result
