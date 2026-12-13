-- =============================================================================
-- V240: 经验 owner_scope（MySQL）—— 个人经验边界（架构文档开放问题 3）
--
-- 背景：ai_experiences 只有 tenant_scope（租户硬隔离）。若未来支持「只对我
-- 生效的个人经验」（如从个人会话提炼的做法），必须有列区分「公共经验」与
-- 「个人经验」，否则个人做法会注入给同租户的所有人。
--
-- 设计：owner_scope NULL = 公共经验（tenant_scope 内全员可注入，现状不变）；
-- 非 NULL = 归属用户标识，检索时只注入给该用户本人的会话。
-- 可空且不回填：存量经验都是公共语义，不回填等于保持现状。
--
-- 不建独立索引：owner_scope 是低基数过滤项，检索永远先走 tenant_scope+scene
-- 组合索引（V236 建表时已建 idx_exp_tenant_scene），候选集在 200 行以内，
-- 可见性过滤在候选上做即可，单独索引的收益不抵维护成本。
--
-- 幂等：列按存在性判断。
-- =============================================================================

SET @has_owner := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_experiences'
      AND COLUMN_NAME = 'owner_scope'
);
SET @sql_owner := IF(
    @has_owner = 0,
    'ALTER TABLE `ai_experiences` ADD COLUMN `owner_scope` VARCHAR(64) NULL COMMENT ''个人经验归属用户；NULL=公共'' AFTER `tenant_scope`',
    'SELECT 1'
);
PREPARE stmt_owner FROM @sql_owner;
EXECUTE stmt_owner;
DEALLOCATE PREPARE stmt_owner;
