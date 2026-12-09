import type {
  CategoryStats,
  FinanceSummary,
  FinancialAdvice,
  FinancialBaseline,
  FinancialProfile,
  SimulationDraft,
  SimulationResult,
  KernelEvent,
  MonthlyTrend,
  Budget,
  BudgetDraft,
  BudgetList,
  BudgetStatus,
  SavingsAdviceResult,
  SavingsDepositDraft,
  SavingsGoal,
  SavingsGoalDraft,
  SavingsGoalList,
  SavingsRecord,
  SpendingInsights,
  PendingInterrupt,
  SessionMessage,
  SessionSummary,
  ReceiptRecognition,
  RefundDetail,
  RefundCandidate,
  Transaction,
  TransactionDraft,
  TransactionList,
} from "./types";

async function json<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${text}`);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  listSessions: () =>
    fetch("/api/sessions?limit=50").then((r) => json<{ sessions: SessionSummary[] }>(r)),

  createSession: (initialQuery = "新会话") =>
    fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ initial_query: initialQuery }),
    }).then((r) => json<{ task_id: string }>(r)),

  getSession: (id: string) =>
    fetch(`/api/sessions/${id}`).then((r) =>
      json<SessionSummary & { pending_interrupt: PendingInterrupt | null }>(r)
    ),

  getMessages: (id: string) =>
    fetch(`/api/sessions/${id}/messages`).then((r) =>
      json<{ messages: SessionMessage[]; token_usage: any }>(r)
    ),

  deleteSession: (id: string) =>
    fetch(`/api/sessions/${id}`, { method: "DELETE" }).then((r) => json<{ ok: boolean }>(r)),

  tools: () => fetch("/api/tools").then((r) => json<any>(r)),
  reloadTools: () => fetch("/api/tools/reload", { method: "POST" }).then((r) => json<any>(r)),
  models: () => fetch("/api/models").then((r) => json<any>(r)),
  profile: () => fetch("/api/profile").then((r) => json<any>(r)),
  reloadProfile: () => fetch("/api/profile/reload", { method: "POST" }).then((r) => json<any>(r)),
  skills: () => fetch("/api/skills").then((r) => json<any>(r)),
  reloadSkills: () => fetch("/api/skills/reload", { method: "POST" }).then((r) => json<any>(r)),

  /* ---------- 小柴账本 ---------- */

  financeSummary: (recentLimit = 5) =>
    fetch(`/api/finance/summary?recent_limit=${recentLimit}`).then((r) =>
      json<FinanceSummary>(r)
    ),

  financialAdvice: () =>
    fetch("/api/finance/advice").then((r) => json<FinancialAdvice>(r)),

  financeTransactions: (params: {
    transaction_type?: string;
    category?: string;
    date_from?: string;
    date_to?: string;
    keyword?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== "") {
        query.set(key, String(value));
      }
    });
    const suffix = query.toString();
    return fetch(`/api/finance/transactions${suffix ? `?${suffix}` : ""}`).then((r) =>
      json<TransactionList>(r)
    );
  },

  financeCategories: () =>
    fetch("/api/finance/categories").then((r) =>
      json<{
        items: { category: string; transaction_type: string; use_count: number }[];
      }>(r)
    ),

  createTransaction: (draft: TransactionDraft) =>
    fetch("/api/finance/transactions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<Transaction>(r)),

  recognizeReceipt: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return fetch("/api/finance/receipts/recognize", {
      method: "POST",
      body: form,
    }).then((r) => json<ReceiptRecognition>(r));
  },

  updateTransaction: (id: number, draft: Partial<TransactionDraft>) =>
    fetch(`/api/finance/transactions/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<Transaction>(r)),

  deleteTransaction: (id: number) =>
    fetch(`/api/finance/transactions/${id}`, { method: "DELETE" }).then((r) =>
      json<{ ok: boolean; id: number }>(r)
    ),

  refundDetail: (transactionId: number) =>
    fetch(`/api/finance/transactions/${transactionId}/refunds`).then((r) =>
      json<RefundDetail>(r)
    ),

  matchRefund: (payload: {
    amount: number;
    transaction_date: string;
    merchant?: string;
    order_id?: string;
  }) =>
    fetch("/api/finance/refunds/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).then((r) =>
      json<{ strategy: string; candidates: RefundCandidate[]; all_candidates?: RefundCandidate[] }>(r)
    ),

  categoryStats: (dateFrom?: string, dateTo?: string) => {
    const query = new URLSearchParams();
    if (dateFrom) query.set("date_from", dateFrom);
    if (dateTo) query.set("date_to", dateTo);
    const suffix = query.toString();
    return fetch(`/api/finance/stats/category${suffix ? `?${suffix}` : ""}`).then((r) =>
      json<CategoryStats>(r)
    );
  },

  monthlyTrend: (months = 6) =>
    fetch(`/api/finance/stats/monthly?months=${months}`).then((r) =>
      json<MonthlyTrend>(r)
    ),

  spendingInsights: () =>
    fetch("/api/finance/analytics/insights").then((r) => json<SpendingInsights>(r)),

  /* ---------- 小柴预算 ---------- */

  budgets: (month = "") =>
    fetch(`/api/finance/budgets${month ? `?month=${month}` : ""}`).then((r) =>
      json<BudgetList>(r)
    ),

  budgetStatus: (month = "") =>
    fetch(`/api/finance/budgets/status${month ? `?month=${month}` : ""}`).then((r) =>
      json<BudgetStatus>(r)
    ),

  setBudget: (draft: BudgetDraft) =>
    fetch("/api/finance/budgets", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<Budget>(r)),

  deleteBudget: (id: number) =>
    fetch(`/api/finance/budgets/${id}`, { method: "DELETE" }).then((r) =>
      json<{ ok: boolean; id: number }>(r)
    ),

  /* ---------- 小柴储蓄计划 ---------- */

  savingsGoals: () =>
    fetch("/api/finance/savings").then((r) => json<SavingsGoalList>(r)),

  savingsGoalDetail: (id: number) =>
    fetch(`/api/finance/savings/${id}`).then((r) => json<SavingsGoal>(r)),

  savingsAdvice: (goalId?: number) =>
    fetch(`/api/finance/savings/advice${goalId ? `?goal_id=${goalId}` : ""}`).then((r) =>
      json<SavingsAdviceResult>(r)
    ),

  createSavingsGoal: (draft: SavingsGoalDraft) =>
    fetch("/api/finance/savings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<SavingsGoal>(r)),

  updateSavingsGoal: (id: number, draft: Partial<SavingsGoalDraft>) =>
    fetch(`/api/finance/savings/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<SavingsGoal>(r)),

  deleteSavingsGoal: (id: number) =>
    fetch(`/api/finance/savings/${id}`, { method: "DELETE" }).then((r) =>
      json<{ ok: boolean; id: number }>(r)
    ),

  addSavingsDeposit: (goalId: number, draft: SavingsDepositDraft) =>
    fetch(`/api/finance/savings/${goalId}/records`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<SavingsRecord>(r)),

  deleteSavingsDeposit: (recordId: number) =>
    fetch(`/api/finance/savings/records/${recordId}`, { method: "DELETE" }).then((r) =>
      json<{ ok: boolean; id: number }>(r)
    ),

  financialProfile: () =>
    fetch("/api/finance/profile").then((r) => json<FinancialProfile>(r)),

  saveFinancialProfile: (profile: {
    current_savings: string | number;
    monthly_income: string | number;
    monthly_expense: string | number;
    minimum_cash_reserve: string | number;
  }) =>
    fetch("/api/finance/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(profile),
    }).then((r) => json<FinancialProfile>(r)),

  financeBaseline: () =>
    fetch("/api/finance/profile/baseline").then((r) => json<FinancialBaseline>(r)),

  simulate: (draft: SimulationDraft) =>
    fetch("/api/finance/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    }).then((r) => json<SimulationResult>(r)),
};

/** POST + SSE 消费（EventSource 不支持 POST，用 fetch ReadableStream）。 */
export async function streamSSE(
  url: string,
  body: unknown,
  onEvent: (ev: KernelEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const dataLine = frame.split("\n").find((l) => l.startsWith("data: "));
      if (dataLine) {
        try {
          onEvent(JSON.parse(dataLine.slice(6)) as KernelEvent);
        } catch {
          // 忽略损坏帧
        }
      }
    }
  }
}