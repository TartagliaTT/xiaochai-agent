"""人生选择模拟：确定性计算、缺失追问、三方案对比、财务资料 CRUD。

所有测试使用临时 SQLite 文件，绝不触碰 data/finance.sqlite 中的真实账目。
验收样例来自 spec 11.2 测试任务 B。
"""
from __future__ import annotations

import sqlite3

import pytest

from utils import finance_store as fs
from utils.finance_store import FinanceValidationError


@pytest.fixture
def sim_db(tmp_path, monkeypatch):
    """指向临时库，建立完整 schema（含 financial_profiles）。"""
    db_path = tmp_path / "simulation-test.sqlite"
    monkeypatch.setattr(fs, "get_db_path", lambda: db_path)
    conn = sqlite3.connect(str(db_path))
    fs.init_database(conn)
    conn.close()
    return db_path


def test_spec_acceptance_sample(sim_db):
    """spec 11.2：5000/3000/1800/6月/8000 → 结余1200、缺口3000、每月500、可行。"""
    r = fs.simulate_goal(
        current_savings=5000, monthly_income=3000, monthly_expense=1800,
        target_amount=8000, months=6,
    )
    assert r["status"] == "feasible"
    m = r["metrics"]
    assert m["monthly_surplus"]["cents"] == 120000
    assert m["gap"]["cents"] == 300000
    assert m["required_per_month"]["cents"] == 50000
    assert m["feasible"] is True
    assert "5000.00" in r["assumptions"][0]  # 明确假设储蓄可用于目标
    assert "不构成专业财务建议" in r["disclaimer"]


def test_three_scenarios_present(sim_db):
    r = fs.simulate_goal(
        current_savings=5000, monthly_income=3000, monthly_expense=1800,
        target_amount=8000, months=6,
    )
    assert [s["key"] for s in r["scenarios"]] == ["A", "B", "C"]
    a, b, c = r["scenarios"]
    assert a["months"] == 6
    assert a["monthly_required"]["cents"] == 50000
    assert b["name"] == "延后目标时间"
    assert b["months"] == 3  # 缺口 3000 / 月结余 1200 = 3 个月
    assert c["name"] == "降低目标预算"
    assert all("assumption" in s and "impact" in s for s in r["scenarios"])


def test_missing_fields_trigger_clarification(sim_db):
    r = fs.simulate_goal(current_savings=5000, target_amount=8000)
    assert r["status"] == "need_more_info"
    assert "monthly_income" in r["missing_fields"]
    assert "monthly_expense" in r["missing_fields"]
    assert "months" in r["missing_fields"]
    assert "补充" in r["clarification_question"]
    assert "metrics" not in r


def test_minimum_cash_reserve_constraint(sim_db):
    """储备从储蓄中扣除；储备过高导致每月所需超过结余时不可行。"""
    r = fs.simulate_goal(
        current_savings=5000, monthly_income=3000, monthly_expense=1800,
        minimum_cash_reserve=3000, target_amount=8000, months=6,
    )
    assert r["metrics"]["available_savings"]["cents"] == 200000
    assert r["metrics"]["gap"]["cents"] == 600000
    assert r["metrics"]["feasible"] is True  # 每月 1000 ≤ 结余 1200

    r2 = fs.simulate_goal(
        current_savings=5000, monthly_income=3000, monthly_expense=1800,
        minimum_cash_reserve=5000, target_amount=8000, months=6,
    )
    assert r2["status"] == "gap"
    assert r2["metrics"]["feasible"] is False
    assert r2["scenarios"][1]["feasible"] is True  # B 延长时间兜底


def test_generic_goal_with_large_expense(sim_db):
    """通用目标（非旅行）+ 预期大额支出，仍按同一套内核计算。"""
    r = fs.simulate_goal(
        current_savings=2000, monthly_income=5000, monthly_expense=3000,
        target_amount=10000, months=10, expected_large_expense=1000,
    )
    assert r["metrics"]["available_savings"]["cents"] == 100000
    assert r["metrics"]["gap"]["cents"] == 900000
    assert r["metrics"]["required_per_month"]["cents"] == 90000


def test_other_goals_monthly_reduces_surplus(sim_db):
    r = fs.simulate_goal(
        current_savings=0, monthly_income=5000, monthly_expense=2000,
        other_goals_monthly=1500, target_amount=6000, months=6,
    )
    assert r["metrics"]["monthly_surplus"]["cents"] == 150000
    assert r["metrics"]["required_per_month"]["cents"] == 100000


def test_invalid_inputs_rejected(sim_db):
    with pytest.raises(FinanceValidationError):
        fs.simulate_goal(
            current_savings=-1, monthly_income=3000, monthly_expense=1800,
            target_amount=8000, months=6,
        )
    with pytest.raises(FinanceValidationError):
        fs.simulate_goal(
            current_savings=5000, monthly_income=3000, monthly_expense=1800,
            target_amount=8000, months=0,
        )
    with pytest.raises(FinanceValidationError):
        fs.simulate_goal(
            current_savings=5000, monthly_income=3000, monthly_expense=1800,
            target_amount=8000, months="abc",
        )


def test_no_income_cannot_save(sim_db):
    """月结余为 0 或负时，按期方案不可行，但 B/C 仍给出对比。"""
    r = fs.simulate_goal(
        current_savings=0, monthly_income=1800, monthly_expense=1800,
        target_amount=6000, months=6,
    )
    assert r["status"] == "gap"
    assert r["metrics"]["feasible"] is False
    assert r["scenarios"][1]["feasible"] is False


def test_profile_crud(sim_db):
    assert fs.get_financial_profile()["has_data"] is False
    saved = fs.save_financial_profile({
        "current_savings": 5000, "monthly_income": 3000,
        "monthly_expense": 1800, "minimum_cash_reserve": 1000,
    })
    assert saved["has_data"] is True
    loaded = fs.get_financial_profile()
    assert loaded["current_savings"]["cents"] == 500000
    assert loaded["minimum_cash_reserve"]["cents"] == 100000
    # upsert 覆盖
    fs.save_financial_profile({
        "current_savings": 8000, "monthly_income": 4000,
        "monthly_expense": 2000, "minimum_cash_reserve": 0,
    })
    assert fs.get_financial_profile()["current_savings"]["cents"] == 800000


def test_profile_rejects_negative(sim_db):
    with pytest.raises(FinanceValidationError):
        fs.save_financial_profile({
            "current_savings": -1, "monthly_income": 3000,
            "monthly_expense": 1800, "minimum_cash_reserve": 0,
        })


def test_baseline_from_ledger(sim_db):
    """账本派生参考值；平均消费带警示，不等于必要支出。"""
    conn = sqlite3.connect(str(sim_db))
    conn.execute(
        "INSERT INTO transactions (transaction_type, amount_cents, category, transaction_date, created_at)"
        " VALUES ('收入', 300000, '工资', date('now'), datetime('now'))"
    )
    conn.execute(
        "INSERT INTO transactions (transaction_type, amount_cents, category, transaction_date, created_at)"
        " VALUES ('支出', 150000, '餐饮', date('now'), datetime('now'))"
    )
    conn.commit()
    conn.close()
    base = fs.derive_finance_baseline()
    assert base["has_data"] is True
    assert base["monthly_income"]["cents"] == 300000
    assert base["monthly_expense"]["cents"] == 150000
    assert "不等于必要支出" in base["note"]


def test_formula_disclosed(sim_db):
    r = fs.simulate_goal(
        current_savings=5000, monthly_income=3000, monthly_expense=1800,
        target_amount=8000, months=6,
    )
    assert set(r["formula"].keys()) == {
        "monthly_surplus", "available_savings", "gap", "required_per_month", "feasible"
    }
