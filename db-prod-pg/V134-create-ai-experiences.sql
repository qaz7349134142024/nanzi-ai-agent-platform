-- V134: 新建统一经验库 ai_experiences（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V236-create-ai-experiences.sql 一一对应：列名、类型语义、
-- 默认值必须逐项一致。背景与设计说明见该文件头部注释。
--
-- 方言差异仅三点：
--   1. JSON → JSONB（PG 侧需要按 JSON 检索，JSONB 有索引能力）；
--   2. DATETIME → TIMESTAMP，默认值用 now()；
--   3. 无 ENGINE / CHARSET / COMMENT 行内注释，改用 COMMENT ON。
--
-- 幂等：CREATE TABLE IF NOT EXISTS + COMMENT ON 可重复执行。

CREATE TABLE IF NOT EXISTS "ai_experiences" (
    "id" VARCHAR(36) PRIMARY KEY,
    "scene" VARCHAR(64) NOT NULL,
    "intent" VARCHAR(128) NOT NULL DEFAULT '',
    "query_pattern" VARCHAR(512) NOT NULL DEFAULT '',
    "decision" JSONB NOT NULL,
    "outcome" TEXT NULL,
    "feedback_type" VARCHAR(10) NOT NULL DEFAULT 'up',
    "use_count" INTEGER NOT NULL DEFAULT 0,
    "success_count" INTEGER NOT NULL DEFAULT 0,
    "fail_count" INTEGER NOT NULL DEFAULT 0,
    "confidence" DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    "status" VARCHAR(16) NOT NULL DEFAULT 'draft',
    "source_trace_id" VARCHAR(64) NULL,
    "embedding_id" VARCHAR(64) NULL,
    "tenant_scope" VARCHAR(64) NOT NULL DEFAULT 'default',
    "created_by" VARCHAR(64) NULL,
    "created_at" TIMESTAMP NOT NULL DEFAULT now(),
    "updated_at" TIMESTAMP NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "idx_exp_scene_status"
    ON "ai_experiences" ("scene", "status", "confidence");
CREATE INDEX IF NOT EXISTS "idx_exp_tenant_scene"
    ON "ai_experiences" ("tenant_scope", "scene");
CREATE INDEX IF NOT EXISTS "idx_exp_trace"
    ON "ai_experiences" ("source_trace_id");

COMMENT ON TABLE "ai_experiences" IS '跨执行器可复用的经验条目';
COMMENT ON COLUMN "ai_experiences"."scene"
    IS '场景: assistant/knowledge/data 或具体 agent';
COMMENT ON COLUMN "ai_experiences"."decision"
    IS '经验本体: 工具链/口径/提示词要点/降级策略';
COMMENT ON COLUMN "ai_experiences"."confidence"
    IS '置信度 0-1, 由成功率与样本量共同决定';
COMMENT ON COLUMN "ai_experiences"."status"
    IS 'draft/approved/rejected/archived';
COMMENT ON COLUMN "ai_experiences"."tenant_scope"
    IS '租户/业务域, 跨域不可注入';
