"""小柴账本数据访问层：SQLite 唯一读写入口。

设计约束：
- 金额在库内一律以「分」（INTEGER）存储，对外同时提供元数值与精确字符串。
- 只在已有 schema 上做 CREATE TABLE IF NOT EXISTS，绝不重建表、不删数据。
- 所有写操作在此层完成参数校验，API 与 Agent 工具共用同一套规则。
- 每次调用使用独立 sqlite3 连接，避免跨线程共享连接。
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Optional

from utils.path import get_project_root

MAX_TEXT_LENGTH = 200
VALID_TYPES = ("收入", "支出")

# 账务语义：direction 用英文枚举，transaction_status 遵循 spec 4.3.1
VALID_DIRECTIONS = ("income", "expense", "refund", "transfer")
VALID_STATUSES = (
    "paid",
    "refunded_full",
    "refunded_partial",
    "refund_pending",
    "closed",
    "failed",
    "unknown",
)
# 只有这两个状态代表「已成功退款」，参与净支出冲减（spec 4.3.3）
SUCCESS_REFUND_STATUSES = ("refunded_full", "refunded_partial")

# 预算：月度总预算在库内用保留分类值表示，避免与真实消费分类混淆
BUDGET_TOTAL_CATEGORY = "__TOTAL__"
BUDGET_WARNING_RATIO = 0.8


class FinanceValidationError(ValueError):
    """账本参数校验失败。"""


def get_db_path() -> Path:
    """返回账本数据库路径（data/finance.sqlite）。"""
    data_dir = get_project_root() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "finance.sqlite"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(get_db_path()), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


# 退款/账务语义字段的增量迁移定义：(列名, 列定义)。
# 历史行自动获得合理默认值：普通账目 = expense / paid / confirmed。
_TRANSACTION_NEW_COLUMNS: tuple[tuple[str, str], ...] = (
    ("direction", "TEXT NOT NULL DEFAULT 'expense'"),
    ("transaction_status", "TEXT NOT NULL DEFAULT 'paid'"),
    ("related_transaction_id", "TEXT"),
    ("order_id", "TEXT DEFAULT ''"),
    ("source_type", "TEXT DEFAULT 'manual'"),
    ("review_status", "TEXT NOT NULL DEFAULT 'confirmed'"),
    ("confidence", "REAL"),
    ("updated_at", "TEXT"),
)


def _migrate_transaction_columns(conn: sqlite3.Connection) -> None:
    """对已存在的 transactions 表增量补列，幂等且零数据丢失。

    用 PRAGMA 读取现有列，只 ADD 缺失的列；已有列一律不动。
    新列均带默认值，历史行升级后语义为「支出 / 支付成功 / 已确认」。
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(transactions)").fetchall()}
    for name, definition in _TRANSACTION_NEW_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE transactions ADD COLUMN {name} {definition}")
    conn.commit()


def init_database(conn: sqlite3.Connection) -> None:
    """确保表与索引存在（幂等，不触碰已有数据）。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_type TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            category TEXT NOT NULL,
            transaction_date TEXT NOT NULL,
            merchant TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    # 退款/账务语义字段：增量迁移，历史行自动归入「支出 / paid / confirmed」。
    # 只用 ALTER TABLE ADD COLUMN，绝不重建表或清理数据。
    _migrate_transaction_columns(conn)
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_transactions_date
        ON transactions(transaction_date)
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_transactions_related
        ON transactions(related_transaction_id)
        """
    )
    # 预算表：每月每分类唯一一条；总预算用 BUDGET_TOTAL_CATEGORY 表示。
    # only CREATE IF NOT EXISTS —— 绝不重建或清理已有 transactions 数据。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            budget_month TEXT NOT NULL,
            category TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(budget_month, category)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_budgets_month
        ON budgets(budget_month)
        """
    )
    # 储蓄目标与存入流水：已存金额由流水实时汇总，不做手工累计字段。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS savings_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            target_cents INTEGER NOT NULL CHECK(target_cents > 0),
            target_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS savings_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            record_date TEXT NOT NULL,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (goal_id) REFERENCES savings_goals(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_savings_records_goal
        ON savings_records(goal_id)
        """
    )
    # 人生模拟财务资料：单用户本地 profile，金额按分存储；记录来源与更新时间，
    # 防止过期数据被当成实时余额（spec 7.3）。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS financial_profiles (
            user_id TEXT PRIMARY KEY,
            current_savings_cents INTEGER NOT NULL DEFAULT 0,
            monthly_income_cents INTEGER NOT NULL DEFAULT 0,
            monthly_expense_cents INTEGER NOT NULL DEFAULT 0,
            minimum_cash_reserve_cents INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


def normalise_type(value: Any) -> str:
    """将收支类型归一为「收入」/「支出」。"""
    text = str(value or "").strip().lower()
    mapping = {
        "收入": "收入",
        "支出": "支出",
        "income": "收入",
        "expense": "支出",
        "in": "收入",
        "out": "支出",
    }
    result = mapping.get(text)
    if not result:
        raise FinanceValidationError("收支类型不正确，请填写收入或支出。")
    return result


def normalise_direction(value: Any, *, transaction_type: str = "支出") -> str:
    """归一 direction。兼容中文/常见别名；空值按 transaction_type 推断。"""
    text = str(value or "").strip().lower()
    mapping = {
        "income": "income",
        "expense": "expense",
        "refund": "refund",
        "transfer": "transfer",
        "收入": "income",
        "支出": "expense",
        "退款": "refund",
        "转账": "transfer",
        "in": "income",
        "out": "expense",
    }
    if not text:
        return "income" if transaction_type == "收入" else "expense"
    result = mapping.get(text)
    if not result:
        raise FinanceValidationError("direction 只能是 income / expense / refund / transfer。")
    return result


def normalise_status(value: Any) -> str:
    """归一交易状态；空值按 paid 处理。"""
    text = str(value or "").strip().lower()
    if not text:
        return "paid"
    if text not in VALID_STATUSES:
        raise FinanceValidationError(
            "交易状态不合法，应为 paid / refunded_full / refunded_partial / "
            "refund_pending / closed / failed / unknown。"
        )
    return text


def is_success_refund(status: str) -> bool:
    """是否属于已成功退款（参与净支出冲减）。"""
    return status in SUCCESS_REFUND_STATUSES


def to_cents(value: Any) -> int:
    """将金额（元）转为分，严格校验精度与正数。"""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise FinanceValidationError("金额无效，请提供大于 0 的数字。")
    if not amount.is_finite() or amount <= 0:
        raise FinanceValidationError("金额必须大于 0。")
    if amount.as_tuple().exponent < -2:
        raise FinanceValidationError("金额最多精确到分。")
    cents = int(amount.quantize(Decimal("0.01")) * 100)
    if cents <= 0:
        raise FinanceValidationError("金额至少为 0.01 元。")
    return cents


def normalise_date(value: Any, *, default_today: bool = True) -> str:
    """校验并返回 ISO 日期；空值按今天处理（可关闭）。"""
    text = str(value or "").strip()
    if not text:
        if default_today:
            return date.today().isoformat()
        raise FinanceValidationError("交易日期不能为空。")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise FinanceValidationError("日期格式不正确，请使用 YYYY-MM-DD。")


def _text(value: Any, field: str, *, required: bool = False) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise FinanceValidationError(f"{field}不能为空。")
    if len(result) > MAX_TEXT_LENGTH:
        raise FinanceValidationError(f"{field}不能超过 {MAX_TEXT_LENGTH} 个字符。")
    return result


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    cents = int(row["amount_cents"])
    keys = row.keys()
    direction = (row["direction"] if "direction" in keys else None) or (
        "income" if row["transaction_type"] == "收入" else "expense"
    )
    status = (row["transaction_status"] if "transaction_status" in keys else None) or "paid"
    related = (row["related_transaction_id"] if "related_transaction_id" in keys else None) or ""
    order_id = (row["order_id"] if "order_id" in keys else None) or ""
    source_type = (row["source_type"] if "source_type" in keys else None) or "manual"
    review_status = (row["review_status"] if "review_status" in keys else None) or "confirmed"
    confidence = row["confidence"] if "confidence" in keys else None
    updated_at = (row["updated_at"] if "updated_at" in keys else None) or ""
    return {
        "id": row["id"],
        "transaction_type": row["transaction_type"],
        "amount_cents": cents,
        "amount": float(Decimal(cents) / 100),
        "amount_yuan": f"{Decimal(cents) / 100:.2f}",
        "category": row["category"],
        "transaction_date": row["transaction_date"],
        "merchant": row["merchant"] or "",
        "note": row["note"] or "",
        "direction": direction,
        "transaction_status": status,
        "related_transaction_id": related,
        "order_id": order_id,
        "source_type": source_type,
        "review_status": review_status,
        "confidence": float(confidence) if confidence is not None else None,
        "updated_at": updated_at,
        "created_at": row["created_at"],
    }


def _money(cents: int) -> dict[str, Any]:
    return {
        "cents": cents,
        "yuan": float(Decimal(cents) / 100),
        "yuan_text": f"{Decimal(cents) / 100:.2f}",
    }


def _validate_payload(data: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    """校验新增/修改请求，返回规范化字段。partial=True 时只校验出现的字段。"""
    if not isinstance(data, dict):
        raise FinanceValidationError("请求体必须是 JSON 对象。")

    result: dict[str, Any] = {}
    if not partial or "transaction_type" in data:
        result["transaction_type"] = normalise_type(data.get("transaction_type"))
    if not partial or "amount" in data:
        result["amount_cents"] = to_cents(data.get("amount"))
    if not partial or "category" in data:
        result["category"] = _text(data.get("category"), "交易分类", required=True)
    if not partial or "transaction_date" in data:
        result["transaction_date"] = normalise_date(
            data.get("transaction_date"), default_today=not partial
        )
    if not partial or "merchant" in data:
        result["merchant"] = _text(data.get("merchant"), "商户")
    if not partial or "note" in data:
        result["note"] = _text(data.get("note"), "备注")

    # 账务语义字段：出现才校验，保持向后兼容
    if "direction" in data:
        result["direction"] = normalise_direction(
            data.get("direction"), transaction_type=result.get("transaction_type", "支出")
        )
    elif not partial:
        result["direction"] = normalise_direction(
            None, transaction_type=result.get("transaction_type", "支出")
        )
    if "transaction_status" in data:
        result["transaction_status"] = normalise_status(data.get("transaction_status"))
    elif not partial:
        result["transaction_status"] = "paid"
    if "related_transaction_id" in data:
        result["related_transaction_id"] = _text(
            data.get("related_transaction_id"), "关联交易 ID"
        )
    if "order_id" in data:
        result["order_id"] = _text(data.get("order_id"), "订单号")
    if "source_type" in data:
        source = str(data.get("source_type") or "manual").strip().lower()
        if source not in ("text", "image", "voice", "manual"):
            raise FinanceValidationError("source_type 只能是 text / image / voice / manual。")
        result["source_type"] = source
    elif not partial:
        result["source_type"] = "manual"
    if "review_status" in data:
        review = str(data.get("review_status") or "confirmed").strip().lower()
        if review not in ("pending", "confirmed", "rejected"):
            raise FinanceValidationError("review_status 只能是 pending / confirmed / rejected。")
        result["review_status"] = review
    elif not partial:
        result["review_status"] = "confirmed"
    if "confidence" in data and data.get("confidence") is not None:
        try:
            confidence = float(data.get("confidence"))
        except (TypeError, ValueError):
            raise FinanceValidationError("confidence 必须是 0 到 1 的数字。")
        result["confidence"] = max(0.0, min(1.0, confidence))

    if not result:
        raise FinanceValidationError("没有需要更新的字段。")
    return result


def list_transactions(
    *,
    transaction_type: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """按条件分页查询账目，按交易日期倒序、id 倒序。"""
    where: list[str] = []
    params: list[Any] = []

    if transaction_type:
        where.append("transaction_type = ?")
        params.append(normalise_type(transaction_type))
    if category:
        where.append("category = ?")
        params.append(category.strip())
    if date_from:
        where.append("transaction_date >= ?")
        params.append(normalise_date(date_from))
    if date_to:
        where.append("transaction_date <= ?")
        params.append(normalise_date(date_to))
    if keyword:
        kw = f"%{keyword.strip()}%"
        where.append("(merchant LIKE ? OR note LIKE ? OR category LIKE ?)")
        params.extend([kw, kw, kw])

    clause = f"WHERE {' AND '.join(where)}" if where else ""
    safe_limit = max(1, min(int(limit), 500))
    safe_offset = max(0, int(offset))

    with closing(_connect()) as conn:
        init_database(conn)
        total = conn.execute(
            f"SELECT COUNT(*) FROM transactions {clause}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT * FROM transactions {clause}
            ORDER BY transaction_date DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, safe_limit, safe_offset],
        ).fetchall()

    return {
        "items": [_row_to_dict(r) for r in rows],
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
    }


def get_transaction(transaction_id: int) -> Optional[dict[str, Any]]:
    """按 id 查询单笔账目，不存在返回 None。"""
    with closing(_connect()) as conn:
        init_database(conn)
        row = conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()
    return _row_to_dict(row) if row else None


def create_transaction(data: dict[str, Any]) -> dict[str, Any]:
    """新增一笔账目，返回完整记录。退款事件会校验关联与累计上限。"""
    values = _validate_payload(data)
    now = datetime.now().isoformat(timespec="seconds")
    direction = values.get("direction", "expense")
    status = values.get("transaction_status", "paid")
    related = values.get("related_transaction_id", "") or ""

    with closing(_connect()) as conn:
        init_database(conn)

        # 退款事件：必须指向一笔存在的原交易，且累计已成功退款不得超过原金额。
        if direction == "refund" or is_success_refund(status):
            if not str(related).isdigit():
                raise FinanceValidationError(
                    "退款记录必须提供 related_transaction_id 指向原交易。"
                )
            original = conn.execute(
                "SELECT id, amount_cents, transaction_type FROM transactions WHERE id = ?",
                (int(related),),
            ).fetchone()
            if original is None:
                raise FinanceValidationError(f"关联的原交易 #{related} 不存在。")
            if original["transaction_type"] != "支出":
                raise FinanceValidationError("退款只能关联一笔支出交易。")
            if is_success_refund(status):
                already = conn.execute(
                    """
                    SELECT COALESCE(SUM(amount_cents), 0) AS total
                    FROM transactions
                    WHERE related_transaction_id = ?
                      AND transaction_status IN ('refunded_full', 'refunded_partial')
                    """,
                    (int(related),),
                ).fetchone()["total"]
                if int(already) + values["amount_cents"] > int(original["amount_cents"]):
                    raise FinanceValidationError(
                        "累计退款金额超过原交易金额，请人工核对。"
                    )

        cursor = conn.execute(
            """
            INSERT INTO transactions
                (transaction_type, amount_cents, category, transaction_date,
                 merchant, note, direction, transaction_status,
                 related_transaction_id, order_id, source_type,
                 review_status, confidence, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                values["transaction_type"],
                values["amount_cents"],
                values["category"],
                values["transaction_date"],
                values["merchant"],
                values["note"],
                direction,
                status,
                related or None,
                values.get("order_id", ""),
                values.get("source_type", "manual"),
                values.get("review_status", "confirmed"),
                values.get("confidence"),
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
        conn.commit()
    result = get_transaction(new_id)
    assert result is not None
    return result


def update_transaction(transaction_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """局部修改账目；不存在返回 None。"""
    values = _validate_payload(data, partial=True)
    columns = ", ".join(f"{key} = ?" for key in values)
    with closing(_connect()) as conn:
        init_database(conn)
        existing = conn.execute(
            "SELECT id FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()
        if existing is None:
            return None
        conn.execute(
            f"UPDATE transactions SET {columns} WHERE id = ?",
            [*values.values(), transaction_id],
        )
        conn.commit()
    return get_transaction(transaction_id)


def delete_transaction(transaction_id: int) -> bool:
    """删除账目；返回是否确实删除了记录。"""
    with closing(_connect()) as conn:
        init_database(conn)
        cursor = conn.execute(
            "DELETE FROM transactions WHERE id = ?", (transaction_id,)
        )
        conn.commit()
    return cursor.rowcount > 0


def list_categories() -> dict[str, Any]:
    """返回库中已有分类，按使用次数倒序。"""
    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute(
            """
            SELECT category, transaction_type, COUNT(*) AS use_count
            FROM transactions
            GROUP BY category, transaction_type
            ORDER BY use_count DESC, category ASC
            """
        ).fetchall()
    return {
        "items": [
            {
                "category": r["category"],
                "transaction_type": r["transaction_type"],
                "use_count": r["use_count"],
            }
            for r in rows
        ]
    }


def get_summary(*, recent_limit: int = 5) -> dict[str, Any]:
    """财务总览：累计收支、结余、本月收支、最近交易。"""
    today = date.today()
    month_prefix = f"{today.year:04d}-{today.month:02d}-"
    safe_limit = max(1, min(int(recent_limit), 20))

    # 净支出口径（spec 4.3.3）：原支出金额 − 关联的成功退款金额之和。
    # 退款记录（direction=refund / 带 related_transaction_id）本身不计入收入或原支出。
    net_sql = """
        SELECT
            COALESCE(SUM(CASE WHEN transaction_type = '收入' AND direction <> 'refund'
                              THEN amount_cents ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type = '支出' AND direction <> 'refund'
                              THEN amount_cents ELSE 0 END), 0) AS gross_expense,
            COALESCE(SUM(CASE WHEN direction = 'refund'
                              AND transaction_status IN ('refunded_full', 'refunded_partial')
                              THEN amount_cents ELSE 0 END), 0) AS refund_total,
            COUNT(*) AS cnt
        FROM transactions
        WHERE transaction_status NOT IN ('closed', 'failed')
    """
    with closing(_connect()) as conn:
        init_database(conn)
        totals = conn.execute(net_sql).fetchone()
        month = conn.execute(net_sql + " AND transaction_date LIKE ?", (f"{month_prefix}%",)).fetchone()
        recent_rows = conn.execute(
            """
            SELECT * FROM transactions
            ORDER BY transaction_date DESC, id DESC LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    def _split(row: sqlite3.Row) -> tuple[int, int, int, int]:
        income = int(row["income"])
        gross = int(row["gross_expense"])
        refund = int(row["refund_total"])
        net = max(0, gross - refund)
        return income, gross, refund, net

    total_income, total_gross, total_refund, total_expense = _split(totals)
    month_income, month_gross, month_refund, month_expense = _split(month)

    return {
        "total_income": _money(total_income),
        # total_expense 保持向后兼容，但改为净支出口径（spec 要求）
        "total_expense": _money(total_expense),
        "gross_expense": _money(total_gross),
        "refund_total": _money(total_refund),
        "balance": _money(total_income - total_expense),
        "month_income": _money(month_income),
        "month_expense": _money(month_expense),
        "month_gross_expense": _money(month_gross),
        "month_refund_total": _money(month_refund),
        "month_balance": _money(month_income - month_expense),
        "month_label": f"{today.year:04d}-{today.month:02d}",
        "transaction_count": int(totals["cnt"]),
        "recent_transactions": [_row_to_dict(r) for r in recent_rows],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def get_category_stats(
    *, date_from: Optional[str] = None, date_to: Optional[str] = None
) -> dict[str, Any]:
    """按分类统计支出金额与占比。"""
    where = ["transaction_type = '支出'", "direction <> 'refund'"]
    params: list[Any] = []
    if date_from:
        where.append("transaction_date >= ?")
        params.append(normalise_date(date_from))
    if date_to:
        where.append("transaction_date <= ?")
        params.append(normalise_date(date_to))
    clause = f"WHERE {' AND '.join(where)}"

    with closing(_connect()) as conn:
        init_database(conn)
        # 原支出按分类汇总
        rows = conn.execute(
            f"""
            SELECT category, COUNT(*) AS cnt, SUM(amount_cents) AS cents
            FROM transactions {clause}
            GROUP BY category
            """,
            params,
        ).fetchall()
        # 成功退款按「原交易的分类」归集冲减（退款记录关联到原交易）
        refund_rows = conn.execute(
            """
            SELECT o.category AS category, COALESCE(SUM(r.amount_cents), 0) AS refund_cents
            FROM transactions r
            JOIN transactions o ON o.id = CAST(r.related_transaction_id AS INTEGER)
            WHERE r.direction = 'refund'
              AND r.transaction_status IN ('refunded_full', 'refunded_partial')
            GROUP BY o.category
            """
        ).fetchall()

    refund_by_cat = {r["category"]: int(r["refund_cents"]) for r in refund_rows}
    merged: dict[str, dict[str, int]] = {}
    for r in rows:
        cat = r["category"]
        gross = int(r["cents"])
        net = max(0, gross - refund_by_cat.get(cat, 0))
        merged[cat] = {"cnt": int(r["cnt"]), "gross": gross, "net": net}
    # 若某分类只有退款无原支出（理论不应发生），也保留
    for cat, refund in refund_by_cat.items():
        if cat not in merged:
            merged[cat] = {"cnt": 0, "gross": 0, "net": 0}

    total = sum(v["net"] for v in merged.values())
    sorted_items = sorted(merged.items(), key=lambda kv: kv[1]["net"], reverse=True)
    items = []
    for cat, v in sorted_items:
        items.append(
            {
                "category": cat,
                "count": v["cnt"],
                "total": _money(v["net"]),
                "gross": _money(v["gross"]),
                "refund": _money(v["gross"] - v["net"]),
                "percentage": round(v["net"] / total * 100, 2) if total else 0.0,
            }
        )
    return {
        "items": items,
        "total": _money(total),
        "date_from": normalise_date(date_from) if date_from else None,
        "date_to": normalise_date(date_to) if date_to else None,
    }


def get_monthly_trend(*, months: int = 6) -> dict[str, Any]:
    """近 N 个月的收支趋势（含无数据的月份）。"""
    count = max(1, min(int(months), 24))
    today = date.today()
    buckets: list[str] = []
    year, month = today.year, today.month
    for _ in range(count):
        buckets.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    buckets.reverse()

    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute(
            """
            SELECT substr(transaction_date, 1, 7) AS ym,
                   COALESCE(SUM(CASE WHEN transaction_type = '收入' AND direction <> 'refund'
                                     THEN amount_cents ELSE 0 END), 0) AS income,
                   COALESCE(SUM(CASE WHEN transaction_type = '支出' AND direction <> 'refund'
                                     THEN amount_cents ELSE 0 END), 0) AS gross_expense,
                   COALESCE(SUM(CASE WHEN direction = 'refund'
                                     AND transaction_status IN ('refunded_full', 'refunded_partial')
                                     THEN amount_cents ELSE 0 END), 0) AS refund_total
            FROM transactions
            WHERE transaction_status NOT IN ('closed', 'failed')
            GROUP BY ym
            """
        ).fetchall()

    by_month = {
        r["ym"]: (
            int(r["income"]),
            max(0, int(r["gross_expense"]) - int(r["refund_total"])),
            int(r["refund_total"]),
        )
        for r in rows
    }
    return {
        "items": [
            {
                "month": ym,
                "income": _money(by_month.get(ym, (0, 0, 0))[0]),
                "expense": _money(by_month.get(ym, (0, 0, 0))[1]),
                "refund_total": _money(by_month.get(ym, (0, 0, 0))[2]),
            }
            for ym in buckets
        ]
    }


# ---------------------------------------------------------------------------
# 退款：关联查询、候选匹配、净支出明细
# ---------------------------------------------------------------------------


def get_refunds_for_transaction(transaction_id: int) -> dict[str, Any]:
    """查询某笔原交易关联的所有退款记录及净支出。"""
    with closing(_connect()) as conn:
        init_database(conn)
        original = conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()
        if original is None:
            raise FinanceValidationError(f"原交易 #{transaction_id} 不存在。")
        refunds = conn.execute(
            """
            SELECT * FROM transactions
            WHERE related_transaction_id = ? AND direction = 'refund'
            ORDER BY transaction_date DESC, id DESC
            """,
            (str(transaction_id),),
        ).fetchall()

    gross = int(original["amount_cents"])
    success = sum(
        int(r["amount_cents"])
        for r in refunds
        if is_success_refund(r["transaction_status"])
    )
    return {
        "original": _row_to_dict(original),
        "refunds": [_row_to_dict(r) for r in refunds],
        "gross": _money(gross),
        "refunded": _money(success),
        "net_expense": _money(max(0, gross - success)),
        "is_fully_refunded": success >= gross,
    }


def match_refund_candidates(
    *, amount_cents: int, transaction_date: str, merchant: str = "", order_id: str = ""
) -> dict[str, Any]:
    """为退款生成原交易候选：订单号优先；否则按金额+商户+时间窗匹配。

    只返回候选，不自动合并（spec 4.3.2 / 11.1）。
    """
    with closing(_connect()) as conn:
        init_database(conn)
        # 有订单号：精确匹配
        if order_id:
            exact = conn.execute(
                """
                SELECT * FROM transactions
                WHERE order_id = ? AND direction <> 'refund' AND transaction_type = '支出'
                """,
                (order_id,),
            ).fetchall()
            if exact:
                return {
                    "strategy": "order_id",
                    "candidates": [
                        {**_row_to_dict(r), "match_score": 1.0} for r in exact
                    ],
                }

        target = date.fromisoformat(normalise_date(transaction_date, default_today=False))
        window_start = (target - timedelta(days=7)).isoformat()
        window_end = (target + timedelta(days=7)).isoformat()
        rows = conn.execute(
            """
            SELECT * FROM transactions
            WHERE direction <> 'refund'
              AND transaction_type = '支出'
              AND transaction_date BETWEEN ? AND ?
            """,
            (window_start, window_end),
        ).fetchall()

    clean_merchant = re.sub(r"\s+", "", (merchant or "")).lower()
    candidates: list[dict[str, Any]] = []
    for r in rows:
        score = 0.0
        reasons: list[str] = []
        orig_cents = int(r["amount_cents"])
        if orig_cents == amount_cents:
            score += 0.5
            reasons.append("金额完全一致")
        elif abs(orig_cents - amount_cents) <= max(orig_cents, amount_cents) * 0.1:
            score += 0.2
            reasons.append("金额接近")
        row_merchant = re.sub(r"\s+", "", (r["merchant"] or "")).lower()
        if clean_merchant and row_merchant and (
            clean_merchant == row_merchant
            or clean_merchant in row_merchant
            or row_merchant in clean_merchant
        ):
            score += 0.3
            reasons.append("商户一致")
        if r["transaction_date"] == transaction_date:
            score += 0.2
            reasons.append("日期一致")
        if score > 0:
            candidates.append(
                {**_row_to_dict(r), "match_score": round(min(score, 1.0), 2), "match_reasons": reasons}
            )

    candidates.sort(key=lambda c: c["match_score"], reverse=True)
    return {
        "strategy": "amount_merchant_date",
        # 低置信度候选需人工核对，不自动合并
        "candidates": [c for c in candidates if c["match_score"] >= 0.5][:5],
        "all_candidates": candidates[:5],
    }


# ---------------------------------------------------------------------------
# 预算管理：月度总预算 + 分类预算
# ---------------------------------------------------------------------------


def normalise_month(value: Any) -> str:
    """校验并返回 YYYY-MM；空值按当前月份处理。"""
    text = str(value or "").strip()
    if not text:
        today = date.today()
        return f"{today.year:04d}-{today.month:02d}"
    try:
        year_part, month_part = text.split("-", 1)
        year, month = int(year_part), int(month_part)
    except (ValueError, TypeError):
        raise FinanceValidationError("月份格式不正确，请使用 YYYY-MM。")
    if year < 2000 or year > 2100 or month < 1 or month > 12:
        raise FinanceValidationError("月份超出有效范围，请使用 YYYY-MM。")
    return f"{year:04d}-{month:02d}"


def normalise_budget_category(value: Any) -> str:
    """把用户口语中的「总预算」归一为内部保留值，其余按普通分类处理。"""
    text = str(value or "").strip()
    if text in ("", "总预算", "全部", "全部支出", "月度总预算", "月总预算"):
        return BUDGET_TOTAL_CATEGORY
    return _text(text, "预算分类", required=True)


def _budget_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    is_total = row["category"] == BUDGET_TOTAL_CATEGORY
    return {
        "id": row["id"],
        "budget_month": row["budget_month"],
        "category": "" if is_total else row["category"],
        "is_total": is_total,
        "amount_cents": int(row["amount_cents"]),
        "amount": float(Decimal(int(row["amount_cents"])) / 100),
        "amount_yuan": f"{Decimal(int(row['amount_cents'])) / 100:.2f}",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def set_budget(month: str, category: str, amount: Any) -> dict[str, Any]:
    """设置/更新某月预算（UPSERT），返回完整预算记录。"""
    normalised_month = normalise_month(month)
    normalised_category = normalise_budget_category(category)
    cents = to_cents(amount)
    now = datetime.now().isoformat(timespec="seconds")
    with closing(_connect()) as conn:
        init_database(conn)
        existing = conn.execute(
            "SELECT id FROM budgets WHERE budget_month = ? AND category = ?",
            (normalised_month, normalised_category),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE budgets SET amount_cents = ?, updated_at = ? WHERE id = ?",
                (cents, now, existing["id"]),
            )
            budget_id = int(existing["id"])
        else:
            cursor = conn.execute(
                """
                INSERT INTO budgets
                    (budget_month, category, amount_cents, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (normalised_month, normalised_category, cents, now, now),
            )
            budget_id = int(cursor.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM budgets WHERE id = ?", (budget_id,)).fetchone()
    assert row is not None
    return _budget_to_dict(row)


def list_budgets(month: str = "") -> dict[str, Any]:
    """查询指定月份的预算列表；month 为空表示当前月。"""
    normalised_month = normalise_month(month)
    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute(
            """
            SELECT * FROM budgets WHERE budget_month = ?
            ORDER BY CASE WHEN category = ? THEN 0 ELSE 1 END, category ASC
            """,
            (normalised_month, BUDGET_TOTAL_CATEGORY),
        ).fetchall()
    return {
        "month": normalised_month,
        "items": [_budget_to_dict(r) for r in rows],
        "total": len(rows),
    }


def get_budget(budget_id: int) -> Optional[dict[str, Any]]:
    """按 id 查询单条预算。"""
    with closing(_connect()) as conn:
        init_database(conn)
        row = conn.execute("SELECT * FROM budgets WHERE id = ?", (budget_id,)).fetchone()
    return _budget_to_dict(row) if row else None


def delete_budget(budget_id: int) -> bool:
    """删除一条预算；返回是否确实删除。"""
    with closing(_connect()) as conn:
        init_database(conn)
        cursor = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
        conn.commit()
    return cursor.rowcount > 0


def get_budget_status(month: str = "") -> dict[str, Any]:
    """预算使用情况：每条预算的实际支出、剩余、占比与状态。

    状态判定：>=100% 为 over（超支），>=80% 为 warning（接近），其余为 safe。
    数据不足时 has_data=False，前端与 AI 应提示"本月暂无账目"，不编造结论。
    """
    normalised_month = normalise_month(month)
    month_prefix = f"{normalised_month}-"

    with closing(_connect()) as conn:
        init_database(conn)
        budget_rows = conn.execute(
            """
            SELECT * FROM budgets WHERE budget_month = ?
            ORDER BY CASE WHEN category = ? THEN 0 ELSE 1 END, category ASC
            """,
            (normalised_month, BUDGET_TOTAL_CATEGORY),
        ).fetchall()
        total_spend = conn.execute(
            """
            SELECT COALESCE(SUM(amount_cents), 0) FROM transactions
            WHERE transaction_type = '支出' AND transaction_date LIKE ?
            """,
            (f"{month_prefix}%",),
        ).fetchone()[0]
        category_spend_rows = conn.execute(
            """
            SELECT category, COUNT(*) AS cnt, SUM(amount_cents) AS cents
            FROM transactions
            WHERE transaction_type = '支出' AND transaction_date LIKE ?
            GROUP BY category
            """,
            (f"{month_prefix}%",),
        ).fetchall()
        transaction_count = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE transaction_date LIKE ?",
            (f"{month_prefix}%",),
        ).fetchone()[0]

    spend_by_category = {r["category"]: int(r["cents"]) for r in category_spend_rows}
    count_by_category = {r["category"]: int(r["cnt"]) for r in category_spend_rows}
    total_spend = int(total_spend)
    items = []
    alert_count = 0
    for row in budget_rows:
        is_total = row["category"] == BUDGET_TOTAL_CATEGORY
        used = total_spend if is_total else spend_by_category.get(row["category"], 0)
        limit = int(row["amount_cents"])
        ratio = used / limit if limit else 0.0
        if ratio >= 1:
            status = "over"
            alert_count += 1
        elif ratio >= BUDGET_WARNING_RATIO:
            status = "warning"
            alert_count += 1
        else:
            status = "safe"
        items.append(
            {
                **_budget_to_dict(row),
                "spent": _money(used),
                "remaining": _money(limit - used),
                "usage_percentage": round(ratio * 100, 2),
                "status": status,
                "transaction_count": (
                    sum(count_by_category.values()) if is_total
                    else count_by_category.get(row["category"], 0)
                ),
            }
        )

    budgeted_categories = {
        r["category"] for r in budget_rows if r["category"] != BUDGET_TOTAL_CATEGORY
    }
    unbudgeted = [
        {"category": cat, "spent": _money(cents)}
        for cat, cents in sorted(
            spend_by_category.items(), key=lambda kv: kv[1], reverse=True
        )
        if cat not in budgeted_categories
    ]

    return {
        "month": normalised_month,
        "items": items,
        "total_spend": _money(total_spend),
        "budget_count": len(items),
        "alert_count": alert_count,
        "has_budget": len(items) > 0,
        "has_data": transaction_count > 0,
        "transaction_count": transaction_count,
        "unbudgeted_categories": unbudgeted,
        "warning_threshold": int(BUDGET_WARNING_RATIO * 100),
    }


# ---------------------------------------------------------------------------
# 储蓄计划：目标 + 存入流水 + 基于真实账本的建议
# ---------------------------------------------------------------------------


def _months_to_target(target_date: str, today: Optional[date] = None) -> int:
    """从本月到目标月份的月数（含目标月），至少 1。"""
    today = today or date.today()
    try:
        target = date.fromisoformat(target_date)
    except ValueError:
        return 1
    months = (target.year - today.year) * 12 + (target.month - today.month) + 1
    return max(1, months)


def _average_monthly_balance(conn: sqlite3.Connection, months: int = 3) -> dict[str, Any]:
    """近 N 个月平均结余（收入-支出），完全来自账本真实数据。"""
    today = date.today()
    prefixes: list[str] = []
    year, month = today.year, today.month
    for _ in range(months):
        prefixes.append(f"{year:04d}-{month:02d}-")
        month -= 1
        if month == 0:
            year, month = year - 1, 12

    income = expense = 0
    active_months = 0
    for prefix in prefixes:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN transaction_type = '收入' THEN amount_cents ELSE 0 END), 0) AS inc,
                COALESCE(SUM(CASE WHEN transaction_type = '支出' THEN amount_cents ELSE 0 END), 0) AS exp
            FROM transactions WHERE transaction_date LIKE ?
            """,
            (f"{prefix}%",),
        ).fetchone()
        month_income, month_expense = int(row["inc"]), int(row["exp"])
        income += month_income
        expense += month_expense
        if month_income + month_expense > 0:
            active_months += 1

    # 只按有账目的月份求平均：仅记了1个月时不把结余稀释成 1/3。
    divisor = max(1, active_months)
    avg = (income - expense) // divisor
    return {
        "average_balance": _money(avg),
        "months": months,
        "active_months": active_months,
        "total_income": _money(income),
        "total_expense": _money(expense),
        "has_history": active_months > 0,
    }


def _savings_record_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goal_id": row["goal_id"],
        "amount_cents": int(row["amount_cents"]),
        "amount": float(Decimal(int(row["amount_cents"])) / 100),
        "amount_yuan": f"{Decimal(int(row['amount_cents'])) / 100:.2f}",
        "record_date": row["record_date"],
        "note": row["note"] or "",
        "created_at": row["created_at"],
    }


def _goal_to_dict(
    row: sqlite3.Row,
    saved_cents: int,
    record_count: int,
    records: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    target = int(row["target_cents"])
    remaining = target - saved_cents
    months = _months_to_target(row["target_date"])
    required = max(0, (remaining + months - 1) // months) if remaining > 0 else 0
    today = date.today()
    if saved_cents >= target:
        status = "achieved"
    elif date.fromisoformat(row["target_date"]) < today:
        status = "overdue"
    else:
        status = "active"
    result = {
        "id": row["id"],
        "name": row["name"],
        "target_date": row["target_date"],
        "target": _money(target),
        "saved": _money(saved_cents),
        "remaining": _money(max(0, remaining)),
        "progress_percentage": round(min(100, saved_cents / target * 100), 2) if target else 0.0,
        "months_remaining": months,
        "required_per_month": _money(required),
        "status": status,
        "record_count": record_count,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if records is not None:
        result["records"] = records
    return result


def create_savings_goal(name: str, target: Any, target_date: str) -> dict[str, Any]:
    """新建储蓄目标。"""
    clean_name = _text(name, "目标名称", required=True)
    cents = to_cents(target)
    clean_date = normalise_date(target_date, default_today=False)
    now = datetime.now().isoformat(timespec="seconds")
    with closing(_connect()) as conn:
        init_database(conn)
        cursor = conn.execute(
            """
            INSERT INTO savings_goals (name, target_cents, target_date, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_name, cents, clean_date, now, now),
        )
        goal_id = int(cursor.lastrowid)
        conn.commit()
    item = get_savings_goal(goal_id)
    assert item is not None
    return item


def get_savings_goal(goal_id: int) -> Optional[dict[str, Any]]:
    """单目标详情，含全部存入流水。"""
    with closing(_connect()) as conn:
        init_database(conn)
        row = conn.execute(
            "SELECT * FROM savings_goals WHERE id = ?", (goal_id,)
        ).fetchone()
        if row is None:
            return None
        records = conn.execute(
            """
            SELECT * FROM savings_records WHERE goal_id = ?
            ORDER BY record_date DESC, id DESC
            """,
            (goal_id,),
        ).fetchall()
    saved = sum(int(r["amount_cents"]) for r in records)
    return _goal_to_dict(
        row, saved, len(records), [_savings_record_to_dict(r) for r in records]
    )


def list_savings_goals() -> dict[str, Any]:
    """全部储蓄目标（含进度、每月需存与基于真实账本的建议）。"""
    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute("SELECT * FROM savings_goals ORDER BY target_date ASC, id ASC").fetchall()
        aggregates = conn.execute(
            """
            SELECT goal_id, COUNT(*) AS cnt, COALESCE(SUM(amount_cents), 0) AS saved
            FROM savings_records GROUP BY goal_id
            """
        ).fetchall()
        balance = _average_monthly_balance(conn)

    by_goal = {int(r["goal_id"]): (int(r["saved"]), int(r["cnt"])) for r in aggregates}
    items = []
    for row in rows:
        saved, count = by_goal.get(int(row["id"]), (0, 0))
        items.append(_goal_to_dict(row, saved, count))

    return {
        "items": items,
        "total": len(items),
        "balance_context": balance,
        "has_data": balance["has_history"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def update_savings_goal(goal_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """局部修改目标：name / target / target_date。"""
    if not isinstance(data, dict):
        raise FinanceValidationError("请求体必须是 JSON 对象。")
    values: dict[str, Any] = {}
    if "name" in data:
        values["name"] = _text(data["name"], "目标名称", required=True)
    if "target" in data or "target_cents" in data:
        values["target_cents"] = to_cents(data.get("target", data.get("target_cents")))
    if "target_date" in data:
        values["target_date"] = normalise_date(data["target_date"], default_today=False)
    if not values:
        raise FinanceValidationError("没有需要更新的字段。")
    values["updated_at"] = datetime.now().isoformat(timespec="seconds")

    columns = ", ".join(f"{key} = ?" for key in values)
    with closing(_connect()) as conn:
        init_database(conn)
        existing = conn.execute(
            "SELECT id FROM savings_goals WHERE id = ?", (goal_id,)
        ).fetchone()
        if existing is None:
            return None
        conn.execute(
            f"UPDATE savings_goals SET {columns} WHERE id = ?",
            [*values.values(), goal_id],
        )
        conn.commit()
    return get_savings_goal(goal_id)


def delete_savings_goal(goal_id: int) -> bool:
    """删除目标及其全部存入流水（不动 transactions）。"""
    with closing(_connect()) as conn:
        init_database(conn)
        exists = conn.execute(
            "SELECT id FROM savings_goals WHERE id = ?", (goal_id,)
        ).fetchone()
        if exists is None:
            return False
        conn.execute("DELETE FROM savings_records WHERE goal_id = ?", (goal_id,))
        conn.execute("DELETE FROM savings_goals WHERE id = ?", (goal_id,))
        conn.commit()
    return True


def add_savings_record(
    goal_id: int, amount: Any, record_date: str = "", note: str = ""
) -> dict[str, Any]:
    """向目标存入一笔钱，写入流水；目标不存在时报错。"""
    cents = to_cents(amount)
    clean_date = normalise_date(record_date)
    clean_note = _text(note, "备注")
    now = datetime.now().isoformat(timespec="seconds")
    with closing(_connect()) as conn:
        init_database(conn)
        goal = conn.execute(
            "SELECT id FROM savings_goals WHERE id = ?", (goal_id,)
        ).fetchone()
        if goal is None:
            raise FinanceValidationError(f"编号为 {goal_id} 的储蓄目标不存在。")
        cursor = conn.execute(
            """
            INSERT INTO savings_records (goal_id, amount_cents, record_date, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (goal_id, cents, clean_date, clean_note, now),
        )
        record_id = int(cursor.lastrowid)
        conn.execute(
            "UPDATE savings_goals SET updated_at = ? WHERE id = ?", (now, goal_id)
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM savings_records WHERE id = ?", (record_id,)
        ).fetchone()
    assert row is not None
    return _savings_record_to_dict(row)


def delete_savings_record(record_id: int) -> bool:
    """删除一笔存入流水。"""
    with closing(_connect()) as conn:
        init_database(conn)
        cursor = conn.execute(
            "DELETE FROM savings_records WHERE id = ?", (record_id,)
        )
        conn.commit()
    return cursor.rowcount > 0


def get_savings_advice(goal_id: Optional[int] = None) -> dict[str, Any]:
    """基于真实账本结余与真实存入流水给出可行性判断，不编造数据。"""
    goals = list_savings_goals()
    items = goals["items"]
    if goal_id is not None:
        items = [i for i in items if i["id"] == goal_id]
        if not items:
            raise FinanceValidationError(f"编号为 {goal_id} 的储蓄目标不存在。")

    balance = goals["balance_context"]
    avg = balance["average_balance"]["cents"]
    advices = []
    for item in items:
        required = item["required_per_month"]["cents"]
        if item["status"] == "achieved":
            level, message = "achieved", "目标已达成，无需继续存入。"
        elif not balance["has_history"]:
            level, message = "no_data", "账本暂无收支记录，无法评估储蓄可行性；请先记录日常收支。"
        elif avg <= 0:
            level, message = "insufficient", (
                f"近 {balance['months']} 个月（有记录 {balance['active_months']} 个月）账本结余为负或为零，"
                "当前收支节奏下暂无可用结余储蓄。"
            )
        elif required <= avg:
            level, message = "feasible", (
                f"近 {balance['months']} 个月（有记录 {balance['active_months']} 个月）月均结余 "
                f"¥{balance['average_balance']['yuan_text']}，覆盖每月需存 "
                f"¥{item['required_per_month']['yuan_text']}。"
            )
        else:
            gap = required - avg
            level, message = "tight", (
                f"近 {balance['months']} 个月（有记录 {balance['active_months']} 个月）月均结余 "
                f"¥{balance['average_balance']['yuan_text']}，低于每月需存 "
                f"¥{item['required_per_month']['yuan_text']}，差额 ¥{Decimal(gap) / 100:.2f}。"
            )
        advices.append(
            {
                "goal_id": item["id"],
                "goal_name": item["name"],
                "level": level,
                "message": message,
                "required_per_month": item["required_per_month"],
                "average_balance": balance["average_balance"],
            }
        )

    return {
        "items": advices,
        "balance_context": balance,
        "has_data": goals["has_data"],
        "goal_count": len(advices),
    }


# ---------------------------------------------------------------------------
# 消费分析智能化：习惯识别 + 月份对比 + 异常支出 + 有依据的优化建议
#
# 硬约束（与产品要求一致）：
# - 所有数字来自 transactions 真实记录，不虚构、不填充占位数据。
# - 样本不足时 has_enough_data=False 并给出原因，前端/AI 不得下推断性结论。
# - 每条建议都附 evidence（真实数字构成的依据），不产出空泛建议。
# ---------------------------------------------------------------------------

MIN_HABIT_SAMPLES = 5        # 低于该支出笔数不下「消费习惯」结论
MIN_ANOMALY_SAMPLES = 5      # 单类别低于该笔数不做异常判定
ANOMALY_SIGMA = 2.0          # 异常阈值：均值 + 2 倍总体标准差
ANOMALY_MIN_MULTIPLE = 1.5   # 同时要求超过均值的 1.5 倍，避免小样本误判


def _month_label(offset: int = 0, today: Optional[date] = None) -> str:
    """相对当前月份取 YYYY-MM；offset=0 本月，-1 上月。"""
    today = today or date.today()
    year, month = today.year, today.month + offset
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return f"{year:04d}-{month:02d}"


def _change_percent(current: int, previous: int) -> Optional[float]:
    """环比百分比；上期为 0 时数学上无意义，返回 None。"""
    if previous == 0:
        return None
    return round((current - previous) / previous * 100, 2)


def get_spending_insights() -> dict[str, Any]:
    """基于真实账本生成智能解读，数据不足时明确标注而不是编造。

    四块结论：消费习惯、月份对比、异常支出、优化建议。
    异常检测使用「均值 + 2σ」且要求单类别至少 5 笔，避免小样本误报。
    """
    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute(
            "SELECT * FROM transactions ORDER BY transaction_date ASC, id ASC"
        ).fetchall()

    expense_rows = [r for r in rows if r["transaction_type"] == "支出"]
    total_count = len(rows)
    expense_count = len(expense_rows)
    total_expense = sum(int(r["amount_cents"]) for r in expense_rows)
    total_income = sum(
        int(r["amount_cents"]) for r in rows if r["transaction_type"] == "收入"
    )

    # ---- 按分类聚合（全部来自真实支出） ----
    by_category: dict[str, list[int]] = defaultdict(list)
    for row in expense_rows:
        by_category[row["category"]].append(int(row["amount_cents"]))

    category_stats: list[dict[str, Any]] = []
    for category, amounts in by_category.items():
        category_total = sum(amounts)
        category_stats.append(
            {
                "category": category,
                "spent": _money(category_total),
                "count": len(amounts),
                "percentage": (
                    round(category_total / total_expense * 100, 2)
                    if total_expense
                    else 0.0
                ),
                "average_per_transaction": _money(category_total // len(amounts)),
            }
        )
    category_stats.sort(key=lambda item: item["spent"]["cents"], reverse=True)

    # ---- 消费习惯：真实分布照给，但样本不足不下结论 ----
    habits_ready = expense_count >= MIN_HABIT_SAMPLES
    weekday_names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    weekday_count = [0] * 7
    weekday_amount = [0] * 7
    for row in expense_rows:
        try:
            weekday = date.fromisoformat(row["transaction_date"]).weekday()
        except ValueError:
            continue
        weekday_count[weekday] += 1
        weekday_amount[weekday] += int(row["amount_cents"])
    weekday_pattern = [
        {
            "weekday": weekday_names[idx],
            "count": weekday_count[idx],
            "spent": _money(weekday_amount[idx]),
        }
        for idx in range(7)
        if weekday_count[idx] > 0
    ]
    weekday_pattern.sort(key=lambda item: item["count"], reverse=True)

    merchant_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in expense_rows:
        merchant = (row["merchant"] or "").strip()
        if not merchant:
            continue
        merchant_stats[merchant][0] += 1
        merchant_stats[merchant][1] += int(row["amount_cents"])
    top_merchants = [
        {"merchant": name, "count": values[0], "spent": _money(values[1])}
        for name, values in merchant_stats.items()
    ]
    top_merchants.sort(
        key=lambda item: (item["count"], item["spent"]["cents"]), reverse=True
    )
    top_merchants = top_merchants[:5]

    habits = {
        "has_enough_data": habits_ready,
        "reason": (
            None
            if habits_ready
            else f"账本只有 {expense_count} 笔支出，达到 {MIN_HABIT_SAMPLES} 笔后才会给出消费习惯结论；以下是真实数据统计，仅供参考。"
        ),
        "sample_size": expense_count,
        "min_samples": MIN_HABIT_SAMPLES,
        "top_categories": category_stats[:3],
        "average_transaction": (
            _money(total_expense // expense_count) if expense_count else _money(0)
        ),
        "weekday_pattern": weekday_pattern,
        "top_merchants": top_merchants,
    }

    # ---- 月份对比：本月 vs 上月，两个月都必须有支出记录 ----
    current_month = _month_label(0)
    previous_month = _month_label(-1)

    def _month_buckets(prefix: str) -> tuple[int, int, list[sqlite3.Row]]:
        bucket = [r for r in rows if r["transaction_date"].startswith(prefix)]
        income = sum(
            int(r["amount_cents"]) for r in bucket if r["transaction_type"] == "收入"
        )
        expense = sum(
            int(r["amount_cents"]) for r in bucket if r["transaction_type"] == "支出"
        )
        return income, expense, bucket

    cur_income, cur_expense, cur_rows = _month_buckets(f"{current_month}-")
    prev_income, prev_expense, prev_rows = _month_buckets(f"{previous_month}-")
    cur_expense_rows = [r for r in cur_rows if r["transaction_type"] == "支出"]
    prev_expense_rows = [r for r in prev_rows if r["transaction_type"] == "支出"]
    month_ready = len(cur_expense_rows) > 0 and len(prev_expense_rows) > 0

    cur_by_category: dict[str, int] = defaultdict(int)
    prev_by_category: dict[str, int] = defaultdict(int)
    for row in cur_expense_rows:
        cur_by_category[row["category"]] += int(row["amount_cents"])
    for row in prev_expense_rows:
        prev_by_category[row["category"]] += int(row["amount_cents"])

    category_changes = []
    for category in sorted(set(cur_by_category) | set(prev_by_category)):
        current_cents = cur_by_category.get(category, 0)
        previous_cents = prev_by_category.get(category, 0)
        category_changes.append(
            {
                "category": category,
                "current": _money(current_cents),
                "previous": _money(previous_cents),
                "change": _money(current_cents - previous_cents),
                "change_percentage": _change_percent(current_cents, previous_cents),
            }
        )
    category_changes.sort(key=lambda item: item["change"]["cents"], reverse=True)

    month_comparison = {
        "has_enough_data": month_ready,
        "reason": (
            None
            if month_ready
            else f"{current_month} 或 {previous_month} 缺少支出记录，暂不能做环比对比。"
        ),
        "current_month": current_month,
        "previous_month": previous_month,
        "current": {
            "income": _money(cur_income),
            "expense": _money(cur_expense),
            "transaction_count": len(cur_rows),
        },
        "previous": {
            "income": _money(prev_income),
            "expense": _money(prev_expense),
            "transaction_count": len(prev_rows),
        },
        "expense_change": _money(cur_expense - prev_expense),
        "expense_change_percentage": _change_percent(cur_expense, prev_expense),
        "income_change": _money(cur_income - prev_income),
        "income_change_percentage": _change_percent(cur_income, prev_income),
        "category_changes": category_changes,
        "fastest_growing": category_changes[0] if category_changes else None,
        "fastest_shrinking": category_changes[-1] if category_changes else None,
    }

    # ---- 异常支出：单类别至少 5 笔，均值 + 2σ 且超过均值 1.5 倍 ----
    anomaly_items: list[dict[str, Any]] = []
    analyzed_categories: list[dict[str, Any]] = []
    for category, amounts in sorted(by_category.items()):
        count = len(amounts)
        if count < MIN_ANOMALY_SAMPLES:
            analyzed_categories.append(
                {
                    "category": category,
                    "count": count,
                    "enough": False,
                    "reason": f"仅 {count} 笔，未达到 {MIN_ANOMALY_SAMPLES} 笔判定门槛。",
                }
            )
            continue
        category_average = mean(amounts)
        category_stddev = pstdev(amounts)
        threshold = int(category_average + ANOMALY_SIGMA * category_stddev)
        analyzed_categories.append(
            {
                "category": category,
                "count": count,
                "enough": True,
                "average": _money(int(category_average)),
                "stddev": _money(int(category_stddev)),
                "threshold": _money(threshold),
            }
        )
        if category_stddev == 0:
            continue  # 金额完全一致，无偏离，不制造异常
        for row in expense_rows:
            if row["category"] != category:
                continue
            cents = int(row["amount_cents"])
            if cents > threshold and cents > category_average * ANOMALY_MIN_MULTIPLE:
                anomaly_items.append(
                    {
                        "transaction": _row_to_dict(row),
                        "category": category,
                        "category_average": _money(int(category_average)),
                        "category_stddev": _money(int(category_stddev)),
                        "threshold": _money(threshold),
                        "multiple_of_average": round(cents / category_average, 2),
                        "reason": (
                            f"该笔 ¥{Decimal(cents) / 100:.2f} 是{category}历史均值 "
                            f"¥{Decimal(int(category_average)) / 100:.2f} 的 "
                            f"{cents / category_average:.1f} 倍，超过均值+2倍标准差阈值 "
                            f"¥{Decimal(threshold) / 100:.2f}。"
                        ),
                    }
                )
    anomaly_items.sort(
        key=lambda item: item["transaction"]["amount_cents"], reverse=True
    )
    anomalies = {
        "has_enough_data": any(item["enough"] for item in analyzed_categories),
        "reason": (
            None
            if any(item["enough"] for item in analyzed_categories)
            else "所有类别的支出笔数都不足 5 笔，样本太少无法判定异常；不编造异常结论。"
        ),
        "method": f"单类别至少 {MIN_ANOMALY_SAMPLES} 笔；超过均值+{ANOMALY_SIGMA:g}倍标准差且大于均值{ANOMALY_MIN_MULTIPLE:g}倍视为异常。",
        "min_samples": MIN_ANOMALY_SAMPLES,
        "items": anomaly_items,
        "analyzed_categories": analyzed_categories,
    }

    # ---- 优化建议：每条都带真实数字依据 ----
    recommendations: list[dict[str, Any]] = []
    if total_count == 0:
        recommendations.append(
            {
                "id": "no_data",
                "title": "账本还没有记录",
                "message": "先记下几笔真实收支，小柴才能基于数据给出分析；不会凭空生成消费结论。",
                "evidence": ["当前账本记录数为 0。"],
                "level": "info",
            }
        )
    else:
        if category_stats and category_stats[0]["percentage"] >= 40:
            leader = category_stats[0]
            recommendations.append(
                {
                    "id": "category_concentration",
                    "title": f"{leader['category']}占比偏高",
                    "message": (
                        f"{leader['category']}占已记录支出的 {leader['percentage']:.1f}%，"
                        "是最主要的支出方向。是否调整由你决定，小柴只提示真实占比。"
                    ),
                    "evidence": [
                        f"{leader['category']}累计支出 ¥{leader['spent']['yuan_text']}",
                        f"占全部支出 {leader['percentage']:.1f}%",
                        f"共 {leader['count']} 笔，平均每笔 ¥{leader['average_per_transaction']['yuan_text']}",
                    ],
                    "level": "attention",
                }
            )
        if month_ready:
            expense_pct = month_comparison["expense_change_percentage"]
            if expense_pct is not None and expense_pct >= 20:
                recommendations.append(
                    {
                        "id": "expense_growth",
                        "title": "本月支出高于上月",
                        "message": (
                            f"本月支出比上月增加 {expense_pct:.1f}%，建议留意增长来自哪个分类。"
                        ),
                        "evidence": [
                            f"{current_month} 支出 ¥{Decimal(cur_expense) / 100:.2f}",
                            f"{previous_month} 支出 ¥{Decimal(prev_expense) / 100:.2f}",
                            f"差额 ¥{Decimal(cur_expense - prev_expense) / 100:.2f}",
                        ],
                        "level": "attention",
                    }
                )
        if anomaly_items:
            worst = anomaly_items[0]
            recommendations.append(
                {
                    "id": "anomaly_review",
                    "title": "有一笔支出明显高于同类",
                    "message": "建议回顾这笔支出是否为正常需要；小柴不对消费选择做价值判断。",
                    "evidence": [
                        f"{worst['transaction']['transaction_date']} {worst['category']} "
                        f"¥{worst['transaction']['amount_yuan']}"
                        + (f"（{worst['transaction']['merchant']}）" if worst["transaction"]["merchant"] else ""),
                        f"同类均值 ¥{worst['category_average']['yuan_text']}，是该笔的 1/{worst['multiple_of_average']:g}",
                        f"判定阈值 ¥{worst['threshold']['yuan_text']}",
                    ],
                    "level": "attention",
                }
            )
        if top_merchants and top_merchants[0]["count"] >= 3:
            merchant = top_merchants[0]
            recommendations.append(
                {
                    "id": "frequent_merchant",
                    "title": f"常去{merchant['merchant']}",
                    "message": "这是账本里出现次数最多的商户，累计金额如下。",
                    "evidence": [
                        f"{merchant['merchant']}共 {merchant['count']} 笔",
                        f"累计 ¥{merchant['spent']['yuan_text']}",
                    ],
                    "level": "info",
                }
            )
        if total_income > 0 and total_expense > total_income:
            recommendations.append(
                {
                    "id": "negative_balance",
                    "title": "累计支出超过收入",
                    "message": "账本记录的结余为负，建议结合完整收入来源核对是否漏记。",
                    "evidence": [
                        f"累计收入 ¥{Decimal(total_income) / 100:.2f}",
                        f"累计支出 ¥{Decimal(total_expense) / 100:.2f}",
                        f"结余 ¥{Decimal(total_income - total_expense) / 100:.2f}",
                    ],
                    "level": "attention",
                }
            )
        if not recommendations:
            recommendations.append(
                {
                    "id": "stable",
                    "title": "账本消费结构平稳",
                    "message": "基于已记录的真实账目，未发现明显集中、异常或剧烈环比变化。继续记账会让分析更可靠。",
                    "evidence": [
                        f"共分析 {expense_count} 笔支出、{total_count - expense_count} 笔收入",
                        f"支出合计 ¥{Decimal(total_expense) / 100:.2f}",
                    ],
                    "level": "positive",
                }
            )

    return {
        "has_data": total_count > 0,
        "transaction_count": total_count,
        "expense_count": expense_count,
        "total_expense": _money(total_expense),
        "scope": {
            "earliest_date": rows[0]["transaction_date"] if rows else None,
            "latest_date": rows[-1]["transaction_date"] if rows else None,
        },
        "habits": habits,
        "month_comparison": month_comparison,
        "anomalies": anomalies,
        "recommendations": recommendations,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 智能财务建议：打通账本 + 预算 + 储蓄（交接说明第 10 项）
#
# 硬约束：
#   1. 所有数字来自 get_summary / get_budget_status / list_savings_goals 的真实数据
#   2. 每条建议必须附 evidence，evidence 中必须含可核对的真实数字
#   3. 数据不足时明确提示，不编造习惯、趋势或可行性结论
# ---------------------------------------------------------------------------


def get_financial_advice() -> dict[str, Any]:
    """综合建议：本月预算执行 + 分类预算 + 储蓄目标叠加可行性 + 结余率。"""
    summary = get_summary(recent_limit=1)
    budget = get_budget_status()
    goals = list_savings_goals()
    balance = goals["balance_context"]

    total_income = int(summary["total_income"]["cents"])
    total_expense = int(summary["total_expense"]["cents"])
    month_income = int(summary["month_income"]["cents"])
    month_expense = int(summary["month_expense"]["cents"])
    month_label = summary["month_label"]
    has_transactions = int(summary["transaction_count"]) > 0

    items: list[dict[str, Any]] = []

    def _add(
        priority: str,
        advice_id: str,
        title: str,
        message: str,
        evidence: list[str],
        action: str = "",
    ) -> None:
        items.append(
            {
                "id": advice_id,
                "priority": priority,
                "title": title,
                "message": message,
                "evidence": evidence,
                "action": action,
            }
        )

    # ---- 1. 本月总预算执行 ----
    total_budget = next(
        (b for b in budget["items"] if b.get("is_total")), None
    )
    if total_budget:
        limit_cents = int(total_budget["amount_cents"])
        used_cents = int(total_budget["spent"]["cents"])
        pct = float(total_budget["usage_percentage"])
        status = total_budget["status"]
        if status == "over":
            _add(
                "critical",
                "budget_total_over",
                "本月总预算已超支",
                f"{month_label} 支出已超出总预算 ¥{Decimal(used_cents - limit_cents) / 100:.2f}。",
                [
                    f"月度总预算 ¥{total_budget['amount_yuan']}",
                    f"本月已支出 ¥{total_budget['spent']['yuan_text']}",
                    f"预算使用率 {pct:.1f}%",
                ],
                "到账本明细核对本月支出构成",
            )
        elif status == "warning":
            _add(
                "attention",
                "budget_total_warning",
                "本月总预算接近上限",
                f"已使用总预算的 {pct:.1f}%，剩余可支 ¥{total_budget['remaining']['yuan_text']}。",
                [
                    f"月度总预算 ¥{total_budget['amount_yuan']}",
                    f"本月已支出 ¥{total_budget['spent']['yuan_text']}",
                    f"剩余 ¥{total_budget['remaining']['yuan_text']}",
                ],
                "关注剩余天数与已花金额的关系",
            )
        else:
            _add(
                "info",
                "budget_total_safe",
                "本月总预算仍有余量",
                f"当前使用率 {pct:.1f}%，剩余 ¥{total_budget['remaining']['yuan_text']}。",
                [
                    f"月度总预算 ¥{total_budget['amount_yuan']}",
                    f"本月已支出 ¥{total_budget['spent']['yuan_text']}",
                    f"剩余 ¥{total_budget['remaining']['yuan_text']}",
                ],
            )
    elif has_transactions and month_expense > 0:
        _add(
            "info",
            "no_total_budget",
            "本月尚未设置总预算",
            f"{month_label} 已记录支出 ¥{Decimal(month_expense) / 100:.2f}，设置总预算后可自动跟踪使用进度。",
            [
                f"本月支出 ¥{Decimal(month_expense) / 100:.2f}",
                f"本月收入 ¥{Decimal(month_income) / 100:.2f}",
            ],
            "到预算管理页设置月度总预算",
        )

    # ---- 2. 分类预算超支 / 接近 ----
    for item in budget["items"]:
        if item.get("is_total") or item["status"] == "safe":
            continue
        over = item["status"] == "over"
        _add(
            "critical" if over else "attention",
            f"budget_category_{item['category']}",
            f"{item['category']}预算{'已超支' if over else '接近上限'}",
            f"{item['category']}预算使用率 {item['usage_percentage']:.1f}%，"
            + (
                f"超出 ¥{Decimal(-int(item['remaining']['cents'])) / 100:.2f}。"
                if over
                else f"剩余 ¥{item['remaining']['yuan_text']}。"
            ),
            [
                f"{item['category']}预算 ¥{item['amount_yuan']}",
                f"本月已花 ¥{item['spent']['yuan_text']}",
                f"使用率 {item['usage_percentage']:.1f}%",
                f"共 {item['transaction_count']} 笔账目",
            ],
            "到账本明细按分类核对",
        )

    # ---- 3. 有支出但未设预算的分类（最多 3 条，按金额降序）----
    for unbudgeted in budget["unbudgeted_categories"][:3]:
        _add(
            "info",
            f"unbudgeted_{unbudgeted['category']}",
            f"{unbudgeted['category']}尚未设置预算",
            f"本月{unbudgeted['category']}已支出 ¥{unbudgeted['spent']['yuan_text']}，暂无对应预算可比。",
            [
                f"本月{unbudgeted['category']}支出 ¥{unbudgeted['spent']['yuan_text']}",
                "该分类当前无预算记录",
            ],
            "到预算管理页为它设置分类预算",
        )

    # ---- 4. 储蓄目标叠加可行性（合计需求 vs 真实月均结余）----
    active_goals = [g for g in goals["items"] if g["status"] == "active"]
    total_required = sum(int(g["required_per_month"]["cents"]) for g in active_goals)
    if total_required > 0:
        avg_cents = int(balance["average_balance"]["cents"])
        evidence = [
            f"进行中目标 {len(active_goals)} 个",
            f"合计每月需存 ¥{Decimal(total_required) / 100:.2f}",
            f"近 {balance['months']} 个月（有记录 {balance['active_months']} 个月）月均结余 "
            f"¥{balance['average_balance']['yuan_text']}",
        ]
        if not balance["has_history"]:
            _add(
                "info",
                "savings_no_data",
                "储蓄目标暂无法评估可行性",
                "账本暂无收支记录，无法判断月均结余是否覆盖储蓄目标；不会凭空推测。",
                evidence,
                "先记录日常收支，再来查看可行性",
            )
        elif avg_cents <= 0:
            _add(
                "attention",
                "savings_no_surplus",
                "当前结余不足以支撑储蓄计划",
                "账本月均结余不为正，按当前收支节奏暂无可用结余用于储蓄。",
                evidence,
                "核对是否漏记收入，或调整目标金额/日期",
            )
        elif total_required <= avg_cents:
            _add(
                "positive",
                "savings_feasible",
                "储蓄目标在结余承受范围内",
                f"月均结余可覆盖全部目标的每月需存，富余 ¥{Decimal(avg_cents - total_required) / 100:.2f}。",
                evidence,
            )
        else:
            gap = total_required - avg_cents
            _add(
                "attention",
                "savings_overload",
                "多个储蓄目标合计需存高于月均结余",
                f"每月缺口 ¥{Decimal(gap) / 100:.2f}，可考虑延长目标日期或调整金额。",
                evidence,
                "到储蓄计划页调整目标日期或金额",
            )

    # ---- 5. 结余率（仅收入有真实记录时计算）----
    if total_income > 0:
        rate = (total_income - total_expense) / total_income * 100
        _add(
            "positive" if rate >= 20 else "info",
            "savings_rate",
            "账本结余率",
            f"累计结余占累计收入的 {rate:.1f}%。"
            + ("这是账本口径，完整财务画像取决于收入是否记录齐全。" if rate < 0 else ""),
            [
                f"累计收入 ¥{Decimal(total_income) / 100:.2f}",
                f"累计支出 ¥{Decimal(total_expense) / 100:.2f}",
                f"结余 ¥{Decimal(total_income - total_expense) / 100:.2f}",
            ],
        )
    elif has_transactions:
        _add(
            "info",
            "no_income_record",
            "账本暂无收入记录",
            "结余率无法计算；若收入未记入账本，结余类指标会偏低，建议补记。",
            [
                f"账本记录 {summary['transaction_count']} 笔，收入合计 ¥0.00",
                f"支出合计 ¥{Decimal(total_expense) / 100:.2f}",
            ],
            "补记收入后可获得完整财务画像",
        )

    # ---- 6. 完全没有可分析内容时的兜底 ----
    if not items:
        _add(
            "info",
            "no_data",
            "还没有可分析的财务数据",
            "先记下几笔真实收支；小柴不会在空账本上编造建议。",
            ["当前账本记录数为 0，预算数 0，储蓄目标数 0。"],
            "在聊天里说一笔收支，或到账本明细手动新增",
        )

    priority_order = {"critical": 0, "attention": 1, "info": 2, "positive": 3}
    items.sort(key=lambda i: priority_order.get(i["priority"], 9))

    return {
        "has_data": has_transactions,
        "has_any_goal": bool(budget["has_budget"] or goals["items"]),
        "month": month_label,
        "items": items,
        "context": {
            "total_income": summary["total_income"],
            "total_expense": summary["total_expense"],
            "balance": summary["balance"],
            "month_income": summary["month_income"],
            "month_expense": summary["month_expense"],
            "month_balance": summary["month_balance"],
            "budget_count": budget["budget_count"],
            "budget_alert_count": budget["alert_count"],
            "goal_count": len(goals["items"]),
            "active_goal_count": len(active_goals),
            "average_monthly_balance": balance["average_balance"],
            "balance_months": balance["months"],
            "balance_active_months": balance["active_months"],
            "total_required_per_month": _money(total_required),
        },
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 人生选择模拟：财务资料 + 确定性计算内核（spec 4.8 / 5.5）
#
# 设计约束：
# - 所有金额由程序确定性计算，模型只负责解释，不得自行推算数字。
# - 金额按分存储与计算，用 Decimal 避免浮点误差。
# - 关键字段缺失时必须追问，不得把历史消费额当成「必要支出」。
# - 不替用户做决定：只给方案对比、假设与风险，不给「你应该」。
# - financial_profiles 是单用户本地 profile，user_id 固定 local。
# ---------------------------------------------------------------------------

LOCAL_PROFILE_ID = "local"

# 模拟结果状态：need_more_info=缺关键字段需追问；feasible=基础情景可行；gap=存在资金缺口
SIM_STATUS_NEED_INFO = "need_more_info"
SIM_STATUS_FEASIBLE = "feasible"
SIM_STATUS_GAP = "gap"

_SIM_REQUIRED_FIELDS = (
    ("current_savings", "当前储蓄金额"),
    ("monthly_income", "每月可支配收入"),
    ("monthly_expense", "每月必要支出"),
    ("target_amount", "目标金额"),
    ("months", "目标完成期限（月）"),
)


def _amount_to_cents(value: Any, field: str, *, allow_zero: bool = True) -> int:
    """金额转分：允许 0（储备可为 0），拒绝负数与超过分的精度。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise FinanceValidationError(f"{field}不能为空。")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise FinanceValidationError(f"{field}无效，请提供数字。")
    if not amount.is_finite():
        raise FinanceValidationError(f"{field}必须是有限数字。")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise FinanceValidationError(f"{field}必须大于 0。" if not allow_zero else f"{field}不能为负数。")
    if amount.as_tuple().exponent < -2:
        raise FinanceValidationError(f"{field}最多精确到分。")
    return int(amount.quantize(Decimal("0.01")) * 100)


def _profile_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "user_id": row["user_id"],
        "current_savings": _money(int(row["current_savings_cents"])),
        "monthly_income": _money(int(row["monthly_income_cents"])),
        "monthly_expense": _money(int(row["monthly_expense_cents"])),
        "minimum_cash_reserve": _money(int(row["minimum_cash_reserve_cents"])),
        "updated_at": row["updated_at"],
    }


def get_financial_profile() -> dict[str, Any]:
    """读取本地财务资料；未保存过时返回全 0 并记录 has_data=false。"""
    with closing(_connect()) as conn:
        init_database(conn)
        row = conn.execute(
            "SELECT * FROM financial_profiles WHERE user_id = ?", (LOCAL_PROFILE_ID,)
        ).fetchone()
    if row is None:
        return {
            "has_data": False,
            "user_id": LOCAL_PROFILE_ID,
            "current_savings": _money(0),
            "monthly_income": _money(0),
            "monthly_expense": _money(0),
            "minimum_cash_reserve": _money(0),
            "updated_at": None,
        }
    result = _profile_to_dict(row)
    return {"has_data": True, **result}


def save_financial_profile(data: dict[str, Any]) -> dict[str, Any]:
    """保存（upsert）本地财务资料，金额允许 0（如最低储备），拒绝负数。"""
    if not isinstance(data, dict):
        raise FinanceValidationError("财务资料格式不正确。")
    values = {
        "current_savings_cents": _amount_to_cents(data.get("current_savings"), "当前储蓄金额"),
        "monthly_income_cents": _amount_to_cents(data.get("monthly_income"), "每月可支配收入"),
        "monthly_expense_cents": _amount_to_cents(data.get("monthly_expense"), "每月必要支出"),
        "minimum_cash_reserve_cents": _amount_to_cents(
            data.get("minimum_cash_reserve", 0), "最低现金余额"
        ),
    }
    now = datetime.now().isoformat(timespec="seconds")
    with closing(_connect()) as conn:
        init_database(conn)
        conn.execute(
            """
            INSERT INTO financial_profiles
                (user_id, current_savings_cents, monthly_income_cents,
                 monthly_expense_cents, minimum_cash_reserve_cents, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                current_savings_cents = excluded.current_savings_cents,
                monthly_income_cents = excluded.monthly_income_cents,
                monthly_expense_cents = excluded.monthly_expense_cents,
                minimum_cash_reserve_cents = excluded.minimum_cash_reserve_cents,
                updated_at = excluded.updated_at
            """,
            (
                LOCAL_PROFILE_ID,
                values["current_savings_cents"],
                values["monthly_income_cents"],
                values["monthly_expense_cents"],
                values["minimum_cash_reserve_cents"],
                now,
            ),
        )
        conn.commit()
    result = get_financial_profile()
    result["message"] = "财务资料已保存。"
    return result


def derive_finance_baseline() -> dict[str, Any]:
    """从真实账本派生模拟参考值（近 3 个月有记录月份）。

    重要：派生出的 monthly_expense 是「历史平均消费」，不等于「必要支出」，
    只作为参考提示；spec 4.8.2 明确禁止把历史消费额直接等同于必要支出。
    """
    with closing(_connect()) as conn:
        init_database(conn)
        rows = conn.execute(
            """
            SELECT substr(transaction_date, 1, 7) AS ym,
                   COALESCE(SUM(CASE WHEN transaction_type = '收入' THEN amount_cents ELSE 0 END), 0) AS income,
                   COALESCE(SUM(CASE WHEN transaction_type = '支出' THEN amount_cents ELSE 0 END), 0) AS expense
            FROM transactions
            WHERE transaction_date >= date('now', '-3 months')
            GROUP BY ym
            """
        ).fetchall()
    active = [r for r in rows if int(r["income"]) > 0 or int(r["expense"]) > 0]
    if not active:
        return {
            "has_data": False,
            "monthly_income": _money(0),
            "monthly_expense": _money(0),
            "months": 0,
            "note": "账本近 3 个月暂无记录，无法派生参考值，请手动填写。",
        }
    avg_income = int(mean(int(r["income"]) for r in active))
    avg_expense = int(mean(int(r["expense"]) for r in active))
    return {
        "has_data": True,
        "monthly_income": _money(avg_income),
        "monthly_expense": _money(avg_expense),
        "months": len(active),
        "note": (
            "来自账本近 3 个月有记录月份的平均收支，仅供参考。"
            "平均消费不等于必要支出，请按实际情况核对后再使用。"
        ),
    }


def simulate_goal(
    *,
    current_savings: Any = None,
    monthly_income: Any = None,
    monthly_expense: Any = None,
    minimum_cash_reserve: Any = None,
    target_amount: Any = None,
    months: Any = None,
    other_goals_monthly: Any = 0,
    expected_large_expense: Any = 0,
) -> dict[str, Any]:
    """人生选择模拟的确定性计算内核（spec 4.8.3）。

    所有数值由本函数计算，调用方（工具/API/模型）不得自行推算。
    - 关键字段缺失 → status=need_more_info，附 missing_fields 与追问话术。
    - months<=0 → 校验失败；收入/支出为负 → 校验失败。
    - 结果只做对比与提示，不构成专业财务建议，不替用户决定。
    """
    # 1) 缺失检测：None 或空串视为缺失，先追问，不猜测。
    raw = {
        "current_savings": current_savings,
        "monthly_income": monthly_income,
        "monthly_expense": monthly_expense,
        "target_amount": target_amount,
        "months": months,
    }
    missing = [
        {"field": field, "label": label}
        for field, label in _SIM_REQUIRED_FIELDS
        if raw[field] is None or (isinstance(raw[field], str) and not raw[field].strip())
    ]
    if missing:
        labels = "、".join(item["label"] for item in missing)
        return {
            "ok": True,
            "status": SIM_STATUS_NEED_INFO,
            "missing_fields": [item["field"] for item in missing],
            "clarification_question": f"要完成这次模拟，还需要你补充：{labels}。请提供这些数字。",
            "message": "缺少关键财务信息，小柴不会猜测。请补充后再计算。",
            "disclaimer": "模拟结果依赖你提供的数据和假设，不构成专业财务建议，也不替你做决定。",
        }

    # 2) 严格校验金额与期限。
    savings_cents = _amount_to_cents(current_savings, "当前储蓄金额")
    income_cents = _amount_to_cents(monthly_income, "每月可支配收入")
    expense_cents = _amount_to_cents(monthly_expense, "每月必要支出")
    target_cents = _amount_to_cents(target_amount, "目标金额", allow_zero=False)
    reserve_cents = _amount_to_cents(minimum_cash_reserve if minimum_cash_reserve is not None else 0, "最低现金余额")
    other_goals_cents = _amount_to_cents(other_goals_monthly if other_goals_monthly is not None else 0, "其他储蓄目标月支出")
    large_expense_cents = _amount_to_cents(expected_large_expense if expected_large_expense is not None else 0, "预期大额支出")

    try:
        period = int(str(months).strip())
    except (ValueError, TypeError):
        raise FinanceValidationError("目标完成期限必须是正整数（月）。")
    if period <= 0:
        raise FinanceValidationError("目标完成期限必须大于 0 个月。")
    if period > 600:
        raise FinanceValidationError("目标完成期限不能超过 600 个月（50 年）。")

    # 3) 核心计算（全部按分，Decimal 保证可复算）。
    monthly_surplus = income_cents - expense_cents - other_goals_cents
    # 当前可用于目标的储蓄 = 储蓄 - 最低现金余额 - 预期大额支出，下限 0
    available_savings = max(0, savings_cents - reserve_cents - large_expense_cents)
    gap = max(0, target_cents - available_savings)
    required_per_month_d = Decimal(gap) / Decimal(period)
    required_per_month = int(required_per_month_d.quantize(Decimal("1"), rounding="ROUND_CEILING"))
    feasible = monthly_surplus > 0 and required_per_month <= monthly_surplus

    assumptions = [
        f"当前储蓄 {Decimal(savings_cents) / 100:.2f} 元中，扣除最低现金余额 "
        f"{Decimal(reserve_cents) / 100:.2f} 元与预期大额支出 "
        f"{Decimal(large_expense_cents) / 100:.2f} 元后，其余可用于该目标。",
        f"每月可支配收入 {Decimal(income_cents) / 100:.2f} 元、必要支出 "
        f"{Decimal(expense_cents) / 100:.2f} 元在目标期内保持稳定。",
    ]
    if other_goals_cents:
        assumptions.append(
            f"每月已为其他储蓄目标预留 {Decimal(other_goals_cents) / 100:.2f} 元，不计入本目标结余。"
        )
    risks = [
        "模拟结果依赖你提供的数据和假设，收入或支出变化会影响结论。",
        "未计入通货膨胀、投资收益、突发支出与税费等因素。",
    ]
    if reserve_cents == 0:
        risks.append("你未设置最低现金余额，模拟默认全部储蓄都可用于目标；如有应急资金需求请补充。")
    if monthly_surplus <= 0:
        risks.append("当前每月可结余不足以支撑额外储蓄，基础情景下无法按期完成。")

    # 4) 三方案对比（spec 4.8.4）：A 按期存 / B 延长时间 / C 降低预算。
    # A：保持目标金额与期限
    scenario_a = {
        "key": "A",
        "name": "按目标期限平均储蓄",
        "target_amount": _money(target_cents),
        "months": period,
        "monthly_required": _money(required_per_month),
        "feasible": feasible,
        "impact": (
            f"每月需额外留出 {Decimal(required_per_month) / 100:.2f} 元，"
            f"{'在每月可结余范围内' if feasible else '超出每月可结余，需调整'}"
        ),
        "end_funds": _money(max(0, available_savings + monthly_surplus * period)),
        "assumption": f"假设每月可结余 {Decimal(max(0, monthly_surplus)) / 100:.2f} 元且保持稳定。",
    }

    # B：保持月储蓄上限（用满可结余），反推所需月数
    if monthly_surplus > 0 and gap > 0:
        needed_months = int((Decimal(gap) / Decimal(monthly_surplus)).to_integral_value(rounding="ROUND_CEILING"))
        b_feasible = True
        b_note = f"按每月可结余 {Decimal(monthly_surplus) / 100:.2f} 元，约需 {needed_months} 个月。"
    elif gap == 0:
        needed_months = 0
        b_feasible = True
        b_note = "现有可用储蓄已覆盖目标金额，无需额外储蓄。"
    else:
        needed_months = None
        b_feasible = False
        b_note = "每月可结余不足以储蓄，无法通过延长时间达成。"
    scenario_b = {
        "key": "B",
        "name": "延后目标时间",
        "target_amount": _money(target_cents),
        "months": needed_months,
        "monthly_required": _money(max(0, monthly_surplus)),
        "feasible": b_feasible,
        "impact": b_note,
        "end_funds": _money(target_cents),
        "assumption": "假设每月可结余全部投入该目标，且期间无大额支出。",
    }

    # C：保持期限与月结余，反推可达到的目标金额
    attainable = max(0, available_savings + monthly_surplus * period)
    scenario_c = {
        "key": "C",
        "name": "降低目标预算",
        "target_amount": _money(attainable),
        "months": period,
        "monthly_required": _money(max(0, monthly_surplus)),
        "feasible": attainable >= target_cents,
        "impact": (
            f"在 {period} 个月内最多可积累 {Decimal(attainable) / 100:.2f} 元，"
            f"{'可覆盖原目标' if attainable >= target_cents else f'比原目标少 {Decimal(max(0, target_cents - attainable)) / 100:.2f} 元'}"
        ),
        "end_funds": _money(attainable),
        "assumption": "假设每月可结余全部投入该目标，且不降低必要支出。",
    }

    status = SIM_STATUS_FEASIBLE if feasible else SIM_STATUS_GAP
    return {
        "ok": True,
        "status": status,
        "inputs": {
            "current_savings": _money(savings_cents),
            "monthly_income": _money(income_cents),
            "monthly_expense": _money(expense_cents),
            "minimum_cash_reserve": _money(reserve_cents),
            "other_goals_monthly": _money(other_goals_cents),
            "expected_large_expense": _money(large_expense_cents),
            "target_amount": _money(target_cents),
            "months": period,
        },
        "metrics": {
            "monthly_surplus": _money(monthly_surplus),
            "available_savings": _money(available_savings),
            "gap": _money(gap),
            "required_per_month": _money(required_per_month),
            "required_per_month_exact": f"{required_per_month_d:.2f}",
            "feasible": feasible,
        },
        "scenarios": [scenario_a, scenario_b, scenario_c],
        "assumptions": assumptions,
        "risks": risks,
        "formula": {
            "monthly_surplus": "每月可结余 = 每月可支配收入 − 每月必要支出 − 其他目标月预留",
            "available_savings": "可用储蓄 = max(0, 当前储蓄 − 最低现金余额 − 预期大额支出)",
            "gap": "资金缺口 = max(0, 目标金额 − 可用储蓄)",
            "required_per_month": "每月所需储蓄 = ⌈资金缺口 ÷ 剩余月数⌉（向上取整到分）",
            "feasible": "可行 = 每月所需储蓄 ≤ 每月可结余",
        },
        "message": (
            "基础情景下可行。" if feasible
            else "存在资金缺口，请比较下方方案后自行决定。"
        ),
        "disclaimer": "模拟结果依赖你提供的数据和假设，不构成专业财务建议，也不替你做决定。",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
