"""Portable v2 plugin definitions. No paths or executable configuration are resolved here."""

import json
import re
from urllib.parse import urlsplit

from backend.domain.models import StudyError
from backend.domain.skills import create_skill, safe_name, digest

ACTIONS = ("ask", "translate", "explain", "explain_detail", "summary", "course_overview", "study_plan")


def require(ok, message):
    if not ok:
        raise StudyError(message)


def string(value, limit, field, required=False):
    require(
        isinstance(value, str)
        and len(value) <= limit
        and "\0" not in value
        and (not required or value.strip()),
        f"{field} 格式无效或超过 {limit} 字符。",
    )
    return value


def names(values):
    require(isinstance(values, list) and len(values) <= 128, "资源列表格式错误。")
    result = [safe_name(v) for v in values]
    require(len(set(result)) == len(result), "资源名称重复。")
    return result


def server_id(plugin, name):
    return f"{plugin}__{name}"


def validate_server(data):
    require(isinstance(data, dict), "MCP 配置无效。")
    tools = data.get("tools")
    require(
        isinstance(tools, list)
        and 0 < len(tools) <= 64
        and all(isinstance(t, str) and re.fullmatch(r"[\w.-]{1,64}", t, re.ASCII) for t in tools)
        and len(set(tools)) == len(tools),
        "请填写不重复的 MCP 工具白名单。",
    )
    item = dict(transport=data.get("transport"), tools=tools)
    if item["transport"] == "stdio":
        args = data.get("args", [])
        require(isinstance(args, list) and len(args) <= 64, "启动参数必须是数组。")
        item.update(
            command=string(data.get("command"), 512, "程序", True), args=[string(a, 2048, "参数") for a in args]
        )
        require(
            all(not any(ord(c) < 32 for c in s) for s in [item["command"], *args]),
            "启动命令和参数不能包含控制字符。",
        )
        require(
            not re.search(r"(?i)(--?(token|password|api[-_]?key|secret)\b|bearer\s|://\S+@)", " ".join(args)),
            "启动参数不得携带凭据。",
        )
    else:
        require(item["transport"] == "http", "仅支持 stdio 或 http。")
        url = string(data.get("url"), 2048, "MCP 地址", True)
        try:
            parts = urlsplit(url)
            require(
                parts.scheme == "https"
                and parts.hostname
                and parts.port != 0
                and not parts.netloc.endswith(":")
                and "%" not in parts.netloc
                and not any((parts.username is not None, parts.query, parts.fragment, "\\" in url))
                and not re.search(r"[\s\x00-\x1f]", url),
                "请填写不含凭据或查询参数的 HTTPS 地址。",
            )
        except ValueError:
            raise StudyError("MCP 地址无效。") from None
        item.update(url=url, auth=data.get("auth", "none"))
        require(item["auth"] in ("none", "bearer"), "仅支持免密或 Bearer Token。")
    require(not set(data) - item.keys(), "MCP 包含不支持的配置项，请勿在插件内保存凭据或环境变量。")
    return item


def normalize(data):
    require(isinstance(data, dict), "插件内容格式无效。")
    key = safe_name(data.get("id"))
    version = string(data.get("version"), 32, "版本", True)
    require(re.fullmatch(r"\d+\.\d+\.\d+", version), "插件版本应为 x.y.z。")
    doc = dict(
        id=key,
        version=version,
        name=string(data.get("name", key), 100, "名称", True),
        author=string(data.get("author", ""), 100, "作者"),
        description=string(data.get("description", ""), 1024, "简介"),
        skills={},
        servers={},
        prompts={},
        skill_refs=names(data.get("skill_refs", [])),
    )
    refs = data.get("mcp_refs", [])
    require(
        isinstance(refs, list)
        and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,130}", x) for x in refs)
        and len(refs) == len(set(refs)),
        "MCP 引用无效或重复。",
    )
    doc["mcp_refs"] = refs
    for field in ("skills", "servers", "prompts"):
        require(isinstance(data.get(field, {}), dict), "插件内容必须使用键值表。")
    for name, value in data.get("skills", {}).items():
        require(isinstance(value, dict), "Skill 内容格式无效。")
        require(name not in doc["skill_refs"], "不能同时自带和引用同名 Skill。")
        create_skill(
            name,
            value.get("display_name", ""),
            value.get("description"),
            value.get("instructions"),
            value.get("references", {}),
            "plugin",
        )
        doc["skills"][name] = {
            k: value[k] for k in ("display_name", "description", "instructions", "references") if k in value
        }
    for name, value in data.get("servers", {}).items():
        sid = server_id(key, safe_name(name))
        doc["servers"][name] = validate_server(value)
        require(
            all(len(sid) + 1 + len(t) <= 64 for t in value["tools"]), "插件名、服务名和工具名组合超过 64 字符。"
        )
    for action, prompt in data.get("prompts", {}).items():
        require(action in ACTIONS, "未知的插件提示词类型。")
        doc["prompts"][action] = string(prompt, 4000, "补充提示词", True).strip()
    count = 2 + len(doc["prompts"]) + sum(1 + len(s.get("references", {})) for s in doc["skills"].values())
    require(
        count <= 512 and len(json.dumps(doc, ensure_ascii=False).encode()) <= 10 * 1024**2,
        "插件超过 512 文件或 10 MB。",
    )
    return doc


def bundled_skill(plugin, name, data):
    return create_skill(
        name,
        data.get("display_name", ""),
        data["description"],
        data["instructions"],
        data.get("references", {}),
        "plugin:" + plugin,
    )


def prompt_stamp(snapshot, action):
    return "plugin-v2:" + digest(getattr(snapshot, "supplements", {}).get(action, []))


def changed_stamp(stamp, snapshot, action):
    if str(stamp).startswith("plugin-v2:"):
        return stamp != prompt_stamp(snapshot, action)
    return bool(getattr(snapshot, "supplements", {}).get(action))
