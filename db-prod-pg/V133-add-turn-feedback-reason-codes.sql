-- V133: 对话级反馈补充「原因标签 / 信号来源 / 反馈时间」三列（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V235-add-turn-feedback-reason-codes.sql 一一对应：
-- 列名、类型语义、默认值必须逐项一致。背景与设计说明见该文件头部注释。
--
-- 三列全部可空，存量行语义不变、无需回填：
--   feedback_reason_codes  原因标签数组（白名单在 app/utils/turn_feedback.py）
--   feedback_source        explicit=用户显式反馈, implicit=隐式采纳
--   feedback_at            反馈提交时间
--
-- 幂等：ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。

ALTER TABLE "ai_agent_execution_history"
    ADD COLUMN IF NOT EXISTS "feedback_reason_codes" JSONB NULL;

COMMENT ON COLUMN "ai_agent_execution_history"."feedback_reason_codes"
    IS '反馈原因标签数组(白名单见 utils/turn_feedback)';

ALTER TABLE "ai_agent_execution_history"
    ADD COLUMN IF NOT EXISTS "feedback_source" VARCHAR(16) NULL;

COMMENT ON COLUMN "ai_agent_execution_history"."feedback_source"
    IS '反馈来源: explicit=显式, implicit=隐式采纳';

ALTER TABLE "ai_agent_execution_history"
    ADD COLUMN IF NOT EXISTS "feedback_at" TIMESTAMP NULL;

COMMENT ON COLUMN "ai_agent_execution_history"."feedback_at"
    IS '反馈提交时间';
