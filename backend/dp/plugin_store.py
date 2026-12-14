"""Immutable revisions. Only the existing atomic preferences index makes a revision live."""

import json
import os
from pathlib import Path
import re
import tempfile
import yaml

from backend.domain.models import StudyError
from backend.domain.plugins import normalize, require
from backend.domain.skills import digest, safe_name


class PluginStore:
    def __init__(self, root):
        self.root = Path(root)

    def directory(self, key, builtin):
        path = self.root / ("plugin-overrides" if builtin else "plugins") / safe_name(key) / "revisions"
        require(path.absolute() == path.resolve(), "插件存储不允许链接。")
        return path

    def revision(self, key, entry):
        rev = entry["revision"]
        require(re.fullmatch("[a-f0-9]{64}", rev), "插件版本索引无效。")
        path = self.directory(key, entry.get("builtin")) / (rev + ".json")
        require(path.resolve() == path.absolute(), "插件文件不能为链接。")
        return path

    def read(self, key, entry):
        doc = normalize(json.loads(self.revision(key, entry).read_text("utf-8")))
        require(doc["id"] == key and digest(doc) == entry["revision"], "插件内容与版本不一致。")
        return doc

    def stage(self, prefs, doc):
        path = self.revision(doc["id"], prefs["plugins"][doc["id"]])
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
                temp = Path(out.name)
                json.dump(doc, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            existed = path.exists()
            os.replace(temp, path)
            return None if existed else path
        finally:
            if temp:
                temp.unlink(missing_ok=True)

    def clean(self, old, new):
        for key, entry in old.get("plugins", {}).items():
            current = new.get("plugins", {}).get(key, {})
            for rev in (entry.get("revision"), entry.get("previous")):
                if rev and rev not in (current.get("revision"), current.get("previous")):
                    try:
                        self.revision(key, {**entry, "revision": rev}).unlink(missing_ok=True)
                    except (OSError, StudyError):
                        pass

    def discover(self, folder, prefs):
        from .plugin_packages import parse_package

        items = {}
        for manifest in sorted(folder.glob("*/plugin.yaml")):
            key = manifest.parent.name
            try:
                safe_name(key)
                require(manifest.resolve() == manifest.absolute(), "插件清单不能为链接。")
                raw = yaml.safe_load(manifest.read_text("utf-8"))
                require(raw["id"] == key, "内置插件目录必须与标识符一致。")
                legacy = raw.get("schema_version", 1) == 1
                if legacy:
                    doc = normalize(
                        dict(
                            id=key,
                            version=raw["version"],
                            description=raw.get("description", ""),
                            skill_refs=raw.get("skills", []),
                            mcp_refs=raw.get("mcp", []),
                        )
                    )
                else:
                    files = {}
                    size = 0
                    for path in manifest.parent.rglob("*"):
                        require(path.resolve() == path.absolute(), "插件文件不能为链接。")
                        if path.is_file() and path.suffix.lower() in {".md", ".yaml", ".json"}:
                            size += path.stat().st_size
                            require(size <= 10 * 1024**2 and len(files) < 512, "插件过大。")
                            files[path.relative_to(manifest.parent).as_posix()] = path.read_text("utf-8-sig")
                    doc = parse_package(files)
                items[key] = dict(
                    doc=doc,
                    builtin=True,
                    default=bool(raw.get("enabled", False)),
                    legacy=doc if legacy else None,
                    profiles=raw.get("profiles", {}) if legacy else {},
                )
            except Exception as e:
                items[key] = dict(
                    builtin=True, error=str(e) if isinstance(e, StudyError) else "内置插件配置无效。"
                )
        for key, entry in prefs.get("plugins", {}).items():
            try:
                require(bool(entry.get("builtin")) == (key in items), "插件与内置名称冲突或内置版本缺失。")
                doc = self.read(key, entry)
                items.setdefault(key, dict(builtin=False, default=False, legacy=False, profiles={})).update(
                    doc=doc,
                    origin=entry.get("origin", "local"),
                    revision=entry["revision"],
                    previous=entry.get("previous"),
                    source=entry.get("source"),
                    installed=entry.get("installed"),
                    root=entry.get("root"),
                    modified=entry.get("modified", False),
                )
            except Exception as e:
                items[key] = dict(
                    builtin=key in items, error=str(e) if isinstance(e, StudyError) else "插件版本损坏或缺失。"
                )
        return items
