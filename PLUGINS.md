# StudyPage 插件使用与开发

插件是全局学习能力包。它能携带 Skill、参考资料、功能补充提示词及 MCP 连接声明，也能引用已有资源。插件不会直接执行仓库中的 Python 或前端代码。

## 快速体验

1. 运行 `start.cmd`。已经运行旧版本时，先关闭旧服务再重新启动。
2. 在「设置 → 插件管理 → 导入插件」选择本地文件夹 [examples/plugins/learning-check](examples/plugins/learning-check)，点击「读取预览」。
3. 检查自测指令和问答补充规则，确认安装。打开插件详情中的启用开关。插件对所有课程生效。
4. 在真实 AI 模式的主对话输入 `\quick-check`，按 Tab，再输入「根据本页内容出一道自测题」。也可以从「＋ → 工具」选择。Skill 默认仅手动，可在 Skills 页修改。示例不需要新 MCP 服务。安装和浏览无需模型密钥。
5. 在「设置 → 提示词管理 → 课程问答」展开「插件补充提示词」，查看当前有序的规则。停用后新请求不再使用这些规则。

## 管理

- **新建**：在概览填 ID、版本和简介，分别添加 Skill、MCP 或补充提示词。英文 ID 只允许小写字母、数字和单个连接符，创建后固定。版本采用 x.y.z。
- **自带与引用**：自带资源跟随插件版本；引用只记录依赖，不拥有、开启或修改资源。复制现有 Skill 时需填写新的唯一 ID。引用的提供方停用会使依赖方不可用；恢复提供方后按原来的启停设置恢复。先解除其他插件的依赖才能移除被引用的资源。
- **导入**：文件夹、ZIP 或公开 GitHub 仓库、目录、清单链接。多插件仓库先选择目录。没有清单时，从一个或多个 SKILL.md 生成插件，可勾选子集。遇到同名 Skill 时更名或改为引用。GitHub 预览锁定提交，不在确认时重新下载。预览 15 分钟后失效。
- **更新**：GitHub 来源点击「检查更新」，本地来源选择「从文件更新」。核对资源和权限差异后再确认；如有本地修改需确认替换。更新失败保留原版。设置中可回退至上一份已保存版本。没有后台自动更新。
- **导出**：下载标准 ZIP。只包含自带资源和引用声明。不会导出授权、保存在本机的 Token 和运行缓存；本机绝对程序路径、参数路径将替换为 `{local-path}`，接收方应在编辑器中填写实际路径。请勿将任何密钥写入指令、参数或参考文件。
- **停用与卸载**：停用不删除内容。内置插件允许还原，用户插件允许卸载。确认卸载会清理插件自有资源、凭据和授权，保留旧消息标签。要保留修改请先导出。

## 文件格式

复制 [示例清单](examples/plugins/learning-check/plugin.yaml) 作为模板。UTF-8 编码，单包最多 512 个文件、10 MB；单个 Skill 最多 32 个 Markdown 文件、1 MB，指令最多 20,000 字符。不要使用文件链接、绝对资源路径、路径跳转或加密 ZIP。

```yaml
schema_version: 2
id: math-assistant
name: math-assistant
version: 1.0.0
author: Example
description: 公式推导与数学术语辅助
skills:
  bundled: [formula-derivation]
  references: [course-concepts]
mcp:
  bundled: [math-tools]
  references: [terminology]
prompts:
  ask: prompts/ask.md
  explain: prompts/explain.md
```

- `skills/formula-derivation/SKILL.md` 的 front matter 需要 name 和 description，name 必须与目录一致。参考文档放在同一目录下，例如 `references/example.md`。每轮仅加载当前允许的 Skill。
- `prompts/` 中可使用 ask、translate、explain、explain_detail、summary、course_overview 和 study_plan 七种功能。每种每插件最多 4,000 字符，仍需满足当前模型的总预算。只加载本次功能的规则。通用与功能规则优先，插件顺序在「插件详情 → 设置」调整，靠前者优先。之后才追加手动 Skill。生成器使用各自的独立模板。修改相关规则后，旧概况和计划提示更新，不自动发送模型请求。
- `mcp/servers.json` 只声明连接，不分发程序。下面两项是独立示例；实际只需填写清单中列出的服务。工具名最终为 `插件ID__服务ID_工具名`，总长不超过 64 字符。

```json
{
  "servers": {
    "math-tools": {
      "transport": "stdio",
      "command": "{local-path}",
      "args": ["{local-path}"],
      "tools": ["lookup_term"]
    },
    "remote": {
      "transport": "http",
      "url": "https://example.org/mcp",
      "auth": "bearer",
      "tools": ["lookup"]
    }
  }
}
```

## MCP 授权与测试

新服务默认未授权。导入、编辑和启用插件不会批准服务。通过「插件详情 → MCP」或「设置 → MCP 管理」逐项审核服务，勾选允许的工具。授权并启用后，课程问答可能为了工具发现而直接启动服务。只有通过白名单、授权且被实际发现的工具能供模型使用。翻译、划词解释及生成器不新增这些工具。

- **本地**：如需测试本项目的示例，程序选择项目下 `.venv\Scripts\python.exe` 的完整路径，第一个参数填写 `examples\terminology_mcp.py` 的完整路径。每行一个参数，不额外包引号。只使用预先安装好的程序，不能直接填写 shell、内联脚本或自动安装命令。检查显示的实际程序、参数及指纹。程序在当前用户权限下执行，工具白名单并非进程沙箱；只授权信任的程序。程序或入口文件变化后需重新授权。
- **远程**：使用公网 HTTPS Streamable HTTP 地址，禁止内网、本机和重定向。认证选择 none 或 bearer。Token 单独填写，使用 Windows 当前用户 DPAPI 加密，不能通过管理接口读回。服务会收到工具参数，可能包含课程信息。
- **测试连接**：实际启动或连接服务，超时 15 秒，只发现工具，不调用业务工具或模型。需要立即阻止后续使用时选择「撤销授权」，会同时清除该服务本机凭据。已经开始的外部调用不会被追溯撤销。

## 存储与验证

项目预置插件在 `plugins/`。原有 v1 清单仍可加载；仅旧版受信任的项目配置可声明 profiles 覆盖。用户安装包与内置覆盖副本按内容哈希保存在 `data/extensions/plugins/` 和 `data/extensions/plugin-overrides/`。启停、优先级、版本索引、授权和加密凭据在同一个本地 `preferences.json` 中原子提交。临时预览位于项目缓存。上述用户数据不进入 Git。

后端测试：`.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_plugins.py`。浏览器测试仅在单独启动 `tests/browser_server.py` 后运行 `node tests/browser_plugins.cjs`，使用端口 8002 的隔离数据和本地 Playwright。
