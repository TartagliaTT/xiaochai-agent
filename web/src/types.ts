export interface KernelEvent {
  type: string;
  session_id: string;
  run_id: string;
  seq: number;
  ts: string;
  payload: Record<string, any>;
}

export interface SessionSummary {
  task_id: string;
  description: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface SessionMessage {
  role: "user" | "assistant" | "tool";
  content: string;
  timestamp?: string;
  tool_calls?: { name: string; args: Record<string, any>; id: string }[];
  tool_name?: string;
  tool_call_id?: string;
}

export interface PendingInterrupt {
  interrupt_id: string;
  tool_call_id: string;
  tool_name: string;
  args: Record<string, any>;
  tier: string;
  reason: string;
}

export type ChatItem =
  | { kind: "user"; id: string; content: string }
  | { kind: "assistant"; id: string; content: string; streaming?: boolean }
  | {
      kind: "tool";
      id: string;
      toolCallId: string;
      name: string;
      args: Record<string, any>;
      result?: string;
      status: "running" | "ok" | "error" | "denied" | "blocked";
      durationMs?: number;
    }
  | { kind: "system"; id: string; content: string };

export interface UsageTotals {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

/* ---------- 小柴账本 ---------- */

export type ViewKey = "assistant" | "overview" | "ledger" | "analytics" | "budget" | "savings" | "simulation";

export interface MoneyValue {
  cents: number;
  yuan: number;
  yuan_text: string;
}

export type Direction = "income" | "expense" | "refund" | "transfer";
export type TransactionStatus =
  | "paid"
  | "refunded_full"
  | "refunded_partial"
  | "refund_pending"
  | "closed"
  | "failed"
  | "unknown";

export interface Transaction {
  id: number;
  transaction_type: "收入" | "支出";
  amount_cents: number;
  amount: number;
  amount_yuan: string;
  category: string;
  transaction_date: string;
  merchant: string;
  note: string;
  created_at: string;
  direction?: Direction;
  transaction_status?: TransactionStatus;
  related_transaction_id?: string;
  order_id?: string;
  source_type?: string;
  review_status?: string;
  confidence?: number | null;
  updated_at?: string;
}

export interface TransactionDraft {
  transaction_type: "收入" | "支出";
  amount: string | number;
  category: string;
  transaction_date: string;
  merchant?: string;
  note?: string;
  direction?: Direction;
  transaction_status?: TransactionStatus;
  related_transaction_id?: string;
  order_id?: string;
  source_type?: string;
  confidence?: number;
}

export interface TransactionList {
  items: Transaction[];
  total: number;
  limit: number;
  offset: number;
}

export interface FinanceSummary {
  total_income: MoneyValue;
  total_expense: MoneyValue;
  gross_expense?: MoneyValue;
  refund_total?: MoneyValue;
  balance: MoneyValue;
  month_income: MoneyValue;
  month_expense: MoneyValue;
  month_gross_expense?: MoneyValue;
  month_refund_total?: MoneyValue;
  month_balance: MoneyValue;
  month_label: string;
  transaction_count: number;
  recent_transactions: Transaction[];
  generated_at: string;
}

export interface RefundDetail {
  original: Transaction;
  refunds: Transaction[];
  gross: MoneyValue;
  refunded: MoneyValue;
  net_expense: MoneyValue;
  is_fully_refunded: boolean;
}

export interface RefundCandidate extends Transaction {
  match_score: number;
  match_reasons?: string[];
}

export interface ReceiptDuplicateMatch {
  id: number;
  transaction_type: string;
  amount_yuan: string;
  transaction_date: string;
  category: string;
  merchant: string;
  note: string;
}

export interface ReceiptRecognition {
  ok: boolean;
  candidate: {
    transaction_type: string;
    amount: string;
    amount_cents: number;
    transaction_date: string;
    merchant: string;
    category: string;
    note: string;
    refund_type?: "none" | "expense_refunded" | "refund_income";
    direction?: Direction;
    transaction_status?: TransactionStatus;
    order_id?: string;
  } | null;
  confidence: number;
  raw_text?: string;
  duplicate: {
    risk: "none" | "medium" | "high";
    reason: string;
    exact_matches: ReceiptDuplicateMatch[];
    near_matches: ReceiptDuplicateMatch[];
  };
  refund_type?: "none" | "expense_refunded" | "refund_income";
  skip_recommended?: boolean;
  skip_reason?: string;
  refund_candidates?: RefundCandidate[];
  message: string;
  requires_confirmation: boolean;
  model?: string;
}

export interface AdviceItem {
  id: string;
  priority: "critical" | "attention" | "info" | "positive";
  title: string;
  message: string;
  evidence: string[];
  action: string;
}

export interface FinancialAdvice {
  has_data: boolean;
  has_any_goal: boolean;
  month: string;
  items: AdviceItem[];
  context: {
    total_income: MoneyValue;
    total_expense: MoneyValue;
    balance: MoneyValue;
    month_income: MoneyValue;
    month_expense: MoneyValue;
    month_balance: MoneyValue;
    budget_count: number;
    budget_alert_count: number;
    goal_count: number;
    active_goal_count: number;
    average_monthly_balance: MoneyValue;
    balance_months: number;
    balance_active_months: number;
    total_required_per_month: MoneyValue;
  };
  generated_at: string;
}

export interface CategoryStat {
  category: string;
  count: number;
  total: MoneyValue;
  percentage: number;
}

export interface CategoryStats {
  items: CategoryStat[];
  total: MoneyValue;
  date_from: string | null;
  date_to: string | null;
}

export interface MonthlyStat {
  month: string;
  income: MoneyValue;
  expense: MoneyValue;
}

export interface MonthlyTrend {
  items: MonthlyStat[];
}

/* ---------- 消费分析智能化 ---------- */

export interface InsightCategory {
  category: string;
  spent: MoneyValue;
  count: number;
  percentage: number;
  average_per_transaction: MoneyValue;
}

export interface HabitInsight {
  has_enough_data: boolean;
  reason: string | null;
  sample_size: number;
  min_samples: number;
  top_categories: InsightCategory[];
  average_transaction: MoneyValue;
  weekday_pattern: { weekday: string; count: number; spent: MoneyValue }[];
  top_merchants: { merchant: string; count: number; spent: MoneyValue }[];
}

export interface CategoryChange {
  category: string;
  current: MoneyValue;
  previous: MoneyValue;
  change: MoneyValue;
  change_percentage: number | null;
}

export interface MonthComparison {
  has_enough_data: boolean;
  reason: string | null;
  current_month: string;
  previous_month: string;
  current: { income: MoneyValue; expense: MoneyValue; transaction_count: number };
  previous: { income: MoneyValue; expense: MoneyValue; transaction_count: number };
  expense_change: MoneyValue;
  expense_change_percentage: number | null;
  income_change: MoneyValue;
  income_change_percentage: number | null;
  category_changes: CategoryChange[];
  fastest_growing: CategoryChange | null;
  fastest_shrinking: CategoryChange | null;
}

export interface AnomalyItem {
  transaction: Transaction;
  category: string;
  category_average: MoneyValue;
  category_stddev: MoneyValue;
  threshold: MoneyValue;
  multiple_of_average: number;
  reason: string;
}

export interface AnalyzedCategory {
  category: string;
  count: number;
  enough: boolean;
  reason?: string;
  average?: MoneyValue;
  stddev?: MoneyValue;
  threshold?: MoneyValue;
}

export interface AnomalyInsight {
  has_enough_data: boolean;
  reason: string | null;
  method: string;
  min_samples: number;
  items: AnomalyItem[];
  analyzed_categories: AnalyzedCategory[];
}

export interface InsightRecommendation {
  id: string;
  title: string;
  message: string;
  evidence: string[];
  level: "info" | "attention" | "positive";
}

export interface SpendingInsights {
  has_data: boolean;
  transaction_count: number;
  expense_count: number;
  total_expense: MoneyValue;
  scope: { earliest_date: string | null; latest_date: string | null };
  habits: HabitInsight;
  month_comparison: MonthComparison;
  anomalies: AnomalyInsight;
  recommendations: InsightRecommendation[];
  generated_at: string;
}

/* ---------- 预算管理 ---------- */

export interface Budget {
  id: number;
  budget_month: string;
  category: string;
  is_total: boolean;
  amount_cents: number;
  amount: number;
  amount_yuan: string;
  created_at: string;
  updated_at: string;
}

export interface BudgetList {
  month: string;
  items: Budget[];
  total: number;
}

export type BudgetStatusLevel = "safe" | "warning" | "over";

export interface BudgetItemStatus extends Budget {
  spent: MoneyValue;
  remaining: MoneyValue;
  usage_percentage: number;
  status: BudgetStatusLevel;
  transaction_count: number;
}

export interface BudgetStatus {
  month: string;
  items: BudgetItemStatus[];
  total_spend: MoneyValue;
  budget_count: number;
  alert_count: number;
  has_budget: boolean;
  has_data: boolean;
  transaction_count: number;
  unbudgeted_categories: { category: string; spent: MoneyValue }[];
  warning_threshold: number;
}

export interface BudgetDraft {
  month: string;
  category: string;
  amount: string | number;
}

/* ---------- 储蓄计划 ---------- */

export interface SavingsRecord {
  id: number;
  goal_id: number;
  amount_cents: number;
  amount: number;
  amount_yuan: string;
  record_date: string;
  note: string;
  created_at: string;
}

export type GoalStatus = "active" | "achieved" | "overdue";

export interface SavingsGoal {
  id: number;
  name: string;
  target_date: string;
  target: MoneyValue;
  saved: MoneyValue;
  remaining: MoneyValue;
  progress_percentage: number;
  months_remaining: number;
  required_per_month: MoneyValue;
  status: GoalStatus;
  record_count: number;
  created_at: string;
  updated_at: string;
  records?: SavingsRecord[];
}

export interface BalanceContext {
  average_balance: MoneyValue;
  months: number;
  active_months: number;
  total_income: MoneyValue;
  total_expense: MoneyValue;
  has_history: boolean;
}

export interface SavingsGoalList {
  items: SavingsGoal[];
  total: number;
  balance_context: BalanceContext;
  has_data: boolean;
  generated_at: string;
}

export type AdviceLevel = "achieved" | "no_data" | "insufficient" | "feasible" | "tight";

export interface SavingsAdvice {
  goal_id: number;
  goal_name: string;
  level: AdviceLevel;
  message: string;
  required_per_month: MoneyValue;
  average_balance: MoneyValue;
}

export interface SavingsAdviceResult {
  items: SavingsAdvice[];
  balance_context: BalanceContext;
  has_data: boolean;
  goal_count: number;
}

export interface SavingsGoalDraft {
  name: string;
  target: string | number;
  target_date: string;
}

export interface SavingsDepositDraft {
  amount: string | number;
  record_date: string;
  note: string;
}

export interface FinancialProfile {
  has_data: boolean;
  user_id: string;
  current_savings: MoneyValue;
  monthly_income: MoneyValue;
  monthly_expense: MoneyValue;
  minimum_cash_reserve: MoneyValue;
  updated_at: string | null;
  message?: string;
}

export interface FinancialBaseline {
  has_data: boolean;
  monthly_income: MoneyValue;
  monthly_expense: MoneyValue;
  months: number;
  note: string;
}

export type SimulationStatus = "feasible" | "gap" | "need_more_info";

export interface SimulationScenario {
  key: "A" | "B" | "C";
  name: string;
  target_amount: MoneyValue;
  months: number | null;
  monthly_required: MoneyValue;
  feasible: boolean;
  impact: string;
  end_funds: MoneyValue;
  assumption: string;
}

export interface SimulationResult {
  ok: boolean;
  status: SimulationStatus;
  missing_fields?: string[];
  clarification_question?: string;
  message: string;
  inputs?: {
    current_savings: MoneyValue;
    monthly_income: MoneyValue;
    monthly_expense: MoneyValue;
    minimum_cash_reserve: MoneyValue;
    other_goals_monthly: MoneyValue;
    expected_large_expense: MoneyValue;
    target_amount: MoneyValue;
    months: number;
  };
  metrics?: {
    monthly_surplus: MoneyValue;
    available_savings: MoneyValue;
    gap: MoneyValue;
    required_per_month: MoneyValue;
    required_per_month_exact: string;
    feasible: boolean;
  };
  scenarios?: SimulationScenario[];
  assumptions?: string[];
  risks?: string[];
  formula?: Record<string, string>;
  disclaimer: string;
  generated_at?: string;
}

export interface SimulationDraft {
  target_amount: string | number;
  months: string | number;
  current_savings: string | number;
  monthly_income: string | number;
  monthly_expense: string | number;
  minimum_cash_reserve: string | number;
  other_goals_monthly: string | number;
  expected_large_expense: string | number;
}