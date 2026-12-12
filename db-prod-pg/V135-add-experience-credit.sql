-- V135: 经验信用分配所需的数据层（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V237-add-experience-credit.sql 一一对应，背景与取舍说明
-- 见该文件头部注释。要点复述：
--   1. 计数列改浮点——均摊写入 1/k，整型会截断成 0；
--   2. 执行历史记住本轮的注入清单，否则无从归因；
--   3. applied 标记保证同一回合只结一次账。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + ALTER COLUMN TYPE 可重复执行。

ALTER TABLE "ai_agent_execution_history"
    ADD COLUMN IF NOT EXISTS "injected_experience_ids" JSONB NULL;

ALTER TABLE "ai_agent_execution_history"
    ADD COLUMN IF NOT EXISTS "experience_credit_applied" BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN "ai_agent_execution_history"."injected_experience_ids"
    IS '本轮注入的经验 ID 列表，供信用分配归因';
COMMENT ON COLUMN "ai_agent_execution_history"."experience_credit_applied"
    IS '该轮反馈是否已结过经验信用账（幂等标记）';

ALTER TABLE "ai_experiences"
    ADD COLUMN IF NOT EXISTS "reviewed_by" VARCHAR(64) NULL;

ALTER TABLE "ai_experiences"
    ADD COLUMN IF NOT EXISTS "reviewed_at" TIMESTAMP NULL;

COMMENT ON COLUMN "ai_experiences"."reviewed_at"
    IS '人工审核时间（存在即视为人工背书）';

ALTER TABLE "ai_experiences"
    ALTER COLUMN "use_count" TYPE DOUBLE PRECISION,
    ALTER COLUMN "success_count" TYPE DOUBLE PRECISION,
    ALTER COLUMN "fail_count" TYPE DOUBLE PRECISION;

COMMENT ON COLUMN "ai_experiences"."use_count" IS '被注入次数（支持分数）';
COMMENT ON COLUMN "ai_experiences"."success_count" IS '注入后正反馈收益（均摊）';
COMMENT ON COLUMN "ai_experiences"."fail_count" IS '注入后负反馈损失（均摊）';
