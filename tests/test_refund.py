"""退款识别与净支出：数据层迁移、退款校验、净口径统计、OCR 退款分流。

所有测试使用临时 SQLite 文件，绝不触碰 data/finance.sqlite 中的真实账目。
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from utils import finance_store as fs
from utils import receipt_ocr as ocr
from utils.finance_store import FinanceValidationError


@pytest.fixture
def refund_db(tmp_path, monkeypatch):
    """指向临时库，并预建一张只有 8 列的旧表 + 一笔历史支出，模拟升级场景。"""
    db_path = tmp_path / "refund-test.sqlite"
    monkeypatch.setattr(fs, "get_db_path", lambda: db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_type TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            category TEXT NOT NULL,
            transaction_date TEXT NOT NULL,
            merchant TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        "INSERT INTO transactions (transaction_type, amount_cents, category, transaction_date, merchant, note, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        ("支出", 19900, "购物", "2026-11-20", "某商城", "历史订单", "2026-11-20T10:00:00"),
    )
    conn.commit()
    conn.close()
    return db_path


def test_migration_preserves_history(refund_db):
    """旧表增量迁移：新列补齐，历史行归入 expense/paid，金额不变。"""
    conn = sqlite3.connect(str(refund_db))
    fs.init_database(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(transactions)").fetchall()]
    conn.close()
    assert "direction" in cols and "related_transaction_id" in cols
    assert "transaction_status" in cols and "order_id" in cols

    t1 = fs.get_transaction(1)
    assert t1["amount_yuan"] == "199.00"
    assert t1["direction"] == "expense"
    assert t1["transaction_status"] == "paid"
    assert t1["review_status"] == "confirmed"


def test_net_expense_after_partial_refund(refund_db):
    """净支出 = 原支出 − 成功退款；gross/refund 字段便于追溯。"""
    fs.create_transaction({
        "transaction_type": "支出", "amount": "99.00", "category": "购物",
        "transaction_date": "2026-11-22", "merchant": "某商城", "note": "退款成功",
        "direction": "refund", "transaction_status": "refunded_partial",
        "related_transaction_id": "1", "source_type": "image", "review_status": "confirmed",
    })
    s = fs.get_summary()
    assert s["gross_expense"]["cents"] == 19900
    assert s["refund_total"]["cents"] == 9900
    assert s["total_expense"]["cents"] == 10000


def test_refund_cannot_exceed_original(refund_db):
    """累计成功退款超过原交易金额时被拒绝。"""
    fs.create_transaction({
        "transaction_type": "支出", "amount": "99.00", "category": "购物",
        "transaction_date": "2026-11-22", "direction": "refund",
        "transaction_status": "refunded_partial", "related_transaction_id": "1",
    })
    with pytest.raises(FinanceValidationError):
        fs.create_transaction({
            "transaction_type": "支出", "amount": "100.01", "category": "购物",
            "transaction_date": "2026-11-23", "direction": "refund",
            "transaction_status": "refunded_partial", "related_transaction_id": "1",
        })


def test_refund_requires_original(refund_db):
    """退款必须关联一笔存在的原交易。"""
    with pytest.raises(FinanceValidationError):
        fs.create_transaction({
            "transaction_type": "支出", "amount": "10.00", "category": "购物",
            "transaction_date": "2026-11-23", "direction": "refund",
            "transaction_status": "refunded_full",
        })


def test_full_refund_zeroes_net_expense(refund_db):
    """全额退款后净支出归零，且退款明细齐备。"""
    fs.create_transaction({
        "transaction_type": "支出", "amount": "99.00", "category": "购物",
        "transaction_date": "2026-11-22", "direction": "refund",
        "transaction_status": "refunded_partial", "related_transaction_id": "1",
    })
    fs.create_transaction({
        "transaction_type": "支出", "amount": "100.00", "category": "购物",
        "transaction_date": "2026-11-24", "direction": "refund",
        "transaction_status": "refunded_full", "related_transaction_id": "1",
    })
    assert fs.get_summary()["total_expense"]["cents"] == 0
    detail = fs.get_refunds_for_transaction(1)
    assert len(detail["refunds"]) == 2
    assert detail["is_fully_refunded"] is True
    assert detail["net_expense"]["cents"] == 0


def test_category_stats_use_net(refund_db):
    """分类支出统计按净口径：退款归集到原交易的分类。"""
    fs.create_transaction({
        "transaction_type": "支出", "amount": "199.00", "category": "购物",
        "transaction_date": "2026-11-24", "direction": "refund",
        "transaction_status": "refunded_full", "related_transaction_id": "1",
    })
    cs = fs.get_category_stats()
    item = next(i for i in cs["items"] if i["category"] == "购物")
    assert item["gross"]["cents"] == 19900
    assert item["refund"]["cents"] == 19900
    assert item["total"]["cents"] == 0


def test_match_refund_candidates(refund_db):
    """候选匹配：金额/商户/日期接近的原交易入选，低置信度被过滤。"""
    cands = fs.match_refund_candidates(amount_cents=19900, transaction_date="2026-11-21", merchant="某商城")
    assert cands["candidates"] and cands["candidates"][0]["id"] == 1
    low = fs.match_refund_candidates(amount_cents=100, transaction_date="2026-12-01", merchant="无关商家")
    assert not low["candidates"]


class _FakeModel:
    """返回固定 OCR JSON，不依赖真实视觉模型。"""
    def __init__(self, payload):
        self.payload = payload

    def invoke(self, messages):
        class R:
            pass
        r = R()
        r.content = json.dumps(self.payload, ensure_ascii=False)
        return r


_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
_BASE = dict(amount="35.50", transaction_date="2026-11-28", merchant="某店",
             category="餐饮", note="午餐", confidence=0.9, raw_text="合计 35.50")


def _run_ocr(payload):
    return ocr.recognize_receipt(_PNG, "image/png", model=_FakeModel(payload), today="2026-11-28")


def test_ocr_normal_expense_is_recorded(refund_db):
    """普通支出：正常入账，不跳过。"""
    r = _run_ocr({**_BASE, "refund_type": "none"})
    assert r["refund_type"] == "none"
    assert r["skip_recommended"] is False
    assert r["candidate"]["direction"] == "expense"


def test_ocr_expense_already_refunded_is_skipped(refund_db):
    """情形1：支出（已退款）→ 标记不入账，并给出可关联的原交易候选。"""
    fs.init_database(sqlite3.connect(str(refund_db)))
    fs.create_transaction({
        "transaction_type": "支出", "amount": "199.00", "category": "购物",
        "transaction_date": "2026-11-20", "merchant": "某商城", "note": "原订单",
    })
    r = _run_ocr({**_BASE, "amount": "199.00", "merchant": "某商城",
                  "transaction_date": "2026-11-21", "refund_type": "expense_refunded",
                  "note": "订单（已退款）"})
    assert r["refund_type"] == "expense_refunded"
    assert r["skip_recommended"] is True
    assert r["candidate"]["direction"] == "refund"
    assert r["candidate"]["transaction_status"] == "refunded_full"
    assert len(r["refund_candidates"]) >= 1


def test_ocr_merchant_refund_income_is_skipped(refund_db):
    """情形2：商家退款所得收入 → 标记不入账。"""
    r = _run_ocr({**_BASE, "refund_type": "refund_income", "note": "商家退款到账"})
    assert r["refund_type"] == "refund_income"
    assert r["skip_recommended"] is True
    assert r["candidate"]["transaction_type"] == "收入"


def test_ocr_unknown_status_defaults_to_record(refund_db):
    """拿不准时默认按普通账处理，不误跳过。"""
    r = _run_ocr({**_BASE, "note": "状态不明"})
    assert r["refund_type"] == "none"
    assert r["skip_recommended"] is False
