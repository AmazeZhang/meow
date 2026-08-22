# Meow 项目架构全解

> 面向零基础读者的完整导读，帮你从 0 到 1 理解 Meow 的每一个文件在做什么，以及它们如何组合成一个完整的 Coding Agent。

---

## 一句话概括

**Meow 是一个运行在终端里的本地 AI 编程助手。** 你在仓库根目录输入自然语言指令，它会自动读文件、写代码、跑命令，直到任务完成。类似 Claude Code / Cursor Agent，但只有 ~3000 行核心代码、零 npm 依赖。

---

## 总体架构

```
用户终端 (stdin/stdout)
    │
    ▼
┌──────────┐    ┌─────────────────────────────────────────────────────┐
│  cli.py  │───▶│                   core/engine.py                    │
│ (入口层) │    │              Meow 主循环 (ask → parse → run_tool)    │
└──────────┘    │                                                     │
                │   ┌────────────┐  ┌───────────┐  ┌──────────────┐  │
                │   │ core/      │  │ core/     │  │ core/        │  │
                │   │ state.py   │  │ context.py│  │ task_state.py│  │
                │   │ (会话状态) │  │ (Prompt   │  │ (运行状态机)│  │
                │   │            │  │  预算控制)│  │              │  │
                │   └────────────┘  └───────────┘  └──────────────┘  │
                └────────┬───────────────┬─────────────────┬─────────┘
                         │               │                 │
          ┌──────────────┼───────────────┼─────────────────┼────────────┐
          │              │               │                 │            │
    ┌─────▼────┐  ┌──────▼─────┐  ┌──────▼──────┐  ┌──────▼─────┐ ┌───▼───┐
    │ providers│  │  memory/   │  │   tools/    │  │  harness/  │ │sensors│
    │ (模型层) │  │ (记忆层)   │  │ (工具层)   │  │ (治理层)   │ │(嗅探) │
    └──────────┘  └────────────┘  └─────────────┘  └────────────┘ └───────┘
```

---

## 目录结构一览

```
meow/                       # 项目根目录
├── meow/                   # 核心 Python 包
│   ├── __init__.py         # 包入口，导出公共 API
│   ├── __main__.py         # python -m meow 的入口
│   ├── cli.py              # 命令行解析 & REPL 交互循环
│   ├── runtime.py          # 向后兼容的 Facade（仅 re-export）
│   ├── evaluator.py        # 离线基准测试评估器
│   │
│   ├── core/               # 🧠 核心引擎层
│   │   ├── engine.py       #   Meow 主类 & ask() 控制循环
│   │   ├── state.py        #   AgentStateMixin（会话、检查点、记忆管理）
│   │   ├── context.py      #   ContextManager（Prompt 组装 & 预算控制）
│   │   ├── task_state.py   #   TaskState（单次运行的状态机）
│   │   └── run_store.py    #   RunStore（运行工件落盘）
│   │
│   ├── providers/          # 🔌 模型连接层
│   │   ├── __init__.py     #   统一导出
│   │   ├── base.py         #   FakeModelClient（测试用脚本模型）
│   │   ├── openai.py       #   OpenAI / DeepSeek 兼容客户端
│   │   ├── anthropic.py    #   Anthropic 兼容客户端
│   │   ├── ollama.py       #   Ollama 本地模型客户端
│   │   └── utils.py        #   URL 规范化等工具
│   │
│   ├── memory/             # 💾 记忆层
│   │   ├── __init__.py     #   Facade 导出
│   │   ├── episodic.py     #   LayeredMemory（工作记忆 & 笔记）
│   │   ├── durable.py      #   DurableMemoryStore（持久记忆 → Markdown 文件）
│   │   └── retrieval.py    #   RAG 检索（关键词 + 标签 + 时间衰减 + 按文本去重）
│   │
│   ├── tools/              # 🔧 工具层
│   │   ├── __init__.py     #   自动注册所有工具模块
│   │   ├── base.py         #   工具注册器（@tool_runner 装饰器）
│   │   ├── fs.py           #   list_files / read_file / write_file / patch_file
│   │   ├── shell.py        #   run_shell（Shell 命令 + 危险命令拦截）
│   │   ├── search.py       #   search（rg 全文搜索）
│   │   └── delegate.py     #   delegate（子 Agent 委托）
│   │
│   ├── harness/            # 🛡️ 治理层
│   │   ├── __init__.py     #   Facade 导出
│   │   ├── events.py       #   EventBus（轻量发布-订阅）
│   │   ├── guardrails.py   #   Guardrails（脱敏、Shell 环境过滤）
│   │   ├── auditing.py     #   approve()（工具执行审批）
│   │   └── metrics.py      #   离线基准实验套件（1672 行，不参与正常运行）
│   │
│   ├── sensors/            # 📡 嗅探层
│   │   ├── workspace.py    #   WorkspaceContext（Git 信息 & 项目文档快照）
│   │   └── hashing.py      #   file_freshness（文件哈希 → 变更检测）
│   │
│   └── utils/              # 🧰 基础工具
│       ├── text.py         #   clip / tail_clip / tokenize（文本裁剪）
│       ├── paths.py        #   resolve_workspace_path / canonicalize_path
│       ├── env.py          #   load_dotenv（从 .env 加载环境变量）
│       └── render.py       #   ANSI 彩色终端渲染器
│
├── tests/                  # 单元测试（13 个测试文件，覆盖全部模块）
│   ├── test_tools.py       #   工具层（7 种工具 + 危险命令拦截）
│   ├── test_memory.py      #   记忆层（工作记忆 & 笔记 & 持久记忆）
│   ├── test_retrieval.py   #   检索层（episodic + durable 召回 & 去重）
│   ├── test_durable.py     #   持久记忆存储
│   ├── test_task_state.py  #   任务状态机
│   ├── test_run_store.py   #   运行工件落盘
│   ├── test_safety_invariants.py # 安全不变量（路径逃逸 & 脱敏）
│   ├── test_context_manager.py    # 上下文预算控制
│   ├── test_guardrails.py  #   护栏（脱敏 & Shell 环境过滤）
│   ├── test_auditing.py    #   审批流程
│   ├── test_hashing.py     #   文件 freshness 哈希
│   ├── test_utils_text.py  #   文本裁剪 & 分词
│   ├── test_utils_paths.py #   路径规范化
│   ├── test_utils_env.py   #   .env 加载
│   └── test_providers.py   #   模型响应解析
├── spec/                   # SDD 开发规格（规格驱动编程的任务书）
│   ├── README.md           #   规格索引 & SDD 闭环流程
│   ├── spec-01-*.md        #   run_shell 危险命令拦截
│   ├── spec-02-*.md        #   测试覆盖扩展
│   └── spec-03-*.md        #   检索去重修复
├── benchmarks/             # 基准测试任务定义 & fixture 仓库
├── scripts/                # 辅助脚本
├── assets/                 # 静态资源
├── .env / .env.example     # 环境变量配置
├── pyproject.toml          # 项目元数据 & 依赖
└── README.md               # 项目说明
```

---

## 核心流程：一条消息如何从输入到输出

以下是用户输入 `"帮我修复 bug"` 后，Meow 内部的完整处理链路：

```mermaid
sequenceDiagram
    participant U as 用户终端
    participant CLI as cli.py
    participant E as engine.py (Meow.ask)
    participant S as state.py
    participant C as context.py
    participant M as providers/openai.py
    participant T as tools/

    U->>CLI: 输入 "帮我修复 bug"
    CLI->>E: agent.ask("帮我修复 bug")
    E->>S: record(user_message) 写入会话历史
    E->>S: _build_prompt_and_metadata()
    S->>C: ContextManager 组装 prompt
    C-->>S: 返回 prompt 文本 + 元数据
    E->>M: model.complete(prompt)
    M-->>E: 返回模型原始输出
    E->>E: parse(raw) → (kind, payload)

    alt kind == "tool"
        E->>T: run_tool("read_file", {path: ...})
        T-->>E: 工具执行结果
        E->>S: record(tool_result) 写入历史
        Note over E: 回到循环顶部，继续 ask model
    else kind == "final"
        E-->>CLI: 返回最终答案
        CLI-->>U: 打印彩色格式化输出
    end
```

---

## 逐层详解

### 1. 入口层：`cli.py`

**职责**：解析命令行参数 → 装配 Agent → 进入 REPL 循环

| 函数 | 作用 |
|------|------|
| `build_arg_parser()` | 定义所有 CLI 参数（`--provider`, `--model`, `--approval` 等） |
| `_build_model_client()` | 根据 `--provider` 选择具体的模型客户端实例 |
| `build_agent()` | 装配完整的 Meow 实例（模型 + 工作区 + 会话） |
| `main()` | 启动 REPL 循环，处理 `/help`, `/exit` 等内置命令 |

**阅读建议**：这是最好的切入点。从 `main()` 开始，跟着 `build_agent()` → `agent.ask()` 的调用链一路往下走。

---

### 2. 核心引擎层：`core/`

这是 Meow 最核心的五个文件，它们共同实现了 Agent 的"大脑"。

#### `core/engine.py` — 主循环

包含 `Meow` 类。最关键的方法是 `ask()`，它实现了一个 **ReAct 循环**：

```
while 没达到步数上限:
    1. 组装 prompt (含 prefix + memory + history + 当前请求)
    2. 调用 LLM
    3. 解析输出 → tool 调用 / 最终回答 / 需要重试
    4. 如果是 tool → 执行工具 → 记录结果 → 回到 1
    5. 如果是 final → 返回答案
```

还包含 `parse()` 方法，它负责从模型的自由文本输出中提取结构化动作：
- `<tool>{"name":"read_file","args":{...}}</tool>` → 工具调用
- `<final>答案文本</final>` → 最终答案
- 其他 → 视为最终答案或重试

#### `core/state.py` — 会话状态管理 (AgentStateMixin)

以 Mixin 形式注入到 `Meow` 类中，管理所有**跨轮持久化**的状态：

| 方法组 | 职责 |
|--------|------|
| `record()` / `remember()` | 将对话事件写入 session history |
| `build_prefix()` / `refresh_prefix()` | 构建/刷新 prompt 的固定前缀（系统提示 + 工作区描述 + 工具说明） |
| `create_checkpoint()` / `evaluate_resume_state()` | 断点保存与恢复（使文件 freshness 检测、跨 session 续做成为可能） |
| `promote_durable_memory()` | 从模型回答中提取值得长期保存的事实，写入持久记忆 |

#### `core/context.py` — Prompt 组装与预算控制 (ContextManager)

解决的核心问题：**模型的上下文窗口是有限的，怎么在有限预算内塞入最有用的信息？**

它把 prompt 分成 5 个 section，每个 section 有独立的字符预算：

| Section | 预算 | 内容 |
|---------|------|------|
| `prefix` | 3600 字符 | 系统提示 + 工具说明 + 工作区快照 |
| `memory` | 1600 字符 | 工作记忆摘要（当前任务 + 最近文件 + 笔记数） |
| `relevant_memory` | 1200 字符 | 与当前问题相关的检索笔记 |
| `history` | 5200 字符 | 最近的对话历史（从尾部截取） |
| `current_request` | 不限 | 当前用户输入 |

当总字符数超出 `total_budget` (12000) 时，会按优先级依次压缩 section。

#### `core/task_state.py` — 单次运行状态机 (TaskState)

一个 `@dataclass`，记录当前 `ask()` 运行的进度：

```python
@dataclass
class TaskState:
    run_id: str          # 本次运行的唯一 ID
    task_id: str         # 任务 ID
    status: str          # running / completed / stopped / failed
    tool_steps: int      # 已执行的工具步数
    attempts: int        # 已尝试的模型调用次数
    stop_reason: str     # 停止原因（final_answer / step_limit / ...）
    final_answer: str    # 最终答案
```

#### `core/run_store.py` — 运行工件落盘 (RunStore)

每次 `ask()` 都会在 `.meow/runs/<run_id>/` 下生成三个文件：
- `task_state.json` — 状态机快照
- `trace.jsonl` — 事件流（每个重要节点都会 append 一条）
- `report.json` — 运行总结

---

### 3. 模型连接层：`providers/`

将不同 LLM 后端统一为一个 `complete(prompt, max_tokens) → str` 接口。

| 文件 | 支持的后端 |
|------|-----------|
| `openai.py` | OpenAI, DeepSeek, SiliconFlow, 等所有 OpenAI 兼容 API |
| `anthropic.py` | Anthropic Claude 系列 |
| `ollama.py` | 本地 Ollama 服务 |
| `base.py` | `FakeModelClient`（脚本化输出，用于测试） |

**设计亮点**：`openai.py` 使用原生 `urllib` 而非第三方 SDK，零外部依赖。它会自动为非标准 `base_url`（如 `https://api.deepseek.com`）拼接 `/v1/chat/completions` 路径。

---

### 4. 记忆层：`memory/`

Meow 的记忆分为**三个层次**，从短到长：

```
┌─────────────────────────────────────────────┐
│           Session History (完整事件流)        │  ← 在 session.json 中
├─────────────────────────────────────────────┤
│        Episodic Memory (工作记忆)            │  ← episodic.py
│  • task_summary  当前任务摘要                 │
│  • recent_files  最近操作的文件列表           │
│  • file_summaries 文件短摘要 (带 freshness)   │
│  • episodic_notes 跨轮笔记 (最多 12 条)       │
├─────────────────────────────────────────────┤
│        Durable Memory (持久记忆)             │  ← durable.py
│  • 以 Markdown 文件存储在 .meow/memory/       │
│  • 分为 4 个 topic:                          │
│    - project-conventions (项目约定)           │
│    - key-decisions (关键决策)                 │
│    - dependency-facts (依赖事实)              │
│    - user-preferences (用户偏好)              │
└─────────────────────────────────────────────┘
```

| 文件 | 职责 |
|------|------|
| `episodic.py` | `LayeredMemory` 类：管理工作记忆的增删改查、状态规范化 |
| `durable.py` | `DurableMemoryStore`：读写 `.meow/memory/topics/*.md`，支持按主题分类和去重 |
| `retrieval.py` | 轻量 RAG：通过关键词匹配 + 标签匹配 + 时间衰减排序 + 按文本去重，召回与当前问题最相关的笔记。episodic 优先于 durable（相同文本时 episodic 的 `note_index` 使其排位更靠前） |

**检索去重设计**（SPEC-03）：当同一条笔记同时存在于 episodic 和 durable 时，排序后按 `note["text"]` 去重，优先保留排序靠前的（通常是 episodic）。这避免了浪费宝贵的 `relevant_memory` 上下文预算。

---

### 5. 工具层：`tools/`

采用 **装饰器注册模式**，新增工具只需在模块中写一个带 `@tool_runner` 的函数：

```python
# 示例：注册一个新工具
@tool_runner(
    name="my_tool",
    schema={"arg1": "str", "arg2": "int=10"},
    description="做某件事。",
    risky=True,   # True = 执行前需要用户审批
    example='<tool>{"name":"my_tool","args":{"arg1":"hello"}}</tool>'
)
def tool_my_tool(agent, args):
    # 实现逻辑
    return "结果"
```

| 文件 | 工具 | 危险等级 |
|------|------|---------|
| `fs.py` | `list_files`, `read_file`, `write_file`, `patch_file` | write/patch 需审批 |
| `shell.py` | `run_shell` + `check_dangerous_command()` | 需审批 + 危险命令前置拦截 |
| `search.py` | `search` (ripgrep) | 安全 |
| `delegate.py` | `delegate` (创建子 Agent) | 需审批 |

**安全设计**：所有工具调用都经过 `engine.py` 的 `run_tool()` 闸口，依次执行：
1. 工具是否存在？
2. 参数是否合法？（`validate_tool`）
3. 是否重复调用？（`repeated_tool_call`）
4. 是否包含危险命令？（`check_dangerous_command`，仅 `run_shell`，在审批之前拦截）
5. 是否需要审批？（`approve`）
6. 执行工具 + 捕获 workspace 变更

其中第 4 步于 SPEC-01 中新增。`check_dangerous_command()` 用正则模式表检测 `rm -rf /`、fork 炸弹、磁盘覆写等 8 种已知危险模式；命中则直接拒绝，不需要走到审批环节。

---

### 6. 治理层：`harness/`

**不参与核心推理**，只负责安全、审计和可观测性。

| 文件 | 职责 |
|------|------|
| `events.py` | 全局 EventBus，发布-订阅模式。Engine 在关键节点 `emit` 事件，外部可以 `subscribe` 监听 |
| `guardrails.py` | `Guardrails` 类：管理敏感环境变量名单、文本脱敏（`redact_text`）、Shell 环境白名单过滤 |
| `auditing.py` | `approve()` 函数：根据 `approval_policy` 决定是否弹出终端审批提示 |
| `metrics.py` | **离线实验套件**（1672 行），包含 Feature Ablation、安全场景模拟、Provider 对比、Recovery 实验等。**不参与 Agent 正常运行** |

---

### 7. 嗅探层：`sensors/`

在 Agent 启动时采集一份**工作区快照**，作为 prompt prefix 的一部分。

| 文件 | 职责 |
|------|------|
| `workspace.py` | `WorkspaceContext.build()`：采集 Git 分支、status、最近 5 条 commit、README 等项目文档 |
| `hashing.py` | `file_freshness(path, root)`：计算文件完整内容的 SHA256 哈希指纹，用于检测文件是否被外部修改 |

---

### 8. 基础工具：`utils/`

| 文件 | 职责 |
|------|------|
| `text.py` | `clip(text, limit)` 文本截断、`tail_clip` 尾部截断、`tokenize` 简易分词 |
| `paths.py` | 路径规范化（相对路径 → 绝对路径 → 统一分隔符） |
| `env.py` | `load_dotenv()` 从项目根目录的 `.env` 文件加载环境变量 |
| `render.py` | ANSI 彩色终端渲染器（欢迎横幅、工具调用框、Markdown 格式化、审批提示等） |

---

### 9. 开发规格：`spec/`

采用 **SDD（Specification-Driven Development，规格驱动编程）** 范式：先定义"做成什么样"（接口签名 + Gherkin 行为契约 + 边界异常），再动手实现，最后将规格作为回归测试永久守护。

| 文件 | 职责 |
|------|------|
| `spec/README.md` | 规格索引 + SDD 闭环流程说明（写规格 → 测试桩 → 实现 → 回归） |
| `spec-01-shell-safety-hardening.md` | `run_shell` 危险命令拦截：新增 `check_dangerous_command()`，8 种危险模式正则表 |
| `spec-02-test-coverage-extension.md` | 扩展测试覆盖：定义 9 个新测试文件的接口签名和行为契约 |
| `spec-03-retrieval-dedup.md` | 检索去重：`retrieval_candidates()` 排序后按 `note["text"]` 去重 |

**SDD 闭环流程**：每份 spec 包含接口签名（函数类型契约）、Gherkin 行为契约（Given/When/Then → 可执行验收标准）、边界异常表、验收 checklist。实现代码必须通过 spec 中定义的所有场景，否则规格未满足。

---

### 10. 测试套件：`tests/`

目前 13 个测试文件，143 条用例，覆盖全部模块。

| 文件 | 被测模块 | 用例数 |
|------|---------|--------|
| `test_tools.py` | 全部工具 + 危险命令拦截 | 54 |
| `test_safety_invariants.py` | 路径逃逸、脱敏、delegate 安全 | ~15 |
| `test_memory.py` | 工作记忆 & 笔记 & 持久记忆 | 5 |
| `test_context_manager.py` | 上下文预算控制 | 3 |
| `test_task_state.py` | TaskState 状态机 | 6 |
| `test_run_store.py` | RunStore 落盘 | 4 |
| `test_retrieval.py` | 检索 & 去重 | 7 |
| `test_durable.py` | 持久记忆存储 | 6 |
| `test_guardrails.py` | 环境变量脱敏 & Shell 环境过滤 | 14 |
| `test_auditing.py` | 审批流程 | 6 |
| `test_hashing.py` | 文件 freshness 哈希 | 6 |
| `test_utils_text.py` | clip / tail_clip / tokenize / middle | 12 |
| `test_utils_paths.py` | 路径规范化 | 7 |
| `test_utils_env.py` | .env 加载 | 4 |
| `test_providers.py` | OpenAI / Anthropic 响应解析 | 11 |

运行方式：

```bash
uv run python -m pytest tests/ -v
```

---

### 11. 其他文件

| 文件 | 职责 |
|------|------|
| `evaluator.py` | **离线基准测试评估器**。定义了一套固定的 benchmark 任务（写在 `benchmarks/coding_tasks.json` 中），用 `FakeModelClient` 的脚本化输出跑预设任务，验证工具链路是否正确。不参与正常 Agent 运行 |
| `runtime.py` | 纯粹的 **Facade 文件**（仅 16 行），从 `core/engine.py` 和 `core/state.py` 重新导出 `Meow`、`SessionStore` 等，保持旧代码 `from meow.runtime import Meow` 可用 |

---

## 数据流向

### 持久化文件结构

```
.meow/                          # Agent 的所有持久化数据（被 .gitignore 忽略）
├── sessions/                   # 会话存档
│   └── 20260430-105248-d420b3.json
├── runs/                       # 运行工件
│   └── run_20260430-105248-xxxx/
│       ├── task_state.json     # 状态机快照
│       ├── trace.jsonl         # 事件流
│       └── report.json         # 运行总结
└── memory/                     # 持久记忆
    ├── MEMORY.md               # 索引
    └── topics/
        ├── project-conventions.md
        ├── key-decisions.md
        ├── dependency-facts.md
        └── user-preferences.md
```

---

## 推荐阅读顺序

如果你想**深入理解** Meow 的代码，建议按以下顺序阅读：

| 阶段 | 文件 | 你会学到 |
|------|------|---------|
| 1️⃣ 入口 | `cli.py` | 整个系统是如何启动和装配的 |
| 2️⃣ 主循环 | `core/engine.py` (`ask` + `parse` + `run_tool`) | ReAct 循环 + 6 道工具执行闸口 |
| 3️⃣ 工具链 | `tools/base.py` → `tools/fs.py` → `tools/shell.py` | 装饰器注册模式 + 具体工具 + 危险命令拦截 |
| 4️⃣ Prompt | `core/context.py` | 如何在有限上下文窗口内组装最优 prompt |
| 5️⃣ 记忆 | `memory/episodic.py` → `memory/durable.py` → `memory/retrieval.py` | 三层记忆体系 + 检索去重 |
| 6️⃣ 安全 | `harness/guardrails.py` → `core/engine.py` (`run_tool`) | 工具执行的完整安全链路 |
| 7️⃣ 模型 | `providers/openai.py` | 零依赖的 HTTP 请求实现 |
| 8️⃣ 规格 | `spec/README.md` → 三份 spec | 如何用 SDD 驱动新功能开发 |

---

## 关键设计决策

| 决策 | 原因 |
|------|------|
| **零外部依赖** | 只用 Python 标准库 + `uv` 做包管理，启动速度极快 |
| **XML 标签协议** | 用 `<tool>` / `<final>` 标签而非 JSON Schema 作为模型输出协议，对小模型更友好 |
| **字符级预算控制** | 不依赖 tokenizer，用字符数近似 token 数，避免引入 tiktoken 等重依赖 |
| **文件级 freshness** | 用 SHA256 完整文件哈希检测文件变更，精确但适合中小仓库；对大型仓库可考虑降级为 mtime+size |
| **Mixin 模式** | `AgentStateMixin` 把状态管理从主循环中分离，同时避免了多文件间的循环引用 |
| **Markdown 持久记忆** | 持久记忆写成人类可读的 Markdown 文件，方便用户直接编辑和 Git 追踪 |
| **工具执行多道闸口** | 6 道依次校验（存在性→参数→重复→危险命令→审批→执行），危险命令在审批前拦截 |
| **SDD 规格驱动** | 三份 spec（安全/测试/去重）作为唯一真相来源，每份包含接口签名 + Gherkin 契约 + 验收清单 |
| **检索去重（episodic 优先）** | 排序后按文本去重，episodic（有 `note_index`）天然排在 durable 前面，不浪费上下文预算 |
