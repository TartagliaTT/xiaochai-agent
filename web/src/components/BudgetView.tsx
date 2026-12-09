import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { BudgetDraft, BudgetItemStatus, BudgetStatus } from "../types";

const currentMonth = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};

const emptyDraft = (month: string): BudgetDraft => ({
  month,
  category: "",
  amount: "",
});

const statusLabel: Record<string, string> = {
  safe: "正常",
  warning: "接近预算",
  over: "已超预算",
};

function ProgressBar({ item }: { item: BudgetItemStatus }) {
  const width = Math.min(100, Math.max(0, item.usage_percentage));
  return (
    <div className="budget-progress">
      <div className="budget-progress-track">
        <div
          className={`budget-progress-fill ${item.status}`}
          style={{ width: `${width}%` }}
        />
      </div>
      <span className="budget-progress-value">{item.usage_percentage.toFixed(1)}%</span>
    </div>
  );
}

function BudgetCard({
  item,
  onEdit,
  onDelete,
}: {
  item: BudgetItemStatus;
  onEdit: () => void;
  onDelete: () => void;
}) {
  return (
    <div className={`budget-card ${item.status}`}>
      <div className="budget-card-head">
        <div>
          <div className="budget-card-title">
            {item.is_total ? "月度总预算" : item.category}
          </div>
          <div className="budget-card-sub">
            {item.transaction_count} 笔支出 · 预算 ¥{item.amount_yuan}
          </div>
        </div>
        <span className={`budget-status-tag ${item.status}`}>
          {statusLabel[item.status] || item.status}
        </span>
      </div>
      <ProgressBar item={item} />
      <div className="budget-card-figures">
        <div>
          <span>已花</span>
          <strong>¥{item.spent.yuan_text}</strong>
        </div>
        <div>
          <span>{item.remaining.cents < 0 ? "超出" : "剩余"}</span>
          <strong className={item.remaining.cents < 0 ? "over-text" : ""}>
            ¥{Math.abs(item.remaining.yuan).toFixed(2)}
          </strong>
        </div>
      </div>
      <div className="budget-card-actions">
        <button className="row-btn" onClick={onEdit}>编辑</button>
        <button className="row-btn danger" onClick={onDelete}>删除</button>
      </div>
    </div>
  );
}

export default function BudgetView({ version }: { version: number }) {
  const [month, setMonth] = useState(currentMonth());
  const [status, setStatus] = useState<BudgetStatus | null>(null);
  const [draft, setDraft] = useState<BudgetDraft | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setStatus(await api.budgetStatus(month));
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [month]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const openCreate = (category = "") => {
    setEditingId(null);
    setDraft({ ...emptyDraft(month), category });
    setError(null);
  };

  const openEdit = (item: BudgetItemStatus) => {
    setEditingId(item.id);
    setDraft({
      month: item.budget_month,
      category: item.is_total ? "" : item.category,
      amount: item.amount_yuan,
    });
    setError(null);
  };

  const save = async () => {
    if (!draft) return;
    if (!String(draft.amount).trim()) {
      setError("预算金额不能为空。");
      return;
    }
    setSaving(true);
    try {
      await api.setBudget(draft);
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

  const remove = async (item: BudgetItemStatus) => {
    const label = item.is_total ? "月度总预算" : item.category;
    if (!window.confirm(`确定删除「${label}」的预算吗？\n账目数据不会受影响。`)) return;
    try {
      await api.deleteBudget(item.id);
      setError(null);
      await load();
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  const totalItem = status?.items.find((i) => i.is_total) ?? null;
  const categoryItems = status?.items.filter((i) => !i.is_total) ?? [];

  return (
    <div className="view-scroll">
      <div className="view-container">
        <div className="view-heading">
          <div>
            <h2>预算管理</h2>
            <p>设定月度目标，实时掌握每一分钱的去向</p>
          </div>
          <div className="budget-heading-actions">
            <input
              className="budget-month-input"
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
            />
            <button className="btn btn-primary" onClick={() => openCreate()}>
              ＋ 设置预算
            </button>
          </div>
        </div>

        {error && <div className="view-error-inline">{error}</div>}

        {status && !status.has_budget && (
          <div className="budget-empty-banner">
            还没有为 {status.month} 设置预算。设置后，小柴会根据真实账目自动计算使用情况。
          </div>
        )}

        {status && status.has_budget && !status.has_data && (
          <div className="budget-empty-banner">
            {status.month} 还没有账目记录，暂时无法评估预算执行情况。去「账本明细」记一笔吧。
          </div>
        )}

        {status && status.alert_count > 0 && (
          <div className="budget-alert-banner">
            有 {status.alert_count} 项预算已接近或超过设定额度，请留意下方标红项目。
          </div>
        )}

        {totalItem && (
          <section className="panel-card budget-total-card">
            <div className="budget-total-head">
              <div>
                <div className="budget-total-label">月度总预算 · {status?.month}</div>
                <div className="budget-total-amount">¥{totalItem.spent.yuan_text}</div>
                <div className="budget-total-sub">
                  共 {totalItem.transaction_count} 笔支出，预算 ¥{totalItem.amount_yuan}
                </div>
              </div>
              <div className="budget-total-right">
                <span className={`budget-status-tag ${totalItem.status}`}>
                  {statusLabel[totalItem.status]}
                </span>
                <div className={`budget-total-remaining ${totalItem.remaining.cents < 0 ? "over-text" : ""}`}>
                  {totalItem.remaining.cents < 0 ? "超出 " : "剩余 "}
                  ¥{Math.abs(totalItem.remaining.yuan).toFixed(2)}
                </div>
              </div>
            </div>
            <ProgressBar item={totalItem} />
            <div className="budget-total-actions">
              <button className="row-btn" onClick={() => openEdit(totalItem)}>编辑总预算</button>
              <button className="row-btn danger" onClick={() => void remove(totalItem)}>删除</button>
            </div>
          </section>
        )}

        <section className="panel-card">
          <div className="section-heading">
            <h3>分类预算</h3>
            <span>{categoryItems.length} 项</span>
          </div>
          {categoryItems.length > 0 ? (
            <div className="budget-grid">
              {categoryItems.map((item) => (
                <BudgetCard
                  key={item.id}
                  item={item}
                  onEdit={() => openEdit(item)}
                  onDelete={() => void remove(item)}
                />
              ))}
            </div>
          ) : (
            <div className="panel-empty">
              还没有分类预算。可以为餐饮、交通等常用分类单独设定额度。
            </div>
          )}
        </section>

        {status && status.unbudgeted_categories.length > 0 && (
          <section className="panel-card">
            <div className="section-heading">
              <h3>有支出但未设预算</h3>
              <span>点击快速设置</span>
            </div>
            <div className="unbudgeted-list">
              {status.unbudgeted_categories.map((c) => (
                <button
                  key={c.category}
                  className="unbudgeted-item"
                  onClick={() => openCreate(c.category)}
                  title={`为「${c.category}」设置预算`}
                >
                  <span>{c.category}</span>
                  <span>已花 ¥{c.spent.yuan_text}</span>
                  <span className="unbudgeted-plus">＋</span>
                </button>
              ))}
            </div>
          </section>
        )}
      </div>

      {draft && (
        <div className="modal-overlay" onClick={() => setDraft(null)}>
          <div className="modal ledger-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">
              {editingId !== null ? "修改预算" : "设置预算"}
            </div>
            <div className="form-grid">
              <label className="field">
                <span>月份</span>
                <input
                  type="month"
                  value={draft.month}
                  onChange={(e) => setDraft({ ...draft, month: e.target.value })}
                />
              </label>
              <label className="field">
                <span>分类</span>
                <input
                  value={draft.category}
                  placeholder="留空表示月度总预算"
                  onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                />
              </label>
              <label className="field field-wide">
                <span>预算金额（元）</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={draft.amount}
                  placeholder="0.00"
                  onChange={(e) => setDraft({ ...draft, amount: e.target.value })}
                />
              </label>
            </div>
            <div className="modal-hint">
              提示：留空分类即为整月总预算；同一月份同一分类重复设置会覆盖旧值。
            </div>
            {error && <div className="view-error-inline">{error}</div>}
            <div className="modal-actions">
              <button className="btn" onClick={() => setDraft(null)}>取消</button>
              <button className="btn btn-primary" disabled={saving} onClick={() => void save()}>
                {saving ? "保存中…" : "保存"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
