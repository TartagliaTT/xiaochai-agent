"""小柴个人账本工具集：记账、查账、改账、删账、财务总览。

所有数据操作统一委托 utils.finance_store，与 Web API 共用同一份校验规则
和同一个 SQLite 数据库（data/finance.sqlite），确保 AI 与页面看到的数据一致。
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import tool

from utils import finance_store
from utils.finance_store import FinanceValidationError

def _ok(payload: dict[str, Any]) -> str:
    """统一工具返回结构：始终带 ok，兼容旧的 success 字段。"""
    body = {"ok": True, "success": True, **payload}
    return json.dumps(body, ensure_ascii=False)


def _fail(message: str) -> str:
    return json.dumps({"ok": False, "success": False, "error": message}, ensure_ascii=False)


@tool
def add_transaction(
    transaction_type: str,
    amount: float,
    category: str,
    transaction_date: str = "",
    merchant: str = "",
    note: str = "",
) -> str:
    """
    描述：将一笔收入或支出保存到小柴的个人账本。
    使用时机：用户明确要求记账、记录收入、记录支出时调用。
    输入：
    - transaction_type：收支类型，填写“收入”或“支出”。
    - amount：金额，必须大于0，单位为人民币元。
    - category：分类，例如餐饮、交通、购物、学习、工资等。
    - transaction_date：日期 YYYY-MM-DD；不填默认今天。
    - merchant：商户或交易对象，可选。
    - note：备注，可选。
    输出：JSON字符串，含账目编号与交易详情。只有真正写入成功才报告成功。
    """
    try:
        item = finance_store.create_transaction(
            {
                "transaction_type": transaction_type,
                "amount": amount,
                "category": category,
                "transaction_date": transaction_date,
                "merchant": merchant,
                "note": note,
            }
        )
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"保存账目失败：{exc}")
    return _ok(
        {
            "message": "记账成功",
            "transaction": item,
            "database": str(finance_store.get_db_path()),
        }
    )


@tool
def query_transactions(
    transaction_type: str = "",
    category: str = "",
    date_from: str = "",
    date_to: str = "",
    keyword: str = "",
    limit: int = 50,
) -> str:
    """
    描述：从账本查询交易明细，支持类型、分类、日期区间与关键词筛选。
    使用时机：用户问“今天/昨天/本月花了多少”“查一下餐饮消费”“某商户的记录”等查账问题时调用。
    输入：
    - transaction_type：收入或支出，留空表示不限。
    - category：分类，留空表示不限。
    - date_from / date_to：日期区间 YYYY-MM-DD，留空表示不限。
    - keyword：商户、备注或分类关键词。
    - limit：最多返回条数，默认50，上限500。
    输出：JSON字符串，含匹配总数与交易列表；0条表示确实没有记录，不等于查询失败。
    """
    try:
        result = finance_store.list_transactions(
            transaction_type=transaction_type or None,
            category=category or None,
            date_from=date_from or None,
            date_to=date_to or None,
            keyword=keyword or None,
            limit=limit,
        )
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"查询账目失败：{exc}")
    return _ok(result)


@tool
def get_finance_summary() -> str:
    """
    描述：读取账本真实汇总数据：累计收支、结余、本月收支与最近交易。
    使用时机：用户询问总收入、总支出、结余、本月财务状况，或要求基于真实数据分析消费时调用。
    输入：无需参数。
    输出：JSON字符串，所有金额单位为人民币元；统计结果来自 SQLite 实时计算。
    """
    try:
        return _ok(finance_store.get_summary(recent_limit=5))
    except Exception as exc:
        return _fail(f"读取财务汇总失败：{exc}")


@tool
def get_spending_insights() -> str:
    """
    描述：基于账本真实记录生成消费智能解读：消费习惯、本月与上月对比、异常支出、有依据的优化建议。
    使用时机：用户问"我的消费习惯是什么""有没有异常支出""本月比上月花得多吗""给我一些消费建议"时调用。
    输入：无需参数。
    输出：JSON字符串。has_enough_data=false 表示样本不足，此时只能如实说明数据不够，
          严禁编造消费习惯、异常或建议。每条 recommendations 都带 evidence 真实数字依据。
    """
    try:
        return _ok(finance_store.get_spending_insights())
    except Exception as exc:
        return _fail(f"读取消费分析失败：{exc}")


@tool
def get_financial_advice() -> str:
    """
    描述：综合财务建议，打通账本真实收支、本月预算执行与储蓄目标可行性。
    使用时机：用户问"给我综合财务建议""我的预算和储蓄安排合理吗""结合我的目标分析一下"
              "我这个月的财务情况怎么样"时调用。
    输入：无需参数。
    输出：JSON字符串。items 为建议列表，每条含 priority、message、evidence 真实数字依据与 action。
          context 含真实收支、预算数、目标数与月均结余。数据不足时明确提示，严禁编造结论。
    """
    try:
        return _ok(finance_store.get_financial_advice())
    except Exception as exc:
        return _fail(f"读取综合财务建议失败：{exc}")


@tool
def recognize_receipt(image_base64: str, mime_type: str = "image/jpeg") -> str:
    """
    描述：识别小票或支付截图，提取金额、日期、商户、分类与商品信息，并检查重复记账风险。
    使用时机：用户提供了图片的 base64 编码并要求识别记账时调用。网页端用户请改用页面「拍照记账」入口。
    输入：image_base64 为图片内容的 base64 字符串；mime_type 为 image/jpeg、image/png 或 image/webp。
    输出：JSON字符串。candidate 为识别候选，duplicate 为查重结果。识别结果不会自动入账，
          必须由用户确认后再调用 add_transaction。模型未开通或调用失败时 ok=false。
    """
    try:
        import base64

        from utils.receipt_ocr import recognize_receipt as _recognize

        image_bytes = base64.b64decode(image_base64, validate=True)
        return _ok(_recognize(image_bytes, mime_type))
    except Exception as exc:
        return _fail(f"图片识别失败：{exc}")


@tool
def update_transaction(
    transaction_id: int,
    transaction_type: str = "",
    amount: float = 0,
    category: str = "",
    transaction_date: str = "",
    merchant: str = "",
    note: str = "",
) -> str:
    """
    描述：修改账本中已存在的一笔交易，只更新传入的非空字段。
    使用时机：用户明确要求修改某笔账目时调用；调用前先用 query_transactions 确认编号。
    输入：
    - transaction_id：必填，账目编号。
    - transaction_type：收入或支出；不修改请留空。
    - amount：新金额（元）；不修改填 0。
    - category / transaction_date / merchant / note：不修改请留空。
    输出：JSON字符串，含修改后的完整交易记录。编号不存在时返回失败。
    注意：不要凭模糊描述猜测编号，用户未确认前不要调用。
    """
    payload: dict[str, Any] = {}
    if transaction_type:
        payload["transaction_type"] = transaction_type
    if amount:
        payload["amount"] = amount
    if category:
        payload["category"] = category
    if transaction_date:
        payload["transaction_date"] = transaction_date
    if merchant:
        payload["merchant"] = merchant
    if note:
        payload["note"] = note
    if not payload:
        return _fail("没有提供需要修改的字段。")

    try:
        item = finance_store.update_transaction(transaction_id, payload)
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"修改账目失败：{exc}")
    if item is None:
        return _fail(f"编号为 {transaction_id} 的账目不存在。")
    return _ok({"message": "修改成功", "transaction": item})


@tool
def delete_transaction(transaction_id: int) -> str:
    """
    描述：从账本删除一笔交易。
    使用时机：用户明确要求删除某笔账目且已确认编号时调用；调用前应先查询确认。
    输入：transaction_id，必填，账目编号。
    输出：JSON字符串，含删除状态。删除不可恢复，必须取得用户明确同意。
    """
    try:
        removed = finance_store.delete_transaction(transaction_id)
    except Exception as exc:
        return _fail(f"删除账目失败：{exc}")
    if not removed:
        return _fail(f"编号为 {transaction_id} 的账目不存在。")
    return _ok({"message": "删除成功", "id": transaction_id})


@tool
def set_budget(month: str, category: str, amount: float) -> str:
    """
    描述：设置某个月的预算，包含月度总预算与分类预算；同月同分类重复设置会覆盖旧值。
    使用时机：用户明确要求设置/修改预算时调用，例如“这个月预算3000”“餐饮预算800”。
    输入：
    - month：月份 YYYY-MM；不填或留空表示当前月。
    - category：分类名，例如餐饮、交通；留空或填写“总预算”表示整月总预算。
    - amount：预算金额（元），必须大于0。
    输出：JSON字符串，含保存后的预算记录。只有真正写入成功才报告成功。
    """
    try:
        budget = finance_store.set_budget(month, category, amount)
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"保存预算失败：{exc}")
    return _ok({"message": "预算设置成功", "budget": budget})


@tool
def get_budget_status(month: str = "") -> str:
    """
    描述：查询某月预算的真实使用情况：已花、剩余、占比，以及接近/超过预算的提醒。
    使用时机：用户问预算还剩多少、有没有超支、各分类预算执行情况时调用。
    输入：month，月份 YYYY-MM；留空表示当前月。
    输出：JSON字符串。has_data=false 表示该月暂无账目，此时不得编造消费结论；
          status 为 over 表示超支、warning 表示已用80%以上、safe 表示正常。
    """
    try:
        status = finance_store.get_budget_status(month)
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"查询预算失败：{exc}")
    return _ok(status)


@tool
def delete_budget(budget_id: int) -> str:
    """
    描述：删除一条预算设置（不影响任何账目）。
    使用时机：用户明确要求取消某条预算时调用；调用前可用 get_budget_status 确认编号。
    输入：budget_id，必填，预算编号。
    输出：JSON字符串，含删除状态。必须取得用户明确同意后调用。
    """
    try:
        removed = finance_store.delete_budget(budget_id)
    except Exception as exc:
        return _fail(f"删除预算失败：{exc}")
    if not removed:
        return _fail(f"编号为 {budget_id} 的预算不存在。")
    return _ok({"message": "预算已删除", "id": budget_id})


@tool
def create_savings_goal(name: str, target: float, target_date: str) -> str:
    """
    描述：新建一个储蓄目标，例如旅行基金、电脑换新。
    使用时机：用户明确说想存钱达成某个目标时调用。
    输入：
    - name：目标名称，必填。
    - target：目标金额（元），必须大于0。
    - target_date：计划完成日期 YYYY-MM-DD，必填，不能省略。
    输出：JSON字符串，含目标编号、每月需存金额与进度信息。只有真正写入成功才报告成功。
    """
    try:
        goal = finance_store.create_savings_goal(name, target, target_date)
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"创建储蓄目标失败：{exc}")
    return _ok({"message": "储蓄目标已创建", "goal": goal})


@tool
def list_savings_goals() -> str:
    """
    描述：读取全部储蓄目标的真实进度：已存、剩余、进度百分比、每月需存金额。
    使用时机：用户问储蓄目标进展、还差多少、每月要存多少时调用。
    输入：无需参数。
    输出：JSON字符串。已存金额来自真实存入流水；balance_context 提供近3个月真实账本结余。
          goal 的 status 为 achieved 表示已达成、overdue 表示已过期未完成。
    """
    try:
        return _ok(finance_store.list_savings_goals())
    except Exception as exc:
        return _fail(f"读取储蓄目标失败：{exc}")


@tool
def add_savings_deposit(
    goal_id: int, amount: float, record_date: str = "", note: str = ""
) -> str:
    """
    描述：向某个储蓄目标存入一笔钱，写入真实流水。
    使用时机：用户说"往旅行基金存了500"时调用；调用前应先用 list_savings_goals 确认目标编号。
    输入：
    - goal_id：目标编号，必填。
    - amount：存入金额（元），必须大于0。
    - record_date：存入日期 YYYY-MM-DD；不填默认今天。
    - note：备注，可选。
    输出：JSON字符串，含存入记录与更新后的目标进度。只有真正写入成功才报告成功。
    """
    try:
        record = finance_store.add_savings_record(goal_id, amount, record_date, note)
        goal = finance_store.get_savings_goal(goal_id)
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"记录存入失败：{exc}")
    return _ok({"message": "存入已记录", "record": record, "goal": goal})


@tool
def get_savings_advice(goal_id: int = 0) -> str:
    """
    描述：基于真实账本近3个月内有记录月份的结余与真实存入流水，判断储蓄目标是否可行。
    使用时机：用户问"这个目标能实现吗""按月收入我该存多少"时调用。
    输入：goal_id，目标编号；填 0 或留空表示评估全部目标。
    输出：JSON字符串。level 为 feasible 表示现有结余可覆盖、tight 表示有差额、
          insufficient 表示账本结余不足、no_data 表示账本暂无数据、achieved 表示已达成。
          严禁把预测当成真实交易；has_data=false 时不得编造收入或结余数字。
    """
    try:
        return _ok(finance_store.get_savings_advice(goal_id or None))
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"读取储蓄建议失败：{exc}")


@tool
def delete_savings_goal(goal_id: int) -> str:
    """
    描述：删除一个储蓄目标及其全部存入流水（不影响任何账目）。
    使用时机：用户明确要求取消某个储蓄目标时调用，须先确认目标编号。
    输入：goal_id，必填，目标编号。
    输出：JSON字符串，含删除状态。删除不可恢复，必须取得用户明确同意。
    """
    try:
        removed = finance_store.delete_savings_goal(goal_id)
    except Exception as exc:
        return _fail(f"删除储蓄目标失败：{exc}")
    if not removed:
        return _fail(f"编号为 {goal_id} 的储蓄目标不存在。")
    return _ok({"message": "储蓄目标已删除", "id": goal_id})


@tool
def get_refund_detail(transaction_id: int) -> str:
    """
    描述：查询某笔原交易的退款明细与净支出（净支出=原金额−已成功退款）。
    使用时机：用户问某笔交易退了多少钱、净支出多少、是否全额退款时调用。
    输入：transaction_id，必填，原交易编号。
    输出：JSON字符串，含原交易、全部退款记录、净支出金额与是否全额退款。
    """
    try:
        return _ok(finance_store.get_refunds_for_transaction(transaction_id))
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"查询退款明细失败：{exc}")


@tool
def match_refund(
    amount: float,
    transaction_date: str,
    merchant: str = "",
    order_id: str = "",
) -> str:
    """
    描述：为退款生成原交易候选，供用户确认关联，绝不自动合并。
    使用时机：用户说某笔钱退款了、要找回原订单时调用。
    输入：amount 退款金额（元，必填）；transaction_date 退款日期 YYYY-MM-DD（必填）；
          merchant 商户、order_id 订单号可选（有订单号优先精确匹配）。
    输出：JSON字符串，含匹配策略与候选原交易列表（含 match_score 与匹配理由）。
    """
    try:
        return _ok(
            finance_store.match_refund_candidates(
                amount_cents=finance_store.to_cents(amount),
                transaction_date=finance_store.normalise_date(
                    transaction_date, default_today=False
                ),
                merchant=merchant,
                order_id=order_id,
            )
        )
    except (FinanceValidationError, ValueError) as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"匹配退款失败：{exc}")


@tool
def get_financial_profile() -> str:
    """
    描述：读取用户保存的财务资料（当前储蓄、每月可支配收入、每月必要支出、最低现金余额）。
    使用时机：用户要做人生模拟、储蓄规划，或问"我现在有多少储蓄/收入多少"时，先调用这个获取已保存数据。
    输入：无。
    输出：JSON字符串。has_data=false 表示尚未保存过资料；金额为 money 对象（cents/yuan/yuan_text）。
          资料可能过期，回答时要提示用户核对更新时间。
    """
    try:
        return _ok(finance_store.get_financial_profile())
    except Exception as exc:
        return _fail(f"读取财务资料失败：{exc}")


@tool
def save_financial_profile(
    current_savings: float,
    monthly_income: float,
    monthly_expense: float,
    minimum_cash_reserve: float = 0,
) -> str:
    """
    描述：保存用户的财务资料，供人生模拟与储蓄规划复用（单用户本地资料，会覆盖旧值）。
    使用时机：用户明确提供储蓄、收入、必要支出并要求记录，或模拟前主动补齐资料时调用。
    输入：current_savings 当前储蓄；monthly_income 每月可支配收入；monthly_expense 每月必要支出；
          minimum_cash_reserve 最低现金余额（可选，默认 0）。四项均须≥0，最多两位小数。
          注意：必要支出是用户自己认定的固定开销，不要用账本平均消费额代替。
    输出：JSON字符串，含保存后的资料。覆盖写入不可恢复，须先取得用户同意。
    """
    try:
        return _ok(finance_store.save_financial_profile({
            "current_savings": current_savings,
            "monthly_income": monthly_income,
            "monthly_expense": monthly_expense,
            "minimum_cash_reserve": minimum_cash_reserve,
        }))
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"保存财务资料失败：{exc}")


@tool
def simulate_decision(
    target_amount: float,
    months: int,
    current_savings: float | None = None,
    monthly_income: float | None = None,
    monthly_expense: float | None = None,
    minimum_cash_reserve: float = 0,
    other_goals_monthly: float = 0,
    expected_large_expense: float = 0,
) -> str:
    """
    描述：人生选择模拟的确定性计算。计算目标储蓄是否可行，并给出 A 按期存 / B 延长时间 / C 降低预算三个方案。
    使用时机：用户提出储蓄目标、旅行/大额消费/租房等财务规划，问"可行吗/每月要存多少/怎么安排"时调用。
    输入：target_amount 目标金额、months 完成期限（月）必填；其余财务参数可选，留空时先用 get_financial_profile
          读取已保存资料补齐；仍缺失时工具返回 need_more_info，须按 clarification_question 追问用户，不得自行编造。
          minimum_cash_reserve 最低现金余额、other_goals_monthly 其他目标月预留、expected_large_expense 预期大额支出均可选。
    输出：JSON字符串。status 为 feasible（可行）/ gap（有缺口）/ need_more_info（缺信息）。
          metrics 含 monthly_surplus（月结余）、gap（资金缺口）、required_per_month（每月所需储蓄）、feasible；
          scenarios 为三个方案（含金额、期限、每月储蓄、影响、假设）；formula 是计算依据；assumptions/risks 是假设与风险。
    硬约束：所有数字必须以工具返回为准，严禁自行推算或补充；不得把模拟结果当成真实账本交易；
            只展示方案对比，不替用户做决定，必须带出 disclaimer（不构成专业财务建议）。
    """
    try:
        # 财务参数留空时，自动用已保存资料补齐（spec 5.5：先读财务数据，缺失再追问）
        profile = finance_store.get_financial_profile()
        if profile["has_data"]:
            if current_savings is None:
                current_savings = profile["current_savings"]["yuan"]
            if monthly_income is None:
                monthly_income = profile["monthly_income"]["yuan"]
            if monthly_expense is None:
                monthly_expense = profile["monthly_expense"]["yuan"]
            if not minimum_cash_reserve:
                minimum_cash_reserve = profile["minimum_cash_reserve"]["yuan"]
        return _ok(finance_store.simulate_goal(
            current_savings=current_savings,
            monthly_income=monthly_income,
            monthly_expense=monthly_expense,
            minimum_cash_reserve=minimum_cash_reserve,
            target_amount=target_amount,
            months=months,
            other_goals_monthly=other_goals_monthly,
            expected_large_expense=expected_large_expense,
        ))
    except FinanceValidationError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"人生模拟计算失败：{exc}")


TOOLS = [
    add_transaction,
    query_transactions,
    get_finance_summary,
    get_spending_insights,
    get_financial_advice,
    recognize_receipt,
    update_transaction,
    delete_transaction,
    set_budget,
    get_budget_status,
    delete_budget,
    create_savings_goal,
    list_savings_goals,
    add_savings_deposit,
    get_savings_advice,
    delete_savings_goal,
    get_refund_detail,
    match_refund,
    get_financial_profile,
    save_financial_profile,
    simulate_decision,
]
