# 对话自进化演进方案（Self-Evolution Plan）

本文把「对话功能性能治理」与「演进为 openclaw 式越用越聪明」两件事合并成一份可执行计划：先止血、再建闭环、后做自进化。

**本文只做方案与任务拆解，不含代码改动。** 所有任务落地后由负责人在控制台执行 `./dev.sh` 验证。

- 链路现状见 [CHAT_FLOW.md](./CHAT_FLOW.md)，提示词分层见 [PROMPT_LAYERS.md](./PROMPT_LAYERS.md)，索引见 [README.md](./README.md)
- ChatBI 方向的既有反馈优化见 [../chatbi_feedback_optimization.md](../chatbi_feedback_optimization.md)，本方案在其之上做**平台级泛化**，不重复其结论

---

## 1. 目标与判定标准

### 1.1 一句话目标

让平台在**不增加首 token 延迟**的前提下，把每一次对话的反馈沉淀成可复用经验，使同类问题的解决轮次与负反馈率随使用量下降。

### 1.2 北极星指标

**有效解决率 = 无重问、无负反馈、无异常中断的会话占比。**

选它而不是"满意度"或"对话量"：前两者可以被点赞或灌水污染，后者与聪明程度无关。有效解决率同时约束体验与学习效果。

### 1.3 阶段判定标准（go / no-go）

| 阶段 | 通过条件（全部满足才进入下一阶段） |
|---|---|
| P0 → P1 | 基线看板上线；TTFT p95 较基线下降 ≥ 20%；反馈采集覆盖率 ≥ 30% 会话 |
| P1 → P2 | 经验命中率 ≥ 15%；命中样本的负反馈率较未命中样本低 ≥ 20%（相对值） |
| P2 → P3 | 跨会话召回准确率 ≥ 70%（人工抽检 50 条）；记忆冲突消解无回归 |
| P3 → 常态 | golden set 回归不退化；自动沉淀技能人工采纳率 ≥ 40% |

任一阶段未达标 → 停在当前阶段补质量，不叠加新能力。这条是为了避免"功能越加越多、效果说不清"。

---

## 2. 现状基线

### 2.1 已有资产（不需要新建）

| 能力 | 落位 | 现状 |
|---|---|---|
| 短期记忆 | `memory_service`（Redis LIST 会话历史） | 可用 |
| 会话/每日摘要 | `session_summary_service`、`daily_summary_service` | 可用 |
| 语义召回 | `memory_index_service`（RediSearch 向量） | 可用 |
| 长期偏好 | `ltm_service`（Redis HASH） | 可用，但无置信度/时效 |
| 主动召回 | `memory_search` 工具 | 可用 |
| 经验库雏形 | `ai_chatbi_examples`（含 `feedback_type`/`use_count`/`rag_sync_status`） | 仅 ChatBI 采纳场景 |
| 反馈入口 | `POST /chat/feedback`（`chat_feedback.py`）+ `EmbedChat`/`AgentDebug` 调用 | 已有赞/踩，缺原因标签与隐式信号 |
| 技能体系 | 技能注册、发布血缘、审核流（`element:skills:admin`） | 可用 |
| 全链路追踪 | Langfuse、`ExecutionPerformanceTracker`、`nanzi.llm.call` span | 可用 |
| 提示词版本 | `prompt_layout` rollout | 可用 |
| 定时任务 | 平台定时任务表 + 调度 | 可用 |

### 2.2 闭环缺口（本方案要补的五件事）

1. 反馈只覆盖 ChatBI 采纳，**没有对话级信号**（赞/踩/重写/中断）
2. 反馈没有泛化成**所有执行器可复用的经验条目**，也没有回流注入通道
3. LTM 是被动 KV，**没有置信度、时效、冲突消解**，越用越脏
4. 技能只能人工编写，**不能从成功轨迹自动沉淀**
5. 没有**自主复盘**与效果回归，进化不可观测、不可证伪

### 2.3 性能基线（P0-T1 采集后回填）

| 指标 | 来源 | 基线 | 目标 |
|---|---|---|---|
| TTFT p50 / p95 | `nanzi.llm.first_chunk_ms` | 待采集 | p95 −20% |
| 入口三段预热耗时 | `measure` span | 待采集 | 串行改并行 |
| 同会话排队等待 | `session_run_lane` `queue_wait` 事件 | 待采集 | p95 < 1s |
| 模型调用重试率 | 日志 `Model call failed` / `正在重试` | 待采集 | < 2% |
| 前缀缓存命中 | `model_call_stats` 的 `cache_input_tokens` | 待采集 | > 0（若走官方端点） |
| 上下文用量分布 | `context_breakdown.total_tokens` | 待采集 | 避免长期贴近 64k |

> 采集方法：从 Langfuse 按 `nanzi.llm.call` 拉一周数据 + 抽样 200 条慢 trace（P95 以上），按上表分列统计。**不采集基线就直接优化，等于无法证明有效。**

---

## 3. 总体架构

```mermaid
flowchart TB
    subgraph L1["信号层 Signal"]
        S1["显式反馈<br/>赞 / 踩 / 原因标签"]
        S2["隐式信号<br/>重写 / 中断 / 重试 / 追问"]
    end
    subgraph L2["经验层 Experience"]
        E1["ExperienceStore<br/>场景 / 决策 / 工具链 / 结果"]
        E2["审核队列<br/>element:skills:admin"]
    end
    subgraph L3["记忆层 Memory"]
        M1["LTM 2.0<br/>置信度 / 时效 / 冲突消解"]
        M2["事实抽取<br/>异步，挂摘要管线"]
    end
    subgraph L4["进化层 Evolution"]
        V1["技能草稿沉淀"]
        V2["心跳复盘"]
        V3["策略 A/B"]
    end
    subgraph L5["治理层 Governance"]
        G1["投毒防护 / 去重"]
        G2["回滚 / 成本预算"]
        G3["golden set 回归"]
    end

    S1 --> E1
    S2 --> E1
    E1 --> E2
    E2 -->|"审核通过"| INJ["AssembleStep 动态注入<br/>token 预算封顶"]
    M2 --> M1
    M1 --> INJ
    INJ --> TURN["每轮对话"]
    TURN --> S2
    TURN --> V2
    V2 --> V1
    V1 --> E2
    G1 -.-> E1
    G2 -.-> INJ
    G3 -.-> V3
    V3 -.-> TURN
```

**设计约束**：所有学习产物进入对话时必须经过统一的**注入闸门**（token 预算 + 权限 + 去重），不允许任何路径直连 prompt。这是"越聪明越慢"的唯一防线。

---

## 4. 分阶段计划

### P0 观测与反馈地基（预计 2 周）

**目标**：让"聪明"可度量，并把四处明确的性能放大点止血。

| ID | 任务 | 落位 | 验收 |
|---|---|---|---|
| P0-T1 | 采集性能基线并建看板 | Langfuse + `model_call_stats` | 第 2.3 节表格全部有数 |
| P0-T2 | 入口三段预热改并发（保留依赖顺序） | `agent_service.py:1182-1210` | 首 token 前等待 −30% |
| P0-T3 | 复用决策一轮只算一次，结果进 `shared_state` | `route_step.py:83-89`、`:215-229` | 该 key 每轮 GET 由 4 次降为 2 次 |
| P0-T4 | LTM 硬超时改为可降级读取（超时即跳过，不占固定 200ms） | `agent_service.py:1965` | Redis P99 抖动时 TTFT 不劣化 |
| P0-T5 | 收紧重试：解析类异常不再整轮重发；两层重试收敛为单层预算 | `executors/common.py:350-353`、`:20`；`models.py:106` | 人为注入解析异常时不再触发全量重发 |
| P0-T6 | 补齐模型注册的 `context_size` / `max_output_tokens` | `ai_models`（走后台模型管理，不写死） | 上下文用量不再长期贴近 64k |
| P0-T7 | 对话级反馈补「原因标签 + 信号来源」 | **扩展既有接口**（`chat_feedback.py`）+ `ai_agent_execution_history` 三列 + `utils/turn_feedback.py` | 赞/踩可带原因标签落库；撤销反馈同步清空归因 |
| P0-T8 | 前端点踩后补原因标签选择 | `EmbedChat.vue` 消息操作区（赞/踩入口已存在） | 多选原因提交给 `POST /chat/feedback` |

> **实测修正**：`POST /chat/feedback` 与 `ai_agent_execution_history.feedback` 列在 P0 之前就已存在，前端两个页面都在调用，up/down 还会触发 ChatBI 经验沉淀。因此 T7 的落位从「新建 `ai_turn_feedback` 表」改为「扩展现有三列」——另起一张表要么双写、要么改所有读取方，收益不抵风险。缺的只是归因维度。
| P0-T9 | 反馈覆盖率与 TTFT 双指标看板 | 复用现有观测 | 覆盖率 ≥ 30% |

**字段落位（扩展现有表，不新建）**

`ai_agent_execution_history` 新增三列（`db-prod/V235`、`db-prod-pg/V133`）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `feedback_reason_codes` | JSON NULL | 原因标签数组，白名单在 `app/utils/turn_feedback.py` |
| `feedback_source` | VARCHAR(16) NULL | `explicit`=用户显式反馈、`implicit`=隐式采纳、`system`=心跳复盘 |
| `feedback_at` | DATETIME NULL | 反馈提交时间，用于与 trace 时间窗对齐 |

沿用既有列：`trace_id`（唯一，回捞现场）、`conversation_id`、`user_id`、`agent_id`、`feedback`（up/down）。

**隐式信号**（重写采纳、中断、追问）复用同两个列，用 `feedback_source='implicit'` 区分，不额外建表——否则统计时要 union 两张表，口径更难统一。

**风险**：P0-T2/T5 触及主链路，必须分两次上线；先上观测，再改行为。

---

### P1 反馈 → 经验闭环（预计 3–4 周）

**目标**：把一次点赞变成下一次可复用的经验。

| ID | 任务 | 落位 | 验收 |
|---|---|---|---|
| P1-T1 | 统一经验模型 `ai_experiences` | 新表 | 支持场景/决策/结果/正负反馈 |
| P1-T2 | ChatBI 经验库泛化：双写过渡，保留原表回滚能力 | `ai_chatbi_examples` → `ai_experiences` | 双写期间两表条数一致 |
| P1-T3 | 经验检索：按场景 + 意图 + 相似度召回 Top-K | 新 service，复用现有向量索引 | 召回 P95 < 50ms |
| P1-T4 | 注入闸门：AssembleStep 动态后缀 + token 封顶（`experience_inject_max_tokens`，默认 800） | `assemble_step.py` | 注入后 TTFT 增量 < 100ms |
| P1-T5 | 审核队列：复用 `element:skills:admin`，经验默认 `draft`，审核后才生效 | 平台技能管理页 | 未审核经验注入率 = 0 |
| P1-T6 | 负反馈自动归因：踩 → 失败模式分类（检索空/工具错/口径错/答非所问） | 统计任务 | 归因覆盖率 ≥ 80% |

**表设计（`ai_experiences`）**

| 字段 | 说明 |
|---|---|
| `id` / `scene` / `intent` | 主键、场景（agent 或 executor）、意图 |
| `query_pattern` | 问题模式（归一化后的可匹配形态） |
| `decision` | 经验本体：工具链顺序、SQL 口径、提示词要点、降级策略 |
| `outcome` / `feedback_type` | 结果摘要、positive/negative |
| `use_count` / `success_count` / `fail_count` / `confidence` | 使用与效果统计，confidence 由成功比 + 样本量共同决定 |
| `status` | draft / approved / rejected / archived |
| `source_trace_id` / `embedding_id` / `tenant_scope` | 血缘、向量、租户隔离 |
| `created_by` / `created_at` / `updated_at` | 审计字段 |

**风险**：经验注入是最容易反噬的一环——注入越多越慢、越容易串场景。因此 P1-T4 的预算封顶和 `tenant_scope` 隔离是硬性要求，不是优化项。

---

### P2 个性化记忆 2.0（预计 3–4 周）

**目标**：从"记住了"升级为"可信地记住"。

| ID | 任务 | 落位 | 验收 |
|---|---|---|---|
| P2-T1 | LTM 结构化：`ai_user_memory`，含 fact 类型、置信度、TTL、来源 | 新表，双读过渡 | 旧 HASH 读路径保持可用 |
| P2-T2 | 异步事实抽取：挂现有摘要管线，不阻塞响应 | `session_summary_service` 同链路 | 抽取不进入首 token 路径 |
| P2-T3 | 冲突消解 + 时效衰减：同主体新事实覆盖旧事实，低置信度自动降权 | 记忆 service | 冲突样本抽检无脏记忆 |
| P2-T4 | 召回策略按反馈重排：命中后负反馈多的记忆降权 | `memory_recall_policy` | 召回准确率 ≥ 70% |
| P2-T5 | 用户可见与可删：记忆列表 + 单条删除 | 设置页 | 删除后不再被召回 |

**风险**：记忆跨租户泄露是最高危项。`tenant_scope` 与用户可见性必须在 P2-T1 一次做对，不能留到治理阶段补。

---

### P3 自主进化（预计 4–6 周）

**目标**：让系统自己发现问题、自己提出改进、自己验证改进。

| ID | 任务 | 落位 | 验收 |
|---|---|---|---|
| P3-T1 | 成功轨迹 → 技能草稿：高频且高反馈的轨迹生成 draft 技能 | 复用技能审核流 | 草稿人工采纳率 ≥ 40% |
| P3-T2 | 心跳复盘：定时任务扫低分 trace，产出改进建议与失败聚类 | 平台定时任务 | 每周产出可读复盘报告 |
| P3-T3 | 策略 A/B：提示词/注入策略灰度，按有效解决率判定 | 复用 `prompt_layout` rollout | 灰度可回滚，判定有统计口径 |
| P3-T4 | 漂移探测：过期记忆、SQL 口径失效、工具 schema 变更告警 | 定时任务 + 告警 | 漂移发现到处理 < 7 天 |

**风险**：自动沉淀会放大错误——一条被采纳的坏经验会被反复注入。因此 P3-T1 出的草稿**一律 draft**，且必须经 P4 的回归集验证。

---

### P4 治理护栏（贯穿全程，与 P0 同步启动）

| ID | 任务 | 验收 |
|---|---|---|
| P4-T1 | 投毒防护：来源可信度、跨租户隔离、去重指纹、注入内容走 `ContentSanitizer.WrapUntrusted()` | 注入内容 100% 过隔离 |
| P4-T2 | 回滚机制：经验/记忆/技能均可按批次回退 | 单批回滚 < 5 分钟 |
| P4-T3 | golden set 回归：固定 100–200 条代表性问答，每次策略变更必跑 | 回归不退化才可发布 |
| P4-T4 | 成本预算：注入 token、复盘 LLM 调用、回归评测的月度上限 | 超预算自动降级 |

**为什么从第一天做**：投毒与回滚属于地基。等到 P3 再补，前面所有沉淀都得重做一遍可信性验证。

---

## 5. 风险与约束

### 5.1 技术红线（不可违反）

- Python **3.11** 语法，不使用 3.12+ 特性
- 迁移 SQL 分库：MySQL 走 `db-prod/`，PostgreSQL 走 `db-prod-pg/`，两套不可混用
- Redis Stack 向量索引仅 DB0
- **只新增版本化迁移文件，不改生产库**
- 不修改第三方库（CPF、ReoGrid 等）

### 5.2 性能反噬（本方案最大内在矛盾）

注入经验、记忆、技能都会推高 prompt 长度，直接抬高 TTFT 与成本。三条硬约束：

1. 所有注入经统一闸门，**总预算封顶**（初始建议：经验 800 + 记忆 400 token）
2. 学习与抽取一律**异步**，不得进入首 token 路径
3. 每次注入变更必须走 golden set 回归，TTFT 劣化超 100ms 即回滚

### 5.3 其他风险

| 风险 | 表现 | 对策 |
|---|---|---|
| 经验投毒 | 伪造反馈污染经验库 | 审核队列 + 来源可信度 + 去重指纹 |
| 记忆串租户 | 跨用户泄露偏好 | `tenant_scope` 强隔离 + 抽检 |
| 评估不可证伪 | "更聪明了"无法验证 | golden set + 北极星指标 + 阶段门槛 |
| 反馈稀疏 | 采集率低导致经验样本不足 | 隐式信号（重写/中断/追问）补位 |
| 观察偏差 | 只优化了被点赞的样本 | 负反馈与无反馈样本必须同权进入复盘 |

### 5.4 执行边界

Agent **不主动执行** `./dev.sh`、部署脚本或生产库操作。代码就绪后由负责人在控制台验证，本方案所有"验收"均指该验证结果。

---

## 6. 指标体系

| 层级 | 指标 | 口径 | 目标 |
|---|---|---|---|
| 北极星 | 有效解决率 | 无重问 + 无负反馈 + 无中断 | 逐季 +5pp |
| 性能 | TTFT p95 | `first_chunk_ms` | −20% |
| 性能 | 重试率 | 重试事件 / 模型调用 | < 2% |
| 学习 | 反馈覆盖率 | 有反馈会话 / 总会话 | ≥ 30% |
| 学习 | 经验命中率 | 命中会话 / 可匹配会话 | ≥ 15% |
| 学习 | 命中增益 | 命中 vs 未命中的负反馈率差 | ≥ 20% 相对值 |
| 记忆 | 召回准确率 | 人工抽检 50 条 | ≥ 70% |
| 进化 | 技能沉淀采纳率 | 采纳草稿 / 生成草稿 | ≥ 40% |
| 治理 | 注入拦截率 | 被闸门拦下的注入 / 全部注入 | 100% 隔离覆盖 |
| 治理 | 回归不退化 | golden set 通过率 | 100% |

---

## 7. 里程碑

```mermaid
gantt
    title 对话自进化演进里程碑
    dateFormat  YYYY-MM-DD
    axisFormat  %m/%d
    section P0 观测与地基
    基线采集与看板        :p0a, 2026-12-15, 7d
    性能止血（预热/重试/预算） :p0b, 2026-12-22, 7d
    反馈表与前端入口      :p0c, 2026-12-22, 10d
    section P1 经验闭环
    经验模型与泛化迁移    :p1a, 2027-01-05, 14d
    注入闸门与审核队列    :p1b, 2027-01-15, 14d
    section P2 记忆 2.0
    结构化与冲突消解      :p2a, 2027-02-01, 20d
    section P3 自主进化
    技能沉淀与心跳复盘    :p3a, 2027-03-01, 25d
    section P4 治理（贯穿）
    投毒防护与回归集      :p4a, 2026-12-15, 90d
```

> 日期为占位建议，实际以人力投入调整；每阶段结束设一次 go/no-go 评审，按第 1.3 节门槛判定。

---

## 8. 优先级建议

1. **先 P0 后一切**。观测缺失时所有优化都是猜；四处放大点修复成本低、可立刻见效。
2. **P1 与 P4-T1/T3 并行启动**。经验闭环一旦上线就涉及投毒与回归，护栏不能滞后。
3. **P2 的隔离一次做对**。记忆跨租户问题事后修复代价远高于事前设计。
4. **P3 永不全自动**。自动沉淀只产草稿，上线权留在人手上。
5. **每阶段不达标就停**。宁可少一个能力，也不要一个说不清效果的能力。

---

## 9. 附录

### 9.1 埋点与数据速查（无需改代码即可验证）

| 要看什么 | 在哪看 |
|---|---|
| TTFT | Langfuse span `nanzi.llm.call` → `nanzi.llm.first_chunk_ms` |
| 阶段耗时 | measure span：`workspace_prewarm` / `skills_inject` / `memory_load` / `catalog_fetch` / `roster_fetch` |
| 模型调用明细 | Redis List `nanzi:{uid}:{conv}:model_call_stats` |
| 缓存命中 | 同上，字段 `cache_input_tokens` |
| 上下文用量 | 同上，字段 `context_breakdown.total_tokens` |
| 重试 | 日志 `[AgentScope] Model call failed`、`[LLMStreamIdle]`、事件「模型响应异常，正在重试」 |
| 同会话排队 | `session_run_lane` 的 `queue_wait` 事件 |

### 9.2 与既有文档的关系

| 文档 | 关系 |
|---|---|
| [CHAT_FLOW.md](./CHAT_FLOW.md) | 本文第 2 章现状基线的依据 |
| [../chatbi_feedback_optimization.md](../chatbi_feedback_optimization.md) | ChatBI 领域既有方案；本文做平台级泛化，不覆盖其领域结论 |
| [../AGENTSCOPE_RUNTIME.md](../AGENTSCOPE_RUNTIME.md) | P0-T5、P1-T4 涉及运行时的改动须遵守其事件映射契约 |
| [../redis_key_design.md](../redis_key_design.md) | 记忆与统计新增 key 须在此登记 |

### 9.3 部署侧待确认项

> 2026-12-12 复核：实际接入的是 **vLLM 自部署的 Qwen 系模型**（provider 走
> `legacy` 协议，思考开关经 `chat_template_kwargs.enable_thinking` 下发），原先
> 针对第三方 DeepSeek 网关的三条已不再适用，替换如下。

1. vLLM 启动是否带 `--enable-prefix-caching` —— 决定 ReAct 多轮的全量重发有没有
   前缀缓存兜底；未开启时第 5 轮以后的首 token 会明显劣化
2. vLLM 的 `--max-model-len` 实际值 —— 决定 `ai_models.context_size` 该填多少
3. Qwen 系默认思考已确认开启（vLLM 官方文档即以 Qwen3 为例说明
   `enable_thinking: false` 的用法），决定「新会话默认开启思考」是否应关闭

### 9.4 P0-T1 / T6 执行手册

**T1 基线采集**（需在有库的环境执行）

```bash
# 只跑 DB（安全，走索引）：整轮耗时、token、成功率、反馈覆盖率
python scripts/collect_chat_baseline.py --days 7

# 追加 Redis 的模型调用明细（会 SCAN 键空间，避开高峰期）
python scripts/collect_chat_baseline.py --days 7 --redis --max-keys 2000 --out baseline.md
```

把输出的两张表替换回 §2.3 的「待采集」列，即得到可对比的基线。判定门槛见 §1.3：
TTFT p95 −20%、重试率 < 2%、反馈覆盖率 ≥ 30%。

**T6 模型注册配置**（在「系统管理 → 模型管理」里改，不写库）

| 字段 | 应填 | 判据 |
| :--- | :--- | :--- |
| `context_size` | vLLM 的 `--max-model-len` 实际值 | 平台预算与服务端窗口不一致时，要么「平台以为还有空间、服务端已截断」，要么反过来浪费窗口 |
| `max_output_tokens` | 该模型实际可用输出上限 | 为空时走上游默认，长回答可能被提前截断 |

填完后 `agent_context_max_tokens`（默认 65536）应 ≤ `context_size`。若 vLLM 开到
128k，需同步抬高该配置，否则平台仍按 64k 裁剪，窗口有一半用不上。

---

### 9.5 本地验证环境（2026-12-12 实测可用）

| 组件 | 容器 / 镜像 | 端口 | 结果 |
| :--- | :--- | :--- | :--- |
| PostgreSQL | `nanzi-pg` · `postgres:16-alpine` | 5432 | 132 个迁移按版本号数字序全部执行通过，91 张表 |
| Redis Stack | `nanzi-redis` · `redis/redis-stack-server` | **6380** | `MODULE LIST` 含 search / ReJSON / timeseries / bf |

启动：

```bash
docker run -d --name nanzi-pg -e POSTGRES_USER=nanzi -e POSTGRES_PASSWORD=nanzi_dev_pass \
  -e POSTGRES_DB=nanzi -p 5432:5432 postgres:16-alpine
docker run -d --name nanzi-redis -p 6380:6379 redis/redis-stack-server:latest
```

迁移（PG；注意必须按**版本号数字序**，直接 `ls` 的字典序会把 V10 排在 V2 前面）：

```bash
for f in $(ls db-prod-pg/V*.sql | sed 's#db-prod-pg/V\([0-9]*\)-.*#\1 &#' | sort -n | cut -d' ' -f2); do
  python db-prod-pg/apply_sql.py "$f" --host 127.0.0.1 --port 5432 \
    --user nanzi --password nanzi_dev_pass --database nanzi --yes
done
```

两个踩过的坑：

1. **6379 常被本地旧 Redis 占用**（版本低于 6 时不认 `HELLO`，会报
   `unknown command 'HELLO'`）。因此 Redis Stack 映射到 6380，`.env` 里
   `REDIS_PORT=6380`。
2. **Windows 上 psycopg 异步不支持默认的 `ProactorEventLoop`**。采集脚本在
   `__main__` 里按平台切到 `WindowsSelectorEventLoopPolicy`；**服务端不要跟着切**——
   它要创建 docker/k8s 子进程，而 Selector 在 Windows 上不支持
   `create_subprocess_*`，切了会把沙箱能力弄坏。

`.env`（已被 `.gitignore` 忽略）需包含：
`DATABASE_TYPE=postgresql`、`POSTGRES_HOST/PORT/DB/USER/PASSWORD`、
`REDIS_HOST/PORT`、`ENCRYPTION_KEY`；`MYSQL_*` 留占位即可（PG 模式下不连接）。

*文档版本：2026-12-12 ｜ 本文为方案文档，不含代码改动*
