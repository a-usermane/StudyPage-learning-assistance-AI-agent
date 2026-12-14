"""Plugin lifecycle and explicit authority. Mutations share the extension revision lock."""

from backend.domain.models import StudyError, now
from backend.domain.plugins import normalize, server_id, require
from backend.domain.skills import digest, safe_name
from .skill_imports import PreviewTickets


def find(snapshot, key):
    for row in snapshot.plugins:
        if row["id"] == key:
            return row
    raise StudyError("找不到插件。", 404)


def drop_grants(prefs, sid):
    for field in ("permissions", "credentials", "mcp"):
        prefs.get(field, {}).pop(sid, None)


class PluginManagementService:
    def __init__(self, registry, export):
        self.registry, self.export = registry, export

    def list(self):
        snap = self.registry.snapshot()
        return dict(version=snap.version, plugins=list(snap.plugins))

    def detail(self, key):
        snap = self.registry.snapshot()
        return dict(version=snap.version, plugin=find(snap, key), content=snap.plugin_docs.get(key))

    def update(
        self,
        version,
        op,
        key=None,
        *,
        data=None,
        enabled=False,
        order=None,
        origin=None,
        source=None,
        root=None,
    ):
        def change(prefs):
            snap = self.registry.snapshot()
            plugins = prefs.setdefault("plugins", {})
            switches = prefs.setdefault("plugin_enabled", {})
            if op == "order":
                require(
                    len(order) == len(snap.plugins) and set(order) == {r["id"] for r in snap.plugins},
                    "插件顺序无效。",
                )
                prefs["plugin_order"] = order
                return None, None
            safe_name(key)
            row = None if op == "create" else find(snap, key)
            old = snap.plugin_docs.get(key, {})
            if op == "toggle":
                switches[key] = enabled
                if enabled:
                    prefs["_validate_plugin"] = key
                return None, None
            entry = plugins.get(key, {})
            if op in ("restore", "delete"):
                require(row["builtin"] == (op == "restore"), "内置插件只能还原，非内置插件只能卸载。")
                plugins.pop(key, None)
                switches.pop(key, None)
                if op == "delete":
                    prefs["plugin_order"] = [k for k in prefs.get("plugin_order", []) if k != key]
                new = {}
                if op == "restore":
                    new = self.registry.default_plugin(key)
            elif op == "rollback":
                require(entry.get("previous"), "没有可回退的版本。")
                entry["revision"], entry["previous"] = entry["previous"], entry["revision"]
                for field in ("origin", "source", "root", "modified"):
                    entry[field], entry["previous_" + field] = entry.get("previous_" + field), entry.get(field)
                new = self.registry.read_revision(key, entry)
            else:
                new = normalize(data)
                require(new["id"] == key, "不能更改插件 ID。")
                if op == "create":
                    require(all(p["id"] != key for p in snap.plugins), "插件 ID 已存在，请更名或选择更新。")
                    switches[key] = False
                if op == "upgrade":
                    require(not row["builtin"], "不能用外部插件替换内置插件。")
                revision = digest(new)
                require(revision != entry.get("revision"), "插件内容没有变化。")
                plugins[key] = dict(
                    revision=revision,
                    builtin=bool(row and row["builtin"]),
                    installed=entry.get("installed", now()),
                    previous=entry.get("revision"),
                    origin=origin or entry.get("origin", "builtin" if row else "local"),
                    source=source if origin else entry.get("source"),
                    root=root if origin else entry.get("root"),
                    modified=bool(row and not origin),
                )
                for field in ("origin", "source", "root", "modified"):
                    plugins[key]["previous_" + field] = entry.get(field)
                prefs["_stage_plugin"] = new
            removed = set(old.get("skills", {})) - set(new.get("skills", {}))
            lost = {server_id(key, n) for n in set(old.get("servers", {})) - set(new.get("servers", {}))}
            for other in snap.plugins:
                if other["id"] != key and (
                    removed.intersection(other.get("skill_refs", []))
                    or lost.intersection(other.get("mcp_refs", []))
                ):
                    raise StudyError("请先解除插件依赖：" + other["id"], 409)
            for name in removed:
                prefs["skills"].pop(name, None)
            for name, server in old.get("servers", {}).items():
                if server != new.get("servers", {}).get(name):
                    drop_grants(prefs, server_id(key, name))
            if op == "delete":
                for sid in list(prefs.get("permissions", {})) + list(prefs.get("credentials", {})):
                    if sid.startswith(key + "__"):
                        drop_grants(prefs, sid)
            else:
                prefs["_validate_plugin"] = key
            return None, None

        snap = self.registry.change_extensions(version, change)
        return dict(version=snap.version, plugins=list(snap.plugins))


class PluginImports(PreviewTickets):
    def __init__(self, manager, reader, cache):
        super().__init__(cache)
        self.manager, self.reader = manager, reader

    def preview(self, files=None, url="", token="", root=None, target=None):
        try:
            data = self._get(token, "tree") if token else self.reader.read(files, url)
            if token:
                target = data.get("target")
            decoded = self.reader.decode(data, root)
            if token:
                self.cancel(token)
            info = {k: data.get(k) for k in ("source", "origin", "sha", "ignored")}
            if "choices" in decoded:
                return dict(**info, **decoded, token=self._put("tree", {**data, "target": target}))
            snap = self.manager.registry.snapshot()
            doc = decoded["doc"]
            if target:
                require(not find(snap, target)["builtin"], "内置插件不接受外部更新。")
                if decoded.get("loose"):
                    doc.update(id=target, name=target)
                require(doc["id"] == target, "更新包与当前插件 ID 不一致。")
            conflicts = [
                n
                for n in doc["skills"]
                if n in snap.skills and snap.skills[n]["origin"] != "plugin:" + str(target)
            ]
            missing = [n for n in doc["skill_refs"] if n not in snap.skills] + [
                n for n in doc["mcp_refs"] if n not in snap.mcp
            ]
            payload = dict(**decoded, **info, target=target, version=snap.version)
            return dict(
                **payload,
                conflicts=conflicts,
                missing=missing,
                existing=snap.plugin_docs.get(target),
                token=self._put("package", payload),
            )
        except StudyError:
            raise
        except Exception:
            raise StudyError("无法读取插件。请检查插件清单、资源文件、压缩格式或 GitHub 地址。") from None

    def check(self, key):
        row = self.manager.detail(key)["plugin"]
        require(row.get("source"), "请重新选择本地插件文件。")
        return self.preview(url=row["source"], target=key, root=row.get("root"))

    def confirm(self, token, version, key, selected=None, rename=None):
        data = self._get(token, "package")
        require(data["version"] == version, "配置已变化，请重新预览。")
        doc = data["doc"]
        old_id = doc["id"]
        doc["id"] = safe_name(key)
        if doc["name"] == old_id:
            doc["name"] = key
        if selected is not None:
            require(
                data.get("loose") and selected and set(selected) <= doc["skills"].keys(),
                "请选择仓库内的 Skill。",
            )
            doc["skills"] = {n: doc["skills"][n] for n in selected}
        for name, new in (rename or {}).items():
            if name not in doc["skills"]:
                continue
            if new == name:
                doc["skill_refs"].append(name)
                doc["skills"].pop(name)
            else:
                require(new not in doc["skills"], "Skill 名称重复。")
                doc["skills"][safe_name(new)] = doc["skills"].pop(name)
        target = data.get("target")
        result = self.manager.update(
            version,
            "upgrade" if target else "create",
            target or key,
            data=doc,
            origin=data["origin"],
            source=data.get("source"),
            root=data.get("root"),
        )
        self.cancel(token)
        return result


class PluginPermissions:
    def __init__(self, registry, inspect, encrypt):
        self.registry, self.inspect, self.encrypt = registry, inspect, encrypt

    def get(self, name):
        server = self.registry.snapshot().mcp.get(name)
        require(server and server.get("plugin"), "只支持插件自带的 MCP 服务。")
        return server

    def review(self, name):
        server = self.get(name)
        review = self.inspect(server)
        return dict(
            review=review,
            fingerprint=digest(review),
            authorized=server["authorized"],
            approved=server["approved"],
            configured=bool(server.get("credential")),
        )

    def update(self, name, version, op, *, tools=None, fingerprint="", token=""):
        def change(prefs):
            server = self.get(name)
            if op == "authorize":
                require(digest(self.inspect(server)) == fingerprint, "审核内容已变化，请重新查看。")
                require(
                    tools and set(tools) <= set(server["tools"]) and len(set(tools)) == len(tools),
                    "请勾选允许使用的工具。",
                )
                prefs.setdefault("permissions", {})[name] = dict(
                    fingerprint=fingerprint, identity=server["identity"], tools=tools
                )
                prefs["mcp"][name] = True
            elif op == "credential":
                require(server.get("auth") == "bearer", "本服务无需 Bearer 凭据。")
                creds = prefs.setdefault("credentials", {})
                if token:
                    require(len(token) <= 4096 and all(32 < ord(c) < 127 for c in token), "Token 格式无效。")
                    creds[name] = dict(identity=server["identity"], cipher=self.encrypt(token))
                else:
                    creds.pop(name, None)
            else:
                drop_grants(prefs, name)
            return None, None

        return dict(version=self.registry.change_extensions(version, change).version)
