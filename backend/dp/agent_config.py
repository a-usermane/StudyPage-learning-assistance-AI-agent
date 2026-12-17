"""Validated immutable-per-run configuration and declarative plugin discovery."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from threading import RLock
import yaml
from dotenv import dotenv_values
from backend.domain.plugin_resolver import resolve, compose, append_prompts
from backend.dp.plugin_security import protect
from backend.dp.extensions import LocalExtensions, apply_preferences
from backend.domain.models import StudyError
from backend.domain.agent import ConfigSnapshot
from backend.domain.learning_actions import ACTIONS, LearningAction, WORKFLOWS, COURSE_GENERATORS
from backend.dp.tool_registry import BUILTINS


SYSTEM_PROMPTS = {"base": "prompts/base.md", "skill_routing": "prompts/skill-routing.md"}


class LocalProfileRegistry:
    def __init__(self, root, workflows=None, tools=None, adapters=None, extension_dir=None):
        self.root = Path(root).resolve()
        self.extensions = LocalExtensions(extension_dir or self.root / "data/extensions")
        self.workflows = set(workflows or WORKFLOWS.values())
        self.tools = set(BUILTINS) | set(tools or ())
        self.adapters = set(adapters or {"openai_compatible"})
        self.current = None
        self.last_error = None
        self._lock = RLock()
        self.reload()

    def path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise StudyError("配置引用的路径必须位于项目目录内。")
        return path

    def read(self, relative):
        return self.path(relative).read_text(encoding="utf-8")

    def snapshot(self):
        # Do not expose a live mutable configuration to callers.
        return deepcopy(self.current)

    def default_plugin(self, key):
        return self.extensions.plugins.discover(self.path('plugins'), {})[key]['doc']

    def read_revision(self, key, entry):
        return self.extensions.plugins.read(key, entry)

    def reload(self):
        with self._lock:
            return self._reload()

    def _reload(self):
        try:
            candidate = self._load()
        except Exception as exc:
            self.last_error = "配置无效，请检查 YAML、路径、模型预算和工具名称。"
            if isinstance(exc, StudyError):
                raise
            raise StudyError(self.last_error) from exc
        self.current = candidate
        self.last_error = None
        return self.status()

    def local_key(self, env_name):
        return os.environ.get(env_name) or dotenv_values(self.path(".env.local")).get(env_name) or ""

    def save_api_key(self, model_id, api_key, *, connection_env=None):
        """Validate before atomically updating only the selected local credential."""
        with self._lock:
            model = self.current.models.get(model_id)
            if model is None and not connection_env:
                raise StudyError("请选择有效的模型配置。")
            env_name = connection_env or model.get("api_key_env", "STUDY_API_KEY")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
                raise StudyError("密钥环境变量名称无效，请检查模型配置。")
            if os.environ.get(env_name):
                raise StudyError("该模型正在使用系统环境变量中的密钥，请先移除该环境变量再通过页面保存。")
            api_key = api_key.strip()
            if not api_key or len(api_key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in api_key):
                raise StudyError("请输入有效的 API Key，不包含空格或换行。")
            target = self.path(".env.local")
            previous = target.read_text(encoding="utf-8") if target.exists() else ""
            secrets = dict(dotenv_values(target))
            secrets[env_name] = api_key
            try:
                candidate = self._load(secrets)
            except StudyError:
                raise
            except Exception:
                raise StudyError("本地配置无效，请修复配置后再保存密钥；原密钥未更改。") from None
            # Single-quoted dotenv values preserve dollar signs and other key characters.
            quoted = api_key.replace("\\", "\\\\").replace("'", "\\'")
            entry = env_name + "='" + quoted + "'"
            pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(env_name) + r"\s*=.*$")
            lines = [line for line in previous.splitlines() if not pattern.match(line)]
            content = "\n".join([*lines, entry]) + "\n"
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, prefix=".env.", suffix=".tmp", delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
            except OSError:
                raise StudyError("密钥保存失败，请检查项目目录的写入权限。") from None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self.current = candidate
            self.last_error = None
            return self.status()

    def prompt_settings(self):
        with self._lock:
            return {"version": self.current.version, "prompts": dict(self.current.originals), "supplements": deepcopy(self.current.supplements)}

    def save_prompt(self, prompt_id, content, expected_version):
        """Validate a new snapshot before replacing a registered prompt file."""
        with self._lock:
            if prompt_id not in self.current.prompts:
                raise StudyError("提示词类型无效。")
            if expected_version != self.current.version:
                raise StudyError("配置已更新，请重新载入提示词后再保存。", 409)
            if not isinstance(content, str) or not content.strip() or len(content) > 20000 or "\x00" in content:
                raise StudyError("提示词不能为空，且不能超过 20,000 个字符。")
            relative = SYSTEM_PROMPTS.get(prompt_id) or self.current.profiles[prompt_id]["prompt"]
            target = self.path(relative)
            if not target.is_relative_to(self.path("prompts")) or target.suffix != ".md":
                raise StudyError("仅允许编辑 prompts 目录中的 Markdown 提示词。")
            try:
                if target.read_text(encoding="utf-8") != self.current.originals[prompt_id]:
                    raise StudyError("该提示词已在本地文件中修改，请先重载本地配置再重新载入提示词。", 409)
                candidate = self._load(prompt_overrides={target: content})
                self._check_budget(candidate)
                new_relative = SYSTEM_PROMPTS.get(prompt_id) or candidate.profiles[prompt_id]["prompt"]
                if self.path(new_relative) != target:
                    raise StudyError("提示词配置路径已更改，请先重载本地配置。", 409)
            except StudyError:
                raise
            except Exception:
                raise StudyError("本地配置无效，请修复后再保存；原提示词未更改。") from None
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=target.parent, prefix=".prompt-", suffix=".tmp", delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
            except OSError:
                raise StudyError("提示词保存失败，请检查本地文件权限；原提示词未更改。") from None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self.current = candidate
            self.last_error = None
            return self.prompt_settings()

    def _check_budget(self, candidate):
        before = {row['id']:row.get('error') for row in self.current.plugins}
        for row in candidate.plugins:
            error = row.get('error','')
            if '超过上下文预算' in error and error != before.get(row['id']):
                raise StudyError(error,409)
        return candidate

    def change_extensions(self, version, change):
        with self._lock:
            try:
                prefs = self.extensions.preferences()
                if version != self.current.version or self._load(preferences=prefs).version != version:
                    raise StudyError("配置已更改，请重新载入再保存。", 409)
                self.current = self.extensions.commit(prefs, change, lambda p: self._check_budget(self._load(preferences=p)))
                self.last_error = None
                return self.snapshot()
            except StudyError:
                raise
            except Exception:
                raise StudyError("无法保存扩展，请检查本地配置和目录权限。") from None

    def _load(self, local_secrets=None, prompt_overrides=None, preferences=None):
        model_config = yaml.safe_load(self.read("config/models.yaml"))
        agents = yaml.safe_load(self.read("config/agents.yaml"))
        mcp = json.loads(self.read("config/mcp.json")).get("servers", {})
        mode = model_config.get("mode", "demo")
        if mode not in {"demo", "live"}:
            raise StudyError("mode 必须为 demo 或 live。")
        secrets = dotenv_values(self.path(".env.local")) if local_secrets is None else local_secrets
        models = deepcopy(model_config["models"])
        for key, model in models.items():
            if model.get('adapter') not in self.adapters or not model.get('model'):
                raise StudyError("模型名称为空或引用未注册的适配器。")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                raise StudyError("模型配置名称无效。")
            budget, window = int(model.get("context_budget", 16384)), int(model.get("context_window", 16384))
            output = int(model.get("output_tokens", 2048))
            if not 1024 <= budget <= window or not 128 <= output < budget // 2:
                raise StudyError("上下文预算必须在模型窗口内，且输出预算小于总预算的一半。")
            model.update(context_budget=budget, context_window=window, output_tokens=output)
            if not model.get("base_url", "").startswith(("http://", "https://")):
                raise StudyError("模型 base_url 必须是 HTTP 或 HTTPS 地址。")
            env_name = model.get("api_key_env", "STUDY_API_KEY")
            model["api_key"] = os.environ.get(env_name) or secrets.get(env_name) or ""
            model["key_source"] = "environment" if os.environ.get(env_name) else "local" if secrets.get(env_name) else "none"
        prefs = preferences if preferences is not None else self.extensions.preferences()
        skills = self.extensions.load(self.path("skills"), prefs)
        defaults = agents.get("defaults", {})
        profiles = {name: {**defaults, **value} for name, value in agents["profiles"].items()}
        def validate(trial):
            self._validate_profiles(trial, models, skills, mcp)
            for profile in trial.values():
                self.read(profile['prompt'])
        items = self.extensions.plugins.discover(self.path('plugins'), prefs)
        def prompt_text(relative):
            path = self.path(relative)
            if prompt_overrides and path in prompt_overrides:
                return prompt_overrides[path]
            return self.read(relative)
        system_prompts = {name: prompt_text(path) for name, path in SYSTEM_PROMPTS.items()}
        routing = system_prompts["skill_routing"]
        if not routing.strip() or len(routing) > 20000 or "\x00" in routing:
            raise StudyError("Skill 调度提示词不能为空，且不能超过 20,000 个字符。")
        def validate_prompts(trial, active):
            texts = dict(system_prompts)
            texts.update({k:prompt_text(v['prompt']) for k,v in trial.items()})
            append_prompts(active, texts, trial, models)
        plugins, docs, grants, claimed = resolve(items, prefs, skills, mcp, profiles, validate, protect, validate_prompts)
        for name in COURSE_GENERATORS & profiles.keys():
            if 'model' not in agents['profiles'][name] and name not in claimed:
                profiles[name]['model'] = profiles['ask']['model']
        enabled_skills, enabled_mcp = grants['skills'], grants['mcp']
        self._validate_profiles(profiles, models, skills, mcp)
        apply_preferences(skills, profiles, mcp, plugins, prefs, enabled_skills, enabled_mcp)
        prompts = dict(system_prompts)
        for name, profile in profiles.items():
            prompts[name] = prompt_text(profile["prompt"])
            if name in ACTIONS:
                profiles[name] = ACTIONS[name].context.restrict_profile(profile)
        for name, server in mcp.items():
            if server.get("transport") not in {"stdio", "http"}:
                raise StudyError("MCP transport 只能为 stdio 或 http。")
            if server["transport"] == "http" and not server.get("url", "").startswith(("https://", "http://")):
                raise StudyError("MCP URL 无效。")
            if server["transport"] == "stdio" and not server.get("plugin"):
                server["command"] = server["command"].replace("{python}", sys.executable).replace("{root}", str(self.root))
                server["args"] = [a.replace("{root}", str(self.root)) for a in server.get("args", [])]
            if not isinstance(server.get("tools"), list) or not server["tools"]:
                raise StudyError("MCP 必须配置明确的只读工具白名单。")
        originals = dict(prompts)
        supplements = compose(plugins, docs, prompts, profiles, models, mcp, skills)
        payload = {"preferences": prefs, "models": model_config, "profiles": profiles, "prompts": prompts, "skills": skills, "mcp": mcp, "plugins": plugins}
        version = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        return ConfigSnapshot(version, mode, models, profiles, prompts, skills, mcp, tuple(plugins), docs, supplements, originals)

    def _validate_profiles(self, profiles, models, skills, mcp):
        required = set(LearningAction)
        if not required <= set(profiles) or set(profiles) - required - COURSE_GENERATORS:
            raise StudyError('功能配置缺失或含未注册的功能。')
        for name, profile in profiles.items():
            workflow = profile.get('workflow')
            allowed = {WORKFLOWS[name]}
            if name not in COURSE_GENERATORS:
                allowed &= self.workflows
                if not ACTIONS[name].context.direct:
                    allowed |= self.workflows - set(WORKFLOWS.values())
            if profile.get("model") not in models or workflow not in allowed:
                raise StudyError("功能引用了未注册的模型或工作流。")
            if set(mcp) & self.tools or len(profile.get("tools", [])) != len(set(profile.get("tools", []))):
                raise StudyError("工具或 MCP 名称冲突。")
            if set(profile.get("tools", [])) - self.tools - set(mcp) or set(profile.get("skills", [])) - set(skills):
                raise StudyError("功能引用了不存在的工具或 Skill。")
            for key, maximum in (("timeout", 1800 if name in COURSE_GENERATORS else 300), ("max_tool_calls", 20), ("max_steps", 60)):
                if not 1 <= int(profile.get(key, 0)) <= maximum:
                    raise StudyError("运行超时、工具次数或步数限制无效。")

        for name in COURSE_GENERATORS & profiles.keys():
            if not 1 <= int(profiles[name].get('max_model_calls', 30)) <= 200:
                raise StudyError('课程生成任务的模型调用上限必须介于 1 和 200 之间。')

    def status(self):
        value = self.current
        return {"mode": value.mode, "version": value.version, "config_error": self.last_error,
                "profiles": {n: {"workflow": p["workflow"], "model": p["model"], "tools": p.get("tools", []), "skills": p.get("skills", [])} for n,p in value.profiles.items()},
                "models": {n: {"model": m["model"], "configured": bool(m["api_key"]), "key_source": m["key_source"]} for n,m in value.models.items()},
                "plugins": list(value.plugins),
                "mcp": {n: {"enabled": m["enabled"], "tools": m["tools"]} for n,m in value.mcp.items()}}
