"""StudyPage portable packages. Only read selected data files, never extract paths to disk."""

import base64
from io import BytesIO
import json
from pathlib import PureWindowsPath
from urllib.parse import urlsplit
import re
from zipfile import ZipFile, ZIP_DEFLATED
import yaml

from backend.domain.models import StudyError
from backend.domain.plugins import normalize, require, names, bundled_skill
from backend.domain.skills import safe_path
from .extensions import parse_skill
from .skill_imports import archive_entries, GitHubReader, LIMIT


def skill_content(files):
    item = parse_skill(files, "plugin")
    return item["id"], dict(
        description=item["description"],
        instructions=item["instructions"],
        display_name=item["display_name"],
        references={k: v for k, v in files.items() if k != "SKILL.md"},
    )


def parse_package(files):
    raw = yaml.safe_load(files["plugin.yaml"])
    require(isinstance(raw, dict) and raw.get("schema_version", 1) in (1, 2), "插件清单版本不受支持。")
    require(not raw.get("profiles"), "导入插件不能覆盖工作流，请使用功能补充提示词。")
    doc = {k: raw[k] for k in ("id", "version", "name", "description", "author") if k in raw}
    doc.update(skills={}, servers={}, prompts={})
    for field, key in [("skills", "skill_refs"), ("mcp", "mcp_refs")]:
        spec = raw.get(field, {})
        if isinstance(spec, list):
            spec = {"references": spec}
        require(isinstance(spec, dict) and not set(spec) - {"bundled", "references"}, "无效的插件资源声明。")
        doc[key] = spec.get("references", [])
        for name in names(spec.get("bundled", [])):
            if field == "skills":
                prefix = f"skills/{name}/"
                sid, skill = skill_content(
                    {
                        p[len(prefix) :]: v
                        for p, v in files.items()
                        if p.startswith(prefix) and p.lower().endswith(".md")
                    }
                )
                require(sid == name, "Skill 文件夹名称与清单不一致。")
                doc["skills"][name] = skill
            else:
                configs = json.loads(files["mcp/servers.json"])
                doc["servers"][name] = configs.get("servers", configs)[name]
    for action, path in raw.get("prompts", {}).items():
        require(
            safe_path(path).startswith("prompts/") and path.endswith(".md"), "提示词必须放在 prompts 目录。"
        )
        doc["prompts"][action] = files[path]
    return normalize(doc)


def portable(doc):
    import copy

    result = copy.deepcopy(doc)
    for server in result["servers"].values():
        if server["transport"] != "stdio":
            continue
        for key in ("command", "args"):
            values = [server[key]] if key == "command" else server[key]
            cleaned = [
                (
                    "{local-path}"
                    if PureWindowsPath(v).drive
                    or v.startswith(("/", "~", "\\"))
                    or re.search(r"([A-Za-z]:[\\/]|=/)", v)
                    else v
                )
                for v in values
            ]
            server[key] = cleaned[0] if key == "command" else cleaned
    return result


def export_zip(doc):
    doc = portable(doc)
    manifest = {k: doc[k] for k in ("id", "version", "name", "author", "description")}
    manifest.update(
        schema_version=2,
        skills=dict(bundled=list(doc["skills"]), references=doc["skill_refs"]),
        mcp=dict(bundled=list(doc["servers"]), references=doc["mcp_refs"]),
        prompts={k: f"prompts/{k}.md" for k in doc["prompts"]},
    )
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED, compresslevel=1) as z:
        z.writestr("plugin.yaml", yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
        if doc["servers"]:
            z.writestr("mcp/servers.json", json.dumps(doc["servers"], ensure_ascii=False, indent=2))
        for name, content in doc["skills"].items():
            for path, text in bundled_skill(doc["id"], name, content)["files"].items():
                z.writestr(f"skills/{name}/{path}", text)
        for key, text in doc["prompts"].items():
            z.writestr(manifest["prompts"][key], text)
    return out.getvalue()


class PackageReader:
    def __init__(self, github=None):
        self.github = github or GitHubReader()

    def github_entries(self, repo, prefix, rows):
        for row in rows:
            if not row["path"].startswith(prefix):
                continue
            relative = row["path"][len(prefix) :]
            if any(p.startswith(".") and p not in (".", "..") for p in relative.split("/")):
                continue
            require(row["mode"] in ("100644", "100755"), "仓库包含链接或子模块。")

            def read(r=row):
                blob = self.github.get(repo + "/git/blobs/" + r["sha"], 15 * LIMIT)
                require(blob and blob.get("encoding") == "base64", "GitHub 文件读取失败。")
                return base64.b64decode(blob["content"])

            yield relative, row["size"], read

    def read(self, files, url):
        if url:
            parts = urlsplit(url)
            require(not parts.query and not parts.fragment, "请使用不含查询参数和片段的 GitHub 链接。")
            repo, sha, prefix, rows = self.github.discover(url, package=True)
            data = self.collect(self.github_entries(repo, prefix, rows), repo.split("/")[-1])
            data.update(source=url, origin=f"github:{repo}@{sha}", sha=sha)
            return data
        if len(files) == 1 and files[0][0].lower().endswith(".zip"):
            with ZipFile(BytesIO(files[0][1])) as z:
                return self.collect(archive_entries(z), files[0][0][:-4])
        return self.collect(((p, len(v), lambda: v) for p, v in files), files[0][0].split("/")[0])

    @staticmethod
    def collect(entries, label):
        files, ignored, seen, total = {}, [], set(), 0
        for path, size, read in entries:
            safe_path(path)
            require(path.casefold() not in seen and len(seen) < 512, "路径重复或文件超过 512 个。")
            seen.add(path.casefold())
            if not (
                path.lower().endswith(".md")
                or path.split("/")[-1] == "plugin.yaml"
                or path.endswith("mcp/servers.json")
            ):
                ignored.append(path)
                continue
            total += size
            require(total <= 10 * LIMIT, "插件超过 10 MB。")
            data = read()
            require(len(data) == size, "插件文件长度不符。")
            files[path] = data.decode("utf-8-sig")
        require(
            any(p.split("/")[-1] in ("plugin.yaml", "SKILL.md") for p in files),
            "未找到 plugin.yaml 或 SKILL.md。",
        )
        return dict(files=files, ignored=ignored, origin="local", label=label)

    @staticmethod
    def decode(data, root=None):
        files = data["files"]
        roots = [p[:-11] for p in files if p.split("/")[-1] == "plugin.yaml"]
        if roots:
            if len(roots) > 1 and root is None:
                return {"choices": roots}
            prefix = roots[0] if root is None else ("" if root == "." else root)
            require(prefix in roots, "请选择预览中的插件。")
            return dict(
                doc=parse_package({k[len(prefix) :]: v for k, v in files.items() if k.startswith(prefix)}),
                root=prefix,
            )
        label = re.sub("[^a-z0-9]+", "-", data["label"].lower()).strip("-")[:64].rstrip("-") or "skill-pack"
        doc = dict(id=label, version="1.0.0", skills={})
        folders = [p[:-8] for p in files if p.split("/")[-1] == "SKILL.md"]
        for prefix in folders:
            nested = tuple(p for p in folders if p != prefix and p.startswith(prefix))
            name, skill = skill_content(
                {
                    k[len(prefix) :]: v
                    for k, v in files.items()
                    if k.startswith(prefix) and not k.startswith(nested) and k.lower().endswith(".md")
                }
            )
            require(name not in doc["skills"], "仓库内 Skill 名称重复。")
            doc["skills"][name] = skill
        return dict(doc=normalize(doc), loose=True)
