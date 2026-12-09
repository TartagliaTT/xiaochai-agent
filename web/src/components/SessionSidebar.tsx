import type { SessionSummary, ViewKey } from "../types";
import ShibaLogo from "./ShibaLogo";

const NAV_ITEMS: { key: ViewKey; label: string; icon: string }[] = [
  { key: "overview", label: "财务总览", icon: "◫" },
  { key: "ledger", label: "账本明细", icon: "☰" },
  { key: "analytics", label: "消费分析", icon: "◈" },
  { key: "budget", label: "预算管理", icon: "◎" },
  { key: "savings", label: "储蓄计划", icon: "◉" },
  { key: "simulation", label: "人生模拟", icon: "◇" },
  { key: "assistant", label: "AI 智能助手", icon: "✦" },
];

export default function SessionSidebar({
  sessions,
  activeId,
  view,
  onNavigate,
  onSelect,
  onNew,
  onDelete,
}: {
  sessions: SessionSummary[];
  activeId: string | null;
  view: ViewKey;
  onNavigate: (view: ViewKey) => void;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (id: string) => void;
}) {
  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div className="brand">
          <div className="brand-icon"><ShibaLogo /></div>
          <div>
            <div className="brand-name">小柴</div>
            <div className="brand-subtitle">XIAOCHAI · SMART FINANCE</div>
          </div>
        </div>
        <div className="brand-slogan">让每一笔收支，都清晰有数</div>
      </div>

      <div className="sidebar-section">
        <div className="sidebar-section-title">个人财务助手</div>
        <nav className="nav-list">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.key}
              className={`nav-item ${view === item.key ? "active" : ""}`}
              onClick={() => onNavigate(item.key)}
            >
              <span className="nav-icon">{item.icon}</span>
              <span>{item.label}</span>
              {view === item.key && <span className="nav-dot" />}
            </button>
          ))}
        </nav>
      </div>

      <div className="session-heading">
        <span className="sidebar-section-title">最近对话</span>
        <button className="new-session-btn" onClick={onNew}>
          ＋ 新建
        </button>
      </div>

      <div className="session-list">
        {sessions.length === 0 && (
          <div className="empty-hint">还没有对话，开启一次记账之旅吧</div>
        )}
        {sessions.map((s) => (
          <div
            key={s.task_id}
            className={`session-item ${s.task_id === activeId ? "active" : ""}`}
            onClick={() => onSelect(s.task_id)}
          >
            <div className="session-desc">
              {s.description || "新的对话"}
            </div>
            <div className="session-meta">
              <span>{s.message_count} 条消息</span>
              <button
                className="btn-icon"
                title="删除会话"
                onClick={(e) => {
                  e.stopPropagation();
                  if (confirm("确定删除这段对话吗？")) onDelete(s.task_id);
                }}
              >
                ×
              </button>
            </div>
          </div>
        ))}
      </div>

      <div className="sidebar-footer">
        <div className="footer-mark">✧</div>
        <div>
          <div className="footer-title">认真生活，理性规划</div>
          <div className="footer-subtitle">你的专属 AI 财务伙伴</div>
        </div>
      </div>
    </aside>
  );
}
