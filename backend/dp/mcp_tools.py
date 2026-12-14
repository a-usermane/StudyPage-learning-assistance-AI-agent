"""Stateless MCP sessions close their transports and subprocesses after each call."""
import asyncio
from langchain_mcp_adapters.client import MultiServerMCPClient
from backend.domain.skills import digest
from backend.domain.models import StudyError
from .plugin_security import verified, http_factory

class MCPConnections:
    def __init__(self):
        self.registry = None
        self.states = {}
        self._versions = {}

    def status(self, name, server):
        if self._versions.get(name) == digest(server) and name in self.states:
            return self.states[name]
        return {"state": "untested"}

    def check(self, name, server):
        current = self.registry.snapshot().mcp.get(name) if self.registry else None
        if not current or not current['enabled'] or current != server:
            raise StudyError('MCP 权限或配置已变化，请重新发起请求。')
        return verified(current)

    async def tools(self, snapshot, enabled):
        result = []
        for name in enabled:
            server = snapshot.mcp.get(name)
            if not server or not server["enabled"]:
                continue
            connection = {key: server[key] for key in ("transport", "command", "args", "url") if key in server}
            if connection["transport"] == "http":
                connection["transport"] = "streamable_http"
            # Child processes get SDK's minimal env, never .env.local or model key.
            try:
                if server.get('plugin'):
                    review = await asyncio.to_thread(self.check, name, server)
                    if connection['transport'] == 'stdio':
                        connection.update(command=review['resolved'],args=review['resolved_args'])
                    else:
                        connection.update(httpx_client_factory=http_factory(server))
                client = MultiServerMCPClient({name: connection})
                discovered = await asyncio.wait_for(client.get_tools(server_name=name), timeout=15)
                allowed = [tool for tool in discovered if tool.name in server.get("approved",server["tools"])]
                if not allowed:
                    self.states[name] = {"state": "error", "tools": [], "detail": "服务未提供白名单中的任何工具。"}
                    self._versions[name] = digest(server)
                    continue
                for tool in allowed:
                    result.append((name, tool))
                self.states[name] = {"state": "available", "tools": [t.name for t in allowed]}
            except asyncio.CancelledError:
                raise
            except StudyError as e:
                self.states[name] = {"state":"error","detail":str(e)}
            except Exception:
                self.states[name] = {"state": "error", "detail": "MCP 连接失败或超时，请检查本地配置。"}
            self._versions[name] = digest(server)
        return result

    async def call(self, tool, arguments, name=None, server=None):
        if server and server.get('plugin'):
            await asyncio.to_thread(self.check, name, server)
            if tool.name not in server['approved']:
                raise StudyError('工具未授权。')
        try:
            result = await asyncio.wait_for(tool.ainvoke(arguments), timeout=15)
            return {"kind": "external_tool", "content": result}
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise StudyError("外部 MCP 工具失败或超时。") from exc
