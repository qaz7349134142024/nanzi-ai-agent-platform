"""用户记忆 2.0 ORM（P2-T1）。

一条记忆 = 「关于用户的、跨会话有效的一条事实」。与 Redis HASH 的旧 LTM
（手动维护的键值偏好）双读过渡：HASH 读路径保持可用，本表承载自动抽取的
事实与后续结构化管理（SELF_EVOLUTION_PLAN P2）。
"""
from sqlalchemy import Column, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.sql import func

from app.core.orm import Base


class UserMemory(Base):
    __tablename__ = "ai_user_memory"
    __table_args__ = (
        Index("uq_memory_user_subject", "user_id", "subject", unique=True),
        Index("idx_memory_user_active", "user_id", "status", "confidence"),
        Index("idx_memory_expires", "expires_at"),
        Index("idx_memory_tenant", "tenant_scope"),
        {"comment": "用户长期记忆（结构化事实）"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, comment="归属用户")
    # 隔离红线（P2 风险项）：检索一律按 user_id 精确归属；tenant_scope 对齐
    # 经验库口径，作为未来共享场景的防御纵深。
    tenant_scope = Column(
        String(64), nullable=False, default="default", server_default="default", comment="租户/业务域"
    )
    # 冲突消解键：同一 (user_id, subject) 新事实覆盖旧事实。
    subject = Column(String(128), nullable=False, comment="记忆主体（冲突消解键）")
    content = Column(Text, nullable=False, comment="事实内容")
    fact_type = Column(
        String(24), nullable=False, default="preference", server_default="preference",
        comment="事实类型: preference/constraint/environment/profile",
    )
    confidence = Column(Float, nullable=False, default=0.7, server_default="0.7", comment="置信度 0~1")
    source = Column(
        String(16), nullable=False, default="extracted", server_default="extracted",
        comment="来源: manual/extracted",
    )
    source_conversation_id = Column(String(64), nullable=True, comment="来源会话（血缘）")
    source_trace_id = Column(String(64), nullable=True, comment="来源 trace（血缘）")
    status = Column(
        String(16), nullable=False, default="active", server_default="active",
        comment="状态: active/archived（archived 不再召回）",
    )
    # P2-T4（召回按反馈重排）预留列，先落列避免二次迁移。
    use_count = Column(Float, nullable=False, default=0, server_default="0", comment="注入次数")
    up_count = Column(Float, nullable=False, default=0, server_default="0", comment="命中后正反馈次数")
    down_count = Column(Float, nullable=False, default=0, server_default="0", comment="命中后负反馈次数")
    last_used_at = Column(DateTime, nullable=True, comment="最近一次注入时间")
    expires_at = Column(DateTime, nullable=True, comment="过期时间；NULL=不过期")
    created_by = Column(String(64), nullable=True, comment="写入者：用户 ID 或 system:extract")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
