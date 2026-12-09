import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type {
  CategoryStats,
  MonthlyTrend,
  SpendingInsights,
} from "../types";

export default function AnalyticsView({ version }: { version: number }) {
  const [trend, setTrend] = useState<MonthlyTrend | null>(null);
  const [stats, setStats] = useState<CategoryStats | null>(null);
  const [insights, setInsights] = useState<SpendingInsights | null>(null);
  const [scope, setScope] = useState<"all" | "month">("all");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const now = new Date();
      const monthStart = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-01`;
      const [t, s, i] = await Promise.all([
        api.monthlyTrend(6),
        scope === "month" ? api.categoryStats(monthStart) : api.categoryStats(),
        api.spendingInsights(),
      ]);
      setTrend(t);
      setStats(s);
      setInsights(i);
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [scope]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const maxMonthly = Math.max(
    ...(trend?.items ?? []).flatMap((i) => [i.income.cents, i.expense.cents]),
    1
  );
  const maxCategory = Math.max(...(stats?.items ?? []).map((i) => i.total.cents), 1);
  const topCategory = stats?.items?.[0];

  const habits = insights?.habits;
  const comparison = insights?.month_comparison;
  const anomalies = insights?.anomalies;
  const recommendations = insights?.recommendations ?? [];

  return (
    <div className="view-scroll">
      <div className="view-container">
        <div className="view-heading">
          <div>
            <h2>消费分析</h2>
            <p>基于真实账目的分类占比、趋势与智能解读</p>
          </div>
          <div className="scope-switch">
            <button
              className={scope === "all" ? "active" : ""}
              onClick={() => setScope("all")}
            >
              全部时间
            </button>
            <button
              className={scope === "month" ? "active" : ""}
              onClick={() => setScope("month")}
            >
              本月
            </button>
          </div>
        </div>

        {error && <div className="view-error-inline">{error}</div>}

        <section className="panel-card">
          <div className="panel-head">
            <h3>近 6 个月收支趋势</h3>
            <span className="chart-legend">
              <i className="legend-income" /> 收入
              <i className="legend-expense" /> 支出
            </span>
          </div>
          {trend && trend.items.some((i) => i.income.cents || i.expense.cents) ? (
            <div className="trend-chart">
              {trend.items.map((item) => (
                <div className="trend-group" key={item.month}>
                  <div className="trend-bars">
                    <div
                      className="trend-bar income"
                      style={{ height: `${Math.max((item.income.cents / maxMonthly) * 100, 2)}%` }}
                      title={`${item.month} 收入 ¥${item.income.yuan_text}`}
                    />
                    <div
                      className="trend-bar expense"
                      style={{ height: `${Math.max((item.expense.cents / maxMonthly) * 100, 2)}%` }}
                      title={`${item.month} 支出 ¥${item.expense.yuan_text}`}
                    />
                  </div>
                  <div className="trend-label">{item.month.slice(5)}月</div>
                </div>
              ))}
            </div>
          ) : (
            <div className="panel-empty">暂无趋势数据。</div>
          )}
        </section>

        <div className="overview-grid">
          <section className="panel-card">
            <div className="panel-head">
              <h3>分类支出</h3>
              <span className="panel-hint">合计 ¥{stats?.total.yuan_text ?? "0.00"}</span>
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
              <div className="panel-empty">这个范围内还没有支出记录。</div>
            )}
          </section>

          <section className="panel-card">
            <div className="panel-head">
              <h3>统计口径</h3>
            </div>
            <div className="insight-list">
              <div className="insight-item">
                <span className="insight-icon">◈</span>
                <div>
                  <strong>{topCategory ? `主要支出类别：${topCategory.category}` : "暂无支出类别"}</strong>
                  <p>
                    {topCategory
                      ? `累计 ¥${topCategory.total.yuan_text}，占总支出的 ${topCategory.percentage.toFixed(1)}%。`
                      : "记下第一笔支出后，这里会显示真实占比。"}
                  </p>
                </div>
              </div>
              <div className="insight-item">
                <span className="insight-icon">◷</span>
                <div>
                  <strong>上方图表范围</strong>
                  <p>
                    {scope === "month"
                      ? "分类支出仅统计本月；趋势图固定为近 6 个月。"
                      : "分类支出统计账本全部记录；趋势图为近 6 个月。"}
                    占比按金额计算，不含收入。
                  </p>
                </div>
              </div>
              <div className="insight-item">
                <span className="insight-icon">✦</span>
                <div>
                  <strong>智能解读口径</strong>
                  <p>下方四块解读始终基于全部真实账本，不随上方切换范围变化。</p>
                </div>
              </div>
            </div>
          </section>
        </div>

        {/* ---------- 智能解读 ---------- */}
        <div className="section-divider">
          <h2>智能解读</h2>
          <span>基于全部真实账本 · 数据不足时明确提示，不编造结论</span>
        </div>

        {insights && !insights.has_data ? (
          <section className="panel-card">
            <div className="panel-empty panel-empty-lg">
              账本还没有记录。先记下真实收支，小柴才能给出有依据的分析。
            </div>
          </section>
        ) : (
          <>
            <section className="panel-card">
              <div className="panel-head">
                <h3>消费习惯</h3>
                <span className="panel-hint">
                  支出样本 {habits?.sample_size ?? 0} 笔 · 判定门槛 {habits?.min_samples ?? 5} 笔
                </span>
              </div>
              {habits && !habits.has_enough_data && (
                <div className="insight-notice">{habits.reason}</div>
              )}
              {habits && habits.top_categories.length > 0 ? (
                <div className="habit-grid">
                  <div className="habit-col">
                    <h4>主要类别</h4>
                    <div className="habit-mini-list">
                      {habits.top_categories.map((item) => (
                        <div className="habit-mini-row" key={item.category}>
                          <span>{item.category}</span>
                          <strong>¥{item.spent.yuan_text}</strong>
                          <em>{item.percentage.toFixed(1)}%</em>
                        </div>
                      ))}
                    </div>
                    <p className="habit-foot">
                      平均每笔支出 ¥{habits.average_transaction.yuan_text}
                    </p>
                  </div>
                  <div className="habit-col">
                    <h4>周几分布</h4>
                    {habits.weekday_pattern.length > 0 ? (
                      <div className="habit-mini-list">
                        {habits.weekday_pattern.slice(0, 4).map((item) => (
                          <div className="habit-mini-row" key={item.weekday}>
                            <span>{item.weekday}</span>
                            <strong>{item.count} 笔</strong>
                            <em>¥{item.spent.yuan_text}</em>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="habit-foot">暂无可解析日期的支出。</p>
                    )}
                  </div>
                  <div className="habit-col">
                    <h4>高频商户</h4>
                    {habits.top_merchants.length > 0 ? (
                      <div className="habit-mini-list">
                        {habits.top_merchants.map((item) => (
                          <div className="habit-mini-row" key={item.merchant}>
                            <span>{item.merchant}</span>
                            <strong>{item.count} 笔</strong>
                            <em>¥{item.spent.yuan_text}</em>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="habit-foot">账本里还没有填写商户。</p>
                    )}
                  </div>
                </div>
              ) : (
                <div className="panel-empty">还没有支出数据可供分析。</div>
              )}
            </section>

            <div className="insight-grid">
              <section className="panel-card">
                <div className="panel-head">
                  <h3>月份对比</h3>
                  <span className="panel-hint">
                    {comparison?.previous_month} → {comparison?.current_month}
                  </span>
                </div>
                {comparison && !comparison.has_enough_data && (
                  <div className="insight-notice">{comparison.reason}</div>
                )}
                {comparison && (
                  <div className="compare-body">
                    <div className="compare-row">
                      <span>上月支出</span>
                      <strong>¥{comparison.previous.expense.yuan_text}</strong>
                    </div>
                    <div className="compare-row">
                      <span>本月支出</span>
                      <strong>¥{comparison.current.expense.yuan_text}</strong>
                    </div>
                    <div className="compare-row highlight">
                      <span>支出变化</span>
                      <strong>
                        {comparison.expense_change.cents > 0 ? "+" : ""}
                        ¥{comparison.expense_change.yuan_text}
                        <em>
                          {comparison.expense_change_percentage === null
                            ? "无法计算"
                            : `${comparison.expense_change_percentage > 0 ? "+" : ""}${comparison.expense_change_percentage.toFixed(1)}%`}
                        </em>
                      </strong>
                    </div>
                    {comparison.category_changes.length > 0 && (
                      <div className="compare-changes">
                        <h4>分类变化</h4>
                        {comparison.category_changes.slice(0, 4).map((item) => (
                          <div className="compare-change-row" key={item.category}>
                            <span>{item.category}</span>
                            <em>
                              {item.change_percentage === null
                                ? "新增/归零"
                                : `${item.change_percentage > 0 ? "+" : ""}${item.change_percentage.toFixed(1)}%`}
                            </em>
                            <strong>
                              {item.change.cents > 0 ? "+" : ""}¥{item.change.yuan_text}
                            </strong>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </section>

              <section className="panel-card">
                <div className="panel-head">
                  <h3>异常支出</h3>
                  <span className="panel-hint">
                    {anomalies?.items.length ?? 0} 笔待关注
                  </span>
                </div>
                {anomalies && !anomalies.has_enough_data && (
                  <div className="insight-notice">{anomalies.reason}</div>
                )}
                {anomalies && anomalies.items.length > 0 ? (
                  <div className="anomaly-list">
                    {anomalies.items.slice(0, 5).map((item) => (
                      <div className="anomaly-item" key={item.transaction.id}>
                        <div className="anomaly-item-head">
                          <strong>
                            {item.transaction.transaction_date} · {item.transaction.category}
                          </strong>
                          <span>¥{item.transaction.amount_yuan}</span>
                        </div>
                        <p>{item.reason}</p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="panel-empty">
                    {anomalies?.has_enough_data
                      ? "按当前阈值，未发现明显偏离同类均值的支出。"
                      : "样本不足，不判定异常。"}
                  </div>
                )}
                {anomalies && anomalies.analyzed_categories.length > 0 && (
                  <details className="anomaly-method">
                    <summary>判定口径与各类别样本</summary>
                    <p>{anomalies.method}</p>
                    {anomalies.analyzed_categories.map((item) => (
                      <div className="anomaly-method-row" key={item.category}>
                        <span>{item.category}</span>
                        <em>
                          {item.count} 笔 · {item.enough ? `阈值 ¥${item.threshold?.yuan_text}` : "样本不足"}
                        </em>
                      </div>
                    ))}
                  </details>
                )}
              </section>
            </div>

            <section className="panel-card">
              <div className="panel-head">
                <h3>优化建议</h3>
                <span className="panel-hint">每条建议都附真实数字依据</span>
              </div>
              {recommendations.length > 0 ? (
                <div className="recommend-list">
                  {recommendations.map((item) => (
                    <div className={`recommend-card level-${item.level}`} key={item.id}>
                      <div className="recommend-title">{item.title}</div>
                      <p className="recommend-message">{item.message}</p>
                      <ul className="recommend-evidence">
                        {item.evidence.map((line, index) => (
                          <li key={index}>{line}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="panel-empty">暂无建议。</div>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
