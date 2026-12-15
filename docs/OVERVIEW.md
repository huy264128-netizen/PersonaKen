# PersonaKen (`personaken`) — Engineering Overview

> **一句话定位**：面向实时游戏的**纯 Python 异步 NPC 认知隔离与通用双轨 RAG 运行时库**。  
> 核心思路：**用单文件 SQLite 物理分表与统一 `tier` 状态表守住认知硬边界；用通用 `rag` 模块合并世界知识与个人记忆检索；接入层（HTTP/RPC）与 Tool 业务合法性全部留给外部宿主。**

---

## 1. 系统全景（1 分钟看懂架构与并发流程）

### 系统架构总览
![PersonaKen Architecture Overview](assets/architecture-overview.png)

### 并发与分支业务流程图
![PersonaKen Business Flow](assets/business-flow.png)

> 矢量源：[architecture-overview.svg](assets/architecture-overview.svg) · [business-flow.svg](assets/business-flow.svg)

---

## 2. 四个核心工程机制

### ① `session_id` = 独立 SQLite 单文件（极简 5 表 + 1 套通用虚表）
- Runtime 维护 `session_id -> {session_id}.db` 路由，一个文件完整封装该存档/世界的 5 张表：
  - `rag_documents`（通用 RAG 表层文档表，配唯一一套 `vec_rag_docs (sqlite-vec)` + `fts_rag_docs (FTS5)`，按 `namespace = 'world' | 'npc_memory'` 隔离）
  - `knowledge_secrets`（世界事件深层正文，**物理隔离墙下方，通用 RAG 与门控层严禁访问**）
  - `npc_epistemic_state`（`(npc_id, fact_id) -> tier` 统一认知状态表）
  - `npc_profiles`（拆分为 ~100-token `cognitive_profile` 与完整 `persona_prompt`）
  - `dialogue_messages`（按 `npc_id` 托管的活跃短期对话窗口，带 `archived` 归档标记）
- **工程收益**：游戏存档、读档、多周目分叉等价于原子级 `.db` 文件拷贝/切换；不同 `session_id` 零写锁竞争、零跨档污染。

### ② 通用 `personaken.rag` 双轨召回 + 三轨并行扇出 (`asyncio.gather`)
- 每轮切库后拼接完整活跃对话上下文，仅计算 **1 次共享 Query 向量**（无 Query 改写模型跳数），随即三轨并行：
  - **泳道 A（`rag: world`）**：扁平元数据过滤 → 预过滤 `rowid IN (...)` 子集内执行 `sqlite-vec + FTS5 (RRF)`（防跨轨挤压），仅投影 ~40 tok 表层摘要 → 查 `npc_epistemic_state`（Hit 0ms 直读 `tier`，Miss 经 `TaskGroup` 并发轻量门控并落盘，超时降级不落盘）→ `BLOCK` 丢弃 / `RUMOR` 表层 / `ALLOW` 批量回表 `knowledge_secrets`。
  - **泳道 B（`npc_profiles`）**：并行加载完整人设与外部 Tools 声明（`< 2ms`）。
  - **泳道 C（`rag: npc_memory`）**：强制 `owner_npc_id = npc_id` 私有隔离 + `Recency / Importance` 重排，**免门控直通对话层**（`< 10ms`）。

### ③ 上下文压缩顺便 RAG 化（后台 1 次异步 Call）
- `dialogue_messages` 触及活跃窗口上限时，后台异步切出旧对话段 + 2~3 条热尾部只读参考 + 本地 0ms 预捞 Top-5 相似旧记忆，用轻量模型 **1 次 Call** 完成：**按独立原子事件切割 + 滤除闲聊废话 + 推进已完结事件游标防腰斩 + 轻量 `ADD/UPDATE` 覆写**，顺便向量化写入 `rag_documents (namespace='npc_memory')` 并标记旧原文 `archived = 1`。
- **玩家撒谎闭环**：短期留在 `dialogue_messages`，长期压缩后以主观视角归档入 `npc_memory`，绝不污染客观 `world` 知识。

### ④ 原生 Tool Calling 闭环 & 纯 Python 库边界
- **原生 Tool Loop**：角色对话层使用 `openai.AsyncOpenAI`（经内部 `Protocol` 暴露，外部可 100% 替换）。模型原生先触发 `tool_calls` → 直接透传回调外部 Tool → **一切参数校验、背包库存、数值限幅、状态机与调用上限全在外部 Tool 自身执行与 `role="tool"` 回应中解决** → 回注模型流式生成言行一致的台词。
- **纯 Python 库定位**：PersonaKen 不内置 FastAPI / HTTP / WebSocket 服务端，直接提供异步 Python SDK (`AsyncIterator` 流式返回)；若需跨语言/网络接入，由外部宿主自行封装接入层。

---

## 3. 分层技术栈与平级 8 子包速查（4 层逻辑分层）

| 逻辑层次 | 平级子包 (`src/personaken/`) | 技术选型 | 核心职责 |
| :--- | :--- | :--- | :--- |
| **契约层** | `contracts/` | `typing.Protocol` + `Pydantic v2` | 零内部依赖：数据模型、异常、端口协议与 `DecisionTrace` |
| **纯领域层** *(零 I/O)* | `epistemic/` · `memory/` · `dialogue/` | `Python 3.12` + `asyncio` | 门控路由与缓存策略 · 压缩归档策略 · 分级组装与原生闭包 Tool Loop |
| **基础设施层** *(I/O)* | `storage/` · `rag/` · `adapters/` | `SQLite(WAL/FTS5)` · `sqlite-vec` · `openai` · 可选 `fastembed` | 单文件存档与 `secrets` 隔离 · 通用双轨 RAG · 默认 `AsyncOpenAI` 适配（可替换） |
| **应用装配层** | `runtime/` | `asyncio` + `structlog` | 依赖注入接线、4 步 Fork-Join 流水线编排与对外 Python SDK |

---

## 4. 明确边界（Non-Goals）

为保持运行时轻量与职责单一，PersonaKen **刻意不做**：
- ❌ **不内置网络接入层（无 FastAPI / Sidecar）**：只提供纯 Python 异步调用接口，HTTP/WS/RPC 网关归外部宿主。
- ❌ **不管 Tool Call 合法性**：不校验游戏库存/数值/任务状态机，不硬编码调用次数上限，全部在外部 Tool 自身的执行与 `role="tool"` 回应中解决。
- ❌ **不做世界物理/传播仿真**：不维护地图拓扑图或消息扩散速度，仅基于扁平元数据过滤。
- ❌ **不绑定专有门控/框架服务**：不依赖闭源决策 API 或重型 Agent 框架。

> 完整表结构 SQL、SLO 量化预算、时序图与架构决策记录（ADR-001 ~ ADR-010）见 **[docs/ARCHITECTURE.md](ARCHITECTURE.md)**；8 个平级子包的精确职责与依赖红线见 **[docs/MODULES.md](MODULES.md)**。
