<template>
  <div class="space-y-4 px-3 py-3.5 sm:px-0 sm:py-0">
    <header>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0">
          <h1 class="truncate text-xl font-bold tracking-tight text-gray-900 dark:text-slate-100 sm:text-2xl">
            经验审核
          </h1>
          <p class="mt-1 text-xs text-gray-500 dark:text-slate-400">
            自动沉淀与用户反馈产生的经验先进草稿，审核通过后才可被注入到对话提示词。
          </p>
        </div>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-3 py-1.5 text-xs text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
          :disabled="loading"
          @click="loadExperiences"
        >
          {{ loading ? "刷新中…" : "刷新" }}
        </button>
      </div>
    </header>

    <!-- 筛选 -->
    <div class="flex flex-wrap items-end gap-3 rounded-2xl border border-gray-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
      <label class="flex flex-col gap-1 text-xs text-gray-500 dark:text-slate-400">
        状态
        <select
          v-model="statusFilter"
          class="rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs text-gray-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          @change="reload"
        >
          <option value="draft">待审（draft）</option>
          <option value="approved">已通过</option>
          <option value="rejected">已驳回</option>
          <option value="archived">已归档</option>
        </select>
      </label>
      <label class="flex flex-col gap-1 text-xs text-gray-500 dark:text-slate-400">
        场景
        <select
          v-model="sceneFilter"
          class="rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs text-gray-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          @change="reload"
        >
          <option value="">全部</option>
          <option value="assistant">通用助手</option>
          <option value="knowledge">知识问答</option>
          <option value="data">数据查询</option>
        </select>
      </label>
      <span class="ml-auto text-xs text-gray-400 dark:text-slate-500">
        共 {{ total }} 条
      </span>
    </div>

    <!-- 列表 -->
    <div class="overflow-hidden rounded-2xl border border-gray-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div v-if="!loading && !items.length" class="px-4 py-10 text-center text-xs text-gray-400 dark:text-slate-500">
        当前筛选下没有经验条目
      </div>
      <table v-else class="w-full table-auto text-left text-xs">
        <thead class="border-b border-gray-100 bg-gray-50 text-gray-500 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-400">
          <tr>
            <th class="px-3 py-2 font-medium">问题模式</th>
            <th class="px-3 py-2 font-medium">场景</th>
            <th class="px-3 py-2 font-medium">置信度</th>
            <th class="px-3 py-2 font-medium">做法</th>
            <th class="px-3 py-2 font-medium">创建时间</th>
            <th class="px-3 py-2 text-right font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in items"
            :key="item.id"
            class="border-b border-gray-50 last:border-0 align-top dark:border-slate-800/60"
          >
            <td class="max-w-[16rem] px-3 py-2.5 text-gray-700 dark:text-slate-200">
              <div class="truncate" :title="item.query_pattern">{{ item.query_pattern || "—" }}</div>
              <div v-if="item.intent" class="mt-0.5 truncate text-[11px] text-gray-400 dark:text-slate-500">
                意图：{{ item.intent }}
              </div>
            </td>
            <td class="px-3 py-2.5 text-gray-600 dark:text-slate-300">{{ sceneLabel(item.scene) }}</td>
            <td class="px-3 py-2.5 tabular-nums text-gray-700 dark:text-slate-200">{{ item.confidence.toFixed(2) }}</td>
            <td class="max-w-[18rem] px-3 py-2.5 text-gray-500 dark:text-slate-400">
              <div class="line-clamp-2" :title="renderDecision(item.decision)">{{ renderDecision(item.decision) }}</div>
            </td>
            <td class="px-3 py-2.5 whitespace-nowrap text-gray-400 dark:text-slate-500">{{ formatTime(item.created_at) }}</td>
            <td class="px-3 py-2.5 text-right">
              <div class="flex flex-wrap items-center justify-end gap-1.5">
                <button
                  v-if="item.status === 'draft'"
                  type="button"
                  class="rounded-md bg-emerald-600 px-2 py-1 text-[11px] font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
                  :disabled="busyId === item.id"
                  @click="submitReview(item, 'approve')"
                >
                  通过
                </button>
                <button
                  v-if="item.status === 'draft'"
                  type="button"
                  class="rounded-md border border-rose-200 px-2 py-1 text-[11px] font-medium text-rose-600 hover:bg-rose-50 disabled:opacity-50 dark:border-rose-900/60 dark:text-rose-400 dark:hover:bg-rose-950/40"
                  :disabled="busyId === item.id"
                  @click="openReject(item)"
                >
                  驳回
                </button>
                <button
                  v-if="item.status === 'approved'"
                  type="button"
                  class="rounded-md border border-gray-200 px-2 py-1 text-[11px] text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                  :disabled="busyId === item.id"
                  @click="submitReview(item, 'archive')"
                >
                  归档
                </button>
                <button
                  v-if="item.status === 'rejected' || item.status === 'archived'"
                  type="button"
                  class="rounded-md border border-gray-200 px-2 py-1 text-[11px] text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                  :disabled="busyId === item.id"
                  @click="submitReview(item, 'reopen')"
                >
                  重新打开
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 分页 -->
    <div v-if="total > size" class="flex items-center justify-end gap-2 text-xs text-gray-500 dark:text-slate-400">
      <button
        type="button"
        class="rounded-md border border-gray-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
        :disabled="page <= 1"
        @click="turnPage(-1)"
      >
        上一页
      </button>
      <span class="tabular-nums">{{ page }} / {{ totalPages }}</span>
      <button
        type="button"
        class="rounded-md border border-gray-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
        :disabled="page >= totalPages"
        @click="turnPage(1)"
      >
        下一页
      </button>
    </div>

    <!-- 驳回原因 -->
    <Teleport to="body">
      <div
        v-if="rejectTarget"
        class="fixed inset-0 z-[120] flex items-end justify-center bg-black/25 sm:items-center sm:p-4"
        role="dialog"
        aria-modal="true"
        aria-label="驳回原因"
        @click.self="closeReject"
      >
        <div class="w-full rounded-t-2xl border border-gray-200 bg-white p-4 shadow-2xl dark:border-slate-700 dark:bg-slate-900 sm:max-w-md sm:rounded-2xl">
          <h3 class="text-sm font-medium text-gray-800 dark:text-slate-100">驳回这条经验</h3>
          <p class="mt-1 truncate text-xs text-gray-500 dark:text-slate-400">{{ rejectTarget.query_pattern }}</p>
          <textarea
            v-model="rejectReason"
            rows="3"
            placeholder="原因会记入处置痕迹，便于后续追溯（可留空）"
            class="mt-3 w-full resize-none rounded-lg border border-gray-200 px-2.5 py-2 text-xs text-gray-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          />
          <div class="mt-3 flex items-center justify-end gap-2">
            <button
              type="button"
              class="rounded-lg px-3 py-1.5 text-xs text-gray-500 hover:text-gray-700 dark:text-slate-400"
              @click="closeReject"
            >
              取消
            </button>
            <button
              type="button"
              class="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
              :disabled="busyId === rejectTarget.id"
              @click="confirmReject"
            >
              确认驳回
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import axios from "../utils/axios";
import { useToast } from "../composables/useToast";

type ExperienceItem = {
  id: string;
  scene: string;
  intent: string;
  query_pattern: string;
  decision: Record<string, unknown> | string | null;
  confidence: number;
  status: string;
  created_at: string | null;
};

const API_BASE = "/api/portal/experiences";
const SCENE_LABELS: Record<string, string> = {
  assistant: "通用助手",
  knowledge: "知识问答",
  data: "数据查询",
};

const items = ref<ExperienceItem[]>([]);
const total = ref(0);
const page = ref(1);
const size = ref(20);
const loading = ref(false);
const busyId = ref("");
const statusFilter = ref("draft");
const sceneFilter = ref("");
const rejectTarget = ref<ExperienceItem | null>(null);
const rejectReason = ref("");

const { showToast } = useToast();

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)));

const sceneLabel = (scene: string) => SCENE_LABELS[scene] || scene || "—";

const renderDecision = (decision: ExperienceItem["decision"]) => {
  if (!decision) return "—";
  if (typeof decision === "string") return decision;
  const parts = Object.entries(decision)
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([key, value]) => `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`);
  return parts.length ? parts.join("；") : "—";
};

const formatTime = (value: string | null) => {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const loadExperiences = async () => {
  loading.value = true;
  try {
    const response = await axios.get(`${API_BASE}/`, {
      params: {
        status: statusFilter.value || undefined,
        scene: sceneFilter.value || undefined,
        page: page.value,
        size: size.value,
      },
    });
    items.value = response.data?.items ?? [];
    total.value = Number(response.data?.total ?? 0);
  } catch (error) {
    console.error("加载经验列表失败", error);
    showToast("加载经验列表失败", "error");
    items.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
};

const reload = () => {
  page.value = 1;
  void loadExperiences();
};

const turnPage = (delta: number) => {
  const next = page.value + delta;
  if (next < 1 || next > totalPages.value) return;
  page.value = next;
  void loadExperiences();
};

const submitReview = async (item: ExperienceItem, action: string, reason?: string) => {
  if (busyId.value) return;
  busyId.value = item.id;
  try {
    await axios.post(`${API_BASE}/${item.id}/review`, { action, reason: reason || null });
    showToast(
      action === "approve" ? "已通过，该经验可被检索" : action === "archive" ? "已归档" : "已重新打开",
      "success",
    );
    await loadExperiences();
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    // 409 表示状态冲突（通常是被他人先处理了），需要刷新而不是重试
    showToast(detail || "操作失败", "error");
    if (error?.response?.status === 409) await loadExperiences();
  } finally {
    busyId.value = "";
  }
};

const openReject = (item: ExperienceItem) => {
  rejectTarget.value = item;
  rejectReason.value = "";
};

const closeReject = () => {
  rejectTarget.value = null;
  rejectReason.value = "";
};

const confirmReject = async () => {
  const target = rejectTarget.value;
  if (!target) return;
  await submitReview(target, "reject", rejectReason.value.trim());
  closeReject();
};

onMounted(() => {
  void loadExperiences();
});
</script>
