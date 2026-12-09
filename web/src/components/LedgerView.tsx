import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type {
  ReceiptRecognition,
  TransactionDraft,
  TransactionList,
} from "../types";

const PAGE_SIZE = 20;

const todayText = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()
  ).padStart(2, "0")}`;
};

const emptyDraft = (): TransactionDraft => ({
  transaction_type: "支出",
  amount: "",
  category: "",
  transaction_date: todayText(),
  merchant: "",
  note: "",
});

type Filters = {
  transaction_type: string;
  category: string;
  date_from: string;
  date_to: string;
  keyword: string;
};

const emptyFilters = (): Filters => ({
  transaction_type: "",
  category: "",
  date_from: "",
  date_to: "",
  keyword: "",
});

export default function LedgerView({
  version,
  onChange,
}: {
  version: number;
  onChange: () => void;
}) {
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [applied, setApplied] = useState<Filters>(emptyFilters);
  const [data, setData] = useState<TransactionList | null>(null);
  const [categories, setCategories] = useState<string[]>([]);
  const [page, setPage] = useState(0);
  const [draft, setDraft] = useState<TransactionDraft | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [ocrOpen, setOcrOpen] = useState(false);
  const [ocrFile, setOcrFile] = useState<File | null>(null);
  const [ocrResult, setOcrResult] = useState<ReceiptRecognition | null>(null);
  const [ocrDraft, setOcrDraft] = useState<TransactionDraft | null>(null);
  const [ocrLoading, setOcrLoading] = useState(false);
  const [ocrSaving, setOcrSaving] = useState(false);
  const [ocrError, setOcrError] = useState<string | null>(null);
  const [ocrRelatedId, setOcrRelatedId] = useState<string>("");

  const load = useCallback(async () => {
    try {
      const result = await api.financeTransactions({
        ...applied,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      });
      setData(result);
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [applied, page]);

  useEffect(() => {
    void load();
  }, [load, version]);

  useEffect(() => {
    api.financeCategories()
      .then((res) => {
        const names = Array.from(new Set(res.items.map((i) => i.category)));
        setCategories(names);
      })
      .catch(() => setCategories([]));
  }, [version]);

  const applyFilters = () => {
    setPage(0);
    setApplied({ ...filters });
  };

  const resetFilters = () => {
    setFilters(emptyFilters());
    setApplied(emptyFilters());
    setPage(0);
  };

  const openCreate = () => {
    setEditingId(null);
    setDraft(emptyDraft());
    setError(null);
  };

  const openEdit = (tx: TransactionList["items"][number]) => {
    setEditingId(tx.id);
    setDraft({
      transaction_type: tx.transaction_type,
      amount: tx.amount_yuan,
      category: tx.category,
      transaction_date: tx.transaction_date,
      merchant: tx.merchant,
      note: tx.note,
    });
    setError(null);
  };

  const save = async () => {
    if (!draft) return;
    if (!String(draft.amount).trim() || !draft.category.trim()) {
      setError("金额和分类不能为空。");
      return;
    }
    setSaving(true);
    try {
      if (editingId !== null) {
        await api.updateTransaction(editingId, draft);
      } else {
        await api.createTransaction(draft);
      }
      setDraft(null);
      setEditingId(null);
      setError(null);
      onChange();
      await load();
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setSaving(false);
    }
  };

  const openOcr = () => {
    setOcrOpen(true);
    setOcrFile(null);
    setOcrResult(null);
    setOcrDraft(null);
    setOcrError(null);
  };

  const uploadOcr = async (file: File) => {
    setOcrFile(file);
    setOcrLoading(true);
    setOcrResult(null);
    setOcrDraft(null);
    setOcrError(null);
    setOcrRelatedId("");
    try {
      const result = await api.recognizeReceipt(file);
      setOcrResult(result);
      if (result.candidate) {
        setOcrDraft({
          transaction_type: result.candidate.transaction_type as "收入" | "支出",
          amount: result.candidate.amount,
          category: result.candidate.category,
          transaction_date: result.candidate.transaction_date,
          merchant: result.candidate.merchant,
          note: result.candidate.note,
          direction: result.candidate.direction,
          transaction_status: result.candidate.transaction_status,
          order_id: result.candidate.order_id,
        });
        // 已退款支出：默认选中匹配度最高的原交易候选
        const refundCands = result.refund_candidates ?? [];
        if (result.refund_type === "expense_refunded" && refundCands.length > 0) {
          setOcrRelatedId(String(refundCands[0].id));
        }
      }
    } catch (e: any) {
      setOcrError(String(e?.message || e));
    } finally {
      setOcrLoading(false);
    }
  };

  const confirmOcr = async () => {
    if (!ocrDraft) return;

    // 退款类（已退款支出 / 商家退款所得）：按用户规则不入账，直接关闭并提示。
    if (ocrResult?.skip_recommended) {
      setOcrOpen(false);
      setOcrFile(null);
      setOcrResult(null);
      setOcrDraft(null);
      setOcrRelatedId("");
      setOcrError(null);
      window.alert(ocrResult?.skip_reason || "这笔是退款相关流水，已按你的规则跳过，未写入账本。");
      return;
    }

    if (!String(ocrDraft.amount).trim() || !ocrDraft.category.trim()) {
      setOcrError("请补全金额和分类后再入账。");
      return;
    }
    // 若图片判定为退款但用户手动改成了普通账目，关联信息不再适用
    const finalDraft = { ...ocrDraft };
    if (finalDraft.direction === "refund") {
      if (!ocrRelatedId) {
        setOcrError("退款记录需要关联一笔原交易，请选择后再入账。");
        return;
      }
      finalDraft.related_transaction_id = ocrRelatedId;
    } else {
      delete finalDraft.related_transaction_id;
      delete finalDraft.transaction_status;
      delete finalDraft.direction;
    }

    const duplicate = ocrResult?.duplicate;
    if (duplicate && duplicate.risk !== "none") {
      const label = duplicate.risk === "high" ? "高" : "中";
      const ok = window.confirm(
        `小柴检测到可能的重复记账（${label}风险）：\n${duplicate.reason}\n\n确认仍要入账吗？`
      );
      if (!ok) return;
    }
    setOcrSaving(true);
    try {
      await api.createTransaction(finalDraft);
      setOcrOpen(false);
      setOcrFile(null);
      setOcrResult(null);
      setOcrDraft(null);
      setOcrRelatedId("");
      setOcrError(null);
      onChange();
      await load();
    } catch (e: any) {
      setOcrError(String(e?.message || e));
    } finally {
      setOcrSaving(false);
    }
  };

  const remove = async (id: number, label: string) => {
    if (!window.confirm(`确定删除这笔账目吗？\n${label}\n删除后无法恢复。`)) return;
    try {
      await api.deleteTransaction(id);
      setError(null);
      onChange();
      await load();
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <div className="view-scroll">
      <div className="view-container">
        <div className="view-heading">
          <div>
            <h2>账本明细</h2>
            <p>共 {data?.total ?? 0} 笔记录 · 数据实时来自 SQLite 账本</p>
          </div>
          <div className="view-heading-actions">
            <button className="btn" onClick={openOcr}>
              拍照记账
            </button>
            <button className="btn btn-primary" onClick={openCreate}>
              ＋ 新增账目
            </button>
          </div>
        </div>

        {error && <div className="view-error-inline">{error}</div>}

        <section className="panel-card filter-card">
          <div className="filter-grid">
            <label className="field">
              <span>收支类型</span>
              <select
                value={filters.transaction_type}
                onChange={(e) => setFilters({ ...filters, transaction_type: e.target.value })}
              >
                <option value="">全部</option>
                <option value="支出">支出</option>
                <option value="收入">收入</option>
              </select>
            </label>
            <label className="field">
              <span>分类</span>
              <input
                list="ledger-categories"
                value={filters.category}
                placeholder="全部"
                onChange={(e) => setFilters({ ...filters, category: e.target.value })}
              />
              <datalist id="ledger-categories">
                {categories.map((c) => (
                  <option key={c} value={c} />
                ))}
              </datalist>
            </label>
            <label className="field">
              <span>开始日期</span>
              <input
                type="date"
                value={filters.date_from}
                onChange={(e) => setFilters({ ...filters, date_from: e.target.value })}
              />
            </label>
            <label className="field">
              <span>结束日期</span>
              <input
                type="date"
                value={filters.date_to}
                onChange={(e) => setFilters({ ...filters, date_to: e.target.value })}
              />
            </label>
            <label className="field field-wide">
              <span>关键词（商户 / 备注 / 分类）</span>
              <input
                value={filters.keyword}
                placeholder="搜索账目"
                onChange={(e) => setFilters({ ...filters, keyword: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Enter") applyFilters();
                }}
              />
            </label>
          </div>
          <div className="filter-actions">
            <button className="btn btn-primary" onClick={applyFilters}>
              筛选
            </button>
            <button className="btn" onClick={resetFilters}>
              重置
            </button>
          </div>
        </section>

        <section className="panel-card table-card">
          {data && data.items.length > 0 ? (
            <div className="table-wrap">
              <table className="ledger-table">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>类型</th>
                    <th>分类</th>
                    <th>商户</th>
                    <th>备注</th>
                    <th className="amount-col">金额</th>
                    <th className="action-col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((tx) => (
                    <tr key={tx.id}>
                      <td className="date-col">{tx.transaction_date}</td>
                      <td>
                        <span className={`type-tag ${tx.transaction_type === "收入" ? "income" : "expense"}`}>
                          {tx.transaction_type}
                        </span>
                      </td>
                      <td>{tx.category}</td>
                      <td className="muted-cell">{tx.merchant || "—"}</td>
                      <td className="muted-cell">{tx.note || "—"}</td>
                      <td className={`amount-col amount ${tx.transaction_type === "收入" ? "plus" : "minus"}`}>
                        {tx.transaction_type === "收入" ? "+" : "−"}¥{tx.amount_yuan}
                      </td>
                      <td className="action-col">
                        <button className="row-btn" onClick={() => openEdit(tx)}>
                          编辑
                        </button>
                        <button
                          className="row-btn danger"
                          onClick={() =>
                            void remove(tx.id, `${tx.transaction_date} ${tx.category} ¥${tx.amount_yuan}`)
                          }
                        >
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="panel-empty">没有符合条件的账目。</div>
          )}

          {data && data.total > PAGE_SIZE && (
            <div className="pagination">
              <button className="btn" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
                上一页
              </button>
              <span>
                第 {page + 1} / {totalPages} 页
              </span>
              <button
                className="btn"
                disabled={page + 1 >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                下一页
              </button>
            </div>
          )}
        </section>
      </div>

      {draft && (
        <div className="modal-overlay" onClick={() => setDraft(null)}>
          <div className="modal ledger-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">{editingId !== null ? "修改账目" : "新增账目"}</div>
            <div className="form-grid">
              <label className="field">
                <span>收支类型</span>
                <select
                  value={draft.transaction_type}
                  onChange={(e) =>
                    setDraft({ ...draft, transaction_type: e.target.value as "收入" | "支出" })
                  }
                >
                  <option value="支出">支出</option>
                  <option value="收入">收入</option>
                </select>
              </label>
              <label className="field">
                <span>金额（元）</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={draft.amount}
                  placeholder="0.00"
                  onChange={(e) => setDraft({ ...draft, amount: e.target.value })}
                />
              </label>
              <label className="field">
                <span>分类</span>
                <input
                  list="modal-categories"
                  value={draft.category}
                  placeholder="例如：餐饮"
                  onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                />
                <datalist id="modal-categories">
                  {categories.map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </label>
              <label className="field">
                <span>日期</span>
                <input
                  type="date"
                  value={draft.transaction_date}
                  onChange={(e) => setDraft({ ...draft, transaction_date: e.target.value })}
                />
              </label>
              <label className="field field-wide">
                <span>商户</span>
                <input
                  value={draft.merchant ?? ""}
                  placeholder="可选"
                  onChange={(e) => setDraft({ ...draft, merchant: e.target.value })}
                />
              </label>
              <label className="field field-wide">
                <span>备注</span>
                <textarea
                  rows={2}
                  value={draft.note ?? ""}
                  placeholder="可选"
                  onChange={(e) => setDraft({ ...draft, note: e.target.value })}
                />
              </label>
            </div>
            {error && <div className="view-error-inline">{error}</div>}
            <div className="modal-actions">
              <button className="btn" onClick={() => setDraft(null)}>
                取消
              </button>
              <button className="btn btn-primary" disabled={saving} onClick={() => void save()}>
                {saving ? "保存中…" : "保存"}
              </button>
            </div>
          </div>
        </div>
      )}

      {ocrOpen && (
        <div className="modal-overlay" onClick={() => setOcrOpen(false)}>
          <div className="modal ledger-modal ocr-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">拍照记账 · 图片识别</div>
            <div className="ocr-upload">
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void uploadOcr(file);
                }}
              />
              {ocrFile && <div className="ocr-file-name">已选择：{ocrFile.name}</div>}
            </div>

            {ocrLoading && <div className="ocr-loading">正在识别图片…</div>}
            {ocrError && <div className="view-error-inline">{ocrError}</div>}

            {ocrResult && (
              <>
                <div className="ocr-meta">
                  <span>识别置信度：{Math.round(ocrResult.confidence * 100)}%</span>
                  {ocrResult.raw_text && (
                    <span className="ocr-raw-text">图片文字：{ocrResult.raw_text}</span>
                  )}
                </div>

                {ocrResult.refund_type === "expense_refunded" && (
                  <div className="ocr-skip-banner">
                    <strong>识别为「已退款的支出」</strong>
                    <div>{ocrResult.skip_reason}</div>
                  </div>
                )}
                {ocrResult.refund_type === "refund_income" && (
                  <div className="ocr-skip-banner">
                    <strong>识别为「商家退款所得」</strong>
                    <div>{ocrResult.skip_reason}</div>
                  </div>
                )}

                {ocrResult.duplicate.risk !== "none" && (
                  <div className={`ocr-duplicate ocr-dup-${ocrResult.duplicate.risk}`}>
                    <strong>重复记账风险</strong>
                    <div>{ocrResult.duplicate.reason}</div>
                    {[
                      ...ocrResult.duplicate.exact_matches,
                      ...ocrResult.duplicate.near_matches,
                    ].map((m) => (
                      <div key={m.id} className="ocr-dup-row">
                        #{m.id} · {m.transaction_date} · {m.category} · ¥{m.amount_yuan}
                        {m.merchant && ` · ${m.merchant}`}
                      </div>
                    ))}
                  </div>
                )}

                {ocrDraft ? (
                  <>
                    <div className="form-grid">
                      <label className="field">
                        <span>收支类型</span>
                        <select
                          value={ocrDraft.transaction_type}
                          onChange={(e) =>
                            setOcrDraft({
                              ...ocrDraft,
                              transaction_type: e.target.value as "收入" | "支出",
                            })
                          }
                        >
                          <option value="支出">支出</option>
                          <option value="收入">收入</option>
                        </select>
                      </label>
                      <label className="field">
                        <span>金额（元）</span>
                        <input
                          type="number"
                          step="0.01"
                          min="0.01"
                          value={ocrDraft.amount}
                          onChange={(e) =>
                            setOcrDraft({ ...ocrDraft, amount: e.target.value })
                          }
                        />
                      </label>
                      <label className="field">
                        <span>分类</span>
                        <input
                          list="ocr-categories"
                          value={ocrDraft.category}
                          onChange={(e) =>
                            setOcrDraft({ ...ocrDraft, category: e.target.value })
                          }
                        />
                        <datalist id="ocr-categories">
                          {categories.map((c) => (
                            <option key={c} value={c} />
                          ))}
                        </datalist>
                      </label>
                      <label className="field">
                        <span>日期</span>
                        <input
                          type="date"
                          value={ocrDraft.transaction_date}
                          onChange={(e) =>
                            setOcrDraft({ ...ocrDraft, transaction_date: e.target.value })
                          }
                        />
                      </label>
                      <label className="field field-wide">
                        <span>商户</span>
                        <input
                          value={ocrDraft.merchant ?? ""}
                          onChange={(e) =>
                            setOcrDraft({ ...ocrDraft, merchant: e.target.value })
                          }
                        />
                      </label>
                      <label className="field field-wide">
                        <span>备注</span>
                        <textarea
                          rows={2}
                          value={ocrDraft.note ?? ""}
                          onChange={(e) =>
                            setOcrDraft({ ...ocrDraft, note: e.target.value })
                          }
                        />
                      </label>
                    </div>
                    <div className="ocr-hint">
                      {ocrResult?.skip_recommended
                        ? "这笔按你的退款规则不会写入账本。若识别有误，可关闭后手动记账。"
                        : "识别结果仅供核对，逐项确认后才会写入账本。"}
                    </div>
                    <div className="modal-actions">
                      <button className="btn" onClick={() => setOcrOpen(false)}>
                        取消
                      </button>
                      <button
                        className={`btn ${ocrResult?.skip_recommended ? "btn-warning" : "btn-primary"}`}
                        disabled={ocrSaving}
                        onClick={() => void confirmOcr()}
                      >
                        {ocrResult?.skip_recommended
                          ? "确认跳过（不入账）"
                          : ocrSaving
                            ? "入账中…"
                            : "确认入账"}
                      </button>
                    </div>
                  </>
                ) : (
                  <div className="panel-empty">
                    没有识别到明确金额，小柴不会猜测。请换一张更清晰的图片，或手动新增账目。
                  </div>
                )}
              </>
            )}

            {!ocrResult && !ocrLoading && (
              <div className="ocr-hint">
                支持 JPG / PNG / WebP，最大 10 MB。识别后需你确认才会入账。
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
