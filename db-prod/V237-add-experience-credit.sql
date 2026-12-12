-- =============================================================================
-- V237: 经验信用分配所需的数据层（MySQL）
--
-- 背景（P1-T7）：SELF_EVOLUTION_ARCHITECTURE.md §3.6 的信用分配要求——
-- 回合结束后把结果按 1/k 均摊给本轮注入的 k 条经验。这带来三处数据层需求：
--
-- 1. ai_experiences 的计数列必须是浮点。
--    均摊会产生 1/3、1/7 这类小数；整型列会把它们截断成 0，等于永远不记账。
--
-- 2. 执行历史要记住「本轮注入了哪些经验」。
--    没有 injected_experience_ids，事后无从知道该把这次反馈算到谁头上，
--    信用分配就退化成「所有经验一起涨」。
--
-- 3. 每条回合的记账必须幂等。
--    用户可能改主意（先赞后踩），反馈接口也可能被重试。加一个 applied 标记，
--    保证同一 trace 只结一次账，避免刷赞把置信度顶穿。
--    代价是「改反馈不重算」，这是有意的取舍：重算需要撤销旧账，复杂度远高于
--    收益，而改反馈的比例很低。
--
-- 幂等：列存在性逐项判断；MODIFY 重复执行无副作用。
-- =============================================================================

SET @has_injected := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_agent_execution_history'
      AND COLUMN_NAME = 'injected_experience_ids'
);
SET @sql_injected := IF(
    @has_injected = 0,
    'ALTER TABLE `ai_agent_execution_history` ADD COLUMN `injected_experience_ids` JSON NULL COMMENT ''本轮注入的经验 ID 列表，供信用分配归因'' AFTER `feedback_at`',
    'SELECT 1'
);
PREPARE stmt_injected FROM @sql_injected;
EXECUTE stmt_injected;
DEALLOCATE PREPARE stmt_injected;

SET @has_applied := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_agent_execution_history'
      AND COLUMN_NAME = 'experience_credit_applied'
);
SET @sql_applied := IF(
    @has_applied = 0,
    'ALTER TABLE `ai_agent_execution_history` ADD COLUMN `experience_credit_applied` TINYINT(1) NOT NULL DEFAULT 0 COMMENT ''该轮反馈是否已结过经验信用账（幂等标记）'' AFTER `injected_experience_ids`',
    'SELECT 1'
);
PREPARE stmt_applied FROM @sql_applied;
EXECUTE stmt_applied;
DEALLOCATE PREPARE stmt_applied;

-- 人工背书标记：检索侧对「证据不足」的经验只放行人工审核过的那些。
-- 没有这个标记，就只能靠 confidence 数值猜测谁是人审过的，不可靠。
SET @has_reviewed_by := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_experiences'
      AND COLUMN_NAME = 'reviewed_by'
);
SET @sql_reviewed_by := IF(
    @has_reviewed_by = 0,
    'ALTER TABLE `ai_experiences` ADD COLUMN `reviewed_by` VARCHAR(64) NULL COMMENT ''人工审核人'' AFTER `status`',
    'SELECT 1'
);
PREPARE stmt_reviewed_by FROM @sql_reviewed_by;
EXECUTE stmt_reviewed_by;
DEALLOCATE PREPARE stmt_reviewed_by;

SET @has_reviewed_at := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_experiences'
      AND COLUMN_NAME = 'reviewed_at'
);
SET @sql_reviewed_at := IF(
    @has_reviewed_at = 0,
    'ALTER TABLE `ai_experiences` ADD COLUMN `reviewed_at` DATETIME NULL COMMENT ''人工审核时间（存在即视为人工背书）'' AFTER `reviewed_by`',
    'SELECT 1'
);
PREPARE stmt_reviewed_at FROM @sql_reviewed_at;
EXECUTE stmt_reviewed_at;
DEALLOCATE PREPARE stmt_reviewed_at;

-- 计数列改浮点：均摊会写入 1/k。已存在的整型数据会无损转为 FLOAT。
ALTER TABLE `ai_experiences`
    MODIFY COLUMN `use_count` FLOAT NOT NULL DEFAULT 0 COMMENT '被注入次数（支持分数）',
    MODIFY COLUMN `success_count` FLOAT NOT NULL DEFAULT 0 COMMENT '注入后正反馈收益（均摊）',
    MODIFY COLUMN `fail_count` FLOAT NOT NULL DEFAULT 0 COMMENT '注入后负反馈损失（均摊）';
