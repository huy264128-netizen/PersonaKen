# PersonaKen 模块划分与框架边界（Module Boundaries）

> 本文档仅定义 `src/personaken/` 下 **8 个平级子包** 的**宏观职责边界与层间依赖红线**；各子包内部的结构与实现留待后续按需设计。

---

## 一、大框架分层与依赖红线

目录保持平级（简短导入，如 `personaken.rag`、`personaken.epistemic`），逻辑上划分为 **4 层无环依赖（DAG）**：

```mermaid
flowchart TD
    RT["应用装配层\nruntime"]

    subgraph DOMAIN["纯领域层（零 DB / 零 I/O / 零模型 SDK）"]
        EP["epistemic\n认知门控"]
        MEM["memory\n记忆与压缩"]
        DIA["dialogue\n对话与工具调用"]
    end

    subgraph INFRA["基础设施层（承载 I/O 与外部依赖，彼此隔离）"]
        STO["storage\n存档存储"]
        RAG["rag\n通用混合检索"]
        ADP["adapters\n模型适配"]
    end

    CON["契约层（零内部依赖）\ncontracts"]

    RT --> EP
    RT --> MEM
    RT --> DIA
    RT --> STO
    RT --> RAG
    RT --> ADP

    EP --> CON
    MEM --> CON
    DIA --> CON
    STO --> CON
    RAG --> CON
    ADP --> CON
```

### 依赖红线矩阵

| 子包 | 所属逻辑层 | 允许的内部依赖 | 严格禁止（框架红线） |
| :--- | :--- | :--- | :--- |
| **`contracts`** | 契约层 | **无** | 禁止依赖任何其他子包、数据库或模型 SDK |
| **`epistemic`** | 纯领域层 | 仅 `contracts` | 禁止依赖 `storage` / `rag` / `adapters` 及任何 I/O |
| **`memory`** | 纯领域层 | 仅 `contracts` | 禁止依赖 `storage` / `rag` / `adapters` 及任何 I/O |
| **`dialogue`** | 纯领域层 | 仅 `contracts` | 禁止依赖 `storage` / `rag` / `adapters` 及任何 I/O（**零 DB 权限**） |
| **`storage`** | 基础设施层 | 仅 `contracts` | 禁止依赖 `rag` / `adapters` / 任何纯领域层 |
| **`rag`** | 基础设施层 | 仅 `contracts` | 禁止依赖 `storage`（**物理不可触达深层秘密**）/ `adapters` / 任何纯领域层 |
| **`adapters`** | 基础设施层 | 仅 `contracts` | 禁止依赖 `storage` / `rag` / `runtime` / 任何纯领域层 |
| **`runtime`** | 应用装配层 | 全部下层子包 | 禁止绕过认知门控将深层秘密直接透传给 `dialogue` |

---

## 二、8 个平级子包的宏观定义

### 1. `personaken.contracts`（契约层）
- **定位**：全项目的公共语言与依赖反转边界。
- **管什么**：跨模块流转的公共数据模型、异常定义与外部可替换的端口协议（`Protocol`）。
- **不管什么**：不包含任何业务逻辑、存储实现或外部模型调用。

### 2. `personaken.epistemic`（纯领域层）
- **定位**：角色认知边界决策模块。
- **管什么**：世界知识候选的缓存命中分流、门控评估调度、三态（`BLOCK` / `RUMOR` / `ALLOW`）路由及异常 Fail-Closed 判定。
- **不管什么**：不直接读写数据库、不直接调用具体模型 SDK、不负责检索。

### 3. `personaken.memory`（纯领域层）
- **定位**：角色长期记忆与上下文压缩决策模块。
- **管什么**：对话窗口水位判定与上下文压缩归档规划（按原子事件切割并转化为个人记忆）。
- **不管什么**：不直接操作数据库或向量库，不触碰客观世界知识（`world`）。

### 4. `personaken.dialogue`（纯领域层）
- **定位**：角色对话生成与外部工具调用循环模块。
- **管什么**：分级上下文组装、流式回复编排、接收外部 Python 闭包工具并执行原生 Tool Calling 循环。
- **不管什么**：**物理零数据库访问权限**；不负责判断外部 Tool 的业务合法性（全部在外部闭包自身与 `role="tool"` 回应中解决）。

### 5. `personaken.storage`（基础设施层）
- **定位**：Per-Session SQLite 单文件存档管理模块。
- **管什么**：`session_id` 到独立 `.db` 实例的生命周期管理（含存档分叉/删除）、深层秘密表（`knowledge_secrets`）的隔离读写、统一 `tier` 状态表、角色画像表与对话记录表。
- **不管什么**：不承担向量/全文检索，不承担任何认知门控或提示词逻辑。

### 6. `personaken.rag`（基础设施层）
- **定位**：通用嵌入式双轨混合检索引擎。
- **管什么**：基于单套 `sqlite-vec` + `FTS5` 统一索引并检索表层世界知识（`world`）与角色个人记忆（`npc_memory`），保证跨轨与跨角色预过滤隔离。
- **不管什么**：**物理上不触碰深层秘密表**；不耦合游戏剧情、不做认知门控、不做地图拓扑或消息传播仿真。

### 7. `personaken.adapters`（基础设施层）
- **定位**：外部模型能力的默认可拔插适配层。
- **管什么**：基于 `openai`（及可选 `fastembed`）提供 `contracts` 端口的开箱即用默认实现。
- **不管什么**：全仓库唯一接触模型 SDK 的层，外部可完全绕过并注入自定义实现；不持有业务状态、不触碰数据库。

### 8. `personaken.runtime`（应用装配层）
- **定位**：唯一的依赖注入装配根（Composition Root）与对外 Python SDK 入口。
- **管什么**：串联纯领域层与基础设施层完成 4 步并发主流程，托管后台异步任务生命周期，向外部 Python 调用方暴露简洁接口与决策审计轨迹。
- **不管什么**：不内置 HTTP / FastAPI / WebSocket 等网络接入层；不接管游戏引擎的世界真相与工具业务规则。

---

## 三、4 步主流程的模块级分工

| 流程阶段 | 编排入口 | 参与子包 |
| :--- | :--- | :--- |
| **Step 1 · 切库与共享嵌入** | `runtime` | `storage` · `adapters` |
| **Step 2 · 三轨并发与门控** | `runtime` | `rag` · `storage` · `epistemic` · `adapters` |
| **Step 3 · 对话与原生闭包 Tool** | `runtime` | `dialogue` · `adapters` · 外部闭包 |
| **Step 4 · 并行收尾与异步压缩** | `runtime` | `storage` · `memory` · `adapters` · `rag` |
