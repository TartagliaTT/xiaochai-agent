"""小柴账本数据路由：账本明细 CRUD、财务总览、分类与趋势统计。

所有读写都经由 utils.finance_store，与 Agent 的 add_transaction 工具共用
同一份校验规则和同一份 SQLite 数据，避免口径分叉。
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from utils import finance_store, receipt_ocr
from utils.finance_store import FinanceValidationError
from utils.receipt_ocr import ReceiptRecognitionError

router = APIRouter(prefix="/api/finance", tags=["finance"])


def _bad_request(exc: FinanceValidationError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/summary")
def summary(recent_limit: int = Query(default=5, ge=1, le=20)):
    """财务总览：累计/本月收支与结余、最近交易。"""
    return finance_store.get_summary(recent_limit=recent_limit)


@router.get("/transactions")
def transactions(
    transaction_type: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """账本明细：按类型、分类、日期区间、关键词筛选并分页。"""
    try:
        return finance_store.list_transactions(
            transaction_type=transaction_type,
            category=category,
            date_from=date_from,
            date_to=date_to,
            keyword=keyword,
            limit=limit,
            offset=offset,
        )
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.get("/transactions/{transaction_id}")
def transaction_detail(transaction_id: int):
    """单笔账目详情。"""
    item = finance_store.get_transaction(transaction_id)
    if item is None:
        raise HTTPException(status_code=404, detail="账目不存在")
    return item


@router.post("/transactions", status_code=201)
def create_transaction(payload: dict[str, Any]):
    """新增账目（前端手动记账入口）。"""
    try:
        return finance_store.create_transaction(payload)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.put("/transactions/{transaction_id}")
def update_transaction(transaction_id: int, payload: dict[str, Any]):
    """修改账目，支持只提交需要变更的字段。"""
    try:
        item = finance_store.update_transaction(transaction_id, payload)
    except FinanceValidationError as exc:
        raise _bad_request(exc)
    if item is None:
        raise HTTPException(status_code=404, detail="账目不存在")
    return item


@router.delete("/transactions/{transaction_id}")
def delete_transaction(transaction_id: int):
    """删除账目。"""
    if not finance_store.delete_transaction(transaction_id):
        raise HTTPException(status_code=404, detail="账目不存在")
    return {"ok": True, "id": transaction_id}


@router.get("/categories")
def categories():
    """账本中已有的分类（供筛选下拉使用）。"""
    return finance_store.list_categories()


@router.get("/stats/category")
def category_stats(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    """按消费分类统计支出金额与占比。"""
    try:
        return finance_store.get_category_stats(date_from=date_from, date_to=date_to)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.get("/stats/monthly")
def monthly_trend(months: int = Query(default=6, ge=1, le=24)):
    """近 N 个月收支趋势。"""
    return finance_store.get_monthly_trend(months=months)


@router.get("/analytics/insights")
def spending_insights():
    """消费分析智能化：习惯识别、月份对比、异常支出与有依据的建议。

    所有结论来自 transactions 真实记录；样本不足时对应模块返回 has_enough_data=false，
    前端与 AI 必须提示数据不足，不得编造结论。
    """
    return finance_store.get_spending_insights()


@router.get("/advice")
def financial_advice():
    """智能财务建议：账本真实收支 + 本月预算执行 + 储蓄目标可行性。

    每条建议附 evidence 真实数字；数据不足时明确提示，不编造结论。
    """
    return finance_store.get_financial_advice()


@router.post("/receipts/recognize")
async def recognize_receipt(file: UploadFile = File(...)):
    """图片识别记账：返回候选账目与查重结果，用户确认前不写入数据库。

    API Key 只在服务端使用；图片格式/大小在此校验，模型不可用时明确报错。
    """
    content = await file.read()
    try:
        return receipt_ocr.recognize_receipt(
            content, file.content_type or "image/jpeg"
        )
    except ReceiptRecognitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- 退款与净支出 ----------


@router.get("/transactions/{transaction_id}/refunds")
def transaction_refunds(transaction_id: int):
    """查询某笔原交易关联的退款记录与净支出（spec 4.3.3）。"""
    try:
        return finance_store.get_refunds_for_transaction(transaction_id)
    except FinanceValidationError as exc:
        raise _bad_request(exc) from exc


@router.post("/refunds/match")
def match_refunds(payload: dict[str, Any]):
    """为退款生成原交易候选：订单号优先，否则金额+商户+时间窗。只返回候选不自动合并。"""
    try:
        return finance_store.match_refund_candidates(
            amount_cents=finance_store.to_cents(payload.get("amount")),
            transaction_date=finance_store.normalise_date(
                payload.get("transaction_date"), default_today=False
            ),
            merchant=str(payload.get("merchant") or ""),
            order_id=str(payload.get("order_id") or ""),
        )
    except (FinanceValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- 预算管理 ----------


@router.get("/budgets")
def budgets(month: str = ""):
    """查询某月预算列表；month 留空表示当前月。"""
    try:
        return finance_store.list_budgets(month)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.get("/budgets/status")
def budget_status(month: str = ""):
    """预算使用情况：实际支出、剩余、占比、超支/接近提醒与无预算分类。"""
    try:
        return finance_store.get_budget_status(month)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.put("/budgets", status_code=201)
def set_budget(payload: dict[str, Any]):
    """设置或更新预算（同月同分类覆盖）：month、category、amount。"""
    try:
        return finance_store.set_budget(
            payload.get("month", ""),
            payload.get("category", ""),
            payload.get("amount"),
        )
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.delete("/budgets/{budget_id}")
def delete_budget(budget_id: int):
    """删除一条预算。"""
    if not finance_store.delete_budget(budget_id):
        raise HTTPException(status_code=404, detail="预算不存在")
    return {"ok": True, "id": budget_id}


# ---------- 储蓄计划 ----------


@router.get("/savings")
def savings_goals():
    """储蓄目标列表：进度、每月需存与基于真实账本的可行性上下文。"""
    return finance_store.list_savings_goals()


@router.get("/savings/advice")
def savings_advice(goal_id: Optional[int] = None):
    """基于真实收支的储蓄可行性建议；goal_id 留空表示全部目标。"""
    try:
        return finance_store.get_savings_advice(goal_id)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.get("/savings/{goal_id}")
def savings_goal_detail(goal_id: int):
    """单目标详情，含全部存入流水。"""
    item = finance_store.get_savings_goal(goal_id)
    if item is None:
        raise HTTPException(status_code=404, detail="储蓄目标不存在")
    return item


@router.post("/savings", status_code=201)
def create_savings_goal(payload: dict[str, Any]):
    """新建储蓄目标：name、target、target_date。"""
    try:
        return finance_store.create_savings_goal(
            payload.get("name", ""),
            payload.get("target"),
            payload.get("target_date", ""),
        )
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.put("/savings/{goal_id}")
def update_savings_goal(goal_id: int, payload: dict[str, Any]):
    """修改目标名称/金额/日期，支持只提交变更字段。"""
    try:
        item = finance_store.update_savings_goal(goal_id, payload)
    except FinanceValidationError as exc:
        raise _bad_request(exc)
    if item is None:
        raise HTTPException(status_code=404, detail="储蓄目标不存在")
    return item


@router.delete("/savings/{goal_id}")
def delete_savings_goal(goal_id: int):
    """删除目标及其全部存入流水（不影响账目）。"""
    if not finance_store.delete_savings_goal(goal_id):
        raise HTTPException(status_code=404, detail="储蓄目标不存在")
    return {"ok": True, "id": goal_id}


@router.post("/savings/{goal_id}/records", status_code=201)
def add_savings_record(goal_id: int, payload: dict[str, Any]):
    """向目标存入一笔钱：amount、record_date、note。"""
    try:
        return finance_store.add_savings_record(
            goal_id,
            payload.get("amount"),
            payload.get("record_date", ""),
            payload.get("note", ""),
        )
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.delete("/savings/records/{record_id}")
def delete_savings_record(record_id: int):
    """删除一笔存入流水。"""
    if not finance_store.delete_savings_record(record_id):
        raise HTTPException(status_code=404, detail="存入记录不存在")
    return {"ok": True, "id": record_id}


# ---------- 人生选择模拟 ----------

@router.get("/profile")
def get_profile():
    """读取本地财务资料（人生模拟复用）。"""
    return finance_store.get_financial_profile()


@router.put("/profile")
def put_profile(payload: dict[str, Any]):
    """保存/覆盖本地财务资料（储蓄、收入、必要支出、最低现金余额）。"""
    try:
        return finance_store.save_financial_profile(payload)
    except FinanceValidationError as exc:
        raise _bad_request(exc)


@router.get("/profile/baseline")
def get_profile_baseline():
    """从账本近 3 个月派生收支参考值；平均消费仅供参考，不等于必要支出。"""
    return finance_store.derive_finance_baseline()


@router.post("/simulate")
def simulate(payload: dict[str, Any]):
    """确定性人生模拟：返回可行性、三方案对比、计算依据、假设与风险。"""
    try:
        return finance_store.simulate_goal(
            current_savings=payload.get("current_savings"),
            monthly_income=payload.get("monthly_income"),
            monthly_expense=payload.get("monthly_expense"),
            minimum_cash_reserve=payload.get("minimum_cash_reserve"),
            target_amount=payload.get("target_amount"),
            months=payload.get("months"),
            other_goals_monthly=payload.get("other_goals_monthly", 0),
            expected_large_expense=payload.get("expected_large_expense", 0),
        )
    except FinanceValidationError as exc:
        raise _bad_request(exc)
