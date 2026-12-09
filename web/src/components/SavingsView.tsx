import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type {
  AdviceLevel,
  GoalStatus,
  SavingsAdviceResult,
  SavingsDepositDraft,
  SavingsGoal,
  SavingsGoalDraft,
  SavingsGoalList,
} from "../types";

const todayText = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()
  ).padStart(2, "0")}`;
};

const emptyGoalDraft = (): SavingsGoalDraft => ({
  name: "",
  target: "",
  target_date: "",
});

const emptyDepositDraft = (): SavingsDepositDraft => ({
  amount: "",
  record_date: todayText(),
  note: "",
});

const statusLabel: Record<GoalStatus, string> = {
  active: "进行中",
  achieved: "已达成",
  overdue: "已过期",
};

const adviceLabel: Record<AdviceLevel, string> = {
  achieved: "已达成",
  no_data: "数据不足",
  insufficient: "结余不足",
  feasible: "可行",
  tight: "有压力",
};

export default function SavingsView({ version }: { version: number }) {
  const [goals, setGoals] = useState<SavingsGoalList | null>(null);
  const [advice, setAdvice] = useState<SavingsAdviceResult | null>(null);
  const [draft, setDraft] = useState<SavingsGoalDraft | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [depositFor, setDepositFor] = useState<SavingsGoal | null>(null);
  const [depositDraft, setDepositDraft] = useState<SavingsDepositDraft>(emptyDepositDraft);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<SavingsGoal | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const [goalList, adviceList] = await Promise.all([
        api.savingsGoals(),
        api.savingsAdvice(),
      ]);
      setGoals(goalList);
      setAdvice(adviceList);
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, version]);

  const openCreate = () => {
    setEditingId(null);
    setDraft(emptyGoalDraft());
    setError(null);
  };

  const openEdit = (goal: SavingsGoal) => {
    setEditingId(goal.id);
    setDraft({
      name: goal.name,
      target: goal.target.yuan_text,
      target_date: goal.target_date,
    });
    setError(null);
  };

  const saveGoal = async () => {
    if (!draft) return;
    if (!draft.name.trim() || !String(draft.target).trim() || !draft.target_date) {
      setError("目标名称、金额和完成日期都要填写。");
      return;
    }
    setSaving(true);
    try {
      if (editingId !== null) {
        await api.updateSavingsGoal(editingId, draft);
      } else {
        await api.createSavingsGoal(draft);
      }
      setDraft(null);
      setEditingId(null);
      setError(null);
      await load();
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setSaving(false);
    }
  };

  const removeGoal = async (goal: SavingsGoal) => {
    if (!window.confirm(`确定删除「${goal.name}」及其全部存入记录吗？\n账目数据不会受影响。`)) return;
    try {
      await api.deleteSavingsGoal(goal.id);
      setError(null);
      await load();
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  const openDeposit = (goal: SavingsGoal) => {
    setDepositFor(goal);
    setDepositDraft(emptyDepositDraft());
    setError(null);
  };

  const saveDeposit = async () => {
    if (!depositFor) return;
    if (!String(depositDraft.amount).trim()) {
      setError("存入金额不能为空。");
      return;
    }
    setSaving(true);
    try {
      await api.addSavingsDeposit(depositFor.id, depositDraft);
      setDepositFor(null);
      setError(null);
      await load();
      if (expandedId === depositFor.id) await openDetail(depositFor.id);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setSaving(false);
    }
  };

  const openDetail = async (id: number) => {
    try {
      setDetail(await api.savingsGoalDetail(id));
      setExpandedId(id);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  const removeDeposit = async (recordId: number) => {
    if (!window.confirm("确定删除这笔存入记录吗？")) return;
    try {
      await api.deleteSavingsDeposit(recordId);
      setError(null);
      await load();
      if (expandedId !== null) await openDetail(expandedId);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  const balance = goals?.balance_context;

  return (
    <div className="view-scroll">
      <div className="view-container">
        <div className="view-heading">
          <div>
            <h2>储蓄计划</h2>
            <p>把目标拆成每月的小步骤，用真实账本检验可行性</p>
          </div>
          <button className="btn btn-primary" onClick={openCreate}>
            ＋ 新建目标
          </button>
        </div>

        {error && <div className="view-error-inline">{error}</div>}

        {balance && (
          <section className="panel-card savings-context-card">
            <div className="savings-context-head">
              <div>
                <div className="budget-total-label">
                  近 {balance.months} 个月账本结余 · 有记录 {balance.active_months} 个月
                </div>
                <div className="savings-context-amount">
                  月均 ¥{balance.average_balance.yuan_text}
                </div>
              </div>
              <div className="savings-context-figures">
                <div><span>总收入</span><strong>¥{balance.total_income.yuan_text}</strong></div>
                <div><span>总支出</span><strong>¥{balance.total_expense.yuan_text}</strong></div>
              </div>
            </div>
            {!balance.has_history && (
              <div className="savings-note">账本暂无收支记录，无法评估储蓄可行性。先去记几笔账吧。</div>
            )}
            {balance.average_balance.cents <= 0 && balance.has_history && (
              <div className="savings-note">
                近 {balance.months} 个月结余为负或为零，当前收支节奏下暂无可用结余储蓄。
              </div>
            )}
          </section>
        )}

        {goals && goals.total === 0 && (
          <div className="budget-empty-banner">
            还没有储蓄目标。新建一个目标，小柴会帮你算出每月需要存多少。
          </div>
        )}

        {goals && goals.items.length > 0 && (
          <div className="savings-grid">
            {goals.items.map((goal) => (
              <div key={goal.id} className={`savings-card ${goal.status}`}>
                <div className="savings-card-head">
                  <div>
                    <div className="budget-card-title">{goal.name}</div>
                    <div className="budget-card-sub">
                      目标日期 {goal.target_date} · 还剩 {goal.months_remaining} 个月
                    </div>
                  </div>
                  <span className={`budget-status-tag ${goal.status === "achieved" ? "warning" : goal.status === "overdue" ? "over" : ""}`}>
                    {statusLabel[goal.status]}
                  </span>
                </div>

                <div className="savings-amount-row">
                  <strong>¥{goal.saved.yuan_text}</strong>
                  <span>/ ¥{goal.target.yuan_text}</span>
                </div>
                <div className="budget-progress">
                  <div className="budget-progress-track">
                    <div
                      className={`budget-progress-fill ${goal.status === "overdue" ? "over" : goal.status === "achieved" ? "warning" : ""}`}
                      style={{ width: `${goal.progress_percentage}%` }}
                    />
                  </div>
                  <span className="budget-progress-value">{goal.progress_percentage.toFixed(1)}%</span>
                </div>

                <div className="savings-metrics">
                  <div><span>每月需存</span><strong>¥{goal.required_per_month.yuan_text}</strong></div>
                  <div><span>还差</span><strong>¥{goal.remaining.yuan_text}</strong></div>
                  <div><span>存入笔数</span><strong>{goal.record_count}</strong></div>
                </div>

                <div className="budget-card-actions">
                  <button className="row-btn" onClick={() => openDeposit(goal)}>＋ 存入</button>
                  <button className="row-btn" onClick={() => void openDetail(goal.id)}>
                    {expandedId === goal.id ? "收起流水" : "查看流水"}
                  </button>
                  <button className="row-btn" onClick={() => openEdit(goal)}>编辑</button>
                  <button className="row-btn danger" onClick={() => void removeGoal(goal)}>删除</button>
                </div>

                {expandedId === goal.id && detail && (
                  <div className="savings-records">
                    {detail.records && detail.records.length > 0 ? (
                      detail.records.map((r) => (
                        <div key={r.id} className="savings-record-row">
                          <span className="date-col">{r.record_date}</span>
                          <span className="savings-record-note">{r.note || "—"}</span>
                          <strong>¥{r.amount_yuan}</strong>
                          <button className="row-btn danger" onClick={() => void removeDeposit(r.id)}>
                            删除
                          </button>
                        </div>
                      ))
                    ) : (
                      <div className="panel-empty">还没有存入记录。</div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {advice && advice.items.length > 0 && (
          <section className="panel-card">
            <div className="section-heading">
              <h3>可行性建议</h3>
              <span>依据真实账本与存入流水</span>
            </div>
            <div className="insight-list">
              {advice.items.map((a) => (
                <div key={a.goal_id} className={`insight-item advice-${a.level}`}>
                  <div className="insight-icon">◎</div>
                  <div>
                    <strong>{a.goal_name} · {adviceLabel[a.level]}</strong>
                    <p>{a.message}</p>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>

      {draft && (
        <div className="modal-overlay" onClick={() => setDraft(null)}>
          <div className="modal ledger-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">{editingId !== null ? "修改储蓄目标" : "新建储蓄目标"}</div>
            <div className="form-grid">
              <label className="field field-wide">
                <span>目标名称</span>
                <input
                  value={draft.name}
                  placeholder="例如：日本旅行基金"
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
              </label>
              <label className="field">
                <span>目标金额（元）</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={draft.target}
                  placeholder="0.00"
                  onChange={(e) => setDraft({ ...draft, target: e.target.value })}
                />
              </label>
              <label className="field">
                <span>计划完成日期</span>
                <input
                  type="date"
                  value={draft.target_date}
                  onChange={(e) => setDraft({ ...draft, target_date: e.target.value })}
                />
              </label>
            </div>
            {error && <div className="view-error-inline">{error}</div>}
            <div className="modal-actions">
              <button className="btn" onClick={() => setDraft(null)}>取消</button>
              <button className="btn btn-primary" disabled={saving} onClick={() => void saveGoal()}>
                {saving ? "保存中…" : "保存"}
              </button>
            </div>
          </div>
        </div>
      )}

      {depositFor && (
        <div className="modal-overlay" onClick={() => setDepositFor(null)}>
          <div className="modal ledger-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">存入「{depositFor.name}」</div>
            <div className="form-grid">
              <label className="field">
                <span>存入金额（元）</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={depositDraft.amount}
                  placeholder="0.00"
                  onChange={(e) => setDepositDraft({ ...depositDraft, amount: e.target.value })}
                />
              </label>
              <label className="field">
                <span>存入日期</span>
                <input
                  type="date"
                  value={depositDraft.record_date}
                  onChange={(e) => setDepositDraft({ ...depositDraft, record_date: e.target.value })}
                />
              </label>
              <label className="field field-wide">
                <span>备注</span>
                <input
                  value={depositDraft.note}
                  placeholder="可选"
                  onChange={(e) => setDepositDraft({ ...depositDraft, note: e.target.value })}
                />
              </label>
            </div>
            {error && <div className="view-error-inline">{error}</div>}
            <div className="modal-actions">
              <button className="btn" onClick={() => setDepositFor(null)}>取消</button>
              <button className="btn btn-primary" disabled={saving} onClick={() => void saveDeposit()}>
                {saving ? "保存中…" : "记录存入"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
