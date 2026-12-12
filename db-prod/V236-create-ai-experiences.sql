-- =============================================================================
-- V236: 新建统一经验库 ai_experiences（MySQL）
--
-- 背景（P1-T1）：现有经验只有 ai_chatbi_examples 一份，且只服务 ChatBI 的 SQL 采纳。
-- 「越用越聪明」需要的是**跨执行器可复用**的经验：一次点赞应该能帮助下一次同类
-- 问题，而不只是下一次同类 SQL。ChatBI 那张表的字段（dataset_id / sql_text）绑死了
-- 数据查询场景，直接泛化会让其它执行器塞进无意义字段。
--
-- 设计要点：
--   * scene 而不是 agent_id：经验要按「能力边界」检索（助手 / 知识 / 数据 / 具体专家），
--     用 agent_id 会让同一份经验在多个同类型智能体之间无法共享。
--   * decision 存 JSON 而不是拆列：不同场景的经验体形状不同（工具链顺序、SQL 口径、
--     提示词要点、降级策略），拆列会造出大量 NULL。
--   * 带置信度与计数：经验的价值要能被证伪。只用 feedback_type 无法表达「用了 30 次
--     成功 28 次」和「用过 1 次」的差别，二者注入权重必须不同。
--   * status 默认 draft：自动沉淀与用户反馈产生的经验一律先入草稿，人工审核后才可
--     注入。这是防投毒的第一道闸，不能靠代码自觉。
--   * tenant_scope：经验可能包含业务口径，跨租户注入等于泄露。
--
-- 幂等：CREATE TABLE IF NOT EXISTS。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `ai_experiences` (
    `id` VARCHAR(36) NOT NULL COMMENT '主键',
    `scene` VARCHAR(64) NOT NULL COMMENT '场景: assistant/knowledge/data 或具体 agent',
    `intent` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '意图归类',
    `query_pattern` VARCHAR(512) NOT NULL DEFAULT '' COMMENT '归一化后的问题模式, 用于相似召回',
    `decision` JSON NOT NULL COMMENT '经验本体: 工具链/口径/提示词要点/降级策略',
    `outcome` TEXT NULL COMMENT '结果摘要',
    `feedback_type` VARCHAR(10) NOT NULL DEFAULT 'up' COMMENT '来源反馈: up/down',
    `use_count` INT NOT NULL DEFAULT 0 COMMENT '被注入次数',
    `success_count` INT NOT NULL DEFAULT 0 COMMENT '注入后正反馈次数',
    `fail_count` INT NOT NULL DEFAULT 0 COMMENT '注入后负反馈次数',
    `confidence` FLOAT NOT NULL DEFAULT 0.5 COMMENT '置信度 0-1, 由成功率与样本量共同决定',
    `status` VARCHAR(16) NOT NULL DEFAULT 'draft' COMMENT 'draft/approved/rejected/archived',
    `source_trace_id` VARCHAR(64) NULL COMMENT '来源 trace, 用于回捞现场',
    `embedding_id` VARCHAR(64) NULL COMMENT '向量索引 ID（独立索引与经验正文分离，删除经验不影响向量库可用性）',
    `tenant_scope` VARCHAR(64) NOT NULL DEFAULT 'default' COMMENT '租户/业务域, 跨域不可注入',
    `created_by` VARCHAR(64) NULL COMMENT '创建者: 用户ID 或 system:auto',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_exp_scene_status` (`scene`, `status`, `confidence`),
    KEY `idx_exp_tenant_scene` (`tenant_scope`, `scene`),
    KEY `idx_exp_trace` (`source_trace_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='跨执行器可复用的经验条目';
