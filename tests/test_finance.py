"""小柴账本：数据层校验、CRUD、统计与 API 连通性测试。

所有测试使用临时 SQLite 文件，绝不触碰 data/finance.sqlite 中的真实账目。
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from server.app import create_app
from utils import finance_store, receipt_ocr
from utils.finance_store import FinanceValidationError
from utils.receipt_ocr import ReceiptRecognitionError


@pytest.fixture
def finance_db(tmp_path, monkeypatch):
    """把数据层指向临时数据库。"""
    db_path = tmp_path / "finance-test.sqlite"
    monkeypatch.setattr(finance_store, "get_db_path", lambda: db_path)
    return db_path


def _sample(expense: bool = True, **overrides):
    payload = {
        "transaction_type": "支出" if expense else "收入",
        "amount": "35.50",
        "category": "餐饮",
        "transaction_date": "2026-11-27",
        "merchant": "学校食堂",
        "note": "午餐",
    }
    payload.update(overrides)
    return payload


# ---------- 数据层 ----------

def test_create_and_list(finance_db):
    created = finance_store.create_transaction(_sample())
    assert created["id"] > 0
    assert created["amount_cents"] == 3550
    assert created["amount_yuan"] == "35.50"
    assert created["merchant"] == "学校食堂"

    finance_store.create_transaction(
        _sample(transaction_type="收入", amount=2000, category="工资", note="兼职")
    )
    result = finance_store.list_transactions()
    assert result["total"] == 2
    assert len(result["items"]) == 2

    only_expense = finance_store.list_transactions(transaction_type="支出")
    assert only_expense["total"] == 1
    assert only_expense["items"][0]["category"] == "餐饮"

    by_keyword = finance_store.list_transactions(keyword="兼职")
    assert by_keyword["total"] == 1
    assert by_keyword["items"][0]["transaction_type"] == "收入"

    by_range = finance_store.list_transactions(
        date_from="2026-11-01", date_to="2026-11-30"
    )
    assert by_range["total"] == 2


def test_update_and_delete(finance_db):
    item = finance_store.create_transaction(_sample())
    updated = finance_store.update_transaction(item["id"], {"amount": "40.00", "note": "晚餐"})
    assert updated["amount_cents"] == 4000
    assert updated["note"] == "晚餐"
    assert updated["category"] == "餐饮"  # 未提交字段保持不变

    assert finance_store.get_transaction(item["id"])["amount_yuan"] == "40.00"
    assert finance_store.delete_transaction(item["id"]) is True
    assert finance_store.get_transaction(item["id"]) is None
    assert finance_store.delete_transaction(item["id"]) is False


def test_validation(finance_db):
    bad_payloads = [
        {"transaction_type": "支出", "amount": 0, "category": "餐饮"},
        {"transaction_type": "支出", "amount": -5, "category": "餐饮"},
        {"transaction_type": "支出", "amount": "1.001", "category": "餐饮"},
        {"transaction_type": "支出", "amount": 10, "category": "  "},
        {"transaction_type": "花钱", "amount": 10, "category": "餐饮"},
        {"transaction_type": "支出", "amount": 10, "category": "餐饮", "transaction_date": "2026/11/27"},
    ]
    for payload in bad_payloads:
        with pytest.raises(FinanceValidationError):
            finance_store.create_transaction(payload)


def test_summary_and_stats(finance_db):
    finance_store.create_transaction(_sample(amount="100.00"))
    finance_store.create_transaction(_sample(amount=200, category="交通"))
    today = date.today().replace(day=1).isoformat()
    finance_store.create_transaction(
        _sample(expense=False, amount=1000, category="工资", transaction_date=today)
    )

    summary = finance_store.get_summary()
    assert summary["total_expense"]["cents"] == 30000
    assert summary["total_income"]["cents"] == 100000
    assert summary["balance"]["cents"] == 70000
    assert summary["transaction_count"] == 3
    assert len(summary["recent_transactions"]) == 3

    stats = finance_store.get_category_stats()
    assert stats["total"]["cents"] == 30000
    assert {i["category"] for i in stats["items"]} == {"餐饮", "交通"}
    assert all(0 <= i["percentage"] <= 100 for i in stats["items"])

    trend = finance_store.get_monthly_trend(months=3)
    assert len(trend["items"]) == 3


# ---------- API ----------

@pytest.fixture
def client(monkeypatch):
    import core.kernel as ck
    import model.factory as mf

    monkeypatch.setattr(
        mf, "get_react_model", lambda: type("M", (), {"ainvoke": None})()
    )
    monkeypatch.setattr(ck, "load_agent_tools", lambda force_reload=False: [])
    with TestClient(create_app()) as c:
        yield c


def test_api_crud_and_summary(client, finance_db):
    created = client.post("/api/finance/transactions", json=_sample())
    assert created.status_code == 201
    tx_id = created.json()["id"]

    listed = client.get("/api/finance/transactions?transaction_type=支出")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    detail = client.get(f"/api/finance/transactions/{tx_id}")
    assert detail.status_code == 200
    assert detail.json()["amount_yuan"] == "35.50"

    updated = client.put(
        f"/api/finance/transactions/{tx_id}", json={"amount": "88.80"}
    )
    assert updated.status_code == 200
    assert updated.json()["amount_cents"] == 8880

    assert client.get("/api/finance/summary").json()["total_expense"]["cents"] == 8880
    assert client.get("/api/finance/categories").json()["items"][0]["category"] == "餐饮"
    assert client.get("/api/finance/stats/category").status_code == 200
    assert client.get("/api/finance/stats/monthly?months=6").status_code == 200

    assert client.delete(f"/api/finance/transactions/{tx_id}").json()["ok"] is True
    assert client.get(f"/api/finance/transactions/{tx_id}").status_code == 404
    assert client.get("/api/finance/summary").json()["transaction_count"] == 0


def test_api_validation_and_404(client, finance_db):
    bad = client.post(
        "/api/finance/transactions",
        json={"transaction_type": "支出", "amount": "abc", "category": "餐饮"},
    )
    assert bad.status_code == 400
    assert client.put("/api/finance/transactions/999", json={"note": "x"}).status_code == 404
    assert client.delete("/api/finance/transactions/999").status_code == 404


# ---------- Agent 工具端到端 ----------

def test_finance_tools_end_to_end(finance_db):
    """AI 工具链路：新增 → 查询 → 汇总 → 修改 → 删除，全程使用临时库。"""
    import json

    from tools import finance as ft

    added = json.loads(
        ft.add_transaction.invoke(
            {
                "transaction_type": "支出",
                "amount": 12.5,
                "category": "餐饮",
                "transaction_date": "2026-11-27",
                "merchant": "小店",
                "note": "工具测试",
            }
        )
    )
    assert added["ok"] is True
    tx_id = added["transaction"]["id"]
    assert added["transaction"]["amount_cents"] == 1250

    queried = json.loads(ft.query_transactions.invoke({"keyword": "小店"}))
    assert queried["ok"] is True
    assert queried["total"] == 1

    summary = json.loads(ft.get_finance_summary.invoke({}))
    assert summary["ok"] is True
    assert summary["total_expense"]["cents"] == 1250

    updated = json.loads(
        ft.update_transaction.invoke({"transaction_id": tx_id, "amount": 20})
    )
    assert updated["ok"] is True
    assert updated["transaction"]["amount_cents"] == 2000

    removed = json.loads(ft.delete_transaction.invoke({"transaction_id": tx_id}))
    assert removed["ok"] is True
    assert json.loads(ft.query_transactions.invoke({}))["total"] == 0

    invalid = json.loads(
        ft.add_transaction.invoke(
            {"transaction_type": "支出", "amount": -1, "category": "餐饮"}
        )
    )
    assert invalid["ok"] is False
    assert "error" in invalid


# ---------- 预算管理：数据层 ----------

def test_budget_crud_and_status(finance_db):
    month = "2026-11"
    total = finance_store.set_budget(month, "", 1000)
    assert total["is_total"] is True
    assert total["amount_cents"] == 100000

    # 同月同分类重复设置应覆盖而非新增
    finance_store.set_budget(month, "总预算", 800)
    budgets = finance_store.list_budgets(month)
    assert budgets["total"] == 1
    assert budgets["items"][0]["amount_cents"] == 80000

    food = finance_store.set_budget(month, "餐饮", 200)
    assert food["is_total"] is False
    assert finance_store.list_budgets(month)["total"] == 2

    # 无账目时：不编造消费状态
    empty_status = finance_store.get_budget_status(month)
    assert empty_status["has_budget"] is True
    assert empty_status["has_data"] is False
    assert empty_status["total_spend"]["cents"] == 0

    # 写入真实支出：餐饮 160（80%，warning），交通 100（无预算）
    finance_store.create_transaction(_sample(amount="160.00", transaction_date="2026-11-10"))
    finance_store.create_transaction(
        _sample(amount="100.00", category="交通", transaction_date="2026-11-12")
    )
    status = finance_store.get_budget_status(month)
    assert status["has_data"] is True
    assert status["total_spend"]["cents"] == 26000
    assert status["alert_count"] == 1  # 总预算 260/800 尚安全；餐饮 160/200 达 80%

    by_category = {i["category"]: i for i in status["items"]}
    assert by_category[""]["status"] == "safe"
    assert by_category[""]["spent"]["cents"] == 26000
    assert by_category[""]["remaining"]["cents"] == 54000
    assert by_category["餐饮"]["status"] == "warning"
    assert by_category["餐饮"]["usage_percentage"] == 80.0
    assert by_category["餐饮"]["transaction_count"] == 1
    assert status["unbudgeted_categories"][0]["category"] == "交通"

    # 超支判定
    finance_store.create_transaction(
        _sample(amount="100.00", category="餐饮", transaction_date="2026-11-15")
    )
    status = finance_store.get_budget_status(month)
    assert {i["category"]: i for i in status["items"]}["餐饮"]["status"] == "over"
    assert {i["category"]: i for i in status["items"]}["餐饮"]["remaining"]["cents"] == -6000

    assert finance_store.delete_budget(food["id"]) is True
    assert finance_store.get_budget(food["id"]) is None
    assert finance_store.delete_budget(food["id"]) is False


def test_budget_validation(finance_db):
    for bad in (
        {"month": "2026/11", "category": "餐饮", "amount": 100},
        {"month": "2026-13", "category": "餐饮", "amount": 100},
        {"month": "2026-11", "category": "餐饮", "amount": 0},
        {"month": "2026-11", "category": "餐饮", "amount": "1.001"},
    ):
        with pytest.raises(FinanceValidationError):
            finance_store.set_budget(bad["month"], bad["category"], bad["amount"])
    with pytest.raises(FinanceValidationError):
        finance_store.get_budget_status("2026/11")


def test_budget_isolation_from_transactions(finance_db):
    """设置/删除预算不得影响任何账目。"""
    tx = finance_store.create_transaction(_sample())
    budget = finance_store.set_budget("2026-11", "", 500)
    finance_store.delete_budget(budget["id"])
    assert finance_store.get_transaction(tx["id"])["amount_cents"] == 3550
    assert finance_store.list_transactions()["total"] == 1


# ---------- 预算管理：API ----------

def test_api_budget_crud_and_status(client, finance_db):
    created = client.put(
        "/api/finance/budgets",
        json={"month": "2026-11", "category": "", "amount": "1000.00"},
    )
    assert created.status_code == 201
    assert created.json()["is_total"] is True

    updated = client.put(
        "/api/finance/budgets",
        json={"month": "2026-11", "category": "总预算", "amount": 1200},
    )
    assert updated.status_code == 201
    assert updated.json()["amount_cents"] == 120000
    assert client.get("/api/finance/budgets?month=2026-11").json()["total"] == 1

    client.post(
        "/api/finance/transactions",
        json=_sample(amount="300.00", transaction_date="2026-11-08"),
    )
    status = client.get("/api/finance/budgets/status?month=2026-11")
    assert status.status_code == 200
    assert status.json()["total_spend"]["cents"] == 30000
    assert status.json()["items"][0]["status"] == "safe"

    bad = client.put(
        "/api/finance/budgets",
        json={"month": "bad", "category": "餐饮", "amount": 100},
    )
    assert bad.status_code == 400
    assert client.get("/api/finance/budgets/status?month=bad").status_code == 400

    assert client.delete(f"/api/finance/budgets/{created.json()['id']}").json()["ok"] is True
    assert client.delete(f"/api/finance/budgets/{created.json()['id']}").status_code == 404


# ---------- 预算管理：Agent 工具 ----------

def test_budget_tools_end_to_end(finance_db):
    import json

    from tools import finance as ft

    saved = json.loads(
        ft.set_budget.invoke({"month": "2026-11", "category": "餐饮", "amount": 100})
    )
    assert saved["ok"] is True
    assert saved["budget"]["amount_cents"] == 10000

    finance_store.create_transaction(
        _sample(amount="95.00", transaction_date="2026-11-20")
    )
    status = json.loads(ft.get_budget_status.invoke({"month": "2026-11"}))
    assert status["ok"] is True
    assert status["has_data"] is True
    assert status["items"][0]["status"] == "warning"

    removed = json.loads(
        ft.delete_budget.invoke({"budget_id": saved["budget"]["id"]})
    )
    assert removed["ok"] is True
    assert json.loads(ft.get_budget_status.invoke({"month": "2026-11"}))["budget_count"] == 0

    invalid = json.loads(
        ft.set_budget.invoke({"month": "2026-11", "category": "", "amount": -5})
    )
    assert invalid["ok"] is False


# ---------- 储蓄计划：数据层 ----------

def _future_date(days=60):
    return (date.today() + timedelta(days=days)).isoformat()


def _expected_months(target_date):
    today = date.today()
    target = date.fromisoformat(target_date)
    return max(1, (target.year - today.year) * 12 + (target.month - today.month) + 1)


def test_savings_goal_crud_and_progress(finance_db):
    target_date = _future_date()
    goal = finance_store.create_savings_goal("旅行基金", 1000, target_date)
    assert goal["target"]["cents"] == 100000
    assert goal["saved"]["cents"] == 0
    assert goal["record_count"] == 0
    assert goal["status"] == "active"
    months = _expected_months(target_date)
    assert goal["months_remaining"] == months
    assert goal["required_per_month"]["cents"] == (100000 + months - 1) // months

    r1 = finance_store.add_savings_record(goal["id"], 200, target_date, "工资结余")
    r2 = finance_store.add_savings_record(goal["id"], "100.50", target_date)
    detail = finance_store.get_savings_goal(goal["id"])
    assert detail["saved"]["cents"] == 30050
    assert detail["record_count"] == 2
    assert detail["required_per_month"]["cents"] == (100000 - 30050 + months - 1) // months
    assert detail["records"][0]["id"] == r2["id"]  # 日期相同则按 id 倒序

    assert finance_store.delete_savings_record(r1["id"]) is True
    detail = finance_store.get_savings_goal(goal["id"])
    assert detail["saved"]["cents"] == 10050
    assert detail["record_count"] == 1

    updated = finance_store.update_savings_goal(goal["id"], {"target": 150})
    assert updated["target"]["cents"] == 15000
    assert updated["name"] == "旅行基金"  # 未提交字段保持

    finance_store.add_savings_record(goal["id"], 49.5)
    assert finance_store.get_savings_goal(goal["id"])["status"] == "achieved"

    assert finance_store.delete_savings_goal(goal["id"]) is True
    assert finance_store.get_savings_goal(goal["id"]) is None
    assert finance_store.delete_savings_goal(goal["id"]) is False


def test_savings_overdue_and_isolation(finance_db):
    tx = finance_store.create_transaction(_sample())
    goal = finance_store.create_savings_goal("过期目标", 500, "2020-01-01")
    assert goal["status"] == "overdue"
    assert goal["record_count"] == 0

    with pytest.raises(FinanceValidationError):
        finance_store.add_savings_record(9999, 100)
    assert finance_store.get_savings_goal(goal["id"])["saved"]["cents"] == 0

    finance_store.add_savings_record(goal["id"], 600)
    assert finance_store.get_savings_goal(goal["id"])["status"] == "achieved"

    finance_store.delete_savings_goal(goal["id"])
    assert finance_store.get_transaction(tx["id"])["amount_cents"] == 3550
    assert finance_store.list_transactions()["total"] == 1


def test_savings_advice_uses_real_ledger(finance_db):
    target_date = _future_date()
    goal = finance_store.create_savings_goal("电脑基金", 1200, target_date)

    # 账本无数据：不得编造可行性
    advice = finance_store.get_savings_advice()
    assert advice["has_data"] is False
    assert advice["items"][0]["level"] == "no_data"

    # 真实收入 3000 / 支出 500 -> 月均结余 2500，足以覆盖
    first_of_month = date.today().replace(day=1).isoformat()
    finance_store.create_transaction(
        _sample(expense=False, amount=3000, category="工资", transaction_date=first_of_month)
    )
    finance_store.create_transaction(
        _sample(amount=500, category="餐饮", transaction_date=first_of_month)
    )
    advice = finance_store.get_savings_advice(goal["id"])
    assert advice["has_data"] is True
    assert advice["balance_context"]["average_balance"]["cents"] == 250000
    assert advice["items"][0]["level"] == "feasible"
    assert "2500.00" in advice["items"][0]["message"]

    # 大幅提高目标：月需存超过真实结余 -> tight
    finance_store.update_savings_goal(goal["id"], {"target": 100000})
    tight = finance_store.get_savings_advice(goal["id"])["items"][0]
    assert tight["level"] == "tight"


def test_savings_validation(finance_db):
    with pytest.raises(FinanceValidationError):
        finance_store.create_savings_goal("", 100, _future_date())
    with pytest.raises(FinanceValidationError):
        finance_store.create_savings_goal("目标", 0, _future_date())
    with pytest.raises(FinanceValidationError):
        finance_store.create_savings_goal("目标", 100, "2026/12/01")
    with pytest.raises(FinanceValidationError):
        finance_store.create_savings_goal("目标", "1.001", _future_date())


# ---------- 储蓄计划：API ----------

def test_api_savings_crud_and_advice(client, finance_db):
    created = client.post(
        "/api/finance/savings",
        json={"name": "旅行", "target": "1000.00", "target_date": _future_date()},
    )
    assert created.status_code == 201
    goal_id = created.json()["id"]

    listed = client.get("/api/finance/savings")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    detail = client.get(f"/api/finance/savings/{goal_id}")
    assert detail.status_code == 200
    assert detail.json()["records"] == []

    deposit = client.post(
        f"/api/finance/savings/{goal_id}/records",
        json={"amount": 250, "note": "第一笔"},
    )
    assert deposit.status_code == 201
    assert client.get(f"/api/finance/savings/{goal_id}").json()["saved"]["cents"] == 25000

    assert client.get("/api/finance/savings/advice").json()["goal_count"] == 1
    assert client.get("/api/finance/savings/advice?goal_id=999").status_code == 400

    assert client.put(
        f"/api/finance/savings/{goal_id}", json={"name": "新名字"}
    ).json()["name"] == "新名字"

    assert client.delete(
        f"/api/finance/savings/records/{deposit.json()['id']}"
    ).json()["ok"] is True
    assert client.delete(f"/api/finance/savings/{goal_id}").json()["ok"] is True
    assert client.get(f"/api/finance/savings/{goal_id}").status_code == 404
    assert client.delete(f"/api/finance/savings/{goal_id}").status_code == 404

    bad = client.post(
        "/api/finance/savings",
        json={"name": "坏目标", "target": -1, "target_date": _future_date()},
    )
    assert bad.status_code == 400


# ---------- 储蓄计划：Agent 工具 ----------

def test_savings_tools_end_to_end(finance_db):
    import json

    from tools import finance as ft

    created = json.loads(
        ft.create_savings_goal.invoke(
            {"name": "换电脑", "target": 800, "target_date": _future_date()}
        )
    )
    assert created["ok"] is True
    goal_id = created["goal"]["id"]

    empty = json.loads(ft.get_savings_advice.invoke({"goal_id": goal_id}))
    assert empty["ok"] is True
    assert empty["items"][0]["level"] == "no_data"

    saved = json.loads(
        ft.add_savings_deposit.invoke({"goal_id": goal_id, "amount": 100, "note": "测试"})
    )
    assert saved["ok"] is True
    assert saved["goal"]["saved"]["cents"] == 10000

    listed = json.loads(ft.list_savings_goals.invoke({}))
    assert listed["ok"] is True
    assert listed["total"] == 1

    removed = json.loads(ft.delete_savings_goal.invoke({"goal_id": goal_id}))
    assert removed["ok"] is True
    assert json.loads(ft.list_savings_goals.invoke({}))["total"] == 0

    invalid = json.loads(
        ft.create_savings_goal.invoke({"name": "", "target": 100, "target_date": _future_date()})
    )
    assert invalid["ok"] is False


# ---------- 消费分析智能化 ----------


def _month_day(offset: int = 0, day: int = 10) -> str:
    """相对当前月份生成 YYYY-MM-DD，供环比测试使用。"""
    today = date.today()
    year, month = today.year, today.month + offset
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return f"{year:04d}-{month:02d}-{day:02d}"


def test_insights_no_data(finance_db):
    """空账本：所有推断模块都不得给出结论。"""
    result = finance_store.get_spending_insights()
    assert result["has_data"] is False
    assert result["transaction_count"] == 0
    assert result["habits"]["has_enough_data"] is False
    assert result["month_comparison"]["has_enough_data"] is False
    assert result["anomalies"]["has_enough_data"] is False
    assert result["recommendations"][0]["id"] == "no_data"
    assert all(item["evidence"] for item in result["recommendations"])


def test_insights_sample_too_small(finance_db):
    """单笔支出：真实统计照给，但不下习惯/异常结论。"""
    finance_store.create_transaction(_sample(amount="30.00"))
    result = finance_store.get_spending_insights()
    assert result["has_data"] is True
    assert result["expense_count"] == 1
    assert result["habits"]["has_enough_data"] is False
    assert "1 笔" in result["habits"]["reason"]
    assert result["anomalies"]["items"] == []
    assert result["habits"]["top_categories"][0]["category"] == "餐饮"
    assert result["habits"]["top_categories"][0]["spent"]["cents"] == 3000


def test_insights_month_comparison(finance_db):
    """环比用真实两个月数据，增长建议带真实金额依据。"""
    finance_store.create_transaction(
        _sample(amount="60.00", transaction_date=_month_day(-1, 10))
    )
    finance_store.create_transaction(
        _sample(amount="100.00", transaction_date=_month_day(0, 5))
    )
    finance_store.create_transaction(
        _sample(amount="20.00", category="交通", transaction_date=_month_day(0, 6))
    )
    finance_store.create_transaction(
        _sample(amount="20.00", transaction_date=_month_day(0, 7))
    )

    result = finance_store.get_spending_insights()
    comparison = result["month_comparison"]
    assert comparison["has_enough_data"] is True
    assert comparison["expense_change"]["cents"] == 8000  # 140 - 60
    assert comparison["expense_change_percentage"] == 133.33
    assert comparison["fastest_growing"]["category"] == "餐饮"

    growth = [r for r in result["recommendations"] if r["id"] == "expense_growth"]
    assert len(growth) == 1
    assert any("80.00" in item for item in growth[0]["evidence"])
    assert all(r["evidence"] for r in result["recommendations"])


def test_insights_habits_ready(finance_db):
    """达到 5 笔门槛后给出习惯结论，金额一致的类别不误报异常。"""
    for idx in range(6):
        finance_store.create_transaction(
            _sample(
                amount="15.00",
                category="餐饮",
                transaction_date=f"2026-11-{10 + idx:02d}",
                merchant="食堂" if idx < 3 else "小店",
            )
        )
    result = finance_store.get_spending_insights()
    assert result["habits"]["has_enough_data"] is True
    assert result["habits"]["reason"] is None
    assert result["habits"]["sample_size"] == 6
    assert result["habits"]["top_categories"][0]["count"] == 6
    assert result["habits"]["average_transaction"]["cents"] == 1500
    assert len(result["habits"]["top_merchants"]) == 2
    assert result["anomalies"]["analyzed_categories"][0]["enough"] is True
    assert result["anomalies"]["items"] == []


def test_insights_anomaly_detection(finance_db):
    """同类别 15 笔 10 元 + 1 笔 200 元：只报那一笔异常。"""
    for idx in range(15):
        finance_store.create_transaction(
            _sample(
                amount="10.00",
                category="购物",
                transaction_date=f"2026-11-{1 + idx:02d}",
            )
        )
    finance_store.create_transaction(
        _sample(amount="200.00", category="购物", transaction_date="2026-11-20")
    )

    result = finance_store.get_spending_insights()
    anomalies = result["anomalies"]
    assert anomalies["has_enough_data"] is True
    assert len(anomalies["items"]) == 1
    assert anomalies["items"][0]["transaction"]["amount_cents"] == 20000
    assert anomalies["items"][0]["multiple_of_average"] > 1.5
    assert any(r["id"] == "anomaly_review" for r in result["recommendations"])


def test_insights_recommendation_evidence_is_real(finance_db):
    """建议里的每个数字都必须能对应到真实账目。"""
    finance_store.create_transaction(
        _sample(amount="300.00", category="餐饮", transaction_date="2026-11-01")
    )
    finance_store.create_transaction(
        _sample(amount="100.00", category="交通", transaction_date="2026-11-02")
    )
    result = finance_store.get_spending_insights()
    concentration = [r for r in result["recommendations"] if r["id"] == "category_concentration"]
    assert len(concentration) == 1
    assert any("300.00" in item for item in concentration[0]["evidence"])
    assert any("75.0%" in item for item in concentration[0]["evidence"])
    assert all(
        rec["evidence"] and all(item.strip() for item in rec["evidence"])
        for rec in result["recommendations"]
    )


def test_api_insights(client, finance_db):
    """API 与数据层使用同一份真实数据。"""
    empty = client.get("/api/finance/analytics/insights")
    assert empty.status_code == 200
    assert empty.json()["has_data"] is False

    finance_store.create_transaction(_sample(amount="50.00"))
    filled = client.get("/api/finance/analytics/insights")
    assert filled.status_code == 200
    assert filled.json()["has_data"] is True
    assert filled.json()["expense_count"] == 1


def test_insights_tool_end_to_end(finance_db):
    """AI 工具链路读到的同样是真实账本。"""
    import json

    from tools import finance as ft

    empty = json.loads(ft.get_spending_insights.invoke({}))
    assert empty["ok"] is True
    assert empty["has_data"] is False

    finance_store.create_transaction(_sample(amount="42.00"))
    filled = json.loads(ft.get_spending_insights.invoke({}))
    assert filled["ok"] is True
    assert filled["expense_count"] == 1
    assert filled["habits"]["has_enough_data"] is False


# ---------- 智能财务建议 ----------


def _month_now() -> str:
    return date.today().strftime("%Y-%m")


def _today() -> str:
    return date.today().isoformat()


def test_advice_no_data(finance_db):
    advice = finance_store.get_financial_advice()
    assert advice["has_data"] is False
    assert advice["has_any_goal"] is False
    assert any(i["id"] == "no_data" for i in advice["items"])
    assert all(i["evidence"] for i in advice["items"])


def test_advice_unbudgeted_spending(finance_db):
    finance_store.create_transaction(
        _sample(amount="20.00", category="餐饮", transaction_date=_today())
    )
    advice = finance_store.get_financial_advice()
    ids = {i["id"] for i in advice["items"]}
    assert "no_total_budget" in ids
    assert any(i["id"].startswith("unbudgeted_") for i in advice["items"])
    assert "no_income_record" in ids
    for item in advice["items"]:
        assert item["evidence"]
        assert any(any(ch.isdigit() for ch in e) for e in item["evidence"])


def test_advice_total_budget_over(finance_db):
    finance_store.set_budget(_month_now(), "", 1000)
    finance_store.create_transaction(_sample(amount="1500.00", transaction_date=_today()))
    advice = finance_store.get_financial_advice()
    item = next(i for i in advice["items"] if i["id"] == "budget_total_over")
    assert item["priority"] == "critical"
    evidence = " ".join(item["evidence"])
    assert "1500.00" in evidence
    assert "1000.00" in evidence


def test_advice_category_warning(finance_db):
    finance_store.set_budget(_month_now(), "餐饮", 100)
    finance_store.create_transaction(
        _sample(amount="85.00", category="餐饮", transaction_date=_today())
    )
    advice = finance_store.get_financial_advice()
    item = next(i for i in advice["items"] if i["id"] == "budget_category_餐饮")
    assert item["priority"] == "attention"
    assert "85.00" in " ".join(item["evidence"])


def test_advice_savings_feasible(finance_db):
    today = date.today()
    finance_store.create_transaction(
        _sample(
            expense=False,
            amount="3000.00",
            category="工资",
            transaction_date=today.isoformat(),
        )
    )
    finance_store.create_transaction(
        _sample(amount="1000.00", category="餐饮", transaction_date=today.isoformat())
    )
    target = today.replace(year=today.year + 2).isoformat()
    finance_store.create_savings_goal("旅行基金", 1200, target)
    advice = finance_store.get_financial_advice()
    item = next(i for i in advice["items"] if i["id"] == "savings_feasible")
    assert item["priority"] == "positive"
    assert advice["context"]["active_goal_count"] == 1
    assert advice["context"]["total_required_per_month"]["cents"] > 0


def test_advice_savings_overload(finance_db):
    today = date.today()
    finance_store.create_transaction(
        _sample(
            expense=False,
            amount="100.00",
            category="工资",
            transaction_date=today.isoformat(),
        )
    )
    finance_store.create_savings_goal("买车", 12000, today.isoformat())
    advice = finance_store.get_financial_advice()
    item = next(i for i in advice["items"] if i["id"] == "savings_overload")
    assert item["priority"] == "attention"
    assert "每月缺口" in item["message"]


def test_advice_negative_rate(finance_db):
    finance_store.create_transaction(
        _sample(expense=False, amount="100.00", transaction_date=_today())
    )
    finance_store.create_transaction(_sample(amount="200.00", transaction_date=_today()))
    advice = finance_store.get_financial_advice()
    item = next(i for i in advice["items"] if i["id"] == "savings_rate")
    assert "结余率" in item["title"]
    assert "-100.00" in " ".join(item["evidence"])


def test_advice_api_and_tool(finance_db):
    import json

    from tools import finance as ft

    client = TestClient(create_app())
    r = client.get("/api/finance/advice")
    assert r.status_code == 200
    assert "items" in r.json()

    out = json.loads(ft.get_financial_advice.invoke({}))
    assert out["ok"] is True
    assert "items" in out


# ---------- 图片识别记账 ----------


def _fake_vision(content: str):
    """测试用视觉模型：返回固定 JSON，并校验图片确实以 content blocks 传入。"""

    class _Fake:
        def invoke(self, messages):
            parts = messages[0].content
            assert any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in parts
            ), "图片必须作为 image_url content block 传入"
            return AIMessage(content=content)

    return _Fake()


def _receipt_json(**overrides):
    payload = {
        "amount": "35.50",
        "transaction_date": "2026-11-27",
        "merchant": "学校食堂",
        "category": "餐饮",
        "note": "午餐",
        "confidence": 0.92,
        "raw_text": "学校食堂 合计 35.50",
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_receipt_recognize_without_auto_write(finance_db):
    content = "```json\n" + _receipt_json() + "\n```"
    result = receipt_ocr.recognize_receipt(
        b"fake-image-bytes", "image/jpeg", model=_fake_vision(content)
    )
    assert result["ok"] is True
    assert result["candidate"]["amount_cents"] == 3550
    assert result["candidate"]["category"] == "餐饮"
    assert result["requires_confirmation"] is True
    # 关键：识别绝不自动入账
    assert finance_store.list_transactions()["total"] == 0


def test_receipt_duplicate_high(finance_db):
    finance_store.create_transaction(
        _sample(amount="35.50", merchant="学校食堂", transaction_date="2026-11-27")
    )
    result = receipt_ocr.recognize_receipt(
        b"x", "image/jpeg", model=_fake_vision(_receipt_json())
    )
    assert result["duplicate"]["risk"] == "high"
    assert len(result["duplicate"]["exact_matches"]) == 1


def test_receipt_duplicate_medium(finance_db):
    finance_store.create_transaction(
        _sample(amount="35.50", merchant="学校食堂", transaction_date="2026-11-25")
    )
    result = receipt_ocr.recognize_receipt(
        b"x", "image/jpeg", model=_fake_vision(_receipt_json())
    )
    assert result["duplicate"]["risk"] == "medium"
    assert len(result["duplicate"]["near_matches"]) == 1


def test_receipt_no_duplicate_when_merchant_differs(finance_db):
    finance_store.create_transaction(
        _sample(amount="35.50", merchant="便利店", transaction_date="2026-11-27")
    )
    result = receipt_ocr.recognize_receipt(
        b"x", "image/jpeg", model=_fake_vision(_receipt_json())
    )
    assert result["duplicate"]["risk"] == "none"


def test_receipt_validation_and_no_amount(finance_db):
    with pytest.raises(ReceiptRecognitionError):
        receipt_ocr.recognize_receipt(b"x", "image/gif", model=_fake_vision(_receipt_json()))
    with pytest.raises(ReceiptRecognitionError):
        receipt_ocr.recognize_receipt(
            b"x" * (receipt_ocr.MAX_IMAGE_BYTES + 1),
            "image/jpeg",
            model=_fake_vision(_receipt_json()),
        )

    result = receipt_ocr.recognize_receipt(
        b"x", "image/jpeg", model=_fake_vision(_receipt_json(amount="", confidence=0))
    )
    assert result["candidate"] is None
    assert result["confidence"] == 0.0
    assert "不会猜测" in result["message"]
    assert finance_store.list_transactions()["total"] == 0


def test_receipt_model_failure_is_explicit(finance_db):
    class _Failing:
        def invoke(self, messages):
            raise RuntimeError("429 余额不足或无可用资源包")

    with pytest.raises(ReceiptRecognitionError) as exc:
        receipt_ocr.recognize_receipt(b"x", "image/jpeg", model=_Failing())
    assert "GLM-4.6V" in str(exc.value)


def test_receipt_api_with_fake_model(finance_db, monkeypatch):
    import model.factory as mf

    monkeypatch.setattr(mf, "get_vision_model", lambda: _fake_vision(_receipt_json()))
    client = TestClient(create_app())
    r = client.post(
        "/api/finance/receipts/recognize",
        files={"file": ("receipt.jpg", b"fake-image", "image/jpeg")},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["candidate"]["amount_cents"] == 3550
    assert body["requires_confirmation"] is True
    assert finance_store.list_transactions()["total"] == 0


def test_receipt_ai_tool(finance_db, monkeypatch):
    import base64
    import json

    import model.factory as mf
    from tools import finance as ft

    monkeypatch.setattr(mf, "get_vision_model", lambda: _fake_vision(_receipt_json()))
    out = json.loads(
        ft.recognize_receipt.invoke(
            {"image_base64": base64.b64encode(b"fake-image").decode("ascii")}
        )
    )
    assert out["ok"] is True
    assert out["candidate"]["amount_cents"] == 3550


def test_all_profiles_unified_on_glm_46v():
    """主对话与视觉统一走付费 GLM-4.6V（OpenAI 兼容通道）；vision 仍是同步独立 profile。

    背景：免费 glm-4.7-flash 频繁 429，全量切换到已开通资源包的 4.6V。
    4.6V 已实测支持文本对话 / bind_tools / 流式，可完整承担主对话。
    """
    from pathlib import Path

    import yaml

    import model.factory as mf

    root = Path(__file__).resolve().parent.parent
    config = yaml.safe_load((root / "config" / "model.yaml").read_text(encoding="utf-8"))

    # 四类文本 profile 全部切到 4.6V，避免隐藏路径仍走免费通道触发 429
    for name in ("main", "text_generation", "element_extraction", "code_generation"):
        block = config[name]
        assert block["provider"] == "zhipu_openai", name
        assert block["model"] == "glm-4.6v", name
        assert block["kwargs"]["streaming"] is True, name

    # 视觉 profile 保持独立（同步、低温度），但同样用 4.6V
    assert config["vision"]["provider"] == "zhipu_openai"
    assert config["vision"]["model"] == "glm-4.6v"
    assert config["vision"]["kwargs"]["streaming"] is False

    # base_url 不能带 /chat/completions：ChatOpenAI 会自行拼接，重复拼接会 404
    for name in ("main", "text_generation", "element_extraction", "code_generation", "vision"):
        assert "chat/completions" not in config[name]["base_url"], name

    # 全部 profile 共用同一把 Key，且工厂支持该通道
    assert {config[n]["api_key_env"] for n in
            ("main", "text_generation", "element_extraction", "code_generation", "vision")
            } == {"ZHIPU_APIKEY"}
    assert "zhipu_openai" in mf._PROVIDER_CREATORS
