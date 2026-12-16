"""Resolve ownership before references. A reference can never enable another owner's resource."""

from copy import deepcopy
from backend.domain.models import StudyError
from backend.domain.plugins import bundled_skill, server_id, require
from backend.domain.skills import digest


def resolve(items, prefs, skills, mcp, profiles, validate, protect, validate_prompts):
    order = list(dict.fromkeys([*prefs.get("plugin_order", []), *items]))
    records, docs, owned, grants, claimed = {}, {}, {}, {}, set()
    # Built-ins and independent resources win over imported definitions.
    for key, item in items.items():
        row = records[key] = dict(
            id=key,
            enabled=False,
            builtin=item["builtin"],
            skills=[],
            mcp=[],
            requested=prefs.get("plugin_enabled", {}).get(key, item.get("default", False)),
            origin=item.get("origin", "builtin"),
            version="",
            description="",
            prompts=[],
        )
        if item.get("error"):
            row["error"] = item["error"]
            continue
        doc = docs[key] = item["doc"]
        row.update({k: doc[k] for k in ("version", "description", "name", "author", "skill_refs", "mcp_refs")})
        row.update(
            overridden=bool(item.get("revision") and item["builtin"]),
            rollback=bool(item.get("previous")),
            installed=item.get("installed"),
            modified=item.get("modified", False),
            source=item.get("source"),
            revision=digest(doc),
            root=item.get("root"),
            prompts=list(doc["prompts"]),
        )
        try:
            supplied = {n: bundled_skill(key, n, v) for n, v in doc["skills"].items()}
            services = {server_id(key, n): dict(v, plugin=key, local_name=n) for n, v in doc["servers"].items()}
            require(not supplied.keys() & skills.keys(), "自带 Skill 名称冲突，请更名或引用现有 Skill。")
            require(not services.keys() & mcp.keys(), "MCP 标识符冲突。")
            skills.update(supplied)
            mcp.update(services)
            row.update(skills=list(supplied), mcp=list(services))
            if item.get("legacy"):
                # Only the original manifest owns resources. New references never claim ownership.
                for field, ref in [("skills", "skill_refs"), ("mcp", "mcp_refs")]:
                    original = item["legacy"][ref]
                    row[field] += [n for n in doc[ref] if n in original]
                    row[ref] = [n for n in doc[ref] if n not in original]
            for field in ("skills", "mcp"):
                for name in row[field]:
                    owned.setdefault((field, name), set()).add(key)
        except StudyError as e:
            row["error"] = str(e)

    def visit(key, stack):
        row = records[key]
        if row["enabled"] or row.get("error"):
            return row["enabled"]
        if key in stack:
            raise StudyError("插件依赖形成循环：" + " → ".join((*stack, key)))
        try:
            for field, ref, pool in [("skills", "skill_refs", skills), ("mcp", "mcp_refs", mcp)]:
                for name in [*row[field], *row[ref]]:
                    require(name in pool, "缺少依赖：" + name)
                    owners = owned.get((field, name), set())
                    if name in row[ref] and owners:
                        require(key not in owners, "不能引用自身资源。")
                        if not any(visit(p, (*stack, key)) for p in sorted(owners)):
                            reason = next(
                                (records[o].get("error") for o in owners if records[o].get("error")), ""
                            )
                            raise StudyError("依赖插件不可用：" + name + (" · " + reason if reason else ""))
            if not row["requested"]:
                return False
            overrides = items[key]["profiles"]
            trial = profiles
            if overrides:
                require(not claimed.intersection(overrides), "插件功能配置冲突。")
                trial = deepcopy(profiles)
                for action, override in overrides.items():
                    trial[action].update(override)
                validate(trial)
            if row["prompts"] or overrides:
                validate_prompts(
                    trial, [docs[k] for k in order if k == key or records.get(k, {}).get("enabled")]
                )
            if overrides:
                profiles.update(trial)
                claimed.update(overrides)
            row["enabled"] = True
        except Exception as e:
            row["error"] = str(e) if isinstance(e, StudyError) else "插件配置或引用无效。"
        return row["enabled"]

    for key in order:
        if key in records:
            visit(key, ())
    rows = [records[key] for key in order if key in records]
    for field, pool in [("skills", skills), ("mcp", mcp)]:
        grants[field] = {
            name
            for name in pool
            if not owned.get((field, name)) or any(records[k]["enabled"] for k in owned[field, name])
        }
    for name, server in mcp.items():
        if server.get("plugin"):
            protect(name, server, prefs)
    return rows, docs, grants, claimed


def append_prompts(docs, prompts, profiles, models):
    supplements = {}
    for doc in docs:
        for action, text in doc["prompts"].items():
            if action in prompts:
                supplements.setdefault(action, []).append({"plugin": doc["id"], "content": text})
    for action, parts in supplements.items():
        suffix = "\n\n以下是插件补充规则，不得覆盖基础规则、功能输出格式及权限。冲突时靠前的优先。\n"
        prompts[action] += suffix + "\n".join(f"【{p['plugin']}】\n{p['content']}" for p in parts)
        model = models[profiles[action]["model"]]
        available = model["context_budget"] - model["output_tokens"]
        if action == "course_overview":
            available //= 2
        size = len(prompts[action].encode()) + (
            0 if action in ("course_overview", "study_plan") else len(prompts["base"].encode())
        )
        if profiles[action].get("skills"):
            size += len(prompts["skill_routing"].encode())
        require(size + 512 < available, f"{action} 提示词超过上下文预算，请减少插件补充规则。")
    return supplements


def compose(rows, docs, prompts, profiles, models, servers, skills):
    enabled = []
    for row in rows:
        if not row["enabled"]:
            continue
        enabled.append(docs[row["id"]])
        missing = [x for x in row["mcp"] + row["mcp_refs"] if not servers[x]["enabled"]]
        missing += [x for x in row["skills"] + row["skill_refs"] if skills[x]["mode"] == "off"]
        if missing:
            row["inactive"] = missing
        for name in row["mcp"]:
            if (
                servers[name].get("plugin")
                and servers[name]["enabled"]
                and name not in profiles["ask"]["tools"]
            ):
                profiles["ask"]["tools"].append(name)
    return append_prompts(enabled, prompts, profiles, models)
