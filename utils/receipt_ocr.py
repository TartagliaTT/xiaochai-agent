"""图片识别记账：GLM-4.6V 识别小票/支付截图，只产出候选，绝不自动入账。

硬约束（与产品要求一致）：
  1. 识别结果必须先返回给用户确认，确认后才由 add_transaction 入账。
  2. 用金额 + 商户 + 日期在真实账本中查重，返回风险等级与匹配记录。
  3. API Key 只在服务端通过 model.factory 读取，不进入前端或响应体。
  4. 模型不可用时明确报错，绝不假装识别成功或返回编造数据。
"""

from __future__ import annotations

import base64
import json
import re
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from langchain_core.messages import HumanMessage

from utils import finance_store

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}
VALID_CATEGORIES = (
    "餐饮",
    "交通",
    "购物",
    "居住",
    "娱乐",
    "医疗",
    "教育",
    "人情",
    "其他",
)

_PROMPT_TEMPLATE = """你是「小柴」的图片记账识别器。请从图片中提取一笔消费交易，只输出纯 JSON，不要输出 markdown 代码块或任何解释文字。

今天日期：{today}

JSON 字段：
- amount: 金额，数字字符串，单位人民币元，例如 "35.50"
- transaction_date: 交易日期，YYYY-MM-DD；图片里没有就填今天日期
- merchant: 商户名称；识别不出填空字符串
- category: 从 [{categories}] 中选一个最匹配的；无法确定填「其他」
- note: 简短备注，包含商品或服务信息；识别不出填空字符串
- confidence: 0 到 1 的数字，表示对本次识别整体的把握程度
- raw_text: 图片中可见的关键文字，不超过 100 字
- refund_type: 退款语义判定，只能填三者之一：
    "none"            普通交易（正常支出或正常收入）
    "expense_refunded" 一笔支出，但图片标注「已退款 / 已退 / 退款成功 / 全额退款」等
    "refund_income"    商家退还给我的钱（退款到账、退款所得），本质是退款而非真实收入

硬约束：
- 优先取「合计 / 总计 / 实付 / 应付 / TOTAL / AMOUNT DUE」这类最终成交金额，这是用户记账要的金额；
  不要取单个商品的价格，也不要只取图片里数字最大的那一行。
- 若图片有多张小票/多笔独立交易，取其中一笔最终成交金额，并在 note 末尾追加「（图片含多笔）」。
- 【退款识别，最高优先级】必须仔细看交易状态与文字标注：
    · 一笔支出旁边写着「（已退款）」「已退款」「退款成功」「全额退款」→ refund_type = "expense_refunded"
    · 收入是「退款到账」「商家退款」「退款所得」「 ￥×× 已退回」→ refund_type = "refund_income"，
      不要因为它是「+金额 / 收入」就当成正常收入。
    · 只有确认无疑才标退款；正常工资、红包、普通消费一律 "none"。
    · 拿不准时填 "none"，并在 note 末尾追加「（状态存疑，请核对）」，交给用户判断。
- 看不清金额时不要猜测，把 confidence 设为 0，amount 填空字符串。
- 金额必须是图片上真实出现的数字，不得根据常识推断。"""


class ReceiptRecognitionError(Exception):
    """图片识别失败（含模型不可用、格式错误、解析失败）。"""


def _extract_json(text: Any) -> dict[str, Any]:
    """从模型输出里提取 JSON 对象，兼容 ```json 代码块包裹。"""
    if isinstance(text, dict):
        return text
    if isinstance(text, list):
        # 某些适配器返回 content blocks
        for block in text:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text", "")
                break
            if isinstance(block, str):
                text = block
                break
    if not isinstance(text, str):
        raise ReceiptRecognitionError("模型返回的内容不是可解析的文本。")

    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ReceiptRecognitionError("模型没有返回 JSON 对象，无法解析识别结果。")
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ReceiptRecognitionError(f"识别结果 JSON 解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ReceiptRecognitionError("识别结果不是 JSON 对象。")
    return parsed


def _validate_image(image_bytes: bytes, mime_type: str) -> None:
    if mime_type not in ALLOWED_MIME:
        raise ReceiptRecognitionError(
            f"不支持的图片格式 {mime_type}；仅支持 JPG / PNG / WebP。"
        )
    if not image_bytes:
        raise ReceiptRecognitionError("图片内容为空。")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ReceiptRecognitionError(
            f"图片过大（{len(image_bytes) / 1024 / 1024:.1f} MB），请控制在 10 MB 以内。"
        )


def _check_duplicates(
    amount_cents: int, transaction_date: str, merchant: str
) -> dict[str, Any]:
    """基于真实账本查重：同金额 + 日期邻近 + 商户一致。"""
    with closing(finance_store._connect()) as conn:
        finance_store.init_database(conn)
        target = date.fromisoformat(transaction_date)
        window_start = (target - timedelta(days=3)).isoformat()
        window_end = (target + timedelta(days=3)).isoformat()
        rows = conn.execute(
            """
            SELECT id, transaction_type, amount_cents, transaction_date, category, merchant, note
            FROM transactions
            WHERE amount_cents = ?
              AND transaction_date BETWEEN ? AND ?
            ORDER BY transaction_date DESC, id DESC
            """,
            (amount_cents, window_start, window_end),
        ).fetchall()

    clean_merchant = re.sub(r"\s+", "", merchant or "").lower()
    exact: list[dict[str, Any]] = []
    near: list[dict[str, Any]] = []
    for row in rows:
        item = {
            "id": row["id"],
            "transaction_type": row["transaction_type"],
            "amount_yuan": f"{Decimal(int(row['amount_cents'])) / 100:.2f}",
            "transaction_date": row["transaction_date"],
            "category": row["category"],
            "merchant": row["merchant"] or "",
            "note": row["note"] or "",
        }
        row_merchant = re.sub(r"\s+", "", (row["merchant"] or "")).lower()
        same_merchant = bool(clean_merchant) and bool(row_merchant) and (
            clean_merchant == row_merchant
            or clean_merchant in row_merchant
            or row_merchant in clean_merchant
        )
        same_day = row["transaction_date"] == transaction_date
        if same_day and same_merchant:
            exact.append(item)
        elif same_merchant:
            near.append(item)

    if exact:
        risk, reason = "high", "发现同金额、同商户、同日期的账目，极可能已入账。"
    elif near:
        risk, reason = "medium", "发现同金额、同商户但日期相差数日的账目，请核对。"
    else:
        risk, reason = "none", "未在账本中发现同金额、同商户的邻近记录。"

    return {"risk": risk, "reason": reason, "exact_matches": exact, "near_matches": near}


def recognize_receipt(
    image_bytes: bytes,
    mime_type: str,
    *,
    model: Any = None,
    today: Optional[str] = None,
) -> dict[str, Any]:
    """识别图片并返回候选账目 + 查重结果；不会写入数据库。

    model 参数仅供测试注入 fake model；生产路径由 get_vision_model() 提供。
    """
    _validate_image(image_bytes, mime_type)

    if model is None:
        try:
            from model.factory import get_vision_model

            model = get_vision_model()
        except Exception as exc:
            raise ReceiptRecognitionError(
                f"视觉模型初始化失败：{exc}。请检查 config/model.yaml 的 vision 配置与 .env 的 ZHIPU_APIKEY。"
            ) from exc

    today = today or date.today().isoformat()
    prompt = _PROMPT_TEMPLATE.format(
        today=today, categories="、".join(VALID_CATEGORIES)
    )
    image_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"
    message = HumanMessage(
        content=[
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_url}},
        ]
    )

    try:
        response = model.invoke([message])
    except Exception as exc:
        raise ReceiptRecognitionError(
            f"视觉模型调用失败：{exc}。若提示余额不足或无可用资源包，请先在智谱控制台开通 GLM-4.6V。"
        ) from exc

    parsed = _extract_json(getattr(response, "content", response))
    raw_amount = str(parsed.get("amount") or "").strip()
    confidence_raw = parsed.get("confidence", 0)
    try:
        confidence = float(confidence_raw)
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    if not raw_amount:
        return {
            "ok": True,
            "candidate": None,
            "confidence": 0.0,
            "duplicate": {"risk": "none", "reason": "未识别到金额，无法查重。", "exact_matches": [], "near_matches": []},
            "refund_type": "none",
            "skip_recommended": False,
            "skip_reason": "",
            "refund_candidates": [],
            "message": "图片中没有识别到明确金额，小柴不会猜测。请补贴一张更清晰的图片，或手动记账。",
            "requires_confirmation": True,
        }

    try:
        amount_cents = finance_store.to_cents(raw_amount)
    except Exception as exc:
        raise ReceiptRecognitionError(f"识别到的金额无法解析：{raw_amount!r}（{exc}）") from exc
    if amount_cents <= 0:
        raise ReceiptRecognitionError("识别到的金额不是正数，请核对图片。")

    try:
        transaction_date = finance_store.normalise_date(
            parsed.get("transaction_date") or today, default_today=False
        )
    except Exception:
        transaction_date = today

    category = str(parsed.get("category") or "其他").strip()
    if category not in VALID_CATEGORIES:
        category = "其他"
    merchant = str(parsed.get("merchant") or "").strip()[:200]
    note = str(parsed.get("note") or "").strip()[:200]
    raw_text = str(parsed.get("raw_text") or "").strip()[:200]

    # 退款语义：expense_refunded / refund_income 两类「不入账」
    refund_type = str(parsed.get("refund_type") or "none").strip().lower()
    if refund_type not in ("none", "expense_refunded", "refund_income"):
        refund_type = "none"
    skip_recommended = refund_type in ("expense_refunded", "refund_income")

    # 若模型没给订单号，尝试用金额+商户+日期找原交易候选（仅 expense_refunded 需要关联）
    refund_candidates: list[dict[str, Any]] = []
    order_id = str(parsed.get("order_id") or "").strip()[:100]
    if refund_type == "expense_refunded":
        try:
            from utils.finance_store import match_refund_candidates

            match = match_refund_candidates(
                amount_cents=amount_cents,
                transaction_date=transaction_date,
                merchant=merchant,
                order_id=order_id,
            )
            refund_candidates = match.get("candidates", [])
        except Exception:
            refund_candidates = []

    duplicate = _check_duplicates(amount_cents, transaction_date, merchant)

    if refund_type == "expense_refunded":
        status = "refunded_full"
        direction = "refund"
        skip_reason = "这笔支出图片标注为「已退款」，按你的规则不入账。如需追溯，可在账本里关联原交易。"
    elif refund_type == "refund_income":
        status = "paid"
        direction = "refund"
        skip_reason = "这是商家退款所得，不是真实收入，按你的规则不入账。"
    else:
        status = "paid"
        direction = "expense"
        skip_reason = ""

    if skip_recommended:
        message = skip_reason
    else:
        message = "识别完成。请核对以下信息，确认后才会入账。"

    return {
        "ok": True,
        "candidate": {
            "transaction_type": "收入" if refund_type == "refund_income" else "支出",
            "amount": f"{Decimal(amount_cents) / 100:.2f}",
            "amount_cents": amount_cents,
            "transaction_date": transaction_date,
            "merchant": merchant,
            "category": category,
            "note": note,
            "refund_type": refund_type,
            "direction": direction,
            "transaction_status": status,
            "order_id": order_id,
        },
        "confidence": round(confidence, 2),
        "raw_text": raw_text,
        "duplicate": duplicate,
        "refund_type": refund_type,
        "skip_recommended": skip_recommended,
        "skip_reason": skip_reason,
        "refund_candidates": refund_candidates,
        "message": message,
        "requires_confirmation": True,
        "model": "glm-4.6v",
    }
