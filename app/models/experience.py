"""统一经验库 ORM。

一条经验 = 「什么场景下、对什么形态的问题、采取了什么做法、结果如何」。
它与 ``ai_chatbi_examples`` 的关系是泛化而非替代：后者字段（dataset_id / sql_text）
绑死数据查询场景，本表用 ``scene`` + ``decision``(JSON) 承载各执行器的不同形状。
"""
from sqlalchemy import Column, DateTime, Float, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.core.orm import Base


class Experience(Base):
    __tablename__ = "ai_experiences"
    __table_args__ = (
        Index("idx_exp_scene_status", "scene", "status", "confidence"),
        Index("idx_exp_tenant_scene", "tenant_scope", "scene"),
        Index("idx_exp_trace", "source_trace_id"),
        {"comment": "跨执行器可复用的经验条目"},
    )

    id = Column(String(36), primary_key=True, comment="主键")
    # 用 scene 而不是 agent_id：经验按「能力边界」共享，同一份做法应能服务多个同类智能体。
    scene = Column(String(64), nullable=False, comment="场景: assistant/knowledge/data 或具体 agent")
    intent = Column(String(128), nullable=False, default="", server_default="", comment="意图归类")
    query_pattern = Column(
        String(512), nullable=False, default="", server_default="", comment="归一化问题模式"
    )
    # 去重指纹：sha1(scene::归一化模式)。用归一化后的模式而不是原文，才能让
    # 「同一句话换个说法」命中同一条经验，否则库会被同一做法的多种表述填满。
    # 可空：存量行不回填（Python 的归一化规则无法在 SQL 里复现）。
    fingerprint = Column(String(64), nullable=True, comment="去重指纹")
    decision = Column(JSON, nullable=False, comment="经验本体: 工具链/口径/提示词要点/降级策略")
    outcome = Column(Text, nullable=True, comment="结果摘要")
    feedback_type = Column(String(10), nullable=False, default="up", server_default="up")
    # 计数与置信度是经验能否被注入的依据：用过 30 次成功 28 次，与只用过 1 次，
    # 注入权重必须不同，单靠 up/down 无法表达。
    # 浮点而非整型：信用分配按 1/k 均摊（见 SELF_EVOLUTION_ARCHITECTURE.md §3.6），
    # 整型会把 1/3 截断成 0，等于永远不记账。
    use_count = Column(Float, nullable=False, default=0, server_default="0")
    success_count = Column(Float, nullable=False, default=0, server_default="0")
    fail_count = Column(Float, nullable=False, default=0, server_default="0")
    confidence = Column(Float, nullable=False, default=0.5, server_default="0.5")
    # 默认 draft：自动沉淀与用户反馈产生的经验一律先入草稿，人工审核后才可注入。
    status = Column(String(16), nullable=False, default="draft", server_default="draft")
    # 人工背书标记：检索侧对证据不足的经验只放行人审过的那些。没有这列就只能靠
    # confidence 数值去猜「谁是人审过的」，不可靠。
    reviewed_by = Column(String(64), nullable=True, comment="人工审核人")
    reviewed_at = Column(DateTime, nullable=True, comment="人工审核时间")
    source_trace_id = Column(String(64), nullable=True, comment="来源 trace")
    embedding_id = Column(String(64), nullable=True, comment="向量索引 ID")
    tenant_scope = Column(
        String(64), nullable=False, default="default", server_default="default", comment="租户/业务域"
    )
    # 个人经验边界（架构文档开放问题 3）：NULL = 公共经验（tenant_scope 内全员
    # 可注入，现状不变）；非 NULL = 归属用户标识，检索时只注入给该用户本人的
    # 会话。可空不回填——存量经验都是公共语义。写入侧暂无个人入口，反思/审核/
    # ChatBI 镜像产出的经验一律公共；「个人经验从哪来」是后续迭代的事。
    owner_scope = Column(
        String(64), nullable=True, default=None, server_default=None, comment="个人经验归属用户；NULL=公共"
    )
    created_by = Column(String(64), nullable=True, comment="用户ID 或 system:auto")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
