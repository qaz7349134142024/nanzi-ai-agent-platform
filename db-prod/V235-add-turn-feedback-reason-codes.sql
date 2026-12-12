-- =============================================================================
-- V235: 对话级反馈补充「原因标签 / 信号来源 / 反馈时间」三列（MySQL）
--
-- 背景：对话级反馈接口（POST /api/portal/chat/feedback）与 ai_agent_execution_history.feedback
-- 列（V50 引入）已经存在，前端 EmbedChat / AgentDebug 都在调用，up/down 还会触发
-- ChatBI 经验沉淀。但它只有一个二元标记，缺三样东西：
--
--   1. 为什么踩——没有原因标签，就无法把「负反馈」归类成可复用的失败模式
--      （检索为空 / 工具失败 / 口径错 / 太慢 / 答非所问），经验闭环失去入口；
--   2. 反馈从哪来——无法区分「用户显式点赞/点踩」与「隐式采纳（重写后采用）」，
--      后者是覆盖率的重要来源，混在一起会把隐式噪声当成用户意志；
--   3. 什么时候给的——反馈可能延迟到后续轮次才提交，没有时间戳就无法与
--      trace 的时间窗对齐。
--
-- 设计：只扩列、不建新表。理由是现有 feedback 列已被执行历史消费（按 trace_id
-- 唯一），另起一张表要么双写、要么改所有读取方，收益不抵风险。三列全部 NULL，
-- 存量行语义不变、无需回填。
--
--   feedback_reason_codes  JSON NULL      原因标签数组（白名单在
--                                         app/utils/turn_feedback.py 单点定义）
--   feedback_source        VARCHAR(16) NULL  explicit=用户显式反馈, implicit=隐式采纳
--   feedback_at            DATETIME NULL  反馈提交时间
--
-- 幂等：三列各自判存在后动态执行，重复运行无副作用。
-- =============================================================================

SET @has_reason_codes := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_agent_execution_history'
      AND COLUMN_NAME = 'feedback_reason_codes'
);
SET @sql_reason := IF(
    @has_reason_codes = 0,
    'ALTER TABLE `ai_agent_execution_history` ADD COLUMN `feedback_reason_codes` JSON NULL COMMENT ''反馈原因标签数组(白名单见 utils/turn_feedback)'' AFTER `feedback`',
    'SELECT 1'
);
PREPARE stmt_reason FROM @sql_reason;
EXECUTE stmt_reason;
DEALLOCATE PREPARE stmt_reason;

SET @has_source := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_agent_execution_history'
      AND COLUMN_NAME = 'feedback_source'
);
SET @sql_source := IF(
    @has_source = 0,
    'ALTER TABLE `ai_agent_execution_history` ADD COLUMN `feedback_source` VARCHAR(16) NULL COMMENT ''反馈来源: explicit=显式, implicit=隐式采纳'' AFTER `feedback_reason_codes`',
    'SELECT 1'
);
PREPARE stmt_source FROM @sql_source;
EXECUTE stmt_source;
DEALLOCATE PREPARE stmt_source;

SET @has_at := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'ai_agent_execution_history'
      AND COLUMN_NAME = 'feedback_at'
);
SET @sql_at := IF(
    @has_at = 0,
    'ALTER TABLE `ai_agent_execution_history` ADD COLUMN `feedback_at` DATETIME NULL COMMENT ''反馈提交时间'' AFTER `feedback_source`',
    'SELECT 1'
);
PREPARE stmt_at FROM @sql_at;
EXECUTE stmt_at;
DEALLOCATE PREPARE stmt_at;
