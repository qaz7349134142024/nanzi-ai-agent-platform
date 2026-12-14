-- V139: ai_user_memory (P2-T1 user memory table)
CREATE TABLE IF NOT EXISTS "ai_user_memory" (
  "id" SERIAL PRIMARY KEY,
  "user_id" VARCHAR(64) NOT NULL,
  "tenant_scope" VARCHAR(64) NOT NULL DEFAULT 'default',
  "subject" VARCHAR(128) NOT NULL,
  "content" TEXT NOT NULL,
  "fact_type" VARCHAR(24) NOT NULL DEFAULT 'preference',
  "source" VARCHAR(16) NOT NULL DEFAULT 'extracted',
  "source_conversation_id" VARCHAR(64),
  "source_trace_id" VARCHAR(64),
  "status" VARCHAR(16) NOT NULL DEFAULT 'active',
  "confidence" REAL NOT NULL DEFAULT 0.7,
  "use_count" REAL NOT NULL DEFAULT 0,
  "up_count" REAL NOT NULL DEFAULT 0,
  "down_count" REAL NOT NULL DEFAULT 0,
  "last_used_at" TIMESTAMP NULL,
  "expires_at" TIMESTAMP NULL,
  "created_by" VARCHAR(64),
  "created_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updated_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS "uq_memory_user_subject" ON "ai_user_memory" ("user_id", "subject");
CREATE INDEX IF NOT EXISTS "idx_memory_user_active" ON "ai_user_memory" ("user_id", "status", "confidence");
CREATE INDEX IF NOT EXISTS "idx_memory_expires" ON "ai_user_memory" ("expires_at");
CREATE INDEX IF NOT EXISTS "idx_memory_tenant" ON "ai_user_memory" ("tenant_scope");
