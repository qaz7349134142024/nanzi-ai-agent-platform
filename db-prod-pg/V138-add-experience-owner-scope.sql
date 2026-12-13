-- V138: 经验 owner_scope（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V240-add-experience-owner-scope.sql 一一对应，背景与取舍
-- 见该文件头部注释。要点：owner_scope 可空（NULL=公共经验，现状不变，存量
-- 不回填）；不建独立索引（检索先走 tenant_scope+scene 组合索引，候选集在
-- 200 行以内，可见性过滤在候选上做即可）。
--
-- 幂等：ADD COLUMN IF NOT EXISTS。

ALTER TABLE "ai_experiences"
    ADD COLUMN IF NOT EXISTS "owner_scope" VARCHAR(64) NULL;

COMMENT ON COLUMN "ai_experiences"."owner_scope"
    IS '个人经验归属用户；NULL=公共';
