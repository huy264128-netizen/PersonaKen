import os
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator


class RagConfig(BaseModel):
    """通用 RAG 配置项。"""

    # 存储后端配置（MVP 默认 sqlite，阶段 4 可切换 pgvector）
    storage_backend: Literal["sqlite", "pgvector"] = Field(
        default="sqlite",
        description="存储后端类型：sqlite 或 pgvector",
    )
    db_path: str = Field(
        default=":memory:",
        description="SQLite 索引路径；':memory:' 为内存模式，持久化时传文件路径",
    )
    pg_dsn: str | None = Field(
        default=None,
        description="PostgreSQL 连接串（仅 storage_backend='pgvector' 时使用）",
    )
    embedding_dim: int = Field(default=1536, gt=0, description="向量维度（需与向量模型一致）")

    # 文本切分配置
    chunk_size: int = Field(default=500, gt=0, description="单个分片的最大字符数")
    chunk_overlap: int = Field(default=50, ge=0, description="相邻分片的重叠字符数")

    # 混合检索与融合排序配置
    top_k: int = Field(default=5, gt=0, description="默认返回前 K 条结果")
    rrf_k: int = Field(default=60, gt=0, description="RRF 融合平滑常数，常用值 60")
    vector_weight: float = Field(default=1.0, ge=0.0, description="向量召回权重")
    keyword_weight: float = Field(default=1.0, ge=0.0, description="关键词召回权重")
    score_threshold: float | None = Field(
        default=None,
        description="默认低分拒答阈值；None 表示不启用拒答",
    )

    # 模型接入配置（支持任意 OpenAI 兼容接口）
    api_base: str | None = Field(default=None, description="模型接口地址")
    api_key: str | None = Field(default=None, description="模型 API Key")
    embedding_model: str = Field(default="", description="Embedding 模型名称")
    chat_model: str = Field(default="", description="对话生成模型名称")

    @model_validator(mode="after")
    def validate_params(self) -> "RagConfig":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须小于 chunk_size")
        if self.vector_weight == 0 and self.keyword_weight == 0:
            raise ValueError("vector_weight 和 keyword_weight 不能同时为 0")
        if self.storage_backend == "pgvector" and not self.pg_dsn:
            raise ValueError("storage_backend 为 pgvector 时必须提供 pg_dsn")
        return self

    @classmethod
    def from_env(cls, env_file: str = ".env") -> "RagConfig":
        """从环境变量快速加载配置，未设置则使用默认值。"""
        '''设置好的apikey等'''
        load_dotenv(env_file)
        threshold_raw = os.getenv("RAG_SCORE_THRESHOLD")

        return cls(
            storage_backend=os.getenv("RAG_STORAGE_BACKEND", "sqlite"),  # type: ignore[arg-type]
            db_path=os.getenv("RAG_DB_PATH", ":memory:"),
            pg_dsn=os.getenv("RAG_PG_DSN"),
            embedding_dim=int(os.getenv("RAG_EMBEDDING_DIM", "1536")),
            chunk_size=int(os.getenv("RAG_CHUNK_SIZE", "500")),
            chunk_overlap=int(os.getenv("RAG_CHUNK_OVERLAP", "50")),
            top_k=int(os.getenv("RAG_TOP_K", "5")),
            score_threshold=float(threshold_raw) if threshold_raw else None,
            api_base=os.getenv("RAG_API_BASE"),
            api_key=os.getenv("RAG_API_KEY"),
            embedding_model=os.getenv("RAG_EMBEDDING_MODEL", ""),
            chat_model=os.getenv("RAG_CHAT_MODEL", ""),
        )