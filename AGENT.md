# StudyPage Agent：配置、运行与扩展

## 接入真实模型

推荐使用「设置 → 模型与 API」管理连接。火山方舟、DeepSeek、OpenAI 和通用兼容接口使用 Chat Completions；OpenAI 还可以在模型高级选项里选择 Responses。Claude 使用原生 Messages，Gemini 使用原生 Gemini API。模型 ID 和支持的推理档位按具体模型判断；未知档位不发送。可选参数被明确拒绝时才允许一次兼容重试，流已输出后不会重发。设置的档位不等同于接口确认的实际推理量。

首次启动自动将数据库升级到 v9，升级前备份到 data/backups/models-v9/library.db。应用设置和课程偏好保存在 library.db 的 model_settings 表；密钥只从进程环境或 .env.local 获取。旧 YAML 连接在界面编辑后会优先使用本地覆盖配置。删除连接不会删除历史账目。调用账本 model_calls 不保存问题、回复、密钥或完整请求体。

输入框圆环显示当前预计输入除以应用预算减输出预留，包含对话、提示词、选区或当前资料及工具开销。工具和正文估算存在误差，运行时按每轮实际组装的请求重新计算，模型服务返回的用量用于记账。历史压缩不删除聊天记录。

统计页按本机日期聚合。单次提问可能包含多个模型调用。缓存与推理 Token 不再重复加到总量；优先采用接口明确返回且有币种的单次费用，其他按本次单价估算，缺单价不计价。取消和异常可能缺少终端用量，未计价不代表免费。历史汇总只导入原来记录了完整输入和输出用量的请求。

以下是使用配置文件接入的方式：

1. 将 .env.example 复制为 .env.local，填写 STUDY_API_KEY。文件被 Git 忽略，不发送给浏览器。进程环境变量优先。
2. 编辑 config/models.yaml：填写厂商提供的 base_url（通常以 /v1 结尾）和准确模型 ID，将 mode 改为 live。不要把密钥写进 YAML。
3. 依据实际模型窗口填写 context_window、context_budget 和 output_tokens。默认总预算 16,384，输出 2,048；估算包含消息与工具定义，无需下载 tokenizer。很长的中文选区可能需缩小或提高预算。
4. 运行 start.cmd，或到设置页点击“重载本地配置”。设置页可跟随文件配置，也可显式选择演示或真实 AI；显式选择会被浏览器记住。
5. 可点击“测试模型连接”，分别测试普通回答、强制工具调用和流式输出。它会调用真实 API，可能产生少量费用；普通启动不会自动调用；真实模式下新课程首批上传结束会自动尝试生成课程概况。

真实请求失败会显示错误，不会切换成演示成功。不同厂商的工具调用、流式和参数兼容性需实测。未提供真实密钥时自动化测试使用模拟模型，无法证明某个厂商的问答质量。

原文件与会话保存在本地。真实模型会收到选区、检索片段、必要历史和 Skill 指令；不会把原文件上传到托管文件搜索服务。阅读与演示模式可离线运行。

## 提示词与流程

prompts/base.md 是通用规则；课程问答、翻译、简短解释、详细解释和当前页总结各有独立模板。课程概况使用 prompts/course-overview.md 独立模板。修改后重载配置，新请求使用新版本，进行中的请求保留旧快照。无效配置保留旧版本并显示错误。

config/agents.yaml 支持选择模型、提示词、已注册流程、工具白名单和 Skill。默认超时 120 秒、最多 6 次业务工具调用、24 个图执行步骤；模型调用另有限制。严格流程由注册模块实现，YAML 不执行任意代码。

主对话按课程共享；历史压缩不删除页面记录，旧工具调用与结果保持配对，但旧工具正文省略。历史摘要只作为参考数据。翻译、简短解释和详细解释各有独立选区会话；演示历史不进入真实模型记忆。

- 课程问答：问题、可选选区／来源、最多 3,000 字符的当前页资料及课程对话历史。检索优先当前文件，必要时扩展到同课程。
- 翻译：选区、可靠匹配的邻文（最多 800 字符）及课程概况；追问最多补上上一条翻译偏好及译文。不传整页，也不调用工具、MCP 或 Skill。
- 简短解释：选区、最多 1,200 字符邻文、课程概况及最近一轮；详细解释独立保留最近两轮，邻文最多 2,000 字符。两者只开放资料搜索、读页；只有详细解释可额外加载配置的教学 Skill。文件选区限当前文件，消息选区可查同课程。
- 当前页总结：只发送页码、最多 3,000 字符的提取正文及覆盖情况。结果仍显示在对话区，不读写课程 Agent 记忆；正文截断时界面显示“根据本页已读取片段总结”。

问答、划词、压缩和分批生成共用本地消息估算函数。概况和计划另留结构化输出余量。自动候选简介最多占输入预算的六分之一。长会话先压缩，仍超限时按轮精简旧历史、自动目录、课程概况、邻文和资料。当前问题、手动 Skill 和选区不截断，无法容纳时返回错误。

主会话按课程和运行模式隔离。library.db 保存会话、资料版本、业务记录及成功回复的运行摘要，checkpoints.db 保存临时运行状态。v8 迁移先备份，旧文件夹会话按最近成功保存时间恢复，保留原始记录。切换资料版本或快照时清除旧工具结果、内部卸载文件及失效引用，历史内容只作对话背景。失败、取消不提交半完成消息，重启后未完成运行标记为中断。

首次启动进行 v2 迁移，备份到 data/backups/agent-v2/library.db，并补建旧资料索引。重复启动不会重复备份，不修改原文件。备份整个项目数据前先停止服务。

## Skill、MCP 和插件

内置的知识点讲解、公式推导、习题分析分别位于 `skills/course-concepts`、`skills/formula-derivation`、`skills/problem-solving`。每个文件夹独立：SKILL.md 顶部用 name 和 description 定义名称与适用场景，metadata.display_name 可选（兼容旧版顶层 display_name），正文只用相对路径指向自己的参考文件。复制到其他兼容软件时保留文件夹结构。模型只拥有虚拟状态的只读文件工具，没有通用磁盘访问、脚本执行、资料写入和自动委派。

### 调用和管理

在「设置 → Skill 管理」中切换调用模式。「自动＋手动」允许主对话（含学习计划讲解）按需发现，也可以使用 `\` 或工具面板指定；「仅手动」不出现在自动发现列表；「停用」对所有功能生效。所属插件停用时，相关资源不可用。详细解释只可自动使用知识点讲解和公式推导，保持选区、篇幅和检索限制。

SkillInvocationService 依据配置快照确定手动列表和其余自动候选。仅有可用方法时追加 `prompts/skill-routing.md`。SkillWorkspace 依次放入手动指令和候选目录（名称、简介与路径），不重复注入框架默认目录。Deep Agents 在原有模型循环中按需通过 read_file 读取候选 SKILL.md 或任一已授权方法的参考资料，目录为 `/skills/<id>/`。手动指令优先，辅助方法只补充相关步骤。候选缺失时按原任务继续；手动选择不可用或指令超出预算时明确报错。重试沿用原选择；新请求使用已保存的新版本。

支持选择单个 UTF-8 的 SKILL.md、包含一份 Skill 的本地文件夹或 ZIP，也可输入公开 GitHub 仓库、目录或 SKILL.md 链接。GitHub 通过官方 API 固定到提交；多份 Skill 时先选择目录。仓库树过大、请求限流或离线时可改用本地导入。确认前核对完整指令、来源和忽略项。只保留 Markdown，依赖脚本的流程无法直接执行。最多 32 个 Markdown 文件、总计 1 MB、主指令最多 20,000 字符。名称冲突请更换标识符。预览票据有效期 15 分钟。

示例文件：

```markdown
---
name: concept-check
display_name: 概念检查
description: 用户学习完一个课程概念后，检查能否说清它的适用条件。
---
根据用户刚提到的概念和课程资料，只提出一道辨析题，先不揭晓答案。
```

`data/extensions/preferences.json` 指向当前版本。自定义内容保存在其同级的 skills 目录，内置项的本地修改保存在 overrides，可还原。删除自定义项不会更改已保存的对话标签。项目内置文件仍通过 skills 目录提供。管理界面保存时校验配置版本；冲突时重载后再修改。

接口：GET /api/agent/skills 返回目录及版本；主对话 runs 请求可带 `"skill_ids":["course-concepts"]`，SSE 的 skill 事件提供来源、标识符、名称、描述和内容版本。管理写请求携带 expected_version。导入先 POST /api/agent/skill-imports/preview（multipart），再用预览 token、id、expected_version 确认。连接测试仅发现工具，不调用模型或业务工具。

验证：运行 `tests/browser_server.py` 后执行 `node tests/browser_skills.cjs`；使用项目的 Edge 和 Playwright 测试环境。后端 `test_extensions.py` 使用模拟 GitHub 响应和临时数据目录，`test_agent.py` 使用模拟模型检查 Skill 隔离和顺序。

### MCP 和插件

用户插件通过「设置 → 插件管理」安装和管理，参见 [插件格式、使用及安全边界](PLUGINS.md)。以下 `profiles` 覆盖仅适用于旧版受信任的项目配置，导入插件不允许修改工作流。用户安装的 MCP 必须逐项授权。

config/mcp.json 支持本地 stdio 和远程 HTTP。{python} 替换为项目解释器，{root} 替换为项目根目录。示例 examples/terminology_mcp.py 是离线、只读的术语工具。每次连接和调用最多 15 秒，会在请求结束时关闭会话和子进程。

MCP 必须指定工具白名单；白名单应只包含你确认只读的工具。程序无法证明任意第三方 MCP 服务没有副作用。密钥不会作为工具参数交给 MCP。修改连接后重载配置，新请求使用新设置。

academic-helper 使用 v2 清单，仅引用三个内置 Skill 和 terminology，不拥有它们。示例插件和术语服务默认关闭。启用术语服务后，内存缓存工具描述 5 分钟。配置变化和手动测试会重新发现，调用时仍校验授权，每次调用独立建立和关闭连接。

## 开发扩展

- domain 定义 AgentRequest、RunEvent、RunContext 和端口；不引用框架类型。
- service 负责课程隔离、上下文选择、引用校验、并发与取消、结果保存。
- dp 实现模型、框架、检索、配置、存储和 MCP；api 仅处理请求及 SSE。
- 新模型：在 RegisteredModelGateway.register 注册工厂，再把适配器名称交给 LocalProfileRegistry 校验。
- 新流程：在 LearningRuntime.register 注册异步事件生成器，配置 workflow 选择该名称。直接流程和 Deep Agents 流程使用相同服务边界。
- 新工具通过 runtime.tools.register 注册工厂。工厂接收课程绑定的 RunContext。工具名称必须与注册名一致，在创建配置注册表前完成注册。运行中间件统一统计本地业务工具调用次数，工具自身负责遵守资料范围。
- 替换检索：实现 Retriever 接口。当前使用 FTS5、trigram 和短词查询；没有 embedding 或向量数据库，跨语言匹配由 Agent 改写关键词改善。

配置重载会验证模型、预算、流程、工具、插件和路径，状态接口不返回密钥。所有框架版本已锁定；升级后应运行工具白名单和真实工具循环测试。

## 接口

- POST /api/courses/{id}/agent/runs：字段为 action、question、可选 document_id/page_start/page_end/selected_text、session_id、persist、mode。主对话 persist=true，弹窗 persist=false。
- SSE 返回 start、stage、tool、skill、delta、citations、done、error、cancelled。tool 事件标明 running、success 或 error。done 与助手消息可带 run_summary，其中只记录计数、步骤名、耗时及可用性，不记录调用参数和正文。run ID 在 start 中返回；done 为最终、经过来源校验的完整答案，应替换前端增量文本。
- POST /api/courses/{id}/agent/runs/{run_id}/cancel：停止运行。
- POST /api/courses/{id}/agent/runs/{run_id}/transfer：复制完成回复到主对话，不重新生成；重复调用不重复写入。
- GET /api/agent/status：模式、模型是否配置、插件与 MCP 状态，不返回密钥。
- POST /api/agent/config/reload：验证并重载。
- POST /api/agent/diagnose：显式调用真实 API 检查兼容性，可能收费。

引用只接受本轮实际读取且仍存在的片段 ID。验证不代表模型答案一定正确。大页面可能只提供部分片段，回答应注明范围；无正文页不生成假总结。每次搜索最多 6 个片段，每次读页最多 3 页。

## 验证

运行 .venv/Scripts/python.exe -m unittest discover -s tests -v；运行 node --test tests/frontend_state.mjs tests/frontend_agent.mjs。

离线接口回归运行 .venv/Scripts/python.exe tests/offline_check.py，使用隔离的 .cache 数据并阻止外部网络。

可选浏览器测试：将 Playwright 库安装在 .cache/ui-test，使用现有 Edge，不另下载浏览器。运行 .venv/Scripts/python.exe tests/browser_server.py（8002，隔离数据、模拟模型），另一个终端运行 node tests/browser_agent.cjs。截图位于 .cache。正常启动始终使用 start.cmd，不能使用测试服务器。

### 在设置页编辑系统提示词

进入设置页的“提示词管理”栏目（`#/settings/prompts`），可按通用规则、学习功能、内容生成三组管理九份提示词。GET /api/agent/prompts 返回的 skill_routing 是独立系统模块；POST 到同一接口时传 prompt_id、content、expected_version。插件不能向 base 或 skill_routing 追加内容；修改调度提示词也不能改变调用权限。切换栏目保留未保存的草稿，刷新页面会重新读取已保存内容。保存后写入本地 Markdown 文件并立即重载，进行中的生成保持原版本。每份提示词最多 20,000 字符且不能为空。

划词后进入“解释”，默认给出简短定义。点击回复下方“详细解释”，将使用独立的 explain_detail 配置与 prompts/explain-detail.md 重新生成细致讲解，可包含一个小例子和符号说明；不会把简短解释的两句限制带入该会话。之后的追问与重试沿用详细解释；切换弹窗标签会保留当前结果，新选区恢复默认简短解释。详细解释可转入主对话，文件选区检索仅限该文件；消息选区可按需检索同课程资料。演示模式只返回明确标记的词典内容，不生成假详细回答。

“重新载入提示词”可撤销未保存的编辑；放弃编辑前会提示确认。若其他窗口保存过配置，或文件在编辑器中被修改，保存会提示冲突，避免覆盖新内容；外部文件修改需先重载本地配置，再重新载入提示词。工具权限和课程隔离仍由代码与配置控制。

### 在设置页保存 API Key

设置页的“AI API Key”区域支持选择模型配置、输入并保存密钥。密钥保存到项目内被 Git 忽略的 `.env.local`，不回显、不存入浏览器；保存后新请求立即使用新密钥，进行中的请求保持原配置。保存不会调用模型 API，也不会自动切换运行模式。

接口地址与模型名称仍在 `config/models.yaml` 配置。保存后可选择“真实 AI”，使用“测试模型连接”进行显式 API 测试。如果系统环境变量已经提供该模型的密钥，页面会提示先移除该变量，避免本地保存被环境变量覆盖。

## 通用选区来源与课程概况扩展

`TextOperationSource` 位于 domain。service/text_sources.py 校验归属、来源和字符位置并截取至多 2,000 字符的局部背景；消息/笔记不会递归展开关联记录或把整段聊天交给模型。前端 services/text-sources.js 提供来源注册表及阅读器和消息适配器。新增正文只需注册适配器，操作控制器不访问 PDF.js。前端偏移用 Unicode 码点，与 Python 一致。

Agent 运行接口增加 `source`，例如 `{"kind":"message","id":"记录ID","start":0,"end":3,"text_field":"content"}`；document 使用 id/page_start/page_end。selected_text 单独传入。旧 document_id/page_start/page_end 继续可用；新旧字段冲突会拒绝。笔记 UI、API 和 Agent 笔记搜索暂时停用；历史笔记和已保存的来源快照保留。

每轮在 service 固定概况版本；模型收到独立的系统提示词，以及区分任务和参考数据的 JSON；仅本课程背景可注入，补充说明不直接注入。恢复会话时移除历史请求背景，避免累积多个概况。消息/笔记及课程背景不是引用证据，原始资料仍需经专用工具读取和验证。

课程概况由 service/course_overview.py 协调，dp/overview_store.py 原子保存、版本比对与中断恢复，dp/overview_model.py 通过模型网关执行有预算的分批归纳与合并，不启用 Skill/MCP/自主工具。仅资料指纹、提示词和模型配置版本匹配的批次可复用。唯一内容文件是课程目录中的 context/course-overview.json，不另存 Markdown。

`config/agents.yaml` 的 course_overview 未显式指定模型时跟随课程问答模型；可修改模型、提示词、timeout（默认300秒，最多1800）及 max_model_calls（默认30，最多200）。单批输入保守估计不超过可用预算的一半；默认 JSON 解析与一次修复，可在支持的模型配置上显式填写 structured_output: json_schema。结构或长度校验失败不发布。

接口：

- GET/PUT `/api/courses/{id}/overview`：读取或版本化保存，PUT 必须带 expected_version。
- POST `/api/courses/{id}/overview/runs`：mode 可选 demo/live；initial=true 表示首批上传后的幂等尝试。
- GET `/api/courses/{id}/overview/runs/{run_id}`：任务阶段、覆盖及结果状态。
- POST `/api/courses/{id}/overview/runs/{run_id}/cancel`：停止任务并保留旧概况。

自动测试包含所有新来源、旧库迁移、SSE/API、概况版本冲突、无正文与缺密钥、取消超时、分批覆盖、缓存恢复及提示词保存。浏览器启动隔离的 tests/browser_server.py 后运行 `node tests/browser_text_tools.cjs`；它验证首批部分成功、自动尝试、手动编辑、消息划词、文件切换后来源不变、来源跳转和窄屏弹窗。

可选真实模型评估：` .venv/Scripts/python.exe scripts/evaluate_text_operations.py --live `。此命令会调用配置的 API、产生费用；默认不执行，自动化测试也不会运行它。合成课程及报告位于 `.cache/evaluations/<批次>/`，报告包含格式合规率、术语准确率和逐项原始结果，需人工复核。它不替换模型回答；失败后应修订提示词并复测。
