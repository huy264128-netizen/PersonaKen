# PersonaKen (`personaken`)

> **面向实时游戏的纯 Python 异步 NPC 认知边界模拟与通用双轨 RAG 运行时库**  
> A pure-Python, engine-agnostic **Epistemic Isolation & Dual-Track RAG Runtime** for real-time game NPCs.

PersonaKen 专注解决游戏 NPC 接入大模型时的四个结构性痛点：**全知视角剧透（OOC）**、**概率重审导致的认知闪烁**、**多轮长对话记忆噪声与谎言污染**，以及**实时对话的高延迟阻塞**。核心设计哲学是**极简嵌入式底座 + 物理边界隔离 + 外部主权**：以单文件 SQLite 守住认知硬边界，不内置网络接入层，不侵入游戏业务规则，只做纯粹、可控、低延迟的 Python 异步运行时。

---

## 一图看懂：技术参考总览

![PersonaKen Technical Reference](docs/assets/technical-reference.png)

> 更多专项视图：[系统架构总览图](docs/assets/architecture-overview.png) · [并发与分支业务流程图](docs/assets/business-flow.png)

---

## 核心设计支柱

1. **物理级防剧透（Zero-Leak Epistemic Isolation）**
   - 拒绝依赖脆弱的 Prompt“请假装不知道”，从存储与模块依赖层面实施物理截断：
   - 通用检索引擎 `personaken.rag` 只索引 ~40 Tokens 的表层摘要（`rag_documents`），深层真相独立隔离在 `knowledge_secrets` 表中；`rag` 模块与认知门控层均无权触达正文，对话生成层不持有任何数据库连接。被判为 `BLOCK` 的条目向对话层泄漏率严格为 **0%**。
   - 门控超时或异常采用 **Fail-Closed**（本轮降级 `BLOCK` 且严禁写入缓存）。

2. **单文件存档实例与通用双轨 RAG（`session_id -> {session_id}.db`）**
   - 每个 `session_id` 直接对应一个独立的 SQLite (WAL) 单文件数据库，极简 **5 张核心表 + 1 套通用虚表** 完整封装整个存档的世界知识、角色双层画像、认知状态、活跃对话窗口与个人长期记忆——**存档、读档、平行周目分叉等价于原子级 `.db` 文件热拷贝与切换**。
   - 通用 `personaken.rag` 模块用同一套 `rag_documents + vec_rag_docs (sqlite-vec) + fts_rag_docs (FTS5)`，通过 `namespace ('world' | 'npc_memory')` 与预过滤 `rowid` 隔离双轨检索，避免跨轨与跨 NPC 召回挤压。

3. **统一 `tier` 状态表 + 上下文压缩顺便 RAG 化**
   - **世界知识（`namespace = 'world'`）**：统一表 `npc_epistemic_state(npc_id, fact_id -> tier)` 不区分来源地同时承载**门控缓存、显式声明秘密与后天习得**——命中即 **0ms 直读 `tier`**（跳过门控、零认知闪烁），未命中才并发轻量门控并落盘，显式赋予或后天习得直接 `UPSERT` 改 `tier`（`BLOCK < 0.40` 丢弃 / `RUMOR 0.40~0.75` 表层 / `ALLOW >= 0.75` 批量主键回表 `knowledge_secrets`）。
   - **角色长期个人记忆（`namespace = 'npc_memory'`）**：活跃对话窗口触及上限时，后台异步 **1 次轻量 LLM Call** 按独立原子事件切割 + 滤除闲聊 + 推进已完结事件游标防腰斩 + 轻量 `ADD/UPDATE` 覆写，顺便写入 `rag_documents (npc_memory)` 并归档旧原文。后续检索按 `owner_npc_id` 私有隔离、**免门控直通对话层**。玩家口头撒谎短期留在对话窗口，压缩后以主观视角归档入 `npc_memory`，绝不污染客观世界真相。

4. **4 步 Fork-Join 并发流水线与原生 Tool Calling 闭环**
   - **Step 1（切库 & 共享嵌入）**：路由 `{session_id}.db`，读取并拼接活跃对话窗口，每轮仅计算 **1 次**共享 Query 向量（零独立 Query 改写模型延迟）。
   - **Step 2（三轨并发 `asyncio.gather` → `JOIN`）**：泳道 A（`rag: world` 扁平元数据过滤 + 状态表查表 / `TaskGroup` 并发轻量门控 + `ALLOW` 批量回表） || 泳道 B（`npc_profiles` 完整人设装载） || 泳道 C（`rag: npc_memory` 免审直通）。
   - **Step 3（原生流式对话 & Tool Loop）**：组装分级上下文后调用 `openai.AsyncOpenAI`；纯对话回合首包即流式吐字；模型原生触发 `tool_calls` 时，直接并发回调外部传入的 **Python 函数 / 闭包**，一切参数、库存、限幅与调用上限合法性全在外部函数自身及标准 `role="tool"` 回应中解决，原生回注继续流式生成言行一致的台词。
   - **Step 4（并行收尾）**：`AsyncIterator` 实时台词流与结构化 `DecisionTrace` 零等待返回调用方，同时后台异步写回 `dialogue_messages` 并在窗口超限时触发压缩归档。

---

## Pythonic 调用形态

```python
async with ken.session("save_01") as session:
    await session.upsert_npc(innkeeper_profile)
    await session.ingest_event(tavern_fire_event)
    await session.set_tier("innkeeper", "evt_fire_01", Tier.ALLOW, tick=101)

    turn = session.chat(
        npc_id="innkeeper",
        message="昨晚那场火怎么回事？把地窖钥匙给我。",
        tick=105,
        region_id="lower_district",
        tools=[give_item_closure],  # 直接传命名 Python 函数/闭包，零样板包装
    )
    async for token in turn.stream():
        print(token, end="", flush=True)

    result = await turn.result()    # 完整文本 + 全链路 DecisionTrace
```

---

## 极简技术栈与包结构

- **运行时**：Python `3.12` (`>=3.11`) + `asyncio` + `uv` (`uv_build`)
- **核心依赖（仅 4 个）**：`sqlite-vec`（+ 标准库 `sqlite3` WAL/`FTS5`）、`openai` (`AsyncOpenAI`)、`pydantic` v2（仅守系统边界：LLM JSON 解析、闭包自动抽 Tool Schema、入参与 `DecisionTrace`）、`structlog`
- **可选依赖（仅 1 个）**：`[local-embed]`：`fastembed`（本地离线 ONNX Embedding）
- **四类可插拔模型角色**（全经内部 `Protocol` 解耦，外部可 100% 替换，默认 `AsyncOpenAI` 适配云端或本地 vLLM/Ollama/llama.cpp）：Embedding / 认知门控（轻量模型）/ 后台压缩（复用轻量模型）/ 角色对话生成（主力模型）
- **平级 8 子包 · 4 层逻辑分层（`src/personaken/`）**：
  - 公共类型层：`types/`（零内部依赖：数据模型与 `Protocol` 端口）
  - 基础设施层：`db/` · `rag/` · `llm/`（SQLite 存档与业务表 · 通用双轨 RAG · 默认 `AsyncOpenAI` / 可选 `fastembed`，彼此零耦合）
  - 业务领域层：`knowledge/` · `memory/` · `actor/`（世界知识门控闭环 · 个人记忆与压缩闭环 · 物理零 DB 权限角色演出与闭包 Tool 循环）
  - 应用装配层：`runtime/`（组合各模块并对外暴露 Python SDK）

---

## 明确非目标（Non-Goals）

- ❌ **不内置网络接入层**：无 FastAPI / HTTP / WebSocket 服务端，仅提供纯 Python 异步库；跨语言或远程访问由外部宿主自行封装。
- ❌ **不接管 Tool 业务合法性**：不内置游戏动作沙箱，不查库存/状态机/限幅/调用上限，全部在外部 Tool 函数自身的执行与 `role="tool"` 回应中闭环。
- ❌ **不做世界物理与传播仿真**：不维护地图拓扑图或消息扩散模型，只执行基于引擎扁平元数据的确定性过滤。
- ❌ **不绑定专有框架或外置数据库**：无 LangChain / LiteLLM / 专有门控服务 / 外置向量库或图数据库依赖。

---

## 文档导航

- **[docs/OVERVIEW.md](docs/OVERVIEW.md)**：项目总览（聚焦 8 个子包的依赖关系图、各模块职责边界与所使用 Lib 清单）
- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**：完整核心架构设计文档（SLO 预算、时序流转、5 表 SQL 蓝图与 ADR-001 ~ ADR-010）
- **[docs/MODULES.md](docs/MODULES.md)**：平级 8 子包精确定义、依赖允许/禁止矩阵与模块协作映射
- **可视化参考图**：[technical-reference.png](docs/assets/technical-reference.png) · [architecture-overview.png](docs/assets/architecture-overview.png) · [business-flow.png](docs/assets/business-flow.png)
