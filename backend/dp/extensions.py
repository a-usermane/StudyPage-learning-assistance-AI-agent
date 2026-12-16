"""File-backed extensions. Only preferences.json publishes a new revision."""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

import yaml

from backend.domain.models import StudyError
from backend.domain.skills import create_skill, safe_name, safe_path, SkillMode
from .plugin_store import PluginStore


def parse_skill(files, origin):
    raw = files.get("SKILL.md", "").replace("\r\n", "\n")
    match = re.fullmatch(r"---[ \t]*\n(.*?)\n---[ \t]*\n(.*)", raw, re.S)
    if not match or len(match[1]) > 8192:
        raise StudyError("SKILL.md 需要以 --- 分隔的名称和描述。")
    try:
        meta = yaml.safe_load(match[1])
    except (yaml.YAMLError, RecursionError):
        raise StudyError("Skill 元数据不是有效的 YAML。") from None
    if not isinstance(meta, dict):
        raise StudyError("Skill 元数据格式无效。")
    metadata = meta.get("metadata")
    label = metadata.get("display_name") if isinstance(metadata, dict) else None
    legacy = label is None and "display_name" in meta
    return create_skill(meta.get("name"), meta["display_name"] if legacy else label or "", meta.get("description"),
                        match[2], {k: v for k, v in files.items() if k != "SKILL.md"}, origin,
                        legacy_header=legacy)


def read_skill(folder, origin):
    files = {}
    size = 0
    for path in folder.rglob("*"):
        if path.suffix.lower() != ".md" or not path.is_file():
            continue
        if not path.resolve().is_relative_to(folder.resolve()) or path.is_symlink():
            raise StudyError("Skill 文件不能指向其他目录。")
        size += path.stat().st_size
        if size > 1024 * 1024 or len(files) >= 32:
            raise StudyError("Skill 超过文件数量或大小限制。")
        files[path.relative_to(folder).as_posix()] = path.read_bytes().decode("utf-8-sig")
    return parse_skill(files, origin)


class LocalExtensions:
    def __init__(self, root):
        self.root = Path(root)
        self.index = self.root / "preferences.json"
        self.plugins = PluginStore(root)

    def preferences(self):
        if self.index.exists():
            prefs = json.loads(self.index.read_text("utf-8"))
            if not prefs.get("independent_skills"):
                # Normalize legacy preferences on read; persist with the next atomic edit.
                if prefs.get("plugin_enabled", {}).get("academic-helper") is False:
                    for name in ("course-concepts", "formula-derivation", "problem-solving"):
                        prefs["skills"].setdefault(name, "off")
                prefs["independent_skills"] = True
            return prefs
        return {"skills": {}, "mcp": {}, "files": {}, "independent_skills": True}

    def folder(self, name, entry):
        if entry["bucket"] not in ("skills", "overrides") or not re.fullmatch("[a-f0-9]{64}", entry["version"]):
            raise StudyError("扩展目录索引无效。")
        path = self.root / entry["bucket"] / safe_name(name) / entry["version"]
        if path.absolute() != path.resolve() or not path.resolve().is_relative_to(self.root.resolve()):
            # Never publish or remove revisions through redirected storage paths.
            raise StudyError("扩展目录不允许链接。")
        return path

    def load(self, builtin, prefs):
        skills = {}
        for file in sorted(builtin.glob("*/SKILL.md")):
            if not file.resolve().is_relative_to(builtin.resolve()):
                raise StudyError("内置 Skill 路径无效。")
            item = read_skill(file.parent, "builtin")
            if item["id"] in skills:
                raise StudyError("内置 Skill 名称重复。")
            skills[item["id"]] = item
        for name, entry in prefs["files"].items():
            if (name in skills) != (entry["bucket"] == "overrides"):
                raise StudyError("本地 Skill 与内置 Skill 冲突或原始版本缺失。")
            item = read_skill(self.folder(name, entry), entry["origin"])
            if item["id"] != name or item["version"] != entry["version"]:
                raise StudyError("扩展文件与已保存版本不一致。")
            skills[name] = item
        return skills

    def commit(self, prefs, change, validate):
        candidate = deepcopy(prefs)
        name, item = change(candidate)
        old = prefs["files"].get(name)
        new = candidate["files"].get(name)
        self.root.mkdir(parents=True, exist_ok=True)
        created = temp = revision = None
        try:
            pending = candidate.pop('_stage_plugin', None)
            check = candidate.pop('_validate_plugin', None)
            if pending:
                revision = self.plugins.stage(candidate, pending)
            if item and new != old:
                folder = self.folder(name, new)
                folder.parent.mkdir(parents=True, exist_ok=True)
                if not folder.exists():
                    with tempfile.TemporaryDirectory(dir=folder.parent) as staging:
                        for relative, content in item["files"].items():
                            path = Path(staging) / safe_path(relative)
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(content.encode("utf-8"))
                        os.replace(staging, folder)
                    created = folder
            snapshot = validate(candidate)
            if check:
                row = next((r for r in snapshot.plugins if r['id']==check), None)
                if not row or row.get('error'):
                    raise StudyError(row.get('error') if row else '插件未加载。',409)
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.root, delete=False) as out:
                temp = Path(out.name)
                json.dump(candidate, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, self.index)
            revision = None
            created = None
        finally:
            if revision:
                revision.unlink(missing_ok=True)
            if temp:
                temp.unlink(missing_ok=True)
            if created:
                shutil.rmtree(created, ignore_errors=True)
        if old and old != new:
            shutil.rmtree(self.folder(name, old), ignore_errors=True)
        self.plugins.clean(prefs, candidate)
        return snapshot


def apply_preferences(skills, profiles, servers, plugins, prefs, enabled_skills, enabled_mcp):
    for name, item in skills.items():
        builtin = item["origin"] == "builtin"
        default = "auto" if builtin and name in profiles["ask"].get("skills", []) else "manual"
        owners = [p["id"] for p in plugins if name in p.get("skills", [])]
        item.update(builtin=builtin, overridden=builtin and name in prefs["files"], owners=owners,
                    available=name in enabled_skills, mode=SkillMode(prefs["skills"].get(name, default)))
    profiles["ask"]["skills"] = [n for n, s in skills.items() if s["available"] and s["mode"] == "auto"]
    for profile in profiles.values():
        profile["skills"] = [n for n in profile.get("skills", []) if skills[n]["available"] and skills[n]["mode"] == "auto"]
    for name, server in servers.items():
        server["owners"] = [p["id"] for p in plugins if name in p.get("mcp", [])]
        server["available"] = name in enabled_mcp
        if server.get('plugin') and not server.get('enabled'):
            server["enabled"] = False
            continue
        server["enabled"] = bool(server["available"] and prefs["mcp"].get(name, server.get("enabled", False)))
