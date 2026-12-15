# PersonaKen 模块划分与框架边界（Module Boundaries）

> 本文档仅定义 `src/personaken/` 下 **8 个平级子包** 的**宏观职责边界与层间依赖红线**；各子包内部的结构与实现留待后续按需设计。

---

## 一、大框架分层与依赖红线

目录保持平级（简短导入，如 `personaken.rag`、`personaken.knowledge`、`personaken.actor`），逻辑上划分为 **4 层单向无环依赖（DAG）**：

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
```

### 依赖红线矩阵

| 子包 | 所属逻辑层 | 允许的内部依赖 | 严格禁止（框架红线） |
| :--- | :--- | :--- | :--- |
| **`types`** | 公共类型层 | **无** | 禁止依赖任何其他子包、数据库或模型 SDK |
| **`db`** | 基础设施层 | 仅 `types` | 禁止依赖 `rag` / `llm` / 任何业务领域层 |
| **`rag`** | 基础设施层 | 仅 `types` | 仅做向量/全文索引库操作，不依赖 `db` / `llm` / 任何业务领域层 |
| **`llm`** | 基础设施层 | 仅 `types` | 禁止依赖 `db` / `rag` / `runtime` / 任何业务领域层 |
| **`knowledge`** | 业务领域层 | `db` · `rag` · `types` | 禁止依赖 `memory` / `actor` / `llm`（模型通过 `types` 端口注入） |
| **`memory`** | 业务领域层 | `db` · `rag` · `types` | 禁止依赖 `knowledge` / `actor` / `llm`；严禁触碰 `world` 知识 |
| **`actor`** | 业务领域层 | 仅 `types` | **禁止依赖 `db` / `rag` / `llm`（物理零 DB 权限）** |
| **`runtime`** | 应用装配层 | 全部下层子包 | 禁止绕过 `knowledge` 将深层秘密直接透传给 `actor` |

---

## 二、8 个平级子包的宏观定义

### 1. `personaken.types`（公共类型层）
- **定位**：全项目的公共语言与依赖反转边界。
- **管什么**：跨模块流转的公共数据模型、异常定义与外部可替换的端口协议（`Protocol`）。
- **不管什么**：不包含任何业务逻辑、存储实现或外部模型调用。

### 2. `personaken.db`（基础设施层）
- **定位**：Per-Session SQLite 单文件存档与业务表管理模块。
- **管什么**：`session_id` 到独立 `.db` 实例的生命周期管理（含存档热拷贝/分叉/删除）、深层秘密表（`knowledge_secrets`）、统一 `tier` 状态表、角色画像表与对话记录表的 SQLite 读写。
- **不管什么**：不承担向量/全文检索，不承担任何门控策略或提示词逻辑。

### 3. `personaken.rag`（基础设施层）
- **定位**：通用嵌入式双轨向量与全文检索引擎。
- **管什么**：所有行为均归结为对索引库的操作——基于单套 `sqlite-vec` + `FTS5` 统一索引并检索表层世界知识（`world`）与角色个人记忆（`npc_memory`），支持按扁平元数据与 ID 集合预过滤。
- **不管什么**：与 `db` 职责天然正交、互不依赖；不耦合游戏剧情、不做认知门控、不做地图拓扑或消息传播仿真。

### 4. `personaken.llm`（基础设施层）
- **定位**：外部模型能力的默认可拔插客户端层。
- **管什么**：基于 `openai`（及可选 `fastembed`）提供 `types` 端口的开箱即用默认实现。
- **不管什么**：全仓库唯一接触模型 SDK 的层，外部可 100% 绕过并注入自定义实现；不持有业务状态、不触碰数据库。

### 5. `personaken.knowledge`（业务领域层）
- **定位**：世界知识检索、认知门控与秘密回表的完整业务闭环。
- **管什么**：串联 `rag(world)` 粗召回、`db` 状态表读穿查询、Cache Miss 并发轻量门控（经 `types` 端口）与正常结果落盘、超时 Fail-Closed（禁写缓存）、三态（`BLOCK` / `RUMOR` / `ALLOW`）路由以及 `ALLOW` 条目回表 `knowledge_secrets`。
- **不管什么**：不直接绑定具体模型 SDK；不负责角色个人记忆或对话生成。

### 6. `personaken.memory`（业务领域层）
- **定位**：角色个人长期记忆召回与上下文压缩归档的完整业务闭环。
- **管什么**：串联 `rag(npc_memory)` 私有召回与 `Recency/Importance` 重排、向 `db(dialogue_messages)` 追加对话、活跃窗口水位判定、窗口超限时后台 1 次 Call 按原子事件切割压缩并写入 `rag(npc_memory)` 与推进 `archived = 1`。
- **不管什么**：不直接绑定具体模型 SDK；绝不触碰客观 `world` 知识与 `knowledge_secrets`。

### 7. `personaken.actor`（业务领域层）
- **定位**：角色演出模块（上下文组装、流式台词生成与外部闭包工具调用循环）。
- **管什么**：分级上下文组装、流式回复编排、接收外部 Python 闭包工具并执行原生 Tool Calling 循环。
- **不管什么**：**物理零 `db` / `rag` 访问权限**；不负责判断外部 Tool 的业务合法性（全部在外部闭包自身与 `role="tool"` 回应中解决）。

### 8. `personaken.runtime`（应用装配层）
- **定位**：唯一的依赖注入装配根（Composition Root）与对外 Python SDK 入口。
- **管什么**：将 `llm`（或外部自定义端口）注入各业务模块，完成 4 步 Fork-Join 高位并发编排，托管后台异步任务生命周期，向外部 Python 调用方暴露简洁 SDK 与决策审计轨迹。
- **不管什么**：不内置 HTTP / FastAPI / WebSocket 等网络接入层；不接管游戏引擎的世界真相与工具业务规则。

---

## 三、4 步主流程的模块级分工

| 流程阶段 | 编排入口 | 参与子包 |
| :--- | :--- | :--- |
| **Step 1 · 切库与共享嵌入** | `runtime` | `db` · `llm` |
| **Step 2 · 三轨并发与门控** | `runtime` | `knowledge`（调 `rag` + `db` + 门控端口） · `db`（人设） · `memory`（调 `rag`） |
| **Step 3 · 对话与原生闭包 Tool** | `runtime` | `actor`（经对话端口调 `llm` + 外部闭包） |
| **Step 4 · 并行收尾与异步压缩** | `runtime` | `memory`（调 `db` + `rag` + 压缩端口） |
