"""Identifiers and immutable-per-run Skill metadata, independent of the model SDK."""
from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import re
from typing import Protocol

from .models import StudyError


class SkillMode(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"
    OFF = "off"


@dataclass(frozen=True)
class SkillInvocationPlan:
    """Disjoint, ordered selections from the immutable snapshot of one run."""
    manual_ids: tuple[str, ...] = ()
    discoverable_ids: tuple[str, ...] = ()
    manual_instructions: tuple[str, ...] = ()

    @property
    def readable_ids(self) -> tuple[str, ...]:
        return self.manual_ids + self.discoverable_ids


class ExtensionRegistry(Protocol):
    def snapshot(self): ...
    def change_extensions(self, version, change): ...


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def safe_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
        raise StudyError("Skill 标识符限 1–64 个小写英文字母、数字和单个连接符。")
    safe_path(name)
    return name


def safe_path(path):
    if not isinstance(path, str) or len(path) > 220:
        raise StudyError("文件名无效或过长。")
    for part in path.split("/"):
        if (not part or part.startswith(".") or part.endswith((" ", "."))
                or re.search(r'[\x00-\x1f\\:*?"<>|]', part)
                or re.fullmatch(r"(?i:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])", part.split(".")[0].rstrip())):
            raise StudyError("文件路径不安全或包含非法名称。")
    return path


def create_skill(name, display_name, description, instructions, references, origin="local", *, legacy_header=False):
    safe_name(name)
    for value, limit, label in ((display_name, 100, "显示名称"), (description, 1024, "功能描述"),
                                (instructions, 20000, "指令")):
        if not isinstance(value, str) or "\x00" in value or len(value) > limit:
            raise StudyError(f"Skill {label}格式无效或超过 {limit} 字符。")
    if not description.strip() or not instructions.strip():
        raise StudyError("Skill 描述和指令不能为空。")
    if not isinstance(references, dict) or len(references) > 31:
        raise StudyError("每个 Skill 最多允许 31 份参考文档。")
    seen = {"skill.md"}
    for path, content in references.items():
        if (not safe_path(path).lower().endswith(".md") or path.casefold() in seen
                or not isinstance(content, str) or "\x00" in content):
            raise StudyError("仅允许不重名的 Markdown 参考文档。")
        seen.add(path.casefold())
    header = {"name": name, "description": description.strip()}
    if display_name.strip():
        # Keep existing revisions byte-identical when reopening the local store.
        if legacy_header:
            header["display_name"] = display_name.strip()
        else:
            header["metadata"] = {"display_name": display_name.strip()}
    # JSON string scalars are also valid YAML and cannot add new front matter keys.
    meta = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in header.items())
    files = {"SKILL.md": f"---\n{meta}\n---\n{instructions}", **references}
    if sum(len(v.encode()) for v in files.values()) > 1024 * 1024:
        raise StudyError("Skill Markdown 总大小不能超过 1 MB。")
    return {"id": name, "display_name": display_name.strip(), "description": description.strip(),
            "instructions": instructions, "files": files, "version": digest(files), "origin": origin}


def badge(skill, source):
    return {**{key: skill[key] for key in ("id", "display_name", "description", "version")}, "source": source,
            "origin":skill.get("origin",""), "owners":skill.get("owners",[])}
