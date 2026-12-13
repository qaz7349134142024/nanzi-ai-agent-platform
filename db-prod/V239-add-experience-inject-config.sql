-- =============================================================================
-- V239: 预置经验注入配置 experience_inject_config（MySQL）
--
-- 背景（P1-T4 闭环收尾）：经验系统全链路（注入 → 显式反馈记账 → 每日反思沉淀 →
-- 人工审核 → 遗忘归档）已就绪，但注入配置从未写入 KV，normalize_injection_config
-- 读到空串按默认（enabled=false）处理，闭环停在最后一步。
--
-- 本迁移把配置显式置为开启。为什么可以在迁移里开启：
--   * 防投毒闸门在代码里：search_experiences 只返回 status='approved' 且
--     置信度达标的经验（草稿一律不注入），开启只是让审核通过的积累开始生效；
--   * 经验库初始为空，开启后到第一条经验被审核通过之间没有任何行为变化；
--   * 对照组 ratio 默认 0，不做隐性分流。
-- 管理员可随时在系统配置里把 enabled 改回 false（本迁移不覆盖已存在的 value）。
--
-- 幂等：ON DUPLICATE KEY 只刷新描述与分类，不覆盖 value，尊重现网已有人为调整。
-- =============================================================================

INSERT INTO system_configs (`key`, `value`, `description`, `category`, `is_secret`)
VALUES (
  'experience_inject_config',
  '{"enabled": true, "top_k": 3, "min_confidence": 0.6, "max_tokens": 800, "control_ratio": 0.0}',
  '经验注入配置：enabled=开启把审核通过的经验注入同类问题提示词；top_k=每次注入条数上限；min_confidence=注入的最低置信度；max_tokens=经验片段 token 预算；control_ratio=对照组会话占比（0=不分流）',
  'experience',
  0
)
ON DUPLICATE KEY UPDATE
`description` = VALUES(`description`),
`category` = VALUES(`category`);
