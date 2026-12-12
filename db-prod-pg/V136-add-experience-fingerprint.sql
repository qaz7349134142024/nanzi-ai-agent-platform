-- V136: 经验去重指纹（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V238-add-experience-fingerprint.sql 一一对应，背景与取舍
-- 见该文件头部注释。要点：指纹可空（存量不回填），索引带 tenant_scope + scene
-- （查重永远在这两列范围内进行）。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + CREATE INDEX IF NOT EXISTS。

ALTER TABLE "ai_experiences"
    ADD COLUMN IF NOT EXISTS "fingerprint" VARCHAR(64) NULL;

COMMENT ON COLUMN "ai_experiences"."fingerprint"
    IS '去重指纹: sha1(scene::归一化模式)';

CREATE INDEX IF NOT EXISTS "idx_exp_fingerprint"
    ON "ai_experiences" ("tenant_scope", "scene", "fingerprint");
