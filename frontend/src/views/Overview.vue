<template>
  <div class="space-y-4 px-3 py-3.5 sm:space-y-5 sm:px-0 sm:py-0">
    <!-- Toast Notifications -->
    <Toast
      v-for="(toast, index) in toasts"
      :key="toast.id"
      :message="toast.message"
      :type="toast.type"
      :duration="toast.duration"
      @close="removeToast(toast.id)"
      :style="{ top: `${4 + index * 5}rem` }"
    />

    <!-- Header / Toolbar -->
    <header>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex min-w-0 items-center gap-2.5">
          <h1 class="min-w-0 truncate text-xl font-bold tracking-tight text-gray-900 dark:text-slate-100 sm:text-2xl">
            {{ userInfo?.role === "admin" ? "系统概览" : "我的概览" }}
          </h1>
          <button
            v-if="userInfo?.role === 'admin'"
            type="button"
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11.5px] font-semibold text-emerald-700 transition-opacity hover:opacity-85 dark:border-emerald-500/30 dark:bg-emerald-500/15 dark:text-emerald-300"
            title="查看当前在线用户"
            @click="openOnlineDrawer"
          >
            <span class="h-1.5 w-1.5 rounded-full bg-emerald-500 shadow-[0_0_0_3px_rgba(16,185,129,0.22)]"></span>
            <span class="tabular-nums">{{ onlineUserCount }} 人在线</span>
          </button>
          <span
            v-else-if="userInfo && stats"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
            :class="
              apiKeyActive
                ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
                : 'bg-red-50 text-red-700 dark:bg-red-500/15 dark:text-red-300'
            "
          >
            API Key · {{ apiKeyLabel }}
          </span>
        </div>

        <div class="overview-toolbar flex shrink-0 items-center gap-1.5">
          <!-- 统计区间：默认今日，快捷项偏自然周期（本周/上周/本月/上月），也可翻日历任选 -->
          <DateRangePicker
            v-model="dateRange"
            :max-days="90"
            :preset-keys="OVERVIEW_PRESET_KEYS"
            quiet
            @change="onRangeChange"
          />

          <!-- 刷新 + 更多：与日期卡片同一套描边、圆角与高度（h-9 / rounded-xl / border-gray-200） -->
          <div ref="refreshMenuRef" class="relative flex">
            <div class="flex h-9 items-stretch overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm opacity-[0.55] hover:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100 transition-all hover:border-primary/40 dark:border-slate-700 dark:bg-slate-900">
              <button
                type="button"
                class="overview-refresh-btn flex items-center gap-1.5 px-2.5 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 disabled:cursor-not-allowed disabled:opacity-50 dark:text-slate-200 dark:hover:bg-slate-800"
                :disabled="loading"
                :aria-busy="loading"
                :aria-label="loading ? '刷新中' : '刷新概览数据'"
                @click="refreshData"
              >
                <svg
                  class="h-3.5 w-3.5"
                  :class="{ 'animate-spin': loading }"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    stroke-width="2"
                    d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
                  />
                </svg>
                <span class="hidden sm:inline">{{ loading ? '刷新中' : '刷新' }}</span>
              </button>

              <template v-if="userInfo?.role === 'admin'">
                <span class="w-px bg-gray-200 dark:bg-slate-700" aria-hidden="true"></span>
                <button
                  type="button"
                  class="flex w-8 items-center justify-center text-gray-400 transition-colors hover:bg-gray-50 hover:text-gray-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                  :aria-expanded="refreshMenuOpen"
                  aria-haspopup="menu"
                  aria-label="更多操作"
                  title="更多操作"
                  @click="refreshMenuOpen = !refreshMenuOpen"
                >
                  <svg
                    class="h-3.5 w-3.5 transition-transform"
                    :class="{ 'rotate-180': refreshMenuOpen }"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    viewBox="0 0 24 24"
                  >
                    <path d="M6 9l6 6 6-6" />
                  </svg>
                </button>
              </template>
            </div>

            <div
              v-if="refreshMenuOpen && userInfo?.role === 'admin'"
              class="absolute right-0 top-full z-30 mt-1 w-40 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-slate-700 dark:bg-slate-900"
              role="menu"
            >
              <button
                type="button"
                class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 transition-colors hover:bg-gray-50 dark:text-slate-200 dark:hover:bg-slate-800"
                role="menuitem"
                @click="runDeploymentCheck"
              >部署检查</button>
            </div>
          </div>
        </div>
      </div>
    </header>

    <DeploymentChecklist v-if="userInfo?.role === 'admin'" hide-when-complete />

    <!-- Loading State -->
    <div
      v-if="loading && !stats"
      class="flex items-center justify-center py-20"
    >
      <svg
        class="h-10 w-10 animate-spin text-gray-300 dark:text-slate-600"
        fill="none"
        viewBox="0 0 24 24"
      >
        <circle
          class="opacity-25"
          cx="12"
          cy="12"
          r="10"
          stroke="currentColor"
          stroke-width="4"
        ></circle>
        <path
          class="opacity-75"
          fill="currentColor"
          d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
        ></path>
      </svg>
    </div>

    <!-- Admin View -->
    <template v-else-if="userInfo?.role === 'admin'">
      <!-- 第 1 层：健康脉搏带（主角双健康卡 + 4 张可下钻指标卡；中窄屏自动主角通栏 + 2×2 矩阵） -->
      <div class="grid grid-cols-2 gap-3 xl:grid-cols-[minmax(290px,1.85fr)_repeat(4,minmax(0,1fr))]">
        <MetricHeroCard
          class="col-span-2 xl:col-span-1"
          label="接口成功率"
          :value="successPercent.toFixed(2)"
          unit="%"
          :percent="successPercent"
          :total="apiTotal"
          :success="apiSuccess"
          :failed="apiFailed"
          :avg-latency-ms="avgApiLatencyMs"
          :secondary-percent="toolSuccessRate"
          :secondary-title="`工具调用 ${toolCallsTotal.toLocaleString()} 次`"
        />

        <MetricMiniCard
          label="API 调用"
          icon-color="#7c3aed"
          :value="apiTotal.toLocaleString()"
          :foot="rangeFoot"
          :sub-foot="`工具 ${toolCallsTotal.toLocaleString()} 次`"
          clickable
          @select="router.push('/dashboard/audit')"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
          </template>
        </MetricMiniCard>

        <MetricMiniCard
          label="Token 消耗"
          icon-color="#ea580c"
          :value="formatTokenCompact(totalTokens)"
          :foot="tokenRatioFoot"
          :sub-foot="totalTokens > 0 ? `${formatTokenCompact(completionTokens)} 出` : ''"
          clickable
          @select="router.push('/dashboard/token-stats')"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M9 7h6m0 10v-3m-3 3h.01M9 17h.01M9 14h.01M12 14h.01M15 11h.01M12 11h.01M9 11h.01M7 21h10a2 2 0 002-2V5a2 2 0 00-2-2H7a2 2 0 00-2 2v14a2 2 0 002 2z" /></svg>
          </template>
          <template #extra>
            <div v-if="totalTokens > 0" class="mt-0.5 flex h-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <span class="h-full bg-primary" :style="{ width: `${promptTokenPercent}%` }"></span>
              <span class="h-full bg-orange-500" :style="{ width: `${completionTokenPercent}%` }"></span>
            </div>
          </template>
        </MetricMiniCard>

        <MetricMiniCard
          label="用户"
          icon-color="#2563eb"
          :value="totalUsers"
          :foot="activeUsersFoot"
          :sub-foot="`${onlineUserCount} 在线`"
          sub-foot-class="text-emerald-600 dark:text-emerald-400"
          clickable
          @select="openOnlineDrawer"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z" /></svg>
          </template>
        </MetricMiniCard>

        <MetricMiniCard
          label="异常定位"
          icon-color="#059669"
          :value="totalFailuresCount.toLocaleString()"
          unit="起"
          :value-class="totalFailuresCount > 0 ? 'text-amber-700 dark:text-amber-300' : 'text-emerald-700 dark:text-emerald-300'"
          :foot="`接口 ${apiFailed} · 工具 ${toolFailedCount}`"
          :sub-foot="`均耗 ${Math.round(avgToolLatencyMs).toLocaleString()}ms`"
          clickable
          @select="openFailureSummaryDrawer"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
          </template>
        </MetricMiniCard>
      </div>

      <DashboardAlertStrip
        v-if="apiFailed > 0 || toolFailedCount > 0"
        :api-count="apiFailed"
        :api-subjects="apiFailureSubjects"
        :tool-count="toolFailedCount"
        :tool-subjects="toolFailureSubjects"
        :scope="rangeScope"
        :period-label="rangeName"
        show-inspect-action
        @inspect="openFailureSummaryDrawer"
      />

      <!-- 第 2 层：实时态势趋势（请求 + 耗时 + 双轴合一） + 工具调用分布与最近失败 -->
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-[1.42fr_1fr]">
        <RealtimeTrendCard
          :trends="trends24h"
          :latency-points="latencyPoints"
          :threshold="LATENCY_THRESHOLD"
        />

        <div class="ov-card">
          <div class="ov-card-head">
            <div class="flex min-w-0 items-center gap-2">
              <h3 class="ov-card-title">工具调用分布</h3>
              <span class="ov-scope-badge">{{ rangeName }}</span>
            </div>
            <span class="shrink-0 whitespace-nowrap text-xs text-gray-400 tabular-nums dark:text-slate-400">{{ rangeName }} · 共 {{ toolCallsTotal }} 次</span>
          </div>
          <div class="ov-card-body">
            <ToolUsageRanking :items="toolRankingItems" :total="toolCallsTotal">
              <template #footer>
                <div v-if="recentErrors.length" class="mt-4 border-t border-dashed border-gray-200 pt-3.5 dark:border-slate-700">
                  <div class="mb-2 flex items-center justify-between">
                    <span class="text-[11.5px] font-semibold text-gray-400 dark:text-slate-400">区间内最近失败</span>
                    <button type="button" class="text-[11px] font-semibold text-primary hover:underline dark:text-primary-bright" @click="openFailureSummaryDrawer">全部</button>
                  </div>
                  <div class="flex flex-col gap-1">
                    <button
                      v-for="(err, index) in recentErrors"
                      :key="`${err.trace_id}-${index}`"
                      type="button"
                      class="flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[11.5px] transition-colors hover:bg-slate-50 hover:text-primary dark:hover:bg-slate-800/60"
                      @click="openTraceDrawer(err)"
                    >
                      <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-red-500"></span>
                      <span class="max-w-[128px] shrink-0 truncate font-mono font-medium text-gray-700 dark:text-slate-200">{{ err.tool || '未知工具' }}</span>
                      <span class="min-w-0 flex-1 truncate text-gray-400 dark:text-slate-400">{{ err.message || '执行失败' }}</span>
                      <span class="shrink-0 whitespace-nowrap text-gray-400 dark:text-slate-400" :title="formatClock(err.time)">{{ formatRelativeTime(err.time, nowTick) }}</span>
                    </button>
                  </div>
                </div>
              </template>
            </ToolUsageRanking>
          </div>
        </div>
      </div>

      <!-- 第 3 层：智能体效能与 Token 合并宽表 -->
      <div class="ov-card">
        <div class="ov-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h3 class="ov-card-title">智能体效能与 Token 总览</h3>
            <span class="ov-scope-badge">{{ rangeName }} · 性能与消耗合一</span>
          </div>
          <span class="shrink-0 whitespace-nowrap text-xs text-gray-400 tabular-nums dark:text-slate-400">
            合计 Token <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ formatTokenCompact(totalTokens) }}</strong>
          </span>
        </div>
        <div class="ov-card-body pt-3">
          <AgentPerformanceTable :rows="unifiedAgentRows" @select="openAgentDrawer" />
        </div>
      </div>

      <!-- 对话反馈：覆盖率与归因分布（P0 的度量入口） -->
      <div class="ov-card">
        <div class="ov-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h3 class="ov-card-title">对话反馈</h3>
            <span class="ov-scope-badge">{{ rangeName }} · 覆盖率与归因</span>
          </div>
          <span class="shrink-0 whitespace-nowrap text-xs text-gray-400 tabular-nums dark:text-slate-400">
            覆盖
            <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ feedbackCoveragePercent }}%</strong>
          </span>
        </div>
        <div class="ov-card-body pt-3">
          <div v-if="!feedbackStats" class="text-xs text-gray-400 dark:text-slate-500">
            暂无数据
          </div>
          <template v-else>
            <div class="grid grid-cols-3 gap-3 text-center">
              <div>
                <div class="text-lg font-semibold tabular-nums text-gray-900 dark:text-slate-100">
                  {{ feedbackStats.feedback_turns }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">
                  有反馈轮次 / 共 {{ feedbackStats.total_turns }}
                </div>
              </div>
              <div>
                <div class="text-lg font-semibold tabular-nums text-emerald-600">
                  {{ feedbackStats.up }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">赞</div>
              </div>
              <div>
                <div class="text-lg font-semibold tabular-nums text-rose-500">
                  {{ feedbackStats.down }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">踩</div>
              </div>
            </div>

            <div class="mt-4 space-y-2">
              <div
                v-for="row in feedbackStats.reason_breakdown"
                :key="row.code"
                class="flex items-center gap-2"
              >
                <span class="w-20 shrink-0 truncate text-xs text-gray-600 dark:text-slate-300">
                  {{ row.label }}
                </span>
                <div class="h-1.5 flex-1 overflow-hidden rounded-full bg-gray-100 dark:bg-slate-800">
                  <div
                    class="h-full rounded-full bg-primary/70"
                    :style="{ width: `${Math.round((row.count / feedbackReasonPeak) * 100)}%` }"
                  />
                </div>
                <span class="w-8 shrink-0 text-right text-xs tabular-nums text-gray-500 dark:text-slate-400">
                  {{ row.count }}
                </span>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- 经验效果（P4-T1）：注入是否真的让回答变好，靠对照组对比回答 -->
      <div class="ov-card">
        <div class="ov-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h3 class="ov-card-title">经验效果</h3>
            <span class="ov-scope-badge">{{ rangeName }} · 自学习闭环</span>
          </div>
          <span :class="['shrink-0 whitespace-nowrap text-xs font-semibold', expVerdict.cls]">
            {{ expVerdict.text }}
          </span>
        </div>
        <div class="ov-card-body pt-3">
          <div v-if="!expMetrics" class="text-xs text-gray-400 dark:text-slate-500">
            暂无数据
          </div>
          <template v-else>
            <div class="grid grid-cols-3 gap-3 text-center">
              <div>
                <div class="text-lg font-semibold tabular-nums text-gray-900 dark:text-slate-100">
                  {{ pct(expMetrics.injection.injection_rate) }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">
                  注入率 / 共 {{ expMetrics.injection.total_turns }} 轮
                </div>
              </div>
              <div>
                <div class="text-lg font-semibold tabular-nums text-emerald-600">
                  {{ pct(expMetrics.effect.treatment_up_rate) }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">
                  注入组好评率
                </div>
              </div>
              <div>
                <div class="text-lg font-semibold tabular-nums text-gray-600 dark:text-slate-300">
                  {{ pct(expMetrics.effect.control_up_rate) }}
                </div>
                <div class="mt-0.5 text-[11px] text-gray-500 dark:text-slate-400">
                  对照组好评率（{{ Math.round(expMetrics.effect.control_ratio * 100) }}% 分流）
                </div>
              </div>
            </div>

            <div class="mt-4 grid grid-cols-4 gap-3 text-center text-xs">
              <div>
                <div class="font-semibold tabular-nums text-gray-800 dark:text-slate-200">
                  {{ expMetrics.health.draft }}
                </div>
                <div class="text-[11px] text-gray-500 dark:text-slate-400">待审</div>
              </div>
              <div>
                <div class="font-semibold tabular-nums text-gray-800 dark:text-slate-200">
                  {{ expMetrics.health.approved }}
                </div>
                <div class="text-[11px] text-gray-500 dark:text-slate-400">生效中</div>
              </div>
              <div>
                <div class="font-semibold tabular-nums text-gray-800 dark:text-slate-200">
                  {{ expMetrics.health.stale }}
                </div>
                <div class="text-[11px] text-gray-500 dark:text-slate-400">已过期</div>
              </div>
              <div>
                <div class="font-semibold tabular-nums text-gray-800 dark:text-slate-200">
                  {{ pct(expMetrics.reflection_quality.reject_rate) }}
                </div>
                <div class="text-[11px] text-gray-500 dark:text-slate-400">
                  反思驳回率（{{ expMetrics.reflection_quality.auto_reviewed }} 抽检）
                </div>
              </div>
            </div>

            <!-- 信号构成（A4 方案 A）：三档比例条 + 覆盖率/系统信号明细 -->
            <div v-if="expSignals && expSignals.total > 0" class="mt-4">
              <div class="flex h-3 overflow-hidden rounded-md bg-gray-100 dark:bg-slate-700">
                <span
                  class="bg-emerald-600"
                  :style="{ width: pct(expSignals.explicit_count / expSignals.total) }"
                ></span>
                <span
                  class="bg-amber-600"
                  :style="{ width: pct(expSignals.implicit_count / expSignals.total) }"
                ></span>
                <span
                  class="bg-indigo-500"
                  :style="{ width: pct(expSignals.system_count / expSignals.total) }"
                ></span>
              </div>
              <div class="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-gray-500 dark:text-slate-400">
                <span><span class="mr-1 inline-block h-2 w-2 rounded-full bg-emerald-600"></span>显式 {{ pct(expSignals.explicit_count / expSignals.total) }}</span>
                <span><span class="mr-1 inline-block h-2 w-2 rounded-full bg-amber-600"></span>隐式推断 {{ pct(expSignals.implicit_count / expSignals.total) }}</span>
                <span><span class="mr-1 inline-block h-2 w-2 rounded-full bg-indigo-500"></span>系统信号 {{ pct(expSignals.system_count / expSignals.total) }}</span>
              </div>
              <div class="mt-2 border-t border-dashed border-gray-200 pt-2 text-xs dark:border-slate-600">
                <div class="flex justify-between py-0.5 text-gray-600 dark:text-slate-300">
                  <span>反馈覆盖率</span>
                  <span class="font-semibold tabular-nums">{{ pct(expSignals.coverage) }}</span>
                </div>
                <div class="flex justify-between py-0.5 text-gray-600 dark:text-slate-300">
                  <span>换了问法重问</span>
                  <span class="font-semibold tabular-nums">{{ expSignals.system_by_code["rephrased_query"] ?? 0 }}</span>
                </div>
                <div class="flex justify-between py-0.5 text-gray-600 dark:text-slate-300">
                  <span>工具失败后放弃</span>
                  <span class="font-semibold tabular-nums">{{ expSignals.system_by_code["tool_failed"] ?? 0 }}</span>
                </div>
              </div>
            </div>

            <!-- 心跳复盘（P3-T2）：周度聚合报告，无报告时不渲染 -->
            <div v-if="heartbeatReport" class="mt-4 border-t border-gray-100 pt-3 dark:border-slate-700">
              <div class="flex items-center justify-between">
                <h4 class="text-xs font-bold uppercase tracking-wider text-gray-400 dark:text-slate-500">心跳复盘（近 7 天）</h4>
                <span class="text-[10px] text-gray-400 dark:text-slate-500">{{ heartbeatReport.window.start.slice(0, 10) }} ~ {{ heartbeatReport.window.end.slice(0, 10) }}</span>
              </div>
              <pre class="mt-2 whitespace-pre-wrap font-sans text-xs leading-relaxed text-gray-600 dark:text-slate-300">{{ heartbeatReport.summary }}</pre>
              <div v-if="heartbeatReport.drift_alerts?.length" class="mt-1 space-y-0.5">
                <p
                  v-for="alert in heartbeatReport.drift_alerts"
                  :key="alert.code + (alert.tool || '')"
                  class="text-xs leading-relaxed"
                  :class="alert.level === 'warn' ? 'text-amber-600 dark:text-amber-400' : 'text-gray-500 dark:text-slate-400'"
                >
                  <span class="mr-1">⚠</span>{{ alert.message }}
                </p>
              </div>
              <div class="mt-2 grid grid-cols-3 gap-2">
                <div class="rounded-lg bg-gray-50 p-2 dark:bg-slate-800/60">
                  <div class="text-sm font-semibold tabular-nums text-gray-800 dark:text-slate-100">{{ heartbeatReport.current.up_rate === null ? "—" : pct(heartbeatReport.current.up_rate) }}</div>
                  <div class="text-[10px] text-gray-400 dark:text-slate-500">带反馈轮次正反馈率</div>
                </div>
                <div class="rounded-lg bg-gray-50 p-2 dark:bg-slate-800/60">
                  <div class="text-sm font-semibold tabular-nums text-gray-800 dark:text-slate-100">{{ heartbeatReport.current.feedback_total }}</div>
                  <div class="text-[10px] text-gray-400 dark:text-slate-500">带反馈轮次</div>
                </div>
                <div class="rounded-lg bg-gray-50 p-2 dark:bg-slate-800/60">
                  <div class="text-sm font-semibold tabular-nums text-gray-800 dark:text-slate-100">{{ heartbeatReport.delta.up_rate_delta === null ? "—" : (heartbeatReport.delta.up_rate_delta >= 0 ? "+" : "") + (Math.round(Math.abs(heartbeatReport.delta.up_rate_delta) * 1000) / 10) + "pp" }}</div>
                  <div class="text-[10px] text-gray-400 dark:text-slate-500">正反馈率环比</div>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- 第 4 层：近期动态（活跃用户 + 最近调用） -->
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <RecentUsersCard
          :users="activities?.recent_users"
          :online-user-names="onlineUserNameSet"
          :online-count="onlineUserCount"
          @open-online="openOnlineDrawer"
        />
        <RecentCallsCard :calls="activities?.recent_calls" mode="compact" />
      </div>
    </template>

    <!-- User View -->
    <template v-else-if="userInfo">
      <div class="grid grid-cols-2 gap-3 xl:grid-cols-[minmax(290px,1.85fr)_repeat(4,minmax(0,1fr))]">
        <MetricHeroCard
          class="col-span-2 xl:col-span-1"
          label="我的成功率"
          :value="successPercent.toFixed(2)"
          unit="%"
          :percent="successPercent"
          :total="apiTotal"
          :success="apiSuccess"
          :failed="apiFailed"
          :avg-latency-ms="avgApiLatencyMs"
          :secondary-percent="toolSuccessRate"
          :secondary-title="`工具调用 ${toolCallsTotal.toLocaleString()} 次`"
        />

        <MetricMiniCard
          label="我的调用"
          icon-color="#7c3aed"
          :value="apiTotal.toLocaleString()"
          :foot="rangeFoot"
          :sub-foot="`工具 ${toolCallsTotal.toLocaleString()} 次`"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
          </template>
        </MetricMiniCard>

        <MetricMiniCard
          label="我的 Token"
          icon-color="#ea580c"
          :value="formatTokenCompact(totalTokens)"
          :foot="tokenRatioFoot"
          :sub-foot="totalTokens > 0 ? `${formatTokenCompact(completionTokens)} 出` : ''"
          clickable
          @select="router.push({ path: '/dashboard/personal', query: { tab: 'tokens' } })"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M9 7h6m0 10v-3m-3 3h.01M9 17h.01M9 14h.01M12 14h.01M15 11h.01M12 11h.01M9 11h.01M7 21h10a2 2 0 002-2V5a2 2 0 00-2-2H7a2 2 0 00-2 2v14a2 2 0 002 2z" /></svg>
          </template>
          <template #extra>
            <div v-if="totalTokens > 0" class="mt-0.5 flex h-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <span class="h-full bg-primary" :style="{ width: `${promptTokenPercent}%` }"></span>
              <span class="h-full bg-orange-500" :style="{ width: `${completionTokenPercent}%` }"></span>
            </div>
          </template>
        </MetricMiniCard>

        <MetricMiniCard
          label="平均响应"
          icon-color="#059669"
          :value="Math.round(avgApiLatencyMs).toLocaleString()"
          unit="ms"
          foot="接口平均耗时"
          :sub-foot="`工具 ${Math.round(avgToolLatencyMs).toLocaleString()}ms`"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
          </template>
        </MetricMiniCard>

        <!-- API Key 状态是配置项而非数量，用文字与颜色表达，不做成数字 -->
        <MetricMiniCard
          label="API Key"
          icon-color="#2563eb"
          :value="apiKeyLabel"
          :value-class="apiKeyActive ? 'text-[19px] text-emerald-700 dark:text-emerald-300' : 'text-[19px] text-red-600 dark:text-red-400'"
          :foot="apiKeyActive ? '可正常调用接口' : '已被禁用，请联系管理员'"
          clickable
          @select="router.push('/dashboard/personal')"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="h-full w-full"><path d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z" /></svg>
          </template>
        </MetricMiniCard>
      </div>

      <DashboardAlertStrip
        v-if="apiFailed > 0 || toolFailedCount > 0"
        :api-count="apiFailed"
        :api-subjects="apiFailureSubjects"
        :tool-count="toolFailedCount"
        :tool-subjects="toolFailureSubjects"
        :scope="rangeScope"
        :period-label="rangeName"
        show-inspect-action
        @inspect="openFailureSummaryDrawer"
      />

      <!-- 第 2 层：我的实时态势 + 我的工具使用 -->
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-[1.42fr_1fr]">
        <RealtimeTrendCard
          :trends="trends24h"
          :latency-points="latencyPoints"
          :threshold="LATENCY_THRESHOLD"
          latency-line-color="#3b82f6"
        />

        <div class="ov-card">
          <div class="ov-card-head">
            <div class="flex min-w-0 items-center gap-2">
              <h3 class="ov-card-title">我的工具使用</h3>
              <span class="ov-scope-badge">{{ rangeName }}</span>
            </div>
            <span class="shrink-0 whitespace-nowrap text-xs text-gray-400 tabular-nums dark:text-slate-400">{{ rangeName }} · 共 {{ toolCallsTotal }} 次</span>
          </div>
          <div class="ov-card-body">
            <ToolUsageRanking :items="toolRankingItems" :total="toolCallsTotal">
              <template #footer>
                <div v-if="recentErrors.length" class="mt-4 border-t border-dashed border-gray-200 pt-3.5 dark:border-slate-700">
                  <div class="mb-2 flex items-center justify-between">
                    <span class="text-[11.5px] font-semibold text-gray-400 dark:text-slate-400">我的最近失败</span>
                    <button type="button" class="text-[11px] font-semibold text-primary hover:underline dark:text-primary-bright" @click="openFailureSummaryDrawer">全部</button>
                  </div>
                  <div class="flex flex-col gap-1">
                    <button
                      v-for="(err, index) in recentErrors"
                      :key="`${err.trace_id}-${index}`"
                      type="button"
                      class="flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[11.5px] transition-colors hover:bg-slate-50 hover:text-primary dark:hover:bg-slate-800/60"
                      @click="openTraceDrawer(err)"
                    >
                      <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-red-500"></span>
                      <span class="max-w-[128px] shrink-0 truncate font-mono font-medium text-gray-700 dark:text-slate-200">{{ err.tool || '未知工具' }}</span>
                      <span class="min-w-0 flex-1 truncate text-gray-400 dark:text-slate-400">{{ err.message || '执行失败' }}</span>
                      <span class="shrink-0 whitespace-nowrap text-gray-400 dark:text-slate-400" :title="formatClock(err.time)">{{ formatRelativeTime(err.time, nowTick) }}</span>
                    </button>
                  </div>
                </div>
              </template>
            </ToolUsageRanking>
          </div>
        </div>
      </div>

      <!-- 第 3 层：我常用的智能体（效能与 Token 合一） -->
      <div class="ov-card">
        <div class="ov-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h3 class="ov-card-title">我常用的智能体</h3>
            <span class="ov-scope-badge">{{ rangeName }} · 性能与消耗合一</span>
          </div>
          <span class="shrink-0 whitespace-nowrap text-xs text-gray-400 tabular-nums dark:text-slate-400">
            合计 Token <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ formatTokenCompact(totalTokens) }}</strong>
          </span>
        </div>
        <div class="ov-card-body pt-3">
          <AgentPerformanceTable :rows="unifiedAgentRows" @select="openAgentDrawer" />
        </div>
      </div>

      <!-- Quick Start -->
      <div class="ov-card">
        <div class="ov-card-head">
          <h2 class="ov-card-title">快速开始</h2>
          <span class="text-xs text-gray-400 dark:text-slate-400">常用入口</span>
        </div>
        <div class="ov-card-body">
          <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
            <router-link
              to="/dashboard/chat"
              class="flex items-start gap-3 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 transition-colors hover:border-primary/40 hover:bg-white dark:border-slate-800 dark:bg-slate-800/40 dark:hover:border-primary/40 dark:hover:bg-slate-800"
            >
              <div class="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary dark:bg-primary/20 dark:text-primary-bright">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-5 5v-5z" />
                </svg>
              </div>
              <div class="min-w-0">
                <h3 class="text-[13px] font-bold text-gray-900 dark:text-slate-100">发起新对话</h3>
                <p class="mt-0.5 text-xs text-gray-500 dark:text-slate-400">直接调用已授权的智能体与知识库</p>
              </div>
            </router-link>

            <router-link
              to="/dashboard/playground"
              class="flex items-start gap-3 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 transition-colors hover:border-primary/40 hover:bg-white dark:border-slate-800 dark:bg-slate-800/40 dark:hover:border-primary/40 dark:hover:bg-slate-800"
            >
              <div class="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary dark:bg-primary/20 dark:text-primary-bright">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 9l3 3-3 3m5 0h3M5 20h14a2 2 0 002-2V6a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z" />
                </svg>
              </div>
              <div class="min-w-0">
                <h3 class="text-[13px] font-bold text-gray-900 dark:text-slate-100">接口调试台</h3>
                <p class="mt-0.5 text-xs text-gray-500 dark:text-slate-400">在线测试 API 接口，快速验证功能</p>
              </div>
            </router-link>

            <a
              :href="`${API_BASE}/docs`"
              target="_blank"
              rel="noopener noreferrer"
              class="flex items-start gap-3 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 transition-colors hover:border-primary/40 hover:bg-white dark:border-slate-800 dark:bg-slate-800/40 dark:hover:border-primary/40 dark:hover:bg-slate-800"
            >
              <div class="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary dark:bg-primary/20 dark:text-primary-bright">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253" />
                </svg>
              </div>
              <div class="min-w-0">
                <h3 class="text-[13px] font-bold text-gray-900 dark:text-slate-100">API 文档</h3>
                <p class="mt-0.5 text-xs text-gray-500 dark:text-slate-400">查看完整的接口文档与调用示例</p>
              </div>
            </a>
          </div>
        </div>
      </div>

      <RecentCallsCard
        title="我的最近调用"
        :calls="activities?.recent_calls"
        mode="detailed"
      />
    </template>

    <!-- 身份未知（例如本地缓存缺失）：不降级渲染成普通用户视图，否则管理员会看到错误界面 -->
    <div v-else class="rounded-2xl border border-amber-100 bg-amber-50/60 p-6 text-center dark:border-amber-500/30 dark:bg-amber-500/10">
      <p class="text-sm font-semibold text-amber-800 dark:text-amber-200">未能识别当前用户身份</p>
      <p class="mt-1 text-xs text-amber-700 dark:text-amber-300">请刷新页面重试；若仍然如此，请重新登录。</p>
    </div>

    <!-- 右侧轻量详情抽屉：在线用户 / 异常定位汇总 / 失败轨迹快览 / 智能体快照 -->
    <OverviewDetailDrawer
      :open="drawerMode !== null"
      :title="drawerTitle"
      @close="closeDrawer"
    >
      <!-- 1. 当前在线用户 -->
      <template v-if="drawerMode === 'online'">
        <div v-if="onlineUsers.length" class="space-y-2.5">
          <div
            v-for="u in onlineUsers"
            :key="u.user_id || u.user_name"
            class="flex items-center gap-3 rounded-xl border border-gray-100 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-800/40"
          >
            <div class="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-xs font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
              {{ userInitialOf(u.real_name || u.user_name, 'U') }}
              <span class="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-500 dark:border-slate-900"></span>
            </div>
            <div class="min-w-0 flex-1">
              <div class="truncate text-sm font-semibold text-gray-900 dark:text-slate-100">
                {{ u.real_name || u.user_name }}
              </div>
              <div class="truncate text-xs text-gray-400 dark:text-slate-400">
                {{ u.role === 'admin' ? '管理员' : '普通用户' }} · {{ u.user_name }}
              </div>
            </div>
            <span class="shrink-0 whitespace-nowrap rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
              在线
            </span>
          </div>
        </div>
        <div v-else class="py-12 text-center text-xs text-gray-400 dark:text-slate-500">
          当前暂无在线用户记录
        </div>
        <button
          type="button"
          class="w-full rounded-xl bg-primary px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
          @click="closeDrawer(); router.push('/dashboard/users')"
        >
          前往用户管理 →
        </button>
      </template>

      <!-- 2. 区间异常定位汇总 -->
      <template v-else-if="drawerMode === 'failures'">
        <div class="space-y-2 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-800/40">
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">接口请求失败 (HTTP ≥ 400)</span>
            <strong class="font-bold tabular-nums" :class="apiFailed > 0 ? 'text-red-600 dark:text-red-400' : 'text-emerald-600 dark:text-emerald-400'">{{ apiFailed }} 次</strong>
          </div>
          <div v-if="apiFailureSubjects" class="flex items-start justify-between gap-3">
            <span class="shrink-0 text-gray-500 dark:text-slate-400">高频失败接口</span>
            <span class="break-all text-right font-mono text-[11.5px] font-medium text-gray-800 dark:text-slate-200">{{ apiFailureSubjects }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">工具执行失败</span>
            <strong class="font-bold tabular-nums" :class="toolFailedCount > 0 ? 'text-amber-700 dark:text-amber-300' : 'text-emerald-600 dark:text-emerald-400'">{{ toolFailedCount }} 次</strong>
          </div>
          <div v-if="toolFailureSubjects" class="flex items-start justify-between gap-3">
            <span class="shrink-0 text-gray-500 dark:text-slate-400">高频失败工具</span>
            <span class="text-right font-mono text-[11.5px] font-medium text-gray-800 dark:text-slate-200">{{ toolFailureSubjects }}</span>
          </div>
        </div>

        <div class="space-y-2">
          <div class="text-xs font-semibold text-gray-700 dark:text-slate-300">最近失败轨迹</div>
          <div v-if="allRecentErrors.length" class="space-y-2">
            <button
              v-for="(err, idx) in allRecentErrors"
              :key="`${err.trace_id}-${idx}`"
              type="button"
              class="w-full rounded-xl border border-gray-100 bg-white p-3 text-left transition-colors hover:border-primary/40 dark:border-slate-800 dark:bg-slate-800/40"
              @click="openTraceDrawer(err)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="truncate font-mono text-xs font-semibold text-gray-800 dark:text-slate-100">{{ err.tool || '未知工具' }}</span>
                <span class="shrink-0 text-[11px] text-gray-400 dark:text-slate-400" :title="formatClock(err.time)">{{ formatRelativeTime(err.time, nowTick) }}</span>
              </div>
              <p class="mt-1 line-clamp-2 text-xs text-gray-500 dark:text-slate-400">{{ err.message || '执行失败' }}</p>
            </button>
          </div>
          <div v-else class="rounded-xl border border-dashed border-gray-200 py-8 text-center text-xs text-gray-400 dark:border-slate-700 dark:text-slate-500">
            {{ rangeName }}暂无工具失败轨迹
          </div>
        </div>

        <!-- 智能体调试页挂着 menu:agent_debug，普通用户点了会被守卫静默弹回，所以不给他看这个入口 -->
        <button
          v-if="canOpenAgentDebug"
          type="button"
          class="w-full rounded-xl bg-primary px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
          @click="closeDrawer(); goToAgentDebug(allRecentErrors[0]?.trace_id)"
        >
          前往智能体调试页排查 →
        </button>
      </template>

      <!-- 3. 单条失败轨迹快览 -->
      <template v-else-if="drawerMode === 'trace' && selectedTrace">
        <div class="space-y-2.5 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-800/40">
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">Trace ID</span>
            <span class="truncate font-mono font-semibold text-gray-900 dark:text-slate-100">{{ selectedTrace.trace_id || '—' }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">失败工具</span>
            <span class="font-mono font-semibold text-gray-900 dark:text-slate-100">{{ selectedTrace.tool || '未知工具' }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">发生时间</span>
            <span class="font-medium tabular-nums text-gray-900 dark:text-slate-100">{{ formatClock(selectedTrace.time) || formatRelativeTime(selectedTrace.time, nowTick) }}</span>
          </div>
        </div>

        <div>
          <div class="mb-1.5 text-xs font-semibold text-gray-700 dark:text-slate-300">错误摘要</div>
          <pre class="overflow-x-auto whitespace-pre-wrap break-words rounded-xl bg-slate-900 p-3.5 font-mono text-[11.5px] leading-relaxed text-slate-100">{{ selectedTrace.message || '执行失败（无详细错误文本）' }}</pre>
        </div>

        <button
          v-if="selectedTrace.trace_id && canOpenAgentDebug"
          type="button"
          class="w-full rounded-xl bg-primary px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
          @click="closeDrawer(); goToAgentDebug(selectedTrace.trace_id)"
        >
          前往智能体调试页查看完整链路 →
        </button>
      </template>

      <!-- 4. 智能体快照 -->
      <template v-else-if="drawerMode === 'agent' && selectedAgent">
        <div class="space-y-2.5 rounded-xl border border-gray-100 bg-slate-50/70 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-800/40">
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">统计区间</span>
            <span class="font-semibold text-gray-900 dark:text-slate-100">{{ rangeName }}</span>
          </div>
          <div v-if="selectedAgent.version" class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">版本</span>
            <span class="font-mono font-semibold text-gray-900 dark:text-slate-100">{{ selectedAgent.version }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">调用量</span>
            <span class="font-semibold tabular-nums text-gray-900 dark:text-slate-100">{{ selectedAgent.calls.toLocaleString() }} 次</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">平均响应耗时</span>
            <span class="font-semibold tabular-nums text-gray-900 dark:text-slate-100">{{ Math.round(selectedAgent.avgLatency).toLocaleString() }} ms</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">成功率</span>
            <span class="font-semibold tabular-nums text-gray-900 dark:text-slate-100">{{ selectedAgent.calls > 0 ? `${selectedAgent.successRate.toFixed(1)}%` : '—' }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">总 Token 消耗</span>
            <span class="font-semibold tabular-nums text-gray-900 dark:text-slate-100">{{ (selectedAgent.tokens || 0).toLocaleString() }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <span class="text-gray-500 dark:text-slate-400">输入 / 输出拆解</span>
            <span class="font-semibold tabular-nums text-gray-900 dark:text-slate-100">
              {{ formatTokenCompact(selectedAgent.promptTokens || 0) }} / {{ formatTokenCompact(selectedAgent.completionTokens || 0) }}
            </span>
          </div>
        </div>

        <button
          v-if="userInfo?.role === 'admin'"
          type="button"
          class="w-full rounded-xl bg-primary px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
          @click="closeDrawer(); router.push('/dashboard/agent-management')"
        >
          前往智能体中心管理 →
        </button>
      </template>
    </OverviewDetailDrawer>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from "vue";
import { useRouter } from "vue-router";
import axios from "../utils/axios";
import Toast from "../components/Toast.vue";
import MetricHeroCard from "../components/dashboard/MetricHeroCard.vue";
import MetricMiniCard from "../components/dashboard/MetricMiniCard.vue";
import ToolUsageRanking from "../components/dashboard/ToolUsageRanking.vue";
import RealtimeTrendCard from "../components/dashboard/RealtimeTrendCard.vue";
import DashboardAlertStrip from "../components/dashboard/DashboardAlertStrip.vue";
import AgentPerformanceTable, { type AgentPerformanceRow } from "../components/dashboard/AgentPerformanceTable.vue";
import RecentUsersCard from "../components/dashboard/RecentUsersCard.vue";
import RecentCallsCard from "../components/dashboard/RecentCallsCard.vue";
import OverviewDetailDrawer from "../components/dashboard/OverviewDetailDrawer.vue";
import DeploymentChecklist from "../components/system/DeploymentChecklist.vue";
import DateRangePicker from "@/components/common/DateRangePicker.vue";
import { formatTokenCompact } from "@/utils/tokenFormat";
import { buildRangePresets, formatDayKey, startOfDay } from "@/utils/dateRange";
import { formatRelativeTime } from "@/utils/date";
import { userInitialOf } from "@/utils/userInitial";
import { useUser } from "../composables/useUser";

const router = useRouter();
const { hasPermission } = useUser();
const API_BASE = "";

const userInfo = ref<any>(null);
const loading = ref(false);

/** 统计区间：默认今天，快捷项偏自然周期 */
const dateRange = ref({ start: formatDayKey(new Date()), end: formatDayKey(new Date()) });

const OVERVIEW_PRESET_KEYS = ["today", "yesterday", "thisWeek", "lastWeek", "thisMonth", "lastMonth"];

const rangeParams = computed(() => ({
  start_date: dateRange.value.start,
  end_date: dateRange.value.end,
}));

const rangePreset = computed(
  () =>
    buildRangePresets(startOfDay(new Date())).find(
      (preset) => preset.start === dateRange.value.start && preset.end === dateRange.value.end,
    ) ?? null,
);

/** 命中快捷项就用它的名字，否则说明是手选区间 */
const rangeName = computed(() => rangePreset.value?.label ?? "自定义区间");
const rangeFoot = computed(() => (rangePreset.value ? `${rangePreset.value.label}累计` : "区间累计"));
const rangeScope = computed(() =>
  rangePreset.value ? rangePreset.value.key : `${dateRange.value.start}~${dateRange.value.end}`,
);

const stats = ref<any>(null);
const agentStats = ref<any>(null);
const activities = ref<any>(null);
const trends24h = ref<any[]>([]);
const agentTokens = ref<any[]>([]);
const onlineUsers = ref<Array<any>>([]);
const onlineUserCount = ref(0);

/** 刷新按钮右侧的下拉：目前只有「部署检查」，管理员可见 */
const refreshMenuOpen = ref(false);
const refreshMenuRef = ref<HTMLElement | null>(null);

const runDeploymentCheck = () => {
  refreshMenuOpen.value = false;
  window.dispatchEvent(new CustomEvent("deployment-checklist:open"));
};

const onDocumentClick = (event: MouseEvent) => {
  if (!refreshMenuOpen.value) return;
  const target = event.target as Node;
  if (refreshMenuRef.value && refreshMenuRef.value.contains(target)) return;
  refreshMenuOpen.value = false;
};

onMounted(() => document.addEventListener("click", onDocumentClick));
onUnmounted(() => document.removeEventListener("click", onDocumentClick));

/** 请求序号：周期切换或并发刷新时丢弃过期响应，避免数据与所选周期不一致 */
let dataSeq = 0;

const sectionErrors = ref<string[]>([]);
const reportSectionError = (section: string) => {
  if (!sectionErrors.value.includes(section)) sectionErrors.value.push(section);
};

let toastSeq = 0;

const toasts = ref<
  Array<{
    id: number;
    message: string;
    type: "success" | "error" | "warning" | "info";
    duration?: number;
  }>
>([]);

const addToast = (
  message: string,
  type: "success" | "error" | "warning" | "info" = "info",
  duration = 3000
) => {
  toasts.value.push({ id: ++toastSeq, message, type, duration });
};

const removeToast = (id: number) => {
  const index = toasts.value.findIndex((toast) => toast.id === id);
  if (index !== -1) toasts.value.splice(index, 1);
};

const flushSectionErrors = () => {
  if (sectionErrors.value.length === 0) return;
  addToast(
    `以下数据加载失败：${sectionErrors.value.join("、")}，可点击刷新重试`,
    "error"
  );
  sectionErrors.value = [];
};

type ChatFeedbackReasonRow = { code: string; label: string; count: number };

const feedbackStats = ref<{
  total_turns: number;
  feedback_turns: number;
  coverage_rate: number;
  up: number;
  down: number;
  source_breakdown: Record<string, number>;
  reason_breakdown: ChatFeedbackReasonRow[];
} | null>(null);

const feedbackCoveragePercent = computed(
  () => Math.round((feedbackStats.value?.coverage_rate ?? 0) * 1000) / 10
);

/** 条形宽度按出现最多的原因归一；全为 0 时用 1 兜底，避免除零。 */
const feedbackReasonPeak = computed(() =>
  Math.max(1, ...(feedbackStats.value?.reason_breakdown ?? []).map((row) => row.count))
);

const fetchChatFeedbackStats = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/chat-feedback-stats`,
      {
        params: rangeParams.value,
      }
    );
    if (seq !== dataSeq) return;
    feedbackStats.value = response.data?.data ?? null;
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch chat feedback stats:", error);
    reportSectionError("对话反馈");
  }
};

/** 经验效果看板（P4-T1）：注入率、两组正反馈率对比、健康度、反思抽检不合格率。 */
interface ExperienceMetrics {
  injection: { injection_rate: number; injected_turns: number; total_turns: number };
  effect: {
    treatment_up_rate: number | null;
    control_up_rate: number | null;
    uplift: number | null;
    verdict: string;
    control_ratio: number;
    // P3-T3 判定自动化：老后端无此段，可选——缺失时退回旧 verdict 文案。
    judgment?: {
      verdict: string;
      verdict_label: string;
      recommendation: string;
      needed_per_arm: number;
      uplift: number | null;
      ci_lower: number | null;
      ci_upper: number | null;
      min_sample: number;
    };
  };
  health: { draft: number; approved: number; rejected: number; archived: number; stale: number };
  reflection_quality: {
    auto_total: number;
    auto_reviewed: number;
    auto_rejected: number;
    reject_rate: number | null;
  };
  // 信号构成（A4）：老后端无此段，可选——缺失时整段不渲染，向后兼容。
  signals?: {
    coverage: number;
    explicit_count: number;
    implicit_count: number;
    system_count: number;
    system_by_code: Record<string, number>;
  };
}

const expMetrics = ref<ExperienceMetrics | null>(null);

/** 结论的中文文案与配色：优先用 P3-T3 统计判定（带样本量口径），老后端退回旧文案。 */
const expVerdict = computed(() => {
  const j = expMetrics.value?.effect.judgment;
  if (j) {
    const cls =
      j.verdict === "effective"
        ? "text-emerald-600"
        : j.verdict === "worse"
          ? "text-rose-500"
          : j.verdict === "insufficient_data"
            ? "text-gray-400 dark:text-slate-500"
            : "text-amber-600";
    const tail =
      j.verdict === "insufficient_data" && j.needed_per_arm > 0
        ? `（每组还差 ${j.needed_per_arm} 条反馈）`
        : "";
    return { text: j.verdict_label + tail, cls };
  }
  const v = expMetrics.value?.effect.verdict;
  if (v === "effective")
    return { text: "注入有效（≥5pp）", cls: "text-emerald-600" };
  if (v === "worse") return { text: "低于对照组，需排查", cls: "text-rose-500" };
  if (v === "no_effect_yet") return { text: "暂无效果，先看提炼质量", cls: "text-amber-600" };
  return { text: "样本不足 / 未开启对照", cls: "text-gray-400 dark:text-slate-500" };
});

const pct = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : `${Math.round(v * 1000) / 10}%`;

/** 信号构成（A4 方案 A）：三档合计与占比，老后端无 signals 段时返回 null。 */
const expSignals = computed(() => {
  const s = expMetrics.value?.signals;
  if (!s) return null;
  const total = s.explicit_count + s.implicit_count + s.system_count;
  return { ...s, total };
});

const fetchExperienceMetrics = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/experience-metrics`,
      { params: rangeParams.value }
    );
    if (seq !== dataSeq) return;
    expMetrics.value = response.data?.data ?? null;
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch experience metrics:", error);
    reportSectionError("经验效果");
  }
};

/** 心跳复盘（P3-T2）：最新周度报告；无报告时整段不渲染。失败只打日志
 * （可选装饰段，不该把看板标红）。 */
interface HeartbeatReport {
  generated_at: string;
  interval_days: number;
  window: { start: string; end: string };
  current: { feedback_total: number; up_rate: number | null };
  delta: { up_rate_delta: number | null; feedback_total_delta: number };
  failure_codes: Array<{ code: string; label: string; count: number }>;
  stale_experiences?: number;
  drift_alerts?: Array<{ code: string; level: string; message: string; tool?: string }>;
  summary: string;
}
const heartbeatReport = ref<HeartbeatReport | null>(null);

const fetchHeartbeatReport = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/heartbeat-report`
    );
    if (seq !== dataSeq) return;
    heartbeatReport.value = response.data?.data ?? null;
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch heartbeat report:", error);
  }
};

const fetchAgentStats = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/agent-stats`,
      {
        params: rangeParams.value,
      }
    );
    if (seq !== dataSeq) return;
    agentStats.value = response.data;
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch agent stats:", error);
    reportSectionError("智能体统计");
  }
};

const fetchTrends24h = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/api-trends-24h`
    );
    if (seq !== dataSeq) return;
    trends24h.value = response.data;
  } catch (error: any) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch 24h trends:", error);
    reportSectionError("请求趋势");
  }
};

const fetchAdminStats = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/admin-stats`,
      {
        params: rangeParams.value,
      }
    );
    if (seq !== dataSeq) return;
    stats.value = response.data;
  } catch (error: any) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch admin stats:", error);
    addToast(error.response?.data?.detail || "加载统计数据失败", "error");
  }
};

const fetchUserStats = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/user-stats`,
      {
        params: rangeParams.value,
      }
    );
    if (seq !== dataSeq) return;
    stats.value = response.data;
  } catch (error: any) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch user stats:", error);
    addToast(error.response?.data?.detail || "加载统计数据失败", "error");
  }
};

const fetchRecentActivities = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/recent-activities`,
      {
        params: { limit: 10 },
      }
    );
    if (seq !== dataSeq) return;
    activities.value = response.data;
  } catch (error: any) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch recent activities:", error);
    reportSectionError("最近活动");
  }
};

const fetchAgentTokens = async () => {
  const seq = dataSeq;
  try {
    const response = await axios.get(
      `${API_BASE}/api/portal/dashboard/token-stats/agents`,
      {
        params: rangeParams.value,
      }
    );
    if (seq !== dataSeq) return;
    agentTokens.value = response.data;
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch agent token distribution:", error);
    reportSectionError("Token 分布");
  }
};

const fetchOnlineUsers = async () => {
  if (userInfo.value?.role !== "admin") return;
  const seq = dataSeq;
  try {
    const response = await axios.get(`${API_BASE}/api/portal/dashboard/online-users`);
    if (seq !== dataSeq) return;
    onlineUserCount.value = Number(response.data?.count || 0);
    onlineUsers.value = Array.isArray(response.data?.users) ? response.data.users : [];
  } catch (error) {
    if (seq !== dataSeq) return;
    console.error("Failed to fetch online users:", error);
  }
};

/** 周期相关数据：周期切换与整体刷新共用 */
const refreshPeriodBoundData = async () => {
  dataSeq += 1;
  if (userInfo.value?.role === "admin") {
    await fetchAdminStats();
  } else {
    await fetchUserStats();
  }
  await Promise.all([fetchAgentStats(), fetchAgentTokens()]);
};

const onRangeChange = async () => {
  sectionErrors.value = [];
  loading.value = true;
  try {
    await refreshPeriodBoundData();
  } finally {
    loading.value = false;
  }
  flushSectionErrors();
};

const refreshData = async () => {
  sectionErrors.value = [];
  loading.value = true;
  try {
    await refreshPeriodBoundData();
    await Promise.all([
      fetchRecentActivities(),
      fetchTrends24h(),
      fetchOnlineUsers(),
      fetchChatFeedbackStats(),
      fetchExperienceMetrics(),
      fetchHeartbeatReport(),
    ]);
  } finally {
    loading.value = false;
  }
  flushSectionErrors();
};

/**
 * 智能体调试页是 `menu:agent_debug` 菜单页：普通用户没有这个权限，
 * 路由守卫会把他静默弹到别的页面，所以入口必须按权限出现。
 */
const canOpenAgentDebug = computed(() => hasPermission("menu:agent_debug"));

const goToAgentDebug = (traceId?: string | null) => {
  router.push({
    path: "/dashboard/agent-debug",
    query: traceId ? { traceId } : {},
  });
};

/** 耗时阈值：超过即判定「偏高」，与趋势图的阈值线共用同一个数 */
const LATENCY_THRESHOLD = 5000;

const apiTotal = computed(() => Number(stats.value?.api_calls?.total || 0));
const apiSuccess = computed(() => Number(stats.value?.api_calls?.success || 0));

const apiFailed = computed(() => {
  const reported = stats.value?.api_calls?.errors;
  if (reported !== undefined && reported !== null) return Number(reported);
  return Math.max(apiTotal.value - apiSuccess.value, 0);
});
const successPercent = computed(() => Number(stats.value?.success_rate || 0));
const avgApiLatencyMs = computed(() => Number(stats.value?.avg_response_time || 0));

const totalTokens = computed(() => Number(stats.value?.total_tokens || 0));
const promptTokens = computed(() => Number(stats.value?.prompt_tokens || 0));
const completionTokens = computed(() => Number(stats.value?.completion_tokens || 0));
const promptTokenPercent = computed(() => {
  const sum = promptTokens.value + completionTokens.value;
  if (sum <= 0) return 0;
  return Math.round((promptTokens.value / sum) * 100);
});
const completionTokenPercent = computed(() =>
  promptTokens.value + completionTokens.value > 0 ? 100 - promptTokenPercent.value : 0,
);
const tokenRatioFoot = computed(() => {
  if (promptTokens.value + completionTokens.value <= 0) return "含输入与输出";
  return `入 ${promptTokenPercent.value}% · 出 ${completionTokenPercent.value}%`;
});

const totalUsers = computed(() => Number(stats.value?.total_users || 0));
const activeUsers = computed(() => Number(stats.value?.active_users || 0));

const activeUsersFoot = computed(() => {
  if (!totalUsers.value) return "区间内无活跃";
  return `活跃 ${activeUsers.value} · 占 ${Math.round((activeUsers.value / totalUsers.value) * 100)}%`;
});

const onlineUserNameSet = computed(
  () => new Set(onlineUsers.value.map((u) => String(u?.user_name || "")).filter(Boolean)),
);

const toolSuccessRate = computed(() =>
  Number(agentStats.value?.health_stats?.success_rate || 0),
);
const toolCallsTotal = computed(() =>
  Number(agentStats.value?.health_stats?.total_tool_calls || 0),
);
const avgToolLatencyMs = computed(() =>
  Number(agentStats.value?.health_stats?.avg_latency || 0),
);

const toolRankingItems = computed(() =>
  (agentStats.value?.tool_usage || []).map((item: any) => ({
    name: String(item?.name ?? ""),
    value: Number(item?.value || 0),
  })),
);

const latencyPoints = computed(() => agentStats.value?.performance_trend || []);

const allRecentErrors = computed(() => agentStats.value?.recent_errors || []);
const recentErrors = computed(() => allRecentErrors.value.slice(0, 3));

const joinSubjects = (names: unknown[], limit = 2): string => {
  const unique = [
    ...new Set(
      names
        .map((name) => (typeof name === "string" ? name.trim() : ""))
        .filter(Boolean),
    ),
  ];
  return unique.slice(0, limit).join(" 与 ");
};

const apiFailureSubjects = computed(() =>
  joinSubjects((stats.value?.api_failures || []).map((item: any) => item?.endpoint)),
);

const toolFailedCount = computed(() =>
  Number(agentStats.value?.error_stats?.failed_calls || 0),
);
const toolFailureSubjects = computed(() =>
  joinSubjects((agentStats.value?.error_stats?.tools || []).map((item: any) => item?.name)),
);
const totalFailuresCount = computed(() => apiFailed.value + toolFailedCount.value);

/**
 * 智能体效能与 Token 合并行：
 * 1. 先把同 agent_id 多版本性能记录按调用量加权归并，避免 Token 在多版本间重复计数；
 * 2. 再按 agent_id（缺省退回 name）挂入 token-stats/agents 的输入/输出/总消耗；
 * 3. 仅有 Token 记录而无性能记录的条目也保留不丢数。
 */
const unifiedAgentRows = computed<AgentPerformanceRow[]>(() => {
  const perfMap = new Map<
    string,
    {
      agentId: string;
      name: string;
      versions: Set<string>;
      calls: number;
      latencyWeightedSum: number;
      successWeightedSum: number;
      tokens: number;
      promptTokens: number;
      completionTokens: number;
    }
  >();

  for (const agent of agentStats.value?.agent_performance || []) {
    const agentId = String(agent?.agent_id ?? "");
    const name = String(agent?.name ?? agentId ?? "未命名智能体");
    const key = agentId || name;
    const calls = Number(agent?.calls || 0);
    const avgLatency = Number(agent?.avg_latency || 0);
    const successRate = Number(agent?.success_rate || 0);
    const version = String(agent?.version || "").trim();

    const existing = perfMap.get(key);
    if (!existing) {
      perfMap.set(key, {
        agentId,
        name,
        versions: new Set(version && version !== "Unknown" ? [version] : []),
        calls,
        latencyWeightedSum: avgLatency * calls,
        successWeightedSum: successRate * calls,
        tokens: 0,
        promptTokens: 0,
        completionTokens: 0,
      });
    } else {
      if (version && version !== "Unknown") existing.versions.add(version);
      existing.calls += calls;
      existing.latencyWeightedSum += avgLatency * calls;
      existing.successWeightedSum += successRate * calls;
    }
  }

  for (const item of agentTokens.value || []) {
    const agentId = String(item?.agent_id ?? "");
    const name = String(item?.name ?? agentId ?? "未命名智能体");
    const key = agentId || name;
    const total = Number(item?.total_tokens || 0);
    const prompt = Number(item?.prompt_tokens || 0);
    const completion = Number(item?.completion_tokens || 0);

    const existing = perfMap.get(key);
    if (existing) {
      existing.tokens += total;
      existing.promptTokens += prompt;
      existing.completionTokens += completion;
    } else if (total > 0) {
      perfMap.set(key, {
        agentId,
        name,
        versions: new Set(),
        calls: Number(item?.calls || 0),
        latencyWeightedSum: 0,
        successWeightedSum: 0,
        tokens: total,
        promptTokens: prompt,
        completionTokens: completion,
      });
    }
  }

  return Array.from(perfMap.values()).map((entry) => {
    const versions = Array.from(entry.versions);
    const versionLabel =
      versions.length === 0 ? "" : versions.length === 1 ? versions[0] : `${versions[0]} 等 ${versions.length} 版本`;
    return {
      agentId: entry.agentId,
      name: entry.name,
      version: versionLabel,
      calls: entry.calls,
      avgLatency: entry.calls > 0 ? entry.latencyWeightedSum / entry.calls : 0,
      successRate: entry.calls > 0 ? entry.successWeightedSum / entry.calls : 0,
      tokens: entry.tokens,
      promptTokens: entry.promptTokens,
      completionTokens: entry.completionTokens,
    };
  });
});

const apiKeyActive = computed(() => stats.value?.api_key_status === "active");
const apiKeyLabel = computed(() => (apiKeyActive.value ? "正常" : "已禁用"));

/* ---------------- 抽屉状态 ---------------- */
type DrawerMode = "online" | "failures" | "trace" | "agent" | null;
const drawerMode = ref<DrawerMode>(null);
const selectedTrace = ref<any>(null);
const selectedAgent = ref<AgentPerformanceRow | null>(null);

const drawerTitle = computed(() => {
  if (drawerMode.value === "online") return `当前在线用户（${onlineUserCount.value} 人）`;
  if (drawerMode.value === "failures") return `${rangeName.value}异常定位汇总`;
  if (drawerMode.value === "trace") return "失败轨迹快览";
  if (drawerMode.value === "agent") return `智能体快照 · ${selectedAgent.value?.name || ""}`;
  return "";
});

const openOnlineDrawer = () => {
  drawerMode.value = "online";
  void fetchOnlineUsers();
};

const openFailureSummaryDrawer = () => {
  drawerMode.value = "failures";
};

const openTraceDrawer = (err: any) => {
  selectedTrace.value = err;
  drawerMode.value = "trace";
};

const openAgentDrawer = (row: AgentPerformanceRow) => {
  selectedAgent.value = row;
  drawerMode.value = "agent";
};

const closeDrawer = () => {
  drawerMode.value = null;
};

/** 精确时刻（YYYY-MM-DD HH:mm:ss），作悬停提示 */
const formatClock = (iso?: string | null) => {
  if (!iso) return "";
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(iso.trim())
    ? `${iso.trim()}T00:00:00`
    : (iso.includes("T") ? iso : iso.replace(" ", "T"));
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
};

const nowTick = ref(Date.now());
let relativeTimeTimer: ReturnType<typeof setInterval> | null = null;

const loadUserInfo = () => {
  const stored = localStorage.getItem("user_info");
  if (!stored) return;
  try {
    userInfo.value = JSON.parse(stored);
  } catch (error) {
    console.error("解析本地用户信息失败，已清理损坏缓存", error);
    localStorage.removeItem("user_info");
  }
};

onMounted(async () => {
  loadUserInfo();
  relativeTimeTimer = setInterval(() => {
    nowTick.value = Date.now();
  }, 30_000);
  await refreshData();
});

onUnmounted(() => {
  if (relativeTimeTimer) clearInterval(relativeTimeTimer);
  relativeTimeTimer = null;
});
</script>

<style scoped>
.ov-card {
  @apply overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900;
}
.ov-card-head {
  @apply flex flex-wrap items-center justify-between gap-2.5 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5;
}
.ov-card-title {
  @apply truncate text-sm font-bold text-gray-900 dark:text-slate-100;
}
.ov-card-body {
  @apply p-4 sm:p-5;
}
.ov-scope-badge {
  @apply inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10.5px] font-semibold text-gray-500 dark:bg-slate-800 dark:text-slate-400;
}
</style>
