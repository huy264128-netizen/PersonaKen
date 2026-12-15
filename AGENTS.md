# PersonaKen (`personaken`) — AGENTS.md

> 本文档汇总 PersonaKen 迄今为止的所有架构共识、模块边界、技术栈约束、文档与图示规范，以及面向后续开发与协作 Agent 的执行准则。

---

## 1. 项目定位与不可违背的非目标（Non-Goals）

- **定位**：面向实时游戏的**纯 Python 异步 NPC 认知隔离与通用双轨 RAG 运行时库**（`src/personaken/`，Python `>=3.11`，项目默认 `3.12`，`uv` / `uv_build` 构建）。
- **核心思路**：单文件 SQLite 物理分表 + 统一 `tier` 状态表守住认知硬边界；通用 `rag` 模块合并世界知识与个人记忆检索；接入层与业务规则全归外部宿主。
- **严禁越界（Non-Goals）**：
  - ❌ **不内置网络接入层**：不引入 FastAPI / HTTP / WebSocket / Sidecar 服务端，仅提供纯 Python 异步 SDK（`AsyncIterator` 流式返回）。
  - ❌ **不接管 Tool 业务合法性**：不内置动作沙箱，不校验游戏库存、数值限幅、任务状态机或调用上限；全部在外部 Python 闭包函数自身及其标准 `role="tool"` 回应中闭环。
  - ❌ **不做世界物理或传播仿真**：不维护地图拓扑图或消息扩散模型，只做基于扁平元数据的确定性 SQLite 过滤。
  - ❌ **不引入重型框架或外置数据库**：无 LangChain、LiteLLM、专有门控服务、ORM、外置向量库或图数据库。

---

## 2. 8 个平级 Module 的架构与硬红线

目录保持扁平（`src/personaken/<module>/`），逻辑上严格遵守 **4 层无环依赖（DAG）**：`knowledge` 与 `memory` 分别基于 `db` + `rag` 形成完整业务闭环；`actor` 物理零 `db` / `rag` 权限；`db` / `rag` / `llm` 彼此职责正交零耦合；模型能力均经 `types` 端口反转并由 `runtime` 唯一装配。

| 子包 | 逻辑层 | 允许的内部依赖 | 第三方 Lib | 核心标准库 | 核心职责与硬红线 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`types`** | 公共类型层 | **无** | `pydantic` | `typing` (`Protocol`), `enum`, `dataclasses` | 公共数据模型、异常、4 类可替换 `Protocol` 端口与 `DecisionTrace`；零内部依赖、零业务与 I/O |
| **`db`** | 基础设施层 | 仅 `types` | 无 | `sqlite3` (WAL), `asyncio`, `pathlib`, `shutil` | `session_id -> {session_id}.db` 生命周期与热拷贝/分叉；管理 `knowledge_secrets`、`npc_epistemic_state`、`npc_profiles`、`dialogue_messages` |
| **`rag`** | 基础设施层 | 仅 `types` | `sqlite-vec` | `sqlite3` (`FTS5`), `struct`, `asyncio` | 通用双轨混合检索引擎（`rag_documents` + `vec_rag_docs` + `fts_rag_docs`），按 `namespace`/`owner_npc_id` 预过滤 `rowid`；纯索引库操作，与 `db` 正交互不依赖 |
| **`llm`** | 基础设施层 | 仅 `types` | `openai`, `pydantic`, `fastembed` *(可选)* | `asyncio`, `typing` | 全仓库唯一直接依赖模型 SDK 的层（默认 `AsyncOpenAI` + 可选本地 ONNX 嵌入）；外部可 100% 绕过替换 |
| **`knowledge`** | 业务领域层 | `db` · `rag` · `types` | 无 | `asyncio` (`TaskGroup`) | 世界知识闭环：串联 `rag(world)` 召回、`db` 状态表读穿、Miss 并发轻量门控、三态路由（`BLOCK`/`RUMOR`/`ALLOW`）、超时 Fail-Closed（禁写缓存）与 `ALLOW` 回表 `knowledge_secrets` |
| **`memory`** | 业务领域层 | `db` · `rag` · `types` | 无 | `asyncio`, `math` | 个人记忆闭环：`rag(npc_memory)` 私有召回与 `Recency/Importance` 重排、`db` 对话落盘、窗口水位判定与后台压缩顺便 RAG 化；严禁碰 `world` |
| **`actor`** | 业务领域层 | 仅 `types` | `pydantic` *(Tool Schema)* | `asyncio`, `inspect`, `json` | 角色演出：分级分槽上下文组装、流式生成与原生闭包 Tool Loop；**物理零 `db` / `rag` 权限**，不校验 Tool 业务合法性 |
| **`runtime`** | 应用装配层 | 全部 7 个下层子包 | `structlog`, `pydantic` | `asyncio`, `contextlib` | 唯一依赖注入装配根、4 步 Fork-Join 并发编排、后台任务托管与对外 Python SDK；**严禁绕过 `knowledge` 将深层秘密透传给 `actor`** |

### 必须守住的架构不变量（Hard Invariants）
1. **防剧透 0% 泄漏**：被过滤或判定为 `BLOCK` 的条目，其 `title` / 表层 `content` / `secret_content` 严禁进入 `actor` 上下文；`actor` 物理无权接触 `db` 与 `rag`。
2. **Fail-Closed 禁写缓存**：门控超时（预算 400ms）或解析异常时，当轮默认降级 `BLOCK`，且**严禁将故障结果写入 `npc_epistemic_state`**。
3. **已落表条目 0% 误杀**：命中 `npc_epistemic_state`（含历史缓存、显式秘密与后天习得）直接 0ms 按 `tier` 执行，跳过门控模型。
4. **表层摘要体积约束**：`rag_documents` 中 `namespace = 'world'` 的单条轻索引严格控制在 **~40 Tokens（硬上限 64 Tokens）**。
5. **谎言不污染世界真相**：玩家口头撒谎短期留在 `dialogue_messages`，压缩后以主观视角进入 `npc_memory`，绝不写入客观 `world` 知识。

---

## 3. 核心运行管线与存储设计摘要

### 单文件 SQLite 蓝图（`{session_id}.db`，WAL 模式）
- **5 张核心表**：`rag_documents`、`knowledge_secrets`、`npc_epistemic_state`、`npc_profiles`、`dialogue_messages`。
- **1 套通用虚表**：`vec_rag_docs` (`sqlite-vec`) + `fts_rag_docs` (`FTS5`)，由 `personaken.rag` 统一维护，通过 `namespace ('world' | 'npc_memory')` 与 `owner_npc_id` 预过滤 `rowid IN (...)` 防止跨轨/跨 NPC 挤压。

### 单回合 4 步 Fork-Join 并发流程
1. **Step 1 · 切库与共享嵌入**：`runtime` 经 `db` 路由 `{session_id}.db` 并读取未归档活跃对话窗口拼接本轮消息，经 `llm` 仅计算 **1 次**共享 Query 向量（零独立 Query 改写跳数）。
2. **Step 2 · 三轨并发（`asyncio.gather`）**：
   - **泳道 A（世界知识）**：`knowledge` 串联 `rag(world)` 扁平元数据预过滤混合召回 → `db` 批量查 `npc_epistemic_state` → Miss 项经 `TaskGroup` 并发调门控端口并写回正常结果；`BLOCK` 丢弃、`RUMOR` 放行表层、`ALLOW` 经 `db` 单次 `IN (...)` 批量回表 `knowledge_secrets`。
   - **泳道 B（角色人设）**：`db` 加载 `npc_profiles.persona_prompt` 与外部 Tools 声明。
   - **泳道 C（个人记忆）**：`memory` 调 `rag(npc_memory, owner_npc_id=npc_id)` 私有召回并按 `Recency / Importance` 重排，**免门控直通**。
3. **Step 3 · 角色演出与原生 Tool Loop**：`actor` 分槽组装上下文（无 `BLOCK`、无 `db`）并经对话端口流式推理；触发原生 `tool_calls` 时并发回调外部 Python 闭包并回注 `role="tool"` 继续流式输出。
4. **Step 4 · 并行收尾与后台压缩**：实时流与 `DecisionTrace` 立即返回宿主；后台异步交由 `memory` 将对话写入 `db(dialogue_messages)`，触及窗口水位时经 `rag` 预捞 Top-5 相似旧记忆、调压缩端口 **1 次轻量 Call** 按原子事件切割 + 滤闲聊 + 推进已完结游标 `archived_up_to_msg_id` + 轻量 `ADD/UPDATE` 覆写，向量化写入 `rag(npc_memory)` 并更新 `db` `archived = 1`（失败则保持 `archived = 0` 下次顺延重试）。

---

## 4. 锁定的技术栈与依赖边界

> 严格保持极简依赖（**4 Core + 1 Optional**），未经明确同意不要新增第三方运行时依赖。

- **Core**：`pydantic>=2.10,<3` (`2.14.4`) · `sqlite-vec>=0.1.6` (`0.1.9`) · `openai>=1.60` (`3.69.1`) · `structlog>=24.4` (`26.1.0`)
- **Optional**：`[local-embed]` → `fastembed>=0.6` (`0.10.0`)
- **Dev**：`pytest>=8.3` · `pytest-asyncio>=0.24` · `ruff>=0.8`
- **已拍板 ADR（ADR-001 ~ ADR-010）**：
  - ADR-001 原生 Tool Loop 保证言行一致；ADR-002 不做地图拓扑/传播仿真；ADR-003 显式记忆跳过门控且玩家谎言仅入 `npc_memory`；ADR-004 统一 `npc_epistemic_state` 懒加载状态表 + Fail-Closed 禁落盘；ADR-005 移除专有门控依赖（移除 Jev），统一 `Protocol` + 默认 `AsyncOpenAI`；ADR-006 Tool 合法性与上限全归外部；ADR-007 `session_id` 独立单文件 `.db` + 上下文直拼单次共享向量；ADR-008 上下文压缩顺便 RAG 化（后台单次 Call）；ADR-009 合并双轨至通用 `personaken.rag` 并外置隔离 `knowledge_secrets`；ADR-010 纯 Python 库定位（移除内置 FastAPI/Sidecar）。

---

## 5. 文档、图示与协作约定（讨论中确认的偏好）

后续维护文档或绘制架构图时，遵循以下已确认的风格约束：

1. **Overview 以 Module 为主线**（`docs/OVERVIEW.md`）：
   - 先用图示说清 **Module 关系**，再逐一介绍各 Module 的**职责边界**与**使用的 Lib**，最后提供极简依赖全景表与延伸入口。
2. **模块依赖图保持纯净**：
   - 静态依赖图（`docs/OVERVIEW.md` §1.1、`docs/MODULES.md` §1）**只描述 Module 之间的层级与真实依赖箭头**；不要画多余的红色“禁止依赖”虚线，也不要在节点里堆砌外部宿主、详细职责说明或 Lib 列表。
3. **用流程图描绘大致执行过程**：
   - `docs/OVERVIEW.md` §1.2 使用高层次 **Flowchart** 描绘单回合 4 步的大致执行流与并发分叉，并与静态依赖图保持一致的分层配色（`runtime` 紫 / 纯领域层绿 / 基础设施层琥珀）。
   - 更细粒度的消息级调用时序图保留在 `docs/ARCHITECTURE.md` §2.1，避免把 Overview 写得过重。
4. **子包内部按需演进**：
   - 当前仅锁定 8 个平级子包的宏观边界与依赖红线；各子包内部具体文件与类划分在进入编码阶段后再按需设计，不提前过度拆壳。

---

## 6. 仓库现状、文档导航与常用命令

- **当前阶段**：架构设计、模块边界、可视化图示、项目总览与 `uv` 包脚手架已就绪；`src/personaken/*/` 目前为包级 `__init__.py` 占位，核心业务实现尚未开始。
- **核心文档索引**：
  - `docs/OVERVIEW.md` — 项目总览（8 模块静态依赖图、4 步大致执行流程图、逐模块职责与 Lib 清单）
  - `docs/MODULES.md` — 8 个平级子包的宏观职责与依赖红线矩阵
  - `docs/ARCHITECTURE.md` — 完整架构设计（SLO 预算、详细时序图、5 表 SQL 蓝图、ADR-001 ~ ADR-010）
  - `README.md` — 对外项目主页与 Pythonic SDK 目标调用形态
- **代码质量与测试规范**（见 `pyproject.toml`）：
  - `uv run pytest`（`asyncio_mode = "auto"`；`actor` 零 DB、`knowledge`/`memory` 基于 SQLite `:memory:` 毫秒级单测）
  - `uv run ruff check .`（`target-version = "py311"`，`line-length = 100`，规则 `["E", "F", "I", "UP", "B", "SIM"]`）

---

## 7. 截至目前的讨论与决策记录（Timeline）

- **阶段 1 · 架构收敛与脚手架初始化**（`4f304de`）
  - 确定 PersonaKen 纯 Python 异步运行时库定位，拍板 ADR-001 ~ ADR-010、5 表 + 1 套虚表单文件 SQLite 蓝图与 4 步 Fork-Join 流水线。
  - 初始化 `uv` 项目脚手架、4 个核心依赖 + 1 个可选依赖、8 个平级子包目录，以及 `docs/ARCHITECTURE.md`、`docs/OVERVIEW.md`、`README.md` 与 `docs/assets/*` 图示。
- **阶段 2 · 模块宏观边界固化**（`6ca5578`）
  - 新增 `docs/MODULES.md`，明确 4 层无环依赖（DAG）、允许/禁止 import 红线矩阵以及 8 个子包“管什么 / 不管什么”的宏观边界，子包内部设计留待后续按需展开。
- **阶段 3 · Overview 按 Module 视角重构与双图定稿**（`f6c9837`）
  - 重写 `docs/OVERVIEW.md` 聚焦于 Module：拆出纯净的 **1.1 静态依赖关系图**（仅表达模块间依赖与禁止依赖关系），补充直观的 **1.2 4 步大致执行流程图**（Flowchart，与分层配色一致），并逐模块细化职责边界与第三方/标准库 Lib 归属，同步更新 `README.md` 导航并推送 `origin/main`。
- **阶段 4 · 模块简名与真实依赖收口**
  - 将 8 个平级子包简化为直白英文命名：`types` / `db` / `rag` / `llm` / `knowledge` / `memory` / `actor` / `runtime`；
  - 明确 `knowledge` 与 `memory` 直接依赖 `db` + `rag` 形成高内聚业务闭环（避免贫血领域与上帝 `runtime`），同时保持 `actor` 物理零 `db`/`rag` 权限，以及 `rag` 与 `db` 职责正交互不依赖。
