# PersonaKen (`personaken`) 核心架构设计文档

> **文档范围**：定义 `PersonaKen` 的核心设计目标与量化约束、极简 4 步并发执行管线、技术栈选型与 Hexagonal 包分层架构。  
> **运行形态**：纯 Python 异步运行时库（Pure Python Async Library；不含内置 HTTP/FastAPI 接入层）。

---

## 目录

1. [一、设计目标与约束指标（Design Goals & Engineering Constraints）](#一设计目标与约束指标design-goals--engineering-constraints)
2. [二、极简 4 步并发运行流程（End-to-End Fork-Join Pipeline）](#二极简-4-步并发运行流程end-to-end-fork-join-pipeline)
3. [三、技术栈选型与架构级应用方式（Tech Stack & Architectural Application）](#三技术栈选型与架构级应用方式tech-stack--architectural-application)
4. [四、已拍板架构决策（ADR-001 ~ ADR-010）](#四已拍板架构决策adr-001--adr-010)

---

## 一、设计目标与约束指标（Design Goals & Engineering Constraints）

**PersonaKen** 是一个纯 Python、引擎无关、面向实时游戏的**角色认知边界模拟与通用双轨 RAG 运行时库（Epistemic Isolation & Two-Stage Gated Retrieval Runtime）**。

其核心架构收敛为四个极简支柱：
1. **Session 即存档实例（`session_id -> {session_id}.db`）**：每个 `session_id` 映射独立的单文件 SQLite 数据库，仅用 **5 张表 + 1 套通用虚表** 完整封装世界知识、NPC 画像、`tier` 状态缓存、活跃对话窗口与个人长期记忆。
2. **通用 `personaken.rag` + 物理分表防剧透**：统一双轨混合检索引擎同时索引 `world`（仅 ~40 tok 表层摘要）与 `npc_memory`（个人私有记忆）；深层 `knowledge_secrets` 物理隔离在 `rag` 模块之外，绝不进入未获 `ALLOW` 授权的对话上下文。
3. **三轨并发 + 统一 `tier` 状态表 + 压缩即 RAG 化**：每轮算 1 次共享 Query 向量，`asyncio.gather` 三轨并发；世界知识命中状态表即 0ms 直读，未命中才 `TaskGroup` 并发轻量门控；窗口超限时后台 1 次异步 Call 按原子事件切割压缩并顺便写入 `rag_documents (npc_memory)`。
4. **纯 Python 库边界与外部主权**：不内置 FastAPI/Sidecar 接入层；角色对话层走标准原生 `openai.AsyncOpenAI` Tool Calling 循环，一切 Tool 合法性校验与执行全在外部 Tool 自身的 `role="tool"` 回应中闭环。

### 1.1 四大核心设计目标

#### 目标 1：物理级防剧透（Zero-Leak Epistemic Isolation）
- **解决痛点**：传统游戏 RAG 直接把完整世界设定塞入上下文，靠 Prompt 要求“装作不知道”，在长上下文与玩家诱导下极易剧透出戏（OOC）。
- **架构不变量（Hard Invariant）**：
  1. **存储与模块物理隔离**：通用 `rag` 模块的 `rag_documents` 严禁存放深层秘密；`secret_content` 独立存于 `knowledge_secrets`，`rag` 模块与认知门控层均无权访问该表。
  2. **上下文零泄漏**：任何在硬过滤中被排除、或最终 `tier = 'BLOCK'` 的条目，其任何文本片段（包括 `title`、表层 `content`、`secret_content`）**严禁进入角色对话生成层的上下文**。
  3. **依赖隔离**：`DialogueGenerator` 不持有 SQLite 连接，从模块依赖层杜绝越权读取未门控数据。
  4. **Fail-Closed 默认安全**：当认知门控模型超时、解析异常或无法校准时，本轮默认降级为 `BLOCK` 且**严禁将该故障结果写入状态缓存表**，避免一次网络抖动让角色永久失忆。

#### 目标 2：统一 `tier` 状态缓存与双轨记忆（Unified Tier State & Compaction-to-RAG）
- **世界知识（`namespace = 'world'`）**：
  - 使用统一表 `npc_epistemic_state(npc_id, fact_id -> tier)` 不区分来源地统一承载**门控缓存、显式声明秘密与后天习得**：
    - `BLOCK`（门控置信度 `< 0.40`）：物理丢弃，终止流转。
    - `RUMOR`（门控置信度 `0.40 ~ 0.75`）：仅放行 ~40 tok 表层摘要，标注为 `[模糊传闻]`。
    - `ALLOW`（门控置信度 `>= 0.75`）：批量主键回表 `knowledge_secrets`，加载完整真相并标注为 `[确凿认知]`。
  - **统一读穿语义**：查表命中 → **0ms 直读 `tier`，跳过门控模型**；未命中 → 轻量门控模型首次评估后写回 `tier`；显式声明秘密/后天习得 → 宿主直接 `UPSERT tier`。
- **角色个人长期记忆（`namespace = 'npc_memory'`）**：
  - 活跃对话窗口超限时，后台异步通过 **1 次轻量 LLM Call** 按独立原子事件切割压缩（滤除闲聊 + 推进已完结事件游标防腰斩 + 预捞 Top-5 相似旧记忆做轻量 `ADD/UPDATE` 覆写），顺便写入通用 `rag_documents (namespace='npc_memory')`；后续检索按 `owner_npc_id` 严格私有隔离，**免门控直通对话层**。
  - **玩家口头撒谎/试探**：短期留存于 `dialogue_messages`，长期压缩后以主观视角归档入 `npc_memory`（如“玩家曾自称是特使”），绝不污染客观 `world` 知识。

#### 目标 3：实时低延迟并发吞吐（Fork-Join Real-Time Pipeline）
- **单次共享向量**：每轮拼接活跃对话上下文，仅算 **1 次** Query Embedding，零独立 Query 改写模型跳数。
- **三轨并行扇出（`asyncio.gather`）**：世界知识检索门控（泳道 A）、完整人设加载（泳道 B）、个人记忆 RAG 召回（泳道 C）完全并发执行，总前置耗时仅受最慢分支（仅泳道 A 存在 Cache Miss 时）制约。
- **门控内部并发扇出（`asyncio.TaskGroup`）**：单条世界轻索引严格约束在 **~40 Tokens**，NPC 极简认知画像 ~100 Tokens；所有 Miss 候选并发评估，命中多条 `ALLOW` 时合并为单次 SQL `IN (...)` 批量回表。
- **并行收尾与零阻塞压缩**：实时 `AsyncIterator` 台词流直接返回宿主，落盘 `dialogue_messages` 与后台上下文压缩完全异步不阻塞推流。

#### 目标 4：极简纯 Python 边界与外部主权（Pure Python Core & External Sovereignty）
- **接入层归外部**：PersonaKen 仅作为纯 Python 异步库提供服务（不内置 FastAPI / HTTP / WebSocket 服务端），跨语言游戏引擎或微服务如需网络接入，由外部宿主自行包一层薄网关。
- **世界真相与 Tool 合法性归外部**：游戏引擎/宿主永远是唯一的 Ground Truth（PersonaKen 不做地图拓扑或消息传播仿真）；对话层采用标准的原生 `openai.AsyncOpenAI` Tool Calling 循环——模型原生先发 `tool_calls`，直接透传回调外部 Tool，**一切参数校验、背包库存、数值限幅、任务状态机与调用上限全在外部 Tool 自身的执行与 `role="tool"` 回应中解决**，回注模型后自然输出言行一致的台词。

---

### 1.2 量化工程约束与性能预算（SLO Budgets）

| 约束项 | 目标指标 / 硬性上限 | 越界 / 异常处置策略 |
| :--- | :--- | :--- |
| **防剧透泄漏率（`BLOCK` → 对话层）** | **0%**（架构级硬约束） | `rag` 与 `knowledge_secrets` 物理隔离 + 单元测试断言 |
| **已落表条目（含显式/后天改 `tier`）误杀率** | **0%**（跳过门控模型） | 命中 `npc_epistemic_state` 直接按 `tier` 执行 |
| **单条世界索引 Token 体积** | **~40 Tokens**（硬上限 64 Tokens） | 写入期校验约束表层摘要长度 |
| **粗召回候选上限（Top-K）** | 世界轨 `8 ~ 12` 条；个人记忆轨 `3 ~ 5` 条 | 预过滤 `rowid IN (...)` 防跨轨/跨 NPC 挤压 |
| **Step 1 + 泳道 B/C 耗时** | **< 15 ms**（p95，本地 ONNX 嵌入 + SQLite） | 单次共享向量 + WAL 并发读 |
| **泳道 A 查表 + 认知门控耗时** | 缓存命中 **< 1 ms**；未命中 **< 150–250 ms** | `TaskGroup` 并发扇出 + `400ms` 超时 Fail-Closed 且**不落盘** |
| **纯对话回合首字延迟（TTFT）** | **< 800 ms**（全命中时 **< 450 ms**） | 原生流式 `AsyncIterator` 首包直出 |
| **后台上下文压缩开销** | **0 ms 实时阻塞**（后台 1 次轻量 Call） | 失败时保留 `archived = 0` 下次顺延重试；设硬水位防无限膨胀 |
| **存档一致性边界** | **`session_id` = 单文件 SQLite (WAL)** | 存档/读档/分叉等价于原子文件拷贝与切换 |

---

## 二、极简 4 步并发运行流程（End-to-End Fork-Join Pipeline）

### 2.1 可视化并发流程图与时序总览

- **并发 Fork-Join 与显式分支流程图**：![PersonaKen Business Flow](assets/business-flow.png)
- **系统架构与表边界总览图**：![PersonaKen Architecture Overview](assets/architecture-overview.png)

```mermaid
sequenceDiagram
    autonumber
    participant Caller as External Python Host<br/>(Ground Truth & External Tools)
    participant Core as PersonaKen Core<br/>(Session Router & Orchestrator)
    participant RAG as personaken.rag + SQLite<br/>({session_id}.db)
    participant Gate as 认知门控层<br/>(Protocol + AsyncOpenAI)
    participant Dial as 角色对话生成层<br/>(Protocol + AsyncOpenAI)

    Note over Caller,RAG: [旁路写入] 上报世界事件入 rag(world)+secrets，或直接 UPSERT npc_epistemic_state.tier
    Caller--)Core: ingest_world_event / set_epistemic_tier(session_id, npc_id, fact_id, tier)
    Core--)RAG: 原子写入 {session_id}.db

    Note over Caller,Dial: [实时回合] 纯 Python Async API 调用
    Caller->>Core: Step 1. turn(session_id, npc_id, player_msg, tick, tools, tool_handler)
    Core->>RAG: 切库 {session_id}.db -> 读活跃 dialogue_messages -> 拼接算 1 次共享向量

    par Step 2a · 泳道 A（世界知识）
        Core->>RAG: 扁平过滤 + rag(world) 预过滤混合召回 (~40 tok 轻索引)
        RAG-->>Core: Top-K 世界候选 + 批量查 npc_epistemic_state (Hit + Miss)
        opt 存在 Cache Miss
            Core->>Gate: TaskGroup 并发轻量门控 (极简认知画像 + Miss 轻索引)
            Gate-->>Core: 置信度与三态 tier
            Core--)RAG: 正常结果落盘（超时降级 BLOCK 不落盘）
        end
        opt 最终存在 ALLOW
            Core->>RAG: 批量主键回表 SELECT secret_content FROM knowledge_secrets
            RAG-->>Core: Full Secret Content
        end
    and Step 2b · 泳道 B（角色人设）
        Core->>RAG: 读 npc_profiles.persona_prompt + 装载外部 Tools
        RAG-->>Core: Persona Prompt
    and Step 2c · 泳道 C（个人长期记忆，免门控）
        Core->>RAG: rag(npc_memory, owner_npc_id=npc_id) + Recency/Importance 排序
        RAG-->>Core: Top-K Personal Memories (直通)
    end

    Note over Core,Dial: JOIN 汇聚同步 -> Step 3 分级上下文组装 (无 DB 连接，BLOCK 物理不存在)
    Core->>Dial: 发起原生流式 Chat Completions

    loop 原生 Tool Calling 循环（若触发 tool_calls）
        Dial-->>Core: finish_reason = "tool_calls"
        Core->>Caller: 透传回调外部 Tool（合法性/库存/限幅/上限全在外部 Tool 内解决）
        Caller-->>Core: 返回标准 role="tool" 回应（成功 / 限幅实际值 / 拒绝原因）
        Core->>Dial: 回注 role="tool" 继续流式推理
    end

    par Step 4a · 实时流返回宿主
        Dial-->>Core: Text Delta Chunks
        Core-->>Caller: AsyncIterator 逐 Token 实时流 + DecisionTrace
    and Step 4b · 后台异步落盘与压缩 RAG 化
        Core--)RAG: 追加写入 dialogue_messages
        opt 活跃窗口触及压缩上限
            Core--)Gate: 后台 1 次异步 Call（按原子事件切割 + 滤闲聊 + 推进游标 + 轻量 ADD/UPDATE）
            Gate--)Core: archived_up_to_msg_id + memory operations
            Core--)RAG: 向量化写入 rag_documents(npc_memory) 并置旧原文 archived = 1
        end
    end
```

---

### 2.2 四步管线与关键边界拆解

#### Step 1：接入切库与共享嵌入准备（Session Routing & Shared Embedding）
- **独立存档路由**：`SessionDBManager` 根据 `session_id` 路由到独立的 `{session_id}.db`（SQLite WAL 模式），不同存档/测试用例物理文件隔离。
- **单次共享向量**：读取该 NPC 在 `dialogue_messages` 中未归档（`archived = 0`）的活跃对话窗口，**直接与本轮用户输入拼接**，仅计算 **1 次** Query Embedding 供 Step 2 泳道 A 与泳道 C 复用（零 Query 改写模型延迟，自然处理多轮指代）。

#### Step 2：三轨并发加载、通用 RAG 检索与认知门控（`asyncio.gather`）
三轨互无数据依赖，通过 `asyncio.gather` 并发扇出并在 `JOIN` 同步汇聚：
1. **泳道 A — 世界知识检索与门控（主耗时路径）**：
   - **扁平元数据硬过滤**：纯 SQLite `WHERE`（`event_tick <= tick`、`visible_from_tick <= tick`、`region` / `faction_mask`）`UNION` 状态表中该 NPC 非 `BLOCK` 的条目（覆盖 `visibility_scope = 'PRIVATE'` 私有秘密）；**不做**地图拓扑与传播仿真。
   - **通用 `personaken.rag` 预过滤召回**：在合法 `rowid IN (...)` 子集内执行 `sqlite-vec` + `FTS5` (RRF)，防止与 `npc_memory` 互相挤压；仅投影 ~40 tok 表层摘要，物理不碰 `knowledge_secrets`。
   - **状态表读穿与并发门控**：
     - 批量查 `npc_epistemic_state(npc_id, fact_id)`：**Hit 0ms 直读 `tier`**（覆盖历史缓存、显式秘密与后天修改 `tier`）；
     - 仅 **Miss** 子集通过 `asyncio.TaskGroup` 并发扇出给轻量门控模型，正常返回结果写回状态表（`BLOCK < 0.40` / `RUMOR 0.40~0.75` / `ALLOW >= 0.75`）；超时/异常 Fail-Closed 降级为 `BLOCK` 且**绝不落盘**。
   - **三态分流**：`BLOCK` 立即丢弃（不连入 `JOIN`）；`RUMOR` 放行表层摘要；多条 `ALLOW` 合并为单次 SQL `WHERE fact_id IN (...)` 批量回表 `knowledge_secrets`。
2. **泳道 B — 角色画像加载**：并行读取 `npc_profiles.persona_prompt` 并装载宿主传入的 `Tools` 定义（`< 2ms`）。
3. **泳道 C — 个人长期记忆 RAG（免门控直通）**：调用同一 `personaken.rag` 模块（`namespace = 'npc_memory'`、强制 `owner_npc_id = npc_id`、`active = 1`），融合 `Relevance(vec+BM25) + Recency(tick衰减) + Importance` 取 Top-K，**跳过认知门控直达 `JOIN`**（`< 10ms`）。

#### Step 3：角色对话生成与原生 Tool Calling 循环
- **分级分槽组装**：将 `[完整人设]`、`[活跃对话窗口]`、`[个人过往记忆(轨C)]`、`[确凿认知(ALLOW)]`、`[模糊传闻(RUMOR)]` 清晰分槽组装；`BLOCK` 条目在内存中物理不存在。
- **原生 Tool Loop**：调用 `DialogueGenerator`（默认 `openai.AsyncOpenAI`）：
  - 无工具调用时首包即作为 `AsyncIterator` 逐 Token 透传给调用方；
  - 触发原生 `tool_calls` 时直接回调宿主传入的 `ToolHandler`（支持外部多工具并发执行）。**一切参数/库存/限幅/调用上限的合法性校验均在外部 Tool 自身执行并直接体现在标准 `role="tool"` 响应中**，PersonaKen 忠实回注模型继续流式生成，确保言行一致。

#### Step 4：并行收尾与后台异步压缩 RAG 化（Compaction-to-RAG）
- **实时推流不等待持久化**：台词流与 `DecisionTrace` 即时返回外部调用方；后台异步将本轮对话追加写入 `dialogue_messages`。
- **后台 1 次 Call 压缩顺便 RAG 化**：当未归档消息触及活跃窗口上限时，异步切出较早对话段 + 2~3 条热尾部只读参考 + 本地 0ms 预捞的 Top-5 相似旧记忆，由轻量模型 **1 次 Call** 完成：
  1. **按独立原子事件切割**（1 件事 = 1 条 `npc_memory` = 1 个独立向量，防向量语义稀释）；
  2. **过滤纯闲聊废话**（不产出条目）；
  3. **返回已完结游标 `archived_up_to_msg_id`**（防腰斩正在聊的事件；触及硬水位时强制推进防死循环）；
  4. **轻量 `ADD / UPDATE` 覆写**（合并更新旧事件并将旧条 `active = 0`，免去重型图数据库）。
  - 写入 `rag_documents (namespace='npc_memory')` 并标记旧原文 `archived = 1`；若后台压缩失败，保持 `archived = 0` 下次顺延重试，零影响实时对话。

---

## 三、技术栈选型与架构级应用方式（Tech Stack & Architectural Application）

### 3.1 技术栈全景矩阵

| 逻辑层次 | 平级子包 (`src/personaken/`) | 选定技术栈（已锁定） | 架构级核心角色 |
| :--- | :--- | :--- | :--- |
| **公共类型层** | `types/` | **`typing.Protocol`** + **`Pydantic v2` (`2.14.4`)** | 零内部依赖：数据契约、`DecisionTrace` 与 4 个可替换端口 |
| **基础设施层** | `db/` · `rag/` · `llm/` | **SQLite (WAL/`FTS5`)** + **`sqlite-vec` (`0.1.9`)** + **`openai` (`3.69.1`)** + 可选 **`fastembed`** | 单文件存档与业务表 · 通用双轨向量/全文索引 · 默认 `AsyncOpenAI` 客户端（可 100% 替换），三者职责正交互不依赖 |
| **业务领域层** | `knowledge/` · `memory/` · `actor/` | **Python 3.12 (`>=3.11`)** + **`asyncio`** + **`Pydantic v2`** *(闭包 Schema)* | 世界知识门控闭环（调 `db`/`rag`） · 个人记忆与压缩闭环（调 `db`/`rag`） · 角色演出与原生闭包 Tool 循环（仅依赖 `types`，物理零 DB 权限） |
| **应用装配层** | `runtime/` | **`asyncio`** + **`structlog` (`26.1.0`)** + **`uv 0.13.14`** | 唯一依赖注入接线点、4 步 Fork-Join 编排与对外 Python SDK（`PersonaKen` / `Session` / `TurnHandle`） |

---

### 3.2 极简 5 表 + 1 套通用虚表物理蓝图（`{session_id}.db`）

```sql
-- 1. 通用 RAG 文档表（personaken.rag 统一托管 world 表层索引 + npc_memory 个人记忆）
--    仅需 1 套配套虚表：vec_rag_docs (sqlite-vec) + fts_rag_docs (FTS5)
--    红线：严禁存放深层秘密正文；查询必须按 namespace (+ owner_npc_id) 预过滤 rowid 防挤压
CREATE TABLE rag_documents (
    rowid             INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id            TEXT UNIQUE NOT NULL,     -- world: fact_id | npc_memory: memory_id
    namespace         TEXT NOT NULL,            -- 'world' | 'npc_memory'
    owner_npc_id      TEXT,                     -- world 为 NULL；npc_memory 必填，严格私有隔离
    event_tick        INTEGER NOT NULL,
    visible_from_tick INTEGER NOT NULL,
    region_id         TEXT,                     -- NULL 表示全局，否则为扁平区域标识
    visibility_scope  TEXT NOT NULL,            -- 'PUBLIC' | 'FACTION' | 'PRIVATE'
    faction_mask      INTEGER NOT NULL DEFAULT 0,
    title             TEXT NOT NULL DEFAULT '',
    content           TEXT NOT NULL,            -- world: ~40 tok 表层摘要 | npc_memory: 原子个人记忆
    tags_json         TEXT NOT NULL DEFAULT '[]',
    importance        REAL NOT NULL DEFAULT 0.5,
    active            INTEGER NOT NULL DEFAULT 1 -- 1 = 有效；0 = 被 UPDATE 覆写或软删除
);
CREATE INDEX idx_rag_world_filter ON rag_documents(namespace, active, visible_from_tick, region_id);
CREATE INDEX idx_rag_npc_memory   ON rag_documents(namespace, owner_npc_id, active);

-- 2. 世界事件深层正文表（物理隔离墙下方：personaken.rag 与认知门控层严禁访问）
CREATE TABLE knowledge_secrets (
    fact_id            TEXT PRIMARY KEY REFERENCES rag_documents(doc_id) ON DELETE CASCADE,
    secret_content     TEXT NOT NULL,
    epistemic_metadata TEXT
);

-- 3. 统一认知状态表（仅针对 namespace='world'；不区分来源，一张表统管缓存/显式/后天习得）
CREATE TABLE npc_epistemic_state (
    npc_id             TEXT NOT NULL,
    fact_id            TEXT NOT NULL REFERENCES rag_documents(doc_id) ON DELETE CASCADE,
    tier               TEXT NOT NULL,           -- 'BLOCK' | 'RUMOR' | 'ALLOW'
    confidence         REAL,                    -- 门控打分；引擎直接写入时可为 NULL
    updated_tick       INTEGER NOT NULL,
    PRIMARY KEY (npc_id, fact_id)
);

-- 4. NPC 双层画像表
CREATE TABLE npc_profiles (
    npc_id             TEXT PRIMARY KEY,
    cognitive_profile  TEXT NOT NULL,           -- ~80-150 Tokens，喂认知门控层
    persona_prompt     TEXT NOT NULL,           -- 完整性格与表演指导，喂角色对话生成层
    faction_mask       INTEGER NOT NULL DEFAULT 0,
    default_region_id  TEXT
);

-- 5. Session 活跃对话窗口表（服务于 Step 1 共享向量拼接 与 Step 3 短期对话窗口）
CREATE TABLE dialogue_messages (
    msg_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    npc_id             TEXT NOT NULL,
    role               TEXT NOT NULL,           -- 'user' | 'assistant' | 'tool'
    content            TEXT NOT NULL,
    tool_meta_json     TEXT,                    -- 可选：记录 tool_calls 与外部 role="tool" 摘要
    archived           INTEGER NOT NULL DEFAULT 0, -- 0 = 活跃窗口；1 = 已压缩归档入 rag_documents
    tick               INTEGER NOT NULL,
    created_at         TEXT NOT NULL
);
CREATE INDEX idx_dialogue_npc_active ON dialogue_messages(npc_id, archived, msg_id);
```

### 3.3 平级 8 子包布局与 4 层逻辑依赖规则

目录上保持扁平平级（导入简短直观，如 `personaken.rag`、`personaken.knowledge`、`personaken.actor`），逻辑上严格遵守 4 层单向无环依赖：

```text
src/personaken/
├── types/           # 【公共类型层】零内部依赖：数据模型、异常与外部可替换 Protocol
├── db/              # 【基础设施层】Per-Session SQLite 存档与 4 张业务表（含 knowledge_secrets）
├── rag/             # 【基础设施层】通用双轨混合检索引擎 (sqlite-vec + FTS5，纯索引库操作)
├── llm/             # 【基础设施层】默认外部模型客户端 (openai / 可选 fastembed)
├── knowledge/       # 【业务领域层】世界知识召回、认知门控与秘密回表闭环（依赖 db, rag, types）
├── memory/          # 【业务领域层】个人长期记忆召回与上下文压缩归档闭环（依赖 db, rag, types）
├── actor/           # 【业务领域层】角色演出：分级上下文组装、流式生成与原生闭包 Tool 循环（仅依赖 types，零 DB）
└── runtime/         # 【应用装配层】依赖注入接线、4 步 Fork-Join 编排与对外 Python SDK
```

依赖规则（高内聚业务闭环 + 严格单向无环 DAG）：

```text
                    ┌───────────────── runtime ─────────────────┐
                    ▼                     ▼                     ▼
                knowledge              memory                 actor
               ┌────┴────┐           ┌────┴────┐         (物理零DB权限)
               ▼         ▼           ▼         ▼                │
              db        rag         db        rag               │
               │         │           │         │                │
               └─────────┴───────────┴─────────┴───▶ types ◀────┘
                                                       ▲
                                                      llm
```

- **包级防剧透硬约束**：`actor` 仅依赖 `types`，物理上零 `db` / `rag` / `sqlite3` 权限；`rag` 只做索引库操作，与 `db` 职责正交互不依赖；`llm` 独立隔离全部外部模型 SDK。
- **高内聚业务模块**：`knowledge` 与 `memory` 直接依赖 `db` 与 `rag` 完整闭环各自业务，避免把查缓存、回表、压缩归档拆碎塞进 `runtime`；测试可直接基于 SQLite `:memory:` 毫秒级跑通。
- **外部完全主导接入与工具**：Tool 由外部直接传 Python 命名闭包函数；HTTP/WebSocket/gRPC 接入层按需在外部宿主自行封装。

> 每个子包的精确职责、对外端口、允许/禁止 import 矩阵与协作映射请参阅 **[docs/MODULES.md](MODULES.md)**。

---

## 四、已拍板架构决策（ADR-001 ~ ADR-010）

| 编号 | 决策主题 | 已确认结论 |
| :--- | :--- | :--- |
| **ADR-001** | **原生 Tool Loop 保证言行一致** | 依托模型原生先触发 `tool_calls`、再根据 `role="tool"` 回应生成台词的机制实现言行一致；纯对话回合首包直出零额外往返。 |
| **ADR-002** | **时空过滤边界** | **不做**地图拓扑图与消息传播仿真。仅保留纯粹的 SQLite 扁平元数据 `WHERE` 过滤，世界物理完全归属游戏引擎。 |
| **ADR-003** | **显式记忆与玩家撒谎边界** | ① 已写入状态表的记忆（含显式声明与后天习得）**不归门控模型管**；② **玩家口头撒谎/试探**短期留存对话窗口，压缩后以主观视角归档入 `npc_memory`，绝不污染客观世界库。 |
| **ADR-004** | **统一 `tier` 状态缓存** | 采用**懒加载按需缓存 + 统一 `npc_epistemic_state(npc_id, fact_id -> tier)` 表**，不区分来源：命中 0ms 直读，未命中才送审落盘，显式与后天习得直接改 `tier`；Fail-Closed 超时降级 `BLOCK` 严禁落盘。 |
| **ADR-005** | **去专有依赖（移除 Jev）** | 移除专有托管门控依赖，统一采用内部 `Protocol` + 默认 **`openai.AsyncOpenAI`** 适配器（优先单 Token `logprobs` + KV Prefix Caching，云端与本地推理通用）。 |
| **ADR-006** | **Tool 合法性与上限全归外部** | PersonaKen 不内置动作沙箱，不校验 Tool 的业务合法性、库存、限幅或调用上限；全部在外部 Tool 自身的执行与标准 `role="tool"` 回应中解决。 |
| **ADR-007** | **Session 实例隔离与上下文直拼** | `session_id` 直接映射独立单文件 `{session_id}.db`；每轮拼接活跃对话上下文算 **1 次共享 Query 向量**，零独立改写模型跳数。 |
| **ADR-008** | **上下文压缩顺便 RAG 化** | 窗口超限时后台异步 **1 次轻量 LLM Call** 按独立原子事件切割 + 滤闲聊 + 推进已完结游标防腰斩 + 轻量 `ADD/UPDATE` 覆写，顺便写入 `npc_memory`，免门控直通对话层。 |
| **ADR-009** | **通用 `personaken.rag` 模块** | 合并 `world` 表层索引与 `npc_memory` 至单套 `rag_documents + vec_rag_docs + fts_rag_docs`（预过滤 `rowid` 防跨轨挤压），同时保持 `knowledge_secrets` 外置物理隔离。 |
| **ADR-010** | **纯 Python 库定位（移除内置接入层）** | 移除 FastAPI / Sidecar 接入层，PersonaKen 仅保留纯 Python 异步调用接口（`AsyncIterator` 流式返回）；跨语言/网络接入由外部宿主按需自行封装。 |
