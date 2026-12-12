-- =============================================================================
-- V238: 经验去重指纹（MySQL）
--
-- 背景（P2-T2）：原先查重只比对 scene + query_pattern 原文。同一句问题换个说法
-- （多一个空格、多一个逗号、换个语气词）就命中不了已有条目，经验库会被同一做法
-- 的多种表述填满；反过来，tokens 级别的微小差异又会让「真正不同的问题」看起来
-- 一样。指纹把「归一化后的模式」压成一个稳定值，让去重口径唯一。
--
-- 为什么可空：存量行没有指纹，加列时不回填（回填要遍历全表且无法在 SQL 里复现
-- Python 的归一化规则）。查重逻辑对新旧两种形态都兼容。
--
-- 为什么索引带 tenant_scope + scene：查重永远在这两列的范围内进行，单独给
-- fingerprint 建索引会让选择性虚高。
--
-- 幂等：列与索引均按存在性判断。
-- =============================================================================

SET @has_fp := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_experiences'
      AND COLUMN_NAME = 'fingerprint'
);
SET @sql_fp := IF(
    @has_fp = 0,
    'ALTER TABLE `ai_experiences` ADD COLUMN `fingerprint` VARCHAR(64) NULL COMMENT ''去重指纹: sha1(scene::归一化模式)'' AFTER `query_pattern`',
    'SELECT 1'
);
PREPARE stmt_fp FROM @sql_fp;
EXECUTE stmt_fp;
DEALLOCATE PREPARE stmt_fp;

SET @has_idx := (
    SELECT COUNT(*) FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_experiences'
      AND INDEX_NAME = 'idx_exp_fingerprint'
);
SET @sql_idx := IF(
    @has_idx = 0,
    'CREATE INDEX `idx_exp_fingerprint` ON `ai_experiences` (`tenant_scope`, `scene`, `fingerprint`)',
    'SELECT 1'
);
PREPARE stmt_idx FROM @sql_idx;
EXECUTE stmt_idx;
DEALLOCATE PREPARE stmt_idx;
