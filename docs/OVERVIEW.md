# PersonaKen (`personaken`) — Project Overview

> **一句话定位**：面向实时游戏的**纯 Python 异步 NPC 认知隔离与通用双轨 RAG 运行时库**（无内置 HTTP/RPC 接入层，不接管游戏规则与 Tool 业务合法性）。  
> **阅读主线**：本文聚焦 `src/personaken/` 下的 **8 个平级子包（Module）**，依次说明 **模块静态依赖与动态执行流 → 各模块职责与边界 → 各模块使用的 Lib 选型**。

---

## 1. 模块架构与关系

PersonaKen 在目录上保持 **8 个平级子包**（导入路径简短直观，如 `personaken.rag`、`personaken.knowledge`、`personaken.actor`），在逻辑上严格划分为 **4 层单向无环依赖（DAG）**：
- `knowledge` 与 `memory` 分别基于 `db` + `rag` 形成完整的世界知识闭环与个人记忆闭环；
- `actor` 仅依赖 `types`，保持物理零 `db` / `rag` 权限；
- `db`、`rag`、`llm` 彼此职责正交、互不依赖；
- `runtime` 作为唯一装配根，将 `llm`（或外部自定义实现）经 `types` 端口注入业务层并完成 4 步并发编排。

### 1.1 静态依赖关系（4 层无环 DAG）

```mermaid
flowchart TD
    subgraph APP["应用装配层"]
        RT["runtime"]
    end

    subgraph DOMAIN["业务领域层"]
        KN["knowledge"]
        MEM["memory"]
        ACT["actor"]
    end

    subgraph INFRA["基础设施层"]
        DB["db"]
        RAG["rag"]
        LLM["llm"]
    end

    subgraph BASE["公共类型层"]
        TY["types"]
    end

    RT --> KN
    RT --> MEM
    RT --> ACT
    RT --> DB
    RT --> LLM
    RT --> TY

    KN --> DB
    KN --> RAG
    KN --> TY

    MEM --> DB
    MEM --> RAG
    MEM --> TY

    ACT --> TY

    DB --> TY
    RAG --> TY
    LLM --> TY

    classDef app fill:#EEF2FF,stroke:#4F46E5,stroke-width:2px,color:#1E1B4B
    classDef domain fill:#ECFDF5,stroke:#059669,stroke-width:1.5px,color:#064E3B
    classDef infra fill:#FFFBEB,stroke:#D97706,stroke-width:1.5px,color:#78350F
    classDef base fill:#F1F5F9,stroke:#334155,stroke-width:2px,color:#0F172A

    class RT app
    class KN,MEM,ACT domain
    class DB,RAG,LLM infra
    class TY base
```

### 1.2 动态执行流关系（单回合 4 步大致执行过程）

> 下图按执行流描绘各模块的串联与并发关系（节点配色与 1.1 分层一致）；外部模型能力均通过 `types` 端口由 `runtime` 注入，不破坏 1.1 中的静态依赖红线。

```mermaid
flowchart TD
    subgraph S1["Step 1 · 切库与共享嵌入"]
        S1_RT["runtime\n接收回合请求"]
        S1_DB["db\n切库 + 读活跃对话"]
        S1_LLM["llm\n计算 1 次共享向量"]
        S1_RT --> S1_DB --> S1_LLM
    end

    subgraph S2["Step 2 · 三轨并发（Fork → Join）"]
        subgraph LA["泳道 A · 世界知识与门控"]
            A1["knowledge\n世界知识闭环入口"]
            A2["rag\n召回 world 轻索引"]
            A3["db\n查状态表 + ALLOW 回表"]
            A4["llm\nMiss 并发轻量门控"]
            A1 --> A2 --> A3
            A3 -.->|"Cache Miss"| A4
            A4 -.->|"正常结果落盘"| A3
        end

        subgraph LB["泳道 B · 角色人设"]
            B1["db\n加载完整人设"]
        end

        subgraph LC["泳道 C · 个人记忆（免门控）"]
            C1["memory\n个人记忆召回与重排"]
            C2["rag\n召回 npc_memory"]
            C1 --> C2
        end
    end

    subgraph S3["Step 3 · 角色演出与 Tool 循环"]
        S3_ACT["actor\n分级上下文组装（无 BLOCK / 无 DB）"]
        S3_LLM["llm\n流式生成 & 原生 Tool Loop"]
        S3_ACT <--> S3_LLM
    end

    subgraph S4["Step 4 · 并行收尾"]
        S4_OUT["runtime\n实时流 + DecisionTrace"]
        S4_MEM["memory\n落盘对话 + 超限压缩编排"]
        S4_DB["db\n写 dialogue_messages / 游标"]
        S4_LLM["llm\n1 次 Call 事件切割压缩"]
        S4_RAG["rag\n写入 npc_memory"]
        S4_MEM --> S4_DB
        S4_MEM -.->|"窗口超限"| S4_LLM
        S4_LLM -.-> S4_RAG
    end

    S1_LLM --> A1
    S1_LLM --> B1
    S1_LLM --> C1

    A3 -->|"RUMOR / ALLOW"| S3_ACT
    B1 --> S3_ACT
    C2 --> S3_ACT

    S3_ACT --> S4_OUT
    S3_ACT -.->|"异步后台"| S4_MEM

    classDef app fill:#EEF2FF,stroke:#4F46E5,stroke-width:2px,color:#1E1B4B
    classDef domain fill:#ECFDF5,stroke:#059669,stroke-width:1.5px,color:#064E3B
    classDef infra fill:#FFFBEB,stroke:#D97706,stroke-width:1.5px,color:#78350F

    class S1_RT,S4_OUT app
    class A1,C1,S3_ACT,S4_MEM domain
    class S1_DB,S1_LLM,A2,A3,A4,B1,C2,S3_LLM,S4_DB,S4_LLM,S4_RAG infra
```

### 1.3 模块依赖与红线速查矩阵

| 子包 (`src/personaken/`) | 所属逻辑层 | 允许的内部依赖 | 第三方 Lib | 核心标准库 | 架构级硬红线 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`types`** | 公共类型层 | **无** | `pydantic` | `typing` (`Protocol`), `enum`, `dataclasses` | 零内部依赖，不含业务逻辑、DB 或模型 SDK |
| **`db`** | 基础设施层 | 仅 `types` | 无 | `sqlite3` (WAL), `asyncio`, `pathlib`, `shutil` | 不依赖 `rag` / `llm` / 业务层；管理 `knowledge_secrets` 等 4 张业务表 |
| **`rag`** | 基础设施层 | 仅 `types` | `sqlite-vec` | `sqlite3` (`FTS5`), `struct`, `asyncio` | 仅做向量/全文索引库操作，与 `db` 职责正交、互不依赖 |
| **`llm`** | 基础设施层 | 仅 `types` | `openai`, `pydantic`, `fastembed` *(可选)* | `asyncio`, `typing` | 全仓库唯一依赖外部模型 SDK 的层，外部可 100% 替换 |
| **`knowledge`** | 业务领域层 | `db` · `rag` · `types` | 无 | `asyncio` (`TaskGroup`) | 不直接依赖 `llm` SDK；超时 Fail-Closed 禁写缓存 |
| **`memory`** | 业务领域层 | `db` · `rag` · `types` | 无 | `asyncio`, `math` | 不直接依赖 `llm` SDK；严禁触碰客观 `world` 知识 |
| **`actor`** | 业务领域层 | 仅 `types` | `pydantic` *(Tool Schema)* | `asyncio`, `inspect`, `json` | **物理零 `db` / `rag` 权限**；不校验外部 Tool 业务合法性 |
| **`runtime`** | 应用装配层 | 全部下层子包 | `structlog`, `pydantic` | `asyncio`, `contextlib` | 严禁绕过 `knowledge` 将深层秘密直传 `actor`；不内置网络接入层 |

---

## 2. 各 Module 职责与使用的 Lib 详解

### 公共类型层（Types Layer）

#### 1. `personaken.types`
- **职责定位**：全项目的公共语言与依赖反转边界。
  - 定义跨模块流转的公共数据模型：世界事件、角色双层画像、三态认知级别（`Tier`: `BLOCK` / `RUMOR` / `ALLOW`）、检索候选与上下文载荷，以及全链路可观测对象 `DecisionTrace`。
  - 定义统一异常体系与 4 类可替换端口协议（`Protocol`）：Embedding、认知门控、后台上下文压缩、角色对话生成。
- **明确不做**：不包含任何业务逻辑、持久化代码或具体模型 SDK 实现。
- **使用的 Lib**：
  - **`pydantic` (`>=2.10,<3`)**：守护系统外部边界（入参校验、序列化、`DecisionTrace` 结构化定义、LLM 结构化输出模型）。
  - **标准库 `typing.Protocol` / `enum` / `dataclasses`**：声明零侵入的结构化端口契约与轻量值对象。

---

### 基础设施层（Infrastructure Layer · 承载 I/O）

> 本层 3 个子包各自承载单一维度的 I/O 或外部 SDK，职责正交、彼此**零横向依赖**，仅依赖 `types`。

#### 2. `personaken.db`
- **职责定位**：Per-Session SQLite 单文件存档生命周期与核心业务表持久化模块。
  - 维护 `session_id -> {session_id}.db` 的连接路由与 WAL 模式初始化，支持单文件级别的存档热拷贝、读档切换、多周目分叉与删除。
  - 独占管理 4 张非检索业务表：
    1. `knowledge_secrets`（深层世界秘密正文，支持 `ALLOW` 批量 `IN (...)` 主键回表）；
    2. `npc_epistemic_state`（统一 `(npc_id, fact_id) -> tier` 认知状态表）；
    3. `npc_profiles`（双层人设表：`cognitive_profile` + `persona_prompt`）；
    4. `dialogue_messages`（按 `npc_id` 托管的活跃短期对话窗口，带 `archived` 归档标记）。
- **明确不做**：不承担向量/全文检索；不包含任何门控策略或提示词拼装逻辑。
- **使用的 Lib**：
  - **无第三方依赖**（不引入 ORM 或外置数据库服务，保持单文件嵌入式极简架构）。
  - **标准库 `sqlite3` / `asyncio` / `pathlib` / `shutil` / `json`**：驱动 SQLite WAL 事务读写、安全卸载阻塞 I/O、执行 `.db` 文件路由与原子级存档拷贝/分叉。

#### 3. `personaken.rag`
- **职责定位**：通用嵌入式双轨向量与全文检索引擎（所有行为归结为对索引库的操作）。
  - 统一管理 1 张表层文档表 `rag_documents` 及唯一一套配套虚表（`vec_rag_docs` 向量索引 + `fts_rag_docs` 全文索引），同时服务：
    - `namespace = 'world'`（严格约束 ~40 Tokens 的世界事件表层摘要）；
    - `namespace = 'npc_memory'`（按 `owner_npc_id` 严格隔离的角色个人长期记忆）。
  - 在扁平元数据与允许 ID 过滤后的合法 `rowid IN (...)` 子集内执行向量 + BM25（RRF）混合召回，杜绝跨轨与跨 NPC 召回挤压。
- **明确不做**：只做索引库读写与混合检索，与 `db` 职责正交、互不依赖；不做认知门控，不做地图拓扑或消息传播仿真。
- **使用的 Lib**：
  - **`sqlite-vec` (`>=0.1.6`)**：SQLite 嵌入式向量检索扩展，驱动 `vec_rag_docs` 虚表完成本地低延迟近邻检索。
  - **标准库 `sqlite3` (内置 `FTS5`) / `struct` / `asyncio` / `json`**：驱动 `FTS5` 关键词召回与 RRF 融合、将浮点向量打包为 `sqlite-vec` 二进制格式。

#### 4. `personaken.llm`
- **职责定位**：外部模型能力的默认可拔插客户端层（全仓库唯一直接依赖外部模型 SDK 的模块）。
  - 基于 `types` 定义的 4 类模型端口提供开箱即用的默认实现：Embedding、轻量认知门控（优先支持单 Token `logprobs` + KV Prefix Caching）、轻量后台压缩、主力角色对话生成（支持流式与原生 Tool Calling）。
  - 同时兼容云端 OpenAI API 与本地 OpenAI-Compatible 推理服务（vLLM / Ollama / llama.cpp），并可选启用本地离线 ONNX Embedding；外部宿主也可完全绕过本模块注入自定义端口实现。
- **明确不做**：不持有业务状态、不触碰数据库或本地存档。
- **使用的 Lib**：
  - **`openai` (`>=1.60`)**：核心异步客户端 `openai.AsyncOpenAI`，承载流式 Chat Completions、原生 Tool Calling、门控 `logprobs` 与远程 Embedding 调用。
  - **`pydantic` (`>=2.10,<3`)**：校验与解析模型返回的结构化 JSON（如后台压缩的原子事件与 `ADD/UPDATE` 指令）。
  - **`fastembed` (`>=0.6`，可选依赖组 `[local-embed]`)**：基于 ONNX Runtime 的本地离线向量嵌入，将 Step 1 共享向量计算压入毫秒级且免外网依赖。

---

### 业务领域层（Domain Layer）

> `knowledge` 与 `memory` 分别直接组合 `db` + `rag` 形成高内聚业务闭环（模型能力仍经 `types` 端口注入）；`actor` 仅依赖 `types`，守住物理零 DB 权限边界。

#### 5. `personaken.knowledge`
- **职责定位**：世界知识检索、认知门控与秘密回表的完整业务闭环（对应泳道 A）。
  - 串联 `db`（获取已授非 `BLOCK` ID）与 `rag(namespace='world')` 召回 ~40 Tokens 世界轻索引。
  - 批量查 `db(npc_epistemic_state)` 做缓存读穿分流：命中直接复用既有 `tier`（0ms 跳过模型，覆盖历史缓存、显式秘密与后天习得）；Miss 子集通过 `asyncio.TaskGroup` 并发调门控端口，正常结果写回 `db`，超时/异常 Fail-Closed 当轮降级 `BLOCK` 且**严禁写回状态表**。
  - 按三态路由：`BLOCK (< 0.40)` 物理丢弃、`RUMOR (0.40 ~ 0.75)` 放行表层摘要、`ALLOW (>= 0.75)` 调 `db` 批量主键回表 `knowledge_secrets` 加载完整真相。
- **明确不做**：不直接依赖 `llm` SDK；不负责角色个人记忆或对话生成。
- **使用的 Lib**：
  - **无第三方核心依赖**（依赖内部 `db` / `rag` / `types`）。
  - **标准库 `asyncio`**：通过 `asyncio.TaskGroup` 并发扇出 Miss 项门控评估并控制超时边界。

#### 6. `personaken.memory`
- **职责定位**：角色个人长期记忆召回与“上下文压缩即 RAG 化（Compaction-to-RAG）”的完整业务闭环（对应泳道 C 与 Step 4 异步归档）。
  - 召回路径：调 `rag(namespace='npc_memory', owner_npc_id=npc_id)` 私有检索，结合时间衰减（Recency）与重要性（Importance）融合重排，免门控直通。
  - 落盘与压缩路径：向 `db(dialogue_messages)` 追加本轮对话并检查活跃窗口水位；超限时从 `rag` 预捞 Top-5 相似旧记忆、调压缩端口 **1 次轻量 Call**（按原子事件切割 + 滤闲聊 + 推进游标 `archived_up_to_msg_id` + 轻量 `ADD/UPDATE`），写入 `rag(npc_memory)` 并更新 `db` `archived = 1`。
  - 保证玩家口头撒谎短期留存于 `dialogue_messages`，压缩后仅以主观视角进入 `npc_memory`，绝不污染客观 `world` 知识。
- **明确不做**：不直接依赖 `llm` SDK；严禁触碰客观 `world` 知识与 `knowledge_secrets`。
- **使用的 Lib**：
  - **无第三方核心依赖**（依赖内部 `db` / `rag` / `types`）。
  - **标准库 `asyncio` / `math`**：异步编排压缩归档、计算 `tick` 时间衰减与相关性综合打分。

#### 7. `personaken.actor`
- **职责定位**：角色演出核心——上下文组装、流式台词生成与原生闭包 Tool Calling 循环（对应 Step 3）。
  - 按权限分槽组装上下文（`[完整人设]`、`[活跃对话窗口]`、`[个人记忆]`、`[确凿认知 ALLOW]`、`[模糊传闻 RUMOR]`），保证被丢弃的 `BLOCK` 信息在内存中物理不存在。
  - 驱动对话模型端口以 `AsyncIterator` 实时透传流式文本；触发原生 `tool_calls` 时，自动从外部传入的 Python 函数/闭包生成标准 Tool Schema，并发回调外部闭包并将 `role="tool"` 回应回注模型继续流式生成。
- **明确不做**：**物理零 `db` / `rag` 访问权限**；不内置动作沙箱，不校验外部 Tool 的游戏库存、数值限幅、状态机或调用次数上限（全部归外部闭包自身及其 `role="tool"` 回应）。
- **使用的 Lib**：
  - **`pydantic` (`>=2.10,<3`)**：配合函数签名元数据，自动从外部 Python 函数/闭包抽取标准 Tool JSON Schema 并完成边界参数校验。
  - **标准库 `asyncio` / `inspect` / `json`**：驱动流式异步迭代与并发回调外部 Tool，解析闭包函数签名与 docstring，序列化工具参数与返回载荷。

---

### 应用装配层（Application / Composition Layer）

#### 8. `personaken.runtime`
- **职责定位**：全仓库唯一的依赖注入装配根（Composition Root）与对外 Python 异步 SDK 入口。
  - 暴露简洁的 Pythonic 接口（`PersonaKen`、`async with ken.session(session_id)`、`TurnHandle`），将 `llm`（或外部自定义端口）与各模块接线。
  - 编排 **4 步 Fork-Join 高位并发主流程**：
    1. **Step 1（切库 & 共享嵌入）**：`db` 路由 `{session_id}.db` + 读取活跃对话拼接，经 Embedding 端口计算 **1 次**共享 Query 向量；
    2. **Step 2（三轨并发 `asyncio.gather`）**：`knowledge`（泳道 A 世界知识闭环）|| `db`（泳道 B 完整人设加载）|| `memory`（泳道 C 个人记忆召回）；
    3. **Step 3（角色演出 & Tool Loop）**：交由 `actor` 分槽组装并流式生成、回调外部闭包；
    4. **Step 4（并行收尾）**：实时流与 `DecisionTrace` 立即返回宿主，后台异步交由 `memory` 完成对话落盘与超限压缩归档。
  - 托管后台异步任务生命周期与优雅退出，并记录全链路结构化日志与审计轨迹。
- **明确不做**：严禁绕过 `knowledge` 把 `db` 的深层秘密直接传给 `actor`；不内置 FastAPI / HTTP / WebSocket 服务端。
- **使用的 Lib**：
  - **`structlog` (`>=24.4`)**：全链路结构化日志记录（按 `session_id` / `npc_id` / 阶段耗时与门控决策输出可观测上下文）。
  - **`pydantic` (`>=2.10,<3`)**：SDK 入口配置与对外返回对象校验。
  - **标准库 `asyncio` / `contextlib`**：编排 `asyncio.gather` 三轨并发、托管后台 `Task` 生命周期与提供异步上下文管理器。

---

## 3. 项目 Lib 依赖全景（极简清单）

PersonaKen 严格控制外部依赖体积（**4 个核心运行时依赖 + 1 个可选本地嵌入依赖**），不引入 LangChain、LiteLLM、FastAPI、ORM 或外置向量/图数据库：

| 依赖类别 | Lib 名称 | 版本约束 (`pyproject.toml`) | 当前锁定 (`uv.lock`) | 归属模块 | 核心作用 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Core** | `pydantic` | `>=2.10,<3` | `2.14.4` | `types` · `actor` · `llm` · `runtime` | 边界数据契约、`DecisionTrace`、LLM JSON 解析、闭包自动抽 Tool Schema |
| **Core** | `sqlite-vec` | `>=0.1.6` | `0.1.9` | `rag` | SQLite 嵌入式向量检索扩展（`vec_rag_docs` 虚表） |
| **Core** | `openai` | `>=1.60` | `3.69.1` | `llm` | 默认 `AsyncOpenAI` 适配（对话流式 / Tool Calling / 门控 / 兼容本地推理） |
| **Core** | `structlog` | `>=24.4` | `26.1.0` | `runtime` | 结构化日志与实时链路耗时 / 决策观测 |
| **Optional** | `fastembed` | `>=0.6` (`[local-embed]`) | `0.10.0` | `llm` | 可选本地离线 ONNX Embedding（零外网低延迟向量计算） |
| **Dev** | `pytest` / `pytest-asyncio` | `>=8.3` / `>=0.24` | `9.2.0` / `1.5.0` | `tests/` | 异步单测与集成测试 |
| **Dev** | `ruff` | `>=0.8` | `0.17.7` | 全局代码质量 | Lint、格式化与 import 规范检查 |

- **运行环境与构建**：Python `>=3.11`（项目默认 `3.12`）+ `uv` (`uv_build`)。

---

## 4. 模块协作与延伸文档

### 4 步并发主流程中的模块协作映射

| 流程阶段 | 编排入口 | 参与子包 |
| :--- | :--- | :--- |
| **Step 1 · 切库与共享嵌入** | `runtime` | `db` · `llm` |
| **Step 2 · 三轨并发与门控** | `runtime` | `knowledge`（调 `rag` + `db` + 门控端口） · `db`（人设） · `memory`（调 `rag`） |
| **Step 3 · 对话与原生闭包 Tool** | `runtime` | `actor`（经对话端口调 `llm` + 外部闭包） |
| **Step 4 · 并行收尾与异步压缩** | `runtime` | `memory`（调 `db` + `rag` + 压缩端口） |

### 延伸资料与可视化参考图
- **模块边界规范**：[docs/MODULES.md](MODULES.md)（8 子包精确红线与职责定义）
- **完整架构设计**：[docs/ARCHITECTURE.md](ARCHITECTURE.md)（SLO 预算、时序流转、5 表 SQL 蓝图与 ADR-001 ~ ADR-010）
- **可视化参考图**：[architecture-overview.png](assets/architecture-overview.png)（[SVG](assets/architecture-overview.svg)） · [business-flow.png](assets/business-flow.png)（[SVG](assets/business-flow.svg)） · [technical-reference.png](assets/technical-reference.png)（[SVG](assets/technical-reference.svg)）
