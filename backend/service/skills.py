"""Skill selection, catalogue and configuration use cases."""
from backend.domain.models import StudyError
from backend.domain.skills import ExtensionRegistry, SkillInvocationPlan, SkillMode, badge, create_skill


class SkillInvocationService:
    @staticmethod
    def plan(context) -> SkillInvocationPlan:
        request = context.request
        ids = tuple(request.skill_ids)
        if ids and (context.mode != "live" or request.action != "ask" or not request.persist or request.study_task_id):
            raise StudyError("仅真实 AI 的主对话支持手动选择 Skill。", 409)
        if context.mode != "live":
            return SkillInvocationPlan()
        if len(ids) != len(set(ids)):
            raise StudyError("请勿重复选择 Skill。")
        instructions = []
        for name in ids:
            item = context.snapshot.skills.get(name)
            if not item or not item["available"] or item["mode"] == SkillMode.OFF:
                raise StudyError("选中的 Skill 已停用或不可用，请重新选择。", 409)
            instructions.append(item["instructions"])
        # The profile has already been intersected with the action's allowlist.
        automatic = []
        for name in dict.fromkeys(context.profile.get("skills", ())):
            item = context.snapshot.skills.get(name)
            if name not in ids and item and item["available"] and item["mode"] == SkillMode.AUTO:
                automatic.append(name)
        return SkillInvocationPlan(ids, tuple(automatic), tuple(instructions))

    @classmethod
    def bind(cls, context):
        plan = context.skill_plan = cls.plan(context)
        if not plan.readable_ids:
            return
        context.prompt += "\n\n" + context.snapshot.prompts["skill_routing"]
        context.loaded_skills.extend(badge(context.snapshot.skills[name], "manual") for name in plan.manual_ids)


def directory(snapshot):
    return {"version": snapshot.version, "skills": [
        {k: v for k, v in item.items() if k not in {"files", "instructions"}}
        for item in snapshot.skills.values()
    ]}


class SkillManagementService:
    def __init__(self, registry: ExtensionRegistry):
        self.registry = registry

    def list(self):
        return directory(self.registry.snapshot())

    def detail(self, name):
        snapshot = self.registry.snapshot()
        item = snapshot.skills.get(name)
        if not item:
            raise StudyError("找不到 Skill。", 404)
        result = dict(item)
        result["references"] = {k: v for k, v in result.pop("files").items() if k != "SKILL.md"}
        return {"version": snapshot.version, "skill": result}

    def save(self, version, name, *, operation, mode=None, content=None, origin="local"):
        def update(prefs):
            current = self.registry.snapshot().skills.get(name)
            if operation == "create":
                if current:
                    raise StudyError("Skill 名称已存在，请更换标识符。", 409)
            elif not current:
                raise StudyError("找不到 Skill。", 404)
            builtin = current and current["builtin"]
            if current and current["origin"].startswith("plugin:") and (operation != 'edit' or content is not None):
                raise StudyError('请在所属插件中编辑或移除该 Skill。', 409)
            if operation == 'delete' and any(name in p.get('skill_refs', []) for p in self.registry.snapshot().plugins):
                raise StudyError('该 Skill 被插件引用，请先解除依赖。', 409)
            if operation in {"restore", "delete"}:
                if (operation == "restore") != builtin:
                    raise StudyError("内置 Skill 只能还原，自定义 Skill 只能删除。")
                prefs["files"].pop(name, None)
                if operation == "delete":
                    prefs["skills"].pop(name, None)
                return name, None
            if mode is not None:
                prefs["skills"][name] = SkillMode(mode)
            if content is None:
                if not current or mode is None:
                    raise StudyError("请填写 Skill 内容或选择调用模式。")
                return name, None
            item = create_skill(name, **content, origin=current["origin"] if current else origin)
            if current and current["version"] == item["version"]:
                return name, None
            prefs["files"][name] = {"bucket": "overrides" if builtin else "skills",
                                    "version": item["version"], "origin": item["origin"]}
            return name, item
        return directory(self.registry.change_extensions(version, update))


class MCPManagementService:
    def __init__(self, registry: ExtensionRegistry, connections):
        self.registry = registry
        self.connections = connections

    def list(self):
        snapshot = self.registry.snapshot()
        return {"version": snapshot.version, "servers": [
            {"id": name, **{k: item[k] for k in ("transport", "owners", "enabled", "available", "tools")},
             "plugin":item.get("plugin"), "local_name":item.get("local_name"),
             "authorized":item.get("authorized", True), "approved":item.get("approved", item["tools"]),
             "needs_token":item.get('auth')=='bearer' and not item.get('credential'),
             "connection": self.connections.status(name, item) if item["enabled"] else {"state": "disabled"}}
            for name, item in snapshot.mcp.items()
        ]}

    def toggle(self, name, version, enabled):
        def update(prefs):
            server = self.registry.snapshot().mcp.get(name)
            if not server or not server["available"]:
                raise StudyError("服务不存在或所属插件已停用。", 409)
            if enabled and server.get('plugin') and (not server['authorized'] or
                    (server.get('auth')=='bearer' and not server['credential'])):
                raise StudyError('请先授权并配置服务凭据。',409)
            prefs["mcp"][name] = enabled
            return None, None
        self.registry.change_extensions(version, update)
        self.connections.invalidate(name)
        return self.list()

    async def test(self, name):
        snapshot = self.registry.snapshot()
        if not snapshot.mcp.get(name, {}).get("enabled"):
            raise StudyError("请先启用 MCP 服务。", 409)
        await self.connections.tools(snapshot, [name], refresh=True)
        return self.list()
