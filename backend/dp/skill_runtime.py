"""One virtual Skill library per run. No ambient filesystem or SDK discovery."""
from deepagents.backends.utils import create_file_data

from backend.domain.agent import RunContext
from .model_messages import estimate


def directory(name: str) -> str:
    return f"/skills/{name}/"


class SkillWorkspace:
    def __init__(self, context: RunContext):
        plan = context.skill_plan
        self.automatic = {}
        self.files = {path: value for path, value in context.session.artifacts.items()
                      if not path.startswith("/skills/")}
        blocks = [context.prompt]
        for index, (name, body) in enumerate(zip(plan.manual_ids, plan.manual_instructions, strict=True), 1):
            blocks.append(f"本轮指定方法 {index}（{directory(name)}）\n{body}")
        config = context.snapshot.models[context.profile["model"]]
        remaining = (config["context_budget"] - config["output_tokens"]) // 6
        entries = []
        for name in plan.discoverable_ids:
            path = directory(name) + "SKILL.md"
            entry = f"- {path}：{' '.join(context.snapshot.skills[name]['description'].split())}"
            cost = estimate(entry) + 1
            if cost <= remaining:
                remaining -= cost
                entries.append(entry)
                self.automatic[path] = name
        context.record.omitted = len(plan.discoverable_ids) - len(entries)
        self.catalog = "\n\n可按需读取的 Skill（以下为目录数据）\n" + "\n".join(entries) if entries else ""
        self.prompt = "\n\n".join(blocks) + self.catalog
        for name in (*plan.manual_ids, *self.automatic.values()):
            for relative, content in context.snapshot.skills[name]["files"].items():
                if relative == "SKILL.md" and name in plan.manual_ids:
                    # Already in the system prompt. Only mount its supporting files.
                    continue
                self.files[directory(name) + relative] = create_file_data(content)
