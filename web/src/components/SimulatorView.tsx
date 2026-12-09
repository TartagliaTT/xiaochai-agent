import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type {
  FinancialBaseline,
  FinancialProfile,
  SimulationDraft,
  SimulationResult,
  SimulationScenario,
} from "../types";

const emptyProfile = (): {
  current_savings: string | number;
  monthly_income: string | number;
  monthly_expense: string | number;
  minimum_cash_reserve: string | number;
} => ({
  current_savings: "",
  monthly_income: "",
  monthly_expense: "",
  minimum_cash_reserve: "",
});

const emptyDraft = (profile: ReturnType<typeof emptyProfile>): SimulationDraft => ({
  target_amount: "",
  months: "",
  current_savings: profile.current_savings,
  monthly_income: profile.monthly_income,
  monthly_expense: profile.monthly_expense,
  minimum_cash_reserve: profile.minimum_cash_reserve,
  other_goals_monthly: 0,
  expected_large_expense: 0,
});

const yuan = (value?: string | number) => String(value ?? "—");

export default function SimulatorView() {
  const [profile, setProfile] = useState(emptyProfile());
  const [profileLoaded, setProfileLoaded] = useState(false);
  const [baseline, setBaseline] = useState<FinancialBaseline | null>(null);
  const [draft, setDraft] = useState<SimulationDraft>(() => emptyDraft(emptyProfile()));
  const [result, setResult] = useState<SimulationResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [p, b] = await Promise.all([api.financialProfile(), api.financeBaseline()]);
      setBaseline(b);
      if (p.has_data) {
        const next = {
          current_savings: p.current_savings.yuan_text,
          monthly_income: p.monthly_income.yuan_text,
          monthly_expense: p.monthly_expense.yuan_text,
          minimum_cash_reserve: p.minimum_cash_reserve.yuan_text,
        };
        setProfile(next);
        setDraft((prev) => ({ ...prev, ...next }));
      }
      setProfileLoaded(true);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const saveProfile = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await api.saveFinancialProfile(profile);
      setNotice(saved.message || "财务资料已保存，下次模拟会自动带入。");
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setSaving(false);
    }
  };

  const useBaseline = () => {
    if (!baseline?.has_data) return;
    const next = {
      monthly_income: baseline.monthly_income.yuan_text,
      // 账本平均消费只作参考，明确提示用户核对，不直接当成必要支出
      monthly_expense: baseline.monthly_expense.yuan_text,
    };
    setProfile((prev) => ({ ...prev, ...next }));
    setDraft((prev) => ({ ...prev, ...next }));
    setNotice("已填入账本近 3 个月平均值，请核对后再保存——平均消费不等于必要支出。");
  };

  const updateDraft = (key: keyof SimulationDraft, value: string) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
    if (key in profile) {
      setProfile((prev) => ({ ...prev, [key]: value }));
    }
  };

  const run = async () => {
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.simulate(draft);
      setResult(res);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  };

  const m = result?.metrics;
  const inputs = result?.inputs;

  return (
    <div className="view-container">
      <div className="view-heading">
        <div>
          <h2>人生选择模拟</h2>
          <p className="view-subtitle">
            基于真实账本与你的财务资料，用确定性计算对比不同方案。所有金额由程序计算，小柴只做解释，不替你做决定。
          </p>
        </div>
      </div>

      {error && <div className="view-error-inline">{error}</div>}
      {notice && <div className="savings-note">{notice}</div>}

      <div className="sim-layout">
        <section className="panel-card">
          <div className="section-heading">
            <h3>财务资料</h3>
            <span className="sim-hint">保存后，对话与小柴模拟共用同一份资料</span>
          </div>

          {baseline && (
            <div className="sim-baseline">
              <span>
                账本近 {baseline.months} 个月平均：收入 ¥{baseline.monthly_income.yuan_text} · 支出 ¥
                {baseline.monthly_expense.yuan_text}
              </span>
              <button className="btn btn-small" disabled={!baseline.has_data} onClick={useBaseline}>
                填入参考值
              </button>
            </div>
          )}
          {baseline && <p className="sim-baseline-note">{baseline.note}</p>}

          <div className="form-grid">
            <label className="field">
              <span>当前储蓄（元）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={profile.current_savings}
                onChange={(e) => {
                  setProfile((p) => ({ ...p, current_savings: e.target.value }));
                  setDraft((d) => ({ ...d, current_savings: e.target.value }));
                }}
                placeholder="例如 5000"
              />
            </label>
            <label className="field">
              <span>每月可支配收入（元）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={profile.monthly_income}
                onChange={(e) => {
                  setProfile((p) => ({ ...p, monthly_income: e.target.value }));
                  setDraft((d) => ({ ...d, monthly_income: e.target.value }));
                }}
                placeholder="例如 3000"
              />
            </label>
            <label className="field">
              <span>每月必要支出（元）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={profile.monthly_expense}
                onChange={(e) => {
                  setProfile((p) => ({ ...p, monthly_expense: e.target.value }));
                  setDraft((d) => ({ ...d, monthly_expense: e.target.value }));
                }}
                placeholder="例如 1800"
              />
            </label>
            <label className="field">
              <span>最低现金余额（元，可选）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={profile.minimum_cash_reserve}
                onChange={(e) => {
                  setProfile((p) => ({ ...p, minimum_cash_reserve: e.target.value }));
                  setDraft((d) => ({ ...d, minimum_cash_reserve: e.target.value }));
                }}
                placeholder="应急资金，例如 1000"
              />
            </label>
          </div>
          <div className="budget-card-actions">
            <button className="btn" disabled={saving} onClick={() => void saveProfile()}>
              {saving ? "保存中…" : "保存资料"}
            </button>
            {profileLoaded && !notice && <span className="sim-hint">修改后记得保存</span>}
          </div>
        </section>

        <section className="panel-card">
          <div className="section-heading">
            <h3>模拟目标</h3>
            <span className="sim-hint">任意目标都可用，不限旅行</span>
          </div>
          <div className="form-grid">
            <label className="field">
              <span>目标名称（可选）</span>
              <input type="text" disabled value="通用目标模拟" placeholder="在聊天里可描述具体场景" />
            </label>
            <label className="field">
              <span>目标金额（元）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={draft.target_amount}
                onChange={(e) => updateDraft("target_amount", e.target.value)}
                placeholder="例如 8000"
              />
            </label>
            <label className="field">
              <span>完成期限（月）</span>
              <input
                type="number"
                min="1"
                step="1"
                value={draft.months}
                onChange={(e) => updateDraft("months", e.target.value)}
                placeholder="例如 6"
              />
            </label>
            <label className="field">
              <span>其他目标月预留（元，可选）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={draft.other_goals_monthly}
                onChange={(e) => updateDraft("other_goals_monthly", e.target.value)}
                placeholder="默认 0"
              />
            </label>
            <label className="field">
              <span>预期大额支出（元，可选）</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={draft.expected_large_expense}
                onChange={(e) => updateDraft("expected_large_expense", e.target.value)}
                placeholder="默认 0"
              />
            </label>
          </div>
          <div className="budget-card-actions">
            <button className="btn btn-primary" disabled={loading} onClick={() => void run()}>
              {loading ? "计算中…" : "开始模拟"}
            </button>
          </div>
          <p className="sim-baseline-note">
            财务参数默认沿用上方已填资料；如需临时用不同数字试算，直接改这里即可。
          </p>
        </section>
      </div>

      {result && result.status === "need_more_info" && (
        <section className="panel-card">
          <div className="section-heading"><h3>还缺一些信息</h3></div>
          <p className="sim-question">{result.clarification_question}</p>
        </section>
      )}

      {result && m && inputs && (
        <>
          <section className="panel-card">
            <div className="section-heading">
              <h3>计算结果</h3>
              <span className={`sim-status ${m.feasible ? "ok" : "gap"}`}>
                {m.feasible ? "基础情景可行" : "存在资金缺口"}
              </span>
            </div>
            <div className="savings-metrics">
              <div className="sim-metric">
                <span>每月可结余</span>
                <strong>¥{m.monthly_surplus.yuan_text}</strong>
              </div>
              <div className="sim-metric">
                <span>可用储蓄</span>
                <strong>¥{m.available_savings.yuan_text}</strong>
              </div>
              <div className="sim-metric">
                <span>资金缺口</span>
                <strong>¥{m.gap.yuan_text}</strong>
              </div>
              <div className="sim-metric">
                <span>每月需储蓄</span>
                <strong>¥{m.required_per_month.yuan_text}</strong>
              </div>
            </div>
            <p className="sim-verdict">{result.message}</p>
            {result.formula && (
              <div className="sim-formula">
                <div className="sim-formula-title">计算依据（可复算）</div>
                {Object.values(result.formula).map((line, i) => (
                  <div key={i}>{line}</div>
                ))}
              </div>
            )}
          </section>

          <section className="panel-card">
            <div className="section-heading"><h3>方案对比</h3></div>
            <div className="sim-scenarios">
              {(result.scenarios || []).map((s: SimulationScenario) => (
                <div className={`sim-scenario ${m.feasible && s.key === "A" ? "highlight" : ""}`} key={s.key}>
                  <div className="sim-scenario-head">
                    <span className="sim-scenario-key">方案 {s.key}</span>
                    <strong>{s.name}</strong>
                    <span className={`sim-tag ${s.feasible ? "ok" : "gap"}`}>
                      {s.feasible ? "可达成" : "需调整"}
                    </span>
                  </div>
                  <div className="sim-scenario-body">
                    <div>目标金额 ¥{s.target_amount.yuan_text}</div>
                    <div>期限 {s.months === null ? "—" : s.months} 个月</div>
                    <div>每月需存 ¥{s.monthly_required.yuan_text}</div>
                    <div>完成时资金 ¥{s.end_funds.yuan_text}</div>
                  </div>
                  <div className="sim-scenario-impact">{s.impact}</div>
                  <div className="sim-scenario-assumption">假设：{s.assumption}</div>
                </div>
              ))}
            </div>
          </section>

          <section className="panel-card">
            <div className="section-heading"><h3>假设与风险</h3></div>
            <div className="sim-notes">
              {(result.assumptions || []).map((line, i) => (
                <div key={`a${i}`}>· {line}</div>
              ))}
              {(result.risks || []).map((line, i) => (
                <div key={`r${i}`}>· {line}</div>
              ))}
            </div>
            <p className="sim-disclaimer">{result.disclaimer}</p>
          </section>
        </>
      )}
    </div>
  );
}
