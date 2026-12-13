-- =============================================================================
-- V137: 预置经验注入配置 experience_inject_config（PostgreSQL）
--
-- 与 db-prod/V239-add-experience-inject-config.sql 同源，字段口径见该文件头注释。
-- 幂等：ON CONFLICT 只刷新描述与分类，不覆盖 value，尊重现网已有人为调整。
-- =============================================================================

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret")
VALUES (
  'experience_inject_config',
  '{"enabled": true, "top_k": 3, "min_confidence": 0.6, "max_tokens": 800, "control_ratio": 0.0}',
  '经验注入配置：enabled=开启把审核通过的经验注入同类问题提示词；top_k=每次注入条数上限；min_confidence=注入的最低置信度；max_tokens=经验片段 token 预算；control_ratio=对照组会话占比（0=不分流）',
  'experience',
  FALSE
)
ON CONFLICT ("key") DO UPDATE
SET
  "description" = EXCLUDED."description",
  "category" = EXCLUDED."category",
  "is_secret" = EXCLUDED."is_secret",
  "updated_at" = CURRENT_TIMESTAMP;
