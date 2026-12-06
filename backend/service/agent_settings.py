"""Learning configuration, credentials, and explicit model diagnostics."""
from backend.domain.agent import ModelDiagnostics, ProfileRegistry


class AgentSettingsService:
    def __init__(self, registry: ProfileRegistry, diagnostics: ModelDiagnostics, mcp_status, active_count):
        self.registry, self.diagnostics = registry, diagnostics
        self.mcp_status, self.active_count = mcp_status, active_count

    def mode(self):
        return self.registry.snapshot().mode

    def status(self):
        return {**self.registry.status(), "mcp_connections": self.mcp_status(), "active_runs": self.active_count()}

    def reload(self):
        self.registry.reload()
        return self.status()

    def save_api_key(self, model_id, api_key):
        self.registry.save_api_key(model_id, api_key)
        return self.status()

    def prompt_settings(self):
        return self.registry.prompt_settings()

    def save_prompt(self, prompt_id, content, expected_version):
        return self.registry.save_prompt(prompt_id, content, expected_version)

    async def diagnose(self):
        snapshot = self.registry.snapshot()
        return await self.diagnostics.check(snapshot.models[snapshot.profiles["ask"]["model"]])
