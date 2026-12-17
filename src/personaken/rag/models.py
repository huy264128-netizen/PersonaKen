from typing import Any, Literal

from pydantic import BaseModel, Field


class Document(BaseModel):
    """待入库的原始文档（切分前）。"""

    doc_id: str = Field(..., min_length=1, description="文档唯一标识")
    content: str = Field(..., min_length=1, description="文档原始文本")
    namespace: str = Field(
        default="default",
        min_length=1,
        description="高频前置过滤字段：逻辑分区（不同业务或知识库隔离）",
    )
    source: str = Field(default="", description="引用溯源：文件名、路径或 URL")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="任意扩展元数据（如标签、分类、作者、时间等）",
    )


class Chunk(BaseModel):
    """切分后的文本分片（向量库与全文索引实际存储的最小单位）。"""

    chunk_id: str = Field(..., min_length=1, description="分片唯一标识，如 doc_id#0")
    doc_id: str = Field(..., min_length=1, description="所属文档 ID")
    content: str = Field(..., min_length=1, description="分片文本内容")
    chunk_index: int = Field(default=0, ge=0, description="在原文档中的顺序编号")
    namespace: str = Field(default="default", min_length=1)
    source: str = Field(default="", description="引用溯源：来源名或路径")
    section: str = Field(default="", description="引用溯源：所属章节或标题")
    metadata: dict[str, Any] = Field(default_factory=dict)
    active: bool = Field(default=True, description="是否有效；软删除/覆盖更新时置 False")


class SearchFilter(BaseModel):
    """通用检索过滤条件（区分高频前置过滤字段与扩展元数据）。"""

    namespace: str | None = Field(default=None, description="高频过滤：限定分区")
    include_doc_ids: list[str] | None = Field(
        default=None,
        description="高频过滤：仅在指定文档 ID 集合内检索",
    )
    only_active: bool = Field(default=True, description="高频过滤：默认只检索有效分片")
    metadata_equals: dict[str, Any] = Field(
        default_factory=dict,
        description="扩展元数据精确匹配，例如 {'category': 'python'}",
    )


class SearchHit(BaseModel):
    """单条检索命中结果（含标准化溯源与分阶段得分）。"""

    chunk: Chunk
    score: float = Field(..., description="最终排序得分（越高越相关）")
    recall_source: Literal["vector", "keyword", "hybrid"] = Field(
        default="hybrid",
        description="召回来源，方便调试分析",
    )
    scores: dict[str, float] = Field(
        default_factory=dict,
        description="分阶段得分，如 {'vector': ..., 'keyword': ..., 'rrf': ..., 'rerank': ...}",
    )


class RetrieveResult(BaseModel):
    """仅检索接口的返回结果（便于离线评测与直接调用）。"""

    hits: list[SearchHit] = Field(default_factory=list)
    rejected: bool = Field(default=False, description="最高分低于阈值时标记为拒答")
    timings_ms: dict[str, float] = Field(
        default_factory=dict,
        description="分阶段耗时（毫秒），如 embed/vector/keyword/rerank/total",
    )
    trace_id: str | None = Field(default=None, description="跨服务日志追踪 ID")


class QueryResult(BaseModel):
    """同步问答接口的返回结果。"""

    answer: str = Field(default="", description="大模型生成的回答（拒答时为拒答提示）")
    hits: list[SearchHit] = Field(default_factory=list)
    rejected: bool = Field(default=False, description="是否触发低分拒答")
    timings_ms: dict[str, float] = Field(
        default_factory=dict,
        description="全链路分阶段耗时（毫秒），含 llm 与 total",
    )
    trace_id: str | None = Field(default=None, description="跨服务日志追踪 ID")


class StreamEvent(BaseModel):
    """结构化流式事件（顺序：sources -> 多个 delta -> done；或 rejected -> done）。"""

    event: Literal["sources", "delta", "rejected", "done"]
    data: Any = Field(
        default=None,
        description="事件负载：sources 为命中列表，delta 为文本片段，rejected 为原因，done 为耗时",
    )
    trace_id: str | None = Field(default=None, description="跨服务日志追踪 ID")