import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { CategoryStats, FinancialAdvice, FinanceSummary, ViewKey } from "../types";

export default function OverviewView({
  version,
  onNavigate,
}: {
  version: number;
  onNavigate: (view: ViewKey) => void;
}) {
  const [summary, setSummary] = useState<FinanceSummary | null>(null);
  const [stats, setStats] = useState<CategoryStats | null>(null);
  const [advice, setAdvice] = useState<FinancialAdvice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, c, a] = await Promise.all([
        api.financeSummary(6),
        api.categoryStats(),
        api.financialAdvice(),
      ]);
      setSummary(s);
      setStats(c);
      setAdvice(a);
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, version]);

  if (loading && !summary) {
    return <div className="view-loading">正在整理你的账本…</div>;
  }

  if (error) {
    return (
      <div className="view-error">
        <div>读取账本失败：{error}</div>
        <button className="btn btn-primary" onClick={() => void load()}>
          重试
        </button>
      </div>
    );
  }

  if (!summary) return null;

  const maxCategory = Math.max(...(stats?.items ?? []).map((i) => i.total.cents), 1);

  return (
    <div className="view-scroll">
      <div className="view-container">
        <div className="view-heading">
          <div>
            <h2>财务总览</h2>
            <p>所有数字都来自你的真实账本，共 {summary.transaction_count} 笔记录</p>
          </div>
          <div className="view-heading-actions">
            <button className="btn" onClick={() => onNavigate("ledger")}>
              查看账本
            </button>
            <button className="btn btn-primary" onClick={() => onNavigate("assistant")}>
              记一笔
            </button>
          </div>
        </div>

        <div className="stat-grid">
          <div className="stat-card stat-income">
            <div className="stat-label">累计收入</div>
            <div className="stat-value">¥{summary.total_income.yuan_text}</div>
            <div className="stat-foot">历史全部收入</div>
          </div>
          <div className="stat-card stat-expense">
            <div className="stat-label">累计净支出</div>
            <div className="stat-value">¥{summary.total_expense.yuan_text}</div>
            <div className="stat-foot">支出 − 已退款</div>
          </div>
          <div className="stat-card stat-balance">
            <div className="stat-label">当前结余</div>
            <div className="stat-value">¥{summary.balance.yuan_text}</div>
            <div className="stat-foot">收入 − 支出</div>
          </div>
          <div className="stat-card stat-month">
            <div className="stat-label">本月结余 · {summary.month_label}</div>
            <div className="stat-value">¥{summary.month_balance.yuan_text}</div>
            <div className="stat-foot">
              收入 ¥{summary.month_income.yuan_text} · 支出 ¥{summary.month_expense.yuan_text}
            </div>
          </div>
        </div>

        {advice && (
          <section className="panel-card advice-panel">
            <div className="panel-head">
              <h3>小柴综合建议</h3>
              <span className="panel-hint">
                {advice.has_data ? `基于真实账本 · ${advice.month}` : "账本数据不足"}
              </span>
            </div>
            {advice.items.length > 0 ? (
              <div className="advice-list">
                {advice.items.map((item) => (
                  <div className={`advice-item advice-${item.priority}`} key={item.id}>
                    <div className="advice-item-head">
                      <span className="advice-priority">
                        {item.priority === "critical"
                          ? "需关注"
                          : item.priority === "attention"
                            ? "提醒"
                            : item.priority === "positive"
                              ? "良好"
                              : "提示"}
                      </span>
                      <span className="advice-title">{item.title}</span>
                    </div>
                    <p className="advice-message">{item.message}</p>
                    <ul className="advice-evidence">
                      {item.evidence.map((line, idx) => (
                        <li key={idx}>{line}</li>
                      ))}
                    </ul>
                    {item.action && (
                      <div className="advice-action">→ {item.action}</div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <div className="panel-empty">暂无可给出的建议。</div>
            )}
          </section>
        )}

        <div className="overview-grid">
          <section className="panel-card">
            <div className="panel-head">
              <h3>支出分类占比</h3>
              <span className="panel-hint">累计数据</span>
            </div>
            {stats && stats.items.length > 0 ? (
              <div className="category-bars">
                {stats.items.map((item) => (
                  <div className="category-row" key={item.category}>
                    <div className="category-row-head">
                      <span className="category-name">{item.category}</span>
                      <span className="category-value">
                        ¥{item.total.yuan_text}
                        <em>{item.percentage.toFixed(1)}%</em>
                      </span>
                    </div>
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{ width: `${(item.total.cents / maxCategory) * 100}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="panel-empty">还没有支出记录，记一笔后这里会自动生成。</div>
            )}
          </section>

          <section className="panel-card">
            <div className="panel-head">
              <h3>最近交易</h3>
              <button className="link-btn" onClick={() => onNavigate("ledger")}>
                全部明细 →
              </button>
            </div>
            {summary.recent_transactions.length > 0 ? (
              <div className="recent-list">
                {summary.recent_transactions.map((tx) => (
                  <div className="recent-item" key={tx.id}>
                    <div className={`recent-sign ${tx.transaction_type === "收入" ? "plus" : "minus"}`}>
                      {tx.transaction_type === "收入" ? "+" : "−"}
                    </div>
                    <div className="recent-info">
                      <div className="recent-title">
                        {tx.category}
                        {tx.merchant && <span className="recent-merchant"> · {tx.merchant}</span>}
                      </div>
                      <div className="recent-meta">
                        {tx.transaction_date}
                        {tx.note && ` · ${tx.note}`}
                      </div>
                    </div>
                    <div className={`recent-amount ${tx.transaction_type === "收入" ? "plus" : "minus"}`}>
                      ¥{tx.amount_yuan}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="panel-empty">账本还是空的，去和小柴说一笔吧。</div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
