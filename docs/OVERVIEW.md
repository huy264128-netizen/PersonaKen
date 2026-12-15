# PersonaKen (`personaken`) — Project Overview

> **一句话定位**：面向实时游戏的**纯 Python 异步 NPC 认知隔离与通用双轨 RAG 运行时库**（无内置 HTTP/RPC 接入层，不接管游戏规则与 Tool 业务合法性）。  
> **阅读主线**：本文聚焦 `src/personaken/` 下的 **8 个平级子包（Module）**，依次说明 **模块静态依赖与动态执行流 → 各模块职责与边界 → 各模块使用的 Lib 选型**。

---

## 1. 模块架构与关系

PersonaKen 在目录上保持 **8 个平级子包**（导入路径简短直观，如 `personaken.rag`、`personaken.epistemic`），在逻辑上严格划分为 **4 层单向无环依赖（DAG）**。纯领域层与基础设施层彼此完全平行隔离，所有跨层协作统一经由 `contracts` 契约层完成依赖反转，最终在 `runtime` 装配接线。

### 1.1 静态依赖关系（4 层无环 DAG）

```mermaid
flowchart TD
    subgraph APP["应用装配层"]
        RT["runtime"]
    end

    subgraph DOMAIN["纯领域层"]
        EP["epistemic"]
        MEM["memory"]
        DIA["dialogue"]
    end

    subgraph INFRA["基础设施层"]
        STO["storage"]
        RAG["rag"]
        ADP["adapters"]
    end

    subgraph CONTRACT["契约层"]
        CON["contracts"]
    end

    RT --> EP
    RT --> MEM
    RT --> DIA
    RT --> STO
    RT --> RAG
    RT --> ADP
    RT --> CON

    EP --> CON
    MEM --> CON
    DIA --> CON
    STO --> CON
    RAG --> CON
    ADP --> CON

    RAG -.-|"禁止依赖"| STO
    DIA -.-|"禁止依赖"| STO

    linkStyle 13,14 stroke:#DC2626,stroke-width:2px,stroke-dasharray: 5 5,color:#DC2626

    classDef app fill:#EEF2FF,stroke:#4F46E5,stroke-width:2px,color:#1E1B4B
    classDef domain fill:#ECFDF5,stroke:#059669,stroke-width:1.5px,color:#064E3B
    classDef infra fill:#FFFBEB,stroke:#D97706,stroke-width:1.5px,color:#78350F
    classDef contract fill:#F1F5F9,stroke:#334155,stroke-width:2px,color:#0F172A

    class RT app
    class EP,MEM,DIA domain
    class STO,RAG,ADP infra
    class CON contract
```

### 1.2 动态执行流关系（单回合 4 步大致执行过程）

> 下图按执行流描绘各模块的串联与并发关系（节点配色与 1.1 分层一致）；实际调用均由 `runtime` 统一编排、经由 `contracts` 传递数据与 `Protocol` 端口，不破坏 1.1 中的静态依赖红线。

```mermaid
flowchart TD
    subgraph S1["Step 1 · 切库与共享嵌入"]
        S1_RT["runtime\n接收回合请求"]
        S1_STO["storage\n切库 + 读活跃对话"]
        S1_ADP["adapters\n计算 1 次共享向量"]
        S1_RT --> S1_STO --> S1_ADP
    end

    subgraph S2["Step 2 · 三轨并发（Fork → Join）"]
        subgraph LA["泳道 A · 世界知识与门控"]
            A1["rag\n召回 world 轻索引"]
            A2["storage\n查认知状态表"]
            A3["epistemic\n门控路由（Miss 调 adapters）"]
            A4["storage\n回表 knowledge_secrets"]
            A1 --> A2 --> A3
            A3 -->|"ALLOW"| A4
        end

        subgraph LB["泳道 B · 角色人设"]
            B1["storage\n加载完整人设"]
        end

        subgraph LC["泳道 C · 个人记忆（免门控）"]
            C1["rag\n召回 npc_memory"]
            C2["memory\n时间与重要性重排"]
            C1 --> C2
        end
    end

    subgraph S3["Step 3 · 对话生成与 Tool 循环"]
        S3_DIA["dialogue\n分级上下文组装（无 BLOCK / 无 DB）"]
        S3_ADP["adapters\n流式生成 & 原生 Tool Loop"]
        S3_DIA <--> S3_ADP
    end

    subgraph S4["Step 4 · 并行收尾"]
        S4_OUT["runtime\n实时流 + DecisionTrace"]
        S4_STO1["storage\n写入 dialogue_messages"]
        S4_MEM["memory\n窗口超限时调 adapters 压缩"]
        S4_RAG["rag\n写入 npc_memory"]
        S4_STO2["storage\n更新游标 archived = 1"]
        S4_STO1 --> S4_MEM --> S4_RAG --> S4_STO2
    end

    S1_ADP --> A1
    S1_ADP --> B1
    S1_ADP --> C1

    A4 --> S3_DIA
    A3 -->|"RUMOR"| S3_DIA
    B1 --> S3_DIA
    C2 --> S3_DIA

    S3_DIA --> S4_OUT
    S3_DIA -.->|"异步后台"| S4_STO1

    classDef app fill:#EEF2FF,stroke:#4F46E5,stroke-width:2px,color:#1E1B4B
    classDef domain fill:#ECFDF5,stroke:#059669,stroke-width:1.5px,color:#064E3B
    classDef infra fill:#FFFBEB,stroke:#D97706,stroke-width:1.5px,color:#78350F

    class S1_RT,S4_OUT app
    class A3,C2,S3_DIA,S4_MEM domain
    class S1_STO,S1_ADP,A1,A2,A4,B1,C1,S3_ADP,S4_STO1,S4_RAG,S4_STO2 infra
```

### 1.3 模块依赖与红线速查矩阵

| 子包 (`src/personaken/`) | 所属逻辑层 | 允许的内部依赖 | 第三方 Lib | 核心标准库 | 架构级硬红线 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`contracts`** | 契约层 | **无** | `pydantic` | `typing` (`Protocol`), `enum`, `dataclasses` | 零内部依赖，不含业务逻辑、DB 或模型 SDK |
| **`epistemic`** | 纯领域层 | 仅 `contracts` | 无 | `asyncio` (`TaskGroup`) | 零 DB / 零 I/O / 零 SDK；超时 Fail-Closed 禁写缓存 |
| **`memory`** | 纯领域层 | 仅 `contracts` | 无 | `asyncio`, `math` | 零 DB / 零 I/O / 零 SDK；严禁触碰客观 `world` 知识 |
| **`dialogue`** | 纯领域层 | 仅 `contracts` | `pydantic` *(Tool Schema)* | `asyncio`, `inspect`, `json` | **物理零 DB 权限**；不校验外部 Tool 业务合法性 |
| **`storage`** | 基础设施层 | 仅 `contracts` | 无 | `sqlite3` (WAL), `asyncio`, `pathlib`, `shutil` | 禁止依赖 `rag` / `adapters` / 领域层；独占 `knowledge_secrets` |
| **`rag`** | 基础设施层 | 仅 `contracts` | `sqlite-vec` | `sqlite3` (`FTS5`), `struct`, `asyncio` | **严禁依赖 `storage`**，物理无法触达深层秘密表 |
| **`adapters`** | 基础设施层 | 仅 `contracts` | `openai`, `pydantic`, `fastembed` *(可选)* | `asyncio`, `typing` | 全仓库唯一依赖外部模型 SDK 的层，外部可 100% 替换 |
| **`runtime`** | 应用装配层 | 全部 7 个下层子包 | `structlog`, `pydantic` | `asyncio`, `contextlib` | 严禁绕过 `epistemic` 将深层秘密直传 `dialogue`；不内置网络接入层 |

---

## 2. 各 Module 职责与使用的 Lib 详解

### 契约层（Contracts Layer）

#### 1. `personaken.contracts`
- **职责定位**：全项目的公共语言与依赖反转边界。
  - 定义跨模块流转的公共数据模型：世界事件、角色双层画像、三态认知级别（`Tier`: `BLOCK` / `RUMOR` / `ALLOW`）、检索候选与上下文载荷、以及全链路可观测对象 `DecisionTrace`。
  - 定义统一异常体系与 4 类可替换端口协议（`Protocol`）：Embedding、认知门控、后台上下文压缩、角色对话生成（含外部闭包 Tool 回调契约）。
- **明确不做**：不包含任何业务逻辑、持久化代码或具体模型 SDK 实现。
- **使用的 Lib**：
  - **`pydantic` (`>=2.10,<3`)**：守护系统外部边界（入参校验、序列化、`DecisionTrace` 结构化定义、LLM 结构化输出模型）。
  - **标准库 `typing.Protocol` / `enum` / `dataclasses`**：声明零侵入的结构化端口契约与轻量值对象。

---

### 纯领域层（Pure Domain Layer · 零 I/O）

> 本层 3 个子包全部**只依赖 `contracts`**，不持有数据库连接、不发网络请求、不 import 模型 SDK；通过内存 Mock 即可毫秒级跑通全量逻辑单测。

#### 2. `personaken.epistemic`
- **职责定位**：角色认知边界与防剧透门控决策核心。
  - 负责世界知识候选（`namespace = 'world'`）的缓存读穿分流：命中 `npc_epistemic_state` 直接复用既有 `tier`（覆盖历史缓存、显式秘密与后天习得，跳过模型、消除认知闪烁）。
  - 对 Cache Miss 子集执行并发轻量门控调度，依据置信度阈值产出三态决策：`BLOCK (< 0.40)` 物理丢弃、`RUMOR (0.40 ~ 0.75)` 放行表层摘要、`ALLOW (>= 0.75)` 标记回表加载深层真相。
  - 强制执行 **Fail-Closed** 兜底：门控超时或解析失败时当轮降级为 `BLOCK`，且**严禁将该故障结果写回状态表**。
- **明确不做**：不直接读写 SQLite、不做向量/全文检索、不绑定具体 LLM SDK。
- **使用的 Lib**：
  - **无第三方核心依赖**（纯 Python 领域逻辑，仅引用 `contracts` 中的模型与端口）。
  - **标准库 `asyncio`**：通过 `asyncio.TaskGroup` 并发扇出 Miss 项门控评估，并控制单次门控超时边界。

#### 3. `personaken.memory`
- **职责定位**：角色个人长期记忆与“上下文压缩即 RAG 化（Compaction-to-RAG）”策略模块。
  - 维护活跃对话窗口水位策略（软水位触发后台异步压缩；硬水位强制推进游标防死循环）。
  - 编排后台单次轻量模型压缩策略：切出旧对话段 + 附带 2~3 条热尾部只读参考 + 结合预捞 Top-5 相似旧记忆，按独立原子事件切割、过滤纯闲聊、推进已完结事件游标 `archived_up_to_msg_id`（防腰斩正在聊的话题），并产出轻量 `ADD / UPDATE` 记忆覆写指令。
  - 负责个人记忆召回后的时间衰减（Recency）与重要性（Importance）融合重排规则，以及“玩家口头撒谎仅以主观视角进入 `npc_memory`”的隔离语义。
- **明确不做**：不直接操作 SQLite 或向量索引；不读写客观世界知识（`world`）。
- **使用的 Lib**：
  - **无第三方核心依赖**（纯 Python 策略逻辑，依赖 `contracts` 端口与数据契约）。
  - **标准库 `asyncio` / `math`**：异步编排压缩决策、计算 `tick` 时间衰减与相关性综合打分。

#### 4. `personaken.dialogue`
- **职责定位**：角色对话上下文组装、流式生成编排与原生 Tool Calling 循环。
  - 按权限清晰分槽组装提示词上下文（`[完整人设]`、`[活跃对话窗口]`、`[个人记忆]`、`[确凿认知 ALLOW]`、`[模糊传闻 RUMOR]`），保证被丢弃的 `BLOCK` 信息在内存中物理不存在。
  - 驱动对话模型端口以 `AsyncIterator` 实时透传流式文本；当模型原生触发 `tool_calls` 时，自动将外部传入的 Python 函数/闭包暴露为标准 Tool 定义，并发回调外部闭包并将 `role="tool"` 回应回注模型继续流式生成。
- **明确不做**：**物理零数据库连接权限**；不内置动作沙箱，不校验外部 Tool 的游戏库存、数值限幅、状态机或调用次数上限（全部归外部闭包自身及其 `role="tool"` 回应）。
- **使用的 Lib**：
  - **`pydantic` (`>=2.10,<3`)**：配合函数签名元数据，自动从外部 Python 函数/闭包抽取标准 Tool JSON Schema 并完成边界参数校验。
  - **标准库 `asyncio` / `inspect` / `json`**：驱动流式异步迭代与并发回调外部 Tool，解析闭包函数签名与 docstring，序列化工具参数与返回载荷。

---

### 基础设施层（Infrastructure Layer · 承载 I/O）

> 本层 3 个子包各自承载单一维度的 I/O 或外部 SDK，彼此**零横向依赖**，仅依赖 `contracts`。

#### 5. `personaken.storage`
- **职责定位**：Per-Session SQLite 单文件存档生命周期与核心状态持久化模块。
  - 维护 `session_id -> {session_id}.db` 的连接路由与 WAL 模式初始化，支持单文件级别的存档热拷贝、读档切换、多周目分叉与删除。
  - 独占管理 4 张非检索主表：
    1. `knowledge_secrets`（深层世界秘密正文，**物理隔离墙下方，仅本模块可读写**，支持 `ALLOW` 批量 `IN (...)` 主键回表）；
    2. `npc_epistemic_state`（统一 `(npc_id, fact_id) -> tier` 认知状态表）；
    3. `npc_profiles`（双层人设表：`cognitive_profile` + `persona_prompt`）；
    4. `dialogue_messages`（按 `npc_id` 托管的活跃短期对话窗口，带 `archived` 归档标记）。
- **明确不做**：不承担向量/全文检索；不包含任何门控策略或提示词拼装逻辑。
- **使用的 Lib**：
  - **无第三方依赖**（不引入 ORM 或外置数据库服务，保持单文件嵌入式极简架构）。
  - **标准库 `sqlite3` / `asyncio` / `pathlib` / `shutil` / `json`**：驱动 SQLite WAL 事务读写、将阻塞 I/O 安全卸载出事件循环、执行 `.db` 文件路由与原子级存档拷贝/分叉。

#### 6. `personaken.rag`
- **职责定位**：通用嵌入式双轨混合检索引擎。
  - 统一管理 1 张表层文档表 `rag_documents` 及唯一一套配套虚表（`vec_rag_docs` 向量索引 + `fts_rag_docs` 全文索引），同时服务：
    - `namespace = 'world'`（严格约束 ~40 Tokens 的世界事件表层摘要）；
    - `namespace = 'npc_memory'`（按 `owner_npc_id` 严格隔离的角色个人长期记忆）。
  - 在扁平元数据过滤（`event_tick` / `visible_from_tick` / `region_id` / `faction_mask` / `owner_npc_id`）后的合法 `rowid IN (...)` 子集内执行向量 + BM25（RRF）混合召回，杜绝跨轨与跨 NPC 召回挤压。
- **明确不做**：**严禁 import `storage`，物理上无法触达 `knowledge_secrets` 深层秘密表**；不做认知门控，不做地图拓扑或消息传播仿真。
- **使用的 Lib**：
  - **`sqlite-vec` (`>=0.1.6`)**：SQLite 嵌入式向量检索扩展，驱动 `vec_rag_docs` 虚表完成本地低延迟近邻检索。
  - **标准库 `sqlite3` (内置 `FTS5`) / `struct` / `asyncio` / `json`**：驱动 `FTS5` 关键词召回与 RRF 融合、将浮点向量打包为 `sqlite-vec` 二进制格式并管理异步安全访问。

#### 7. `personaken.adapters`
- **职责定位**：外部模型能力的默认可拔插适配层（全仓库唯一直接依赖外部模型 SDK 的模块）。
  - 基于 `contracts` 定义的 4 类模型端口提供开箱即用的默认实现：Embedding、轻量认知门控（优先支持单 Token `logprobs` + KV Prefix Caching）、轻量后台压缩、主力角色对话生成（支持流式与原生 Tool Calling）。
  - 同时兼容云端 OpenAI API 与本地 OpenAI-Compatible 推理服务（vLLM / Ollama / llama.cpp），并可选启用本地离线 ONNX Embedding；外部宿主也可完全绕过本模块注入自定义端口实现。
- **明确不做**：不持有业务状态、不触碰数据库或本地存档。
- **使用的 Lib**：
  - **`openai` (`>=1.60`)**：核心异步客户端 `openai.AsyncOpenAI`，承载流式 Chat Completions、原生 Tool Calling、门控 `logprobs` 与远程 Embedding 调用。
  - **`pydantic` (`>=2.10,<3`)**：校验与解析模型返回的结构化 JSON（如后台压缩的原子事件与 `ADD/UPDATE` 指令）。
  - **`fastembed` (`>=0.6`，可选依赖组 `[local-embed]`)**：基于 ONNX Runtime 的本地离线向量嵌入，将 Step 1 共享向量计算压入毫秒级且免外网依赖。

---

### 应用装配层（Application / Composition Layer）

#### 8. `personaken.runtime`
- **职责定位**：全仓库唯一的依赖注入装配根（Composition Root）与对外 Python 异步 SDK 入口。
  - 暴露简洁的 Pythonic 接口（如 `PersonaKen`、`async with ken.session(session_id)`、`TurnHandle`），将外部注入的模型适配器、闭包工具与下层 7 个模块完成依赖接线。
  - 编排 **4 步 Fork-Join 并发主流程**：
    1. **Step 1（切库 & 共享嵌入）**：`storage` 路由 `{session_id}.db` + 读取活跃对话拼接，经 `adapters` 计算 **1 次**共享 Query 向量；
    2. **Step 2（三轨并发 `asyncio.gather`）**：泳道 A（`rag: world` + `storage` 状态表 + `epistemic` 门控 + `ALLOW` 回表 `secrets`）|| 泳道 B（`storage` 完整人设加载）|| 泳道 C（`rag: npc_memory` 免审直通 + `memory` 重排）；
    3. **Step 3（分级对话 & Tool Loop）**：`dialogue` 分槽组装并经 `adapters` 流式生成与回调外部闭包；
    4. **Step 4（并行收尾）**：实时流与 `DecisionTrace` 立即返回宿主，后台异步经 `storage` / `memory` / `adapters` / `rag` 完成对话落盘与超限压缩归档。
  - 托管后台异步任务生命周期与优雅退出，并记录全链路结构化日志与审计轨迹。
- **明确不做**：严禁绕过 `epistemic` 把 `storage` 的深层秘密直接传给 `dialogue`；不内置 FastAPI / HTTP / WebSocket 服务端。
- **使用的 Lib**：
  - **`structlog` (`>=24.4`)**：全链路结构化日志记录（按 `session_id` / `npc_id` / 阶段耗时与门控决策输出可观测上下文）。
  - **`pydantic` (`>=2.10,<3`)**：SDK 入口配置与对外返回对象校验。
  - **标准库 `asyncio` / `contextlib`**：编排 `asyncio.gather` 三轨并发、托管后台 `Task` 生命周期与提供异步上下文管理器。

---

## 3. 项目 Lib 依赖全景（极简清单）

PersonaKen 严格控制外部依赖体积（**4 个核心运行时依赖 + 1 个可选本地嵌入依赖**），不引入 LangChain、LiteLLM、FastAPI、ORM 或外置向量/图数据库：

| 依赖类别 | Lib 名称 | 版本约束 (`pyproject.toml`) | 当前锁定 (`uv.lock`) | 归属模块 | 核心作用 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Core** | `pydantic` | `>=2.10,<3` | `2.14.4` | `contracts` · `dialogue` · `adapters` · `runtime` | 边界数据契约、`DecisionTrace`、LLM JSON 解析、闭包自动抽 Tool Schema |
| **Core** | `sqlite-vec` | `>=0.1.6` | `0.1.9` | `rag` | SQLite 嵌入式向量检索扩展（`vec_rag_docs` 虚表） |
| **Core** | `openai` | `>=1.60` | `3.69.1` | `adapters` | 默认 `AsyncOpenAI` 适配（对话流式 / Tool Calling / 门控 / 兼容本地推理） |
| **Core** | `structlog` | `>=24.4` | `26.1.0` | `runtime` | 结构化日志与实时链路耗时 / 决策观测 |
| **Optional** | `fastembed` | `>=0.6` (`[local-embed]`) | `0.10.0` | `adapters` | 可选本地离线 ONNX Embedding（零外网低延迟向量计算） |
| **Dev** | `pytest` / `pytest-asyncio` | `>=8.3` / `>=0.24` | `9.2.0` / `1.5.0` | `tests/` | 异步单测与集成测试（纯领域层零 I/O 毫秒级验证） |
| **Dev** | `ruff` | `>=0.8` | `0.17.7` | 全局代码质量 | Lint、格式化与 import 规范检查 |

- **运行环境与构建**：Python `>=3.11`（项目默认 `3.12`）+ `uv` (`uv_build`)。

---

## 4. 模块协作与延伸文档

### 4 步并发主流程中的模块协作映射

| 流程阶段 | 编排入口 | 参与子包 |
| :--- | :--- | :--- |
| **Step 1 · 切库与共享嵌入** | `runtime` | `storage` · `adapters` |
| **Step 2 · 三轨并发与门控** | `runtime` | `rag` · `storage` · `epistemic` · `memory` · `adapters` |
| **Step 3 · 对话与原生闭包 Tool** | `runtime` | `dialogue` · `adapters` · 外部闭包 |
| **Step 4 · 并行收尾与异步压缩** | `runtime` | `storage` · `memory` · `adapters` · `rag` |

### 延伸资料与可视化参考图
- **模块边界规范**：[docs/MODULES.md](MODULES.md)（8 子包精确红线与职责定义）
- **完整架构设计**：[docs/ARCHITECTURE.md](ARCHITECTURE.md)（SLO 预算、时序流转、5 表 SQL 蓝图与 ADR-001 ~ ADR-010）
- **可视化参考图**：[architecture-overview.png](assets/architecture-overview.png)（[SVG](assets/architecture-overview.svg)） · [business-flow.png](assets/business-flow.png)（[SVG](assets/business-flow.svg)） · [technical-reference.png](assets/technical-reference.png)（[SVG](assets/technical-reference.svg)）
