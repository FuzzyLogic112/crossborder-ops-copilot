# -*- coding: utf-8 -*-
"""确定性广告成本上升小批量测试决策计算模块（纯 Python 代码，不让模型编数字）。"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    CurrencyMismatchError,
    MissingDataError,
    REC_COMPLIANCE_BANNED,
    REC_COMPLIANCE_MISSING,
    REC_COMPLIANCE_REVIEW,
    REC_PAUSE,
    REC_PENDING_COSTS,
    REC_PROCEED,
    STATUS_PAUSE,
    STATUS_PENDING_COMPLIANCE_REVIEW,
    STATUS_PENDING_COSTS,
    STATUS_PROCEED,
    STATUS_STOPPED_COMPLIANCE_BANNED,
    ValidationError,
    ZeroAttributedUnitsError,
)


# 缺少时必须显式标明「未计入」、严禁默认按 0 处理的常见下游/平台费用项
UNINCLUDED_COST_CATALOG: Dict[str, str] = {
    "last_mile_fee": "尾程物流费",
    "fba_fee": "FBA/平台履约费",
    "storage_fee": "仓储费",
    "return_logistics_fee": "退货物流费",
    "fixed_fee_per_order": "按单固定费用",
}

_COVERED_TOKENS = frozenset({"included", "covered", "included_in_pre_ad_profit", "已包含"})
_NA_TOKENS = frozenset({"not_applicable", "na", "n/a", "exempt", "不适用"})
_APPLICABLE_TOKENS = frozenset({"applicable", "required", "missing", "unprovided", "适用", "待补"})
_UNCONFIRMED_TOKENS = frozenset({"", "unknown", "unconfirmed", "未确认"})
_VALID_COMPLIANCE_FLAGS = frozenset({"ok", "review_needed", "banned"})

CURRENCY_SYMBOLS: Dict[str, str] = {
    "USD": "$",
    "CNY": "¥",
    "RMB": "¥",
    "EUR": "€",
    "GBP": "£",
}


def parse_required_decimal(value: Any, field_name: str) -> Decimal:
    """解析必填十进制数：空值/None 抛出 MissingDataError，绝不默认为 0。"""
    if value is None:
        raise MissingDataError([field_name])
    if isinstance(value, bool):
        raise ValidationError("字段 %s 必须是数字，不能是布尔值" % field_name)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise MissingDataError([field_name])
        raw = stripped
    else:
        raw = str(value)

    try:
        dec = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ValidationError("字段 %s 不是有效数字：%r" % (field_name, value))

    if not dec.is_finite():
        raise ValidationError("字段 %s 必须是有限数值：%r" % (field_name, value))
    return dec


def normalize_currency(value: Any, field_name: str) -> str:
    """规范化币种代码；缺失时直接报错，不猜测默认币种。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise MissingDataError([field_name])
    if not isinstance(value, str):
        raise ValidationError("字段 %s 必须是字符串币种代码（如 USD / CNY）" % field_name)
    code = value.strip().upper()
    if code == "RMB":
        code = "CNY"
    if not code.isalpha() or len(code) != 3:
        raise ValidationError("字段 %s 不是有效的三位币种代码：%r" % (field_name, value))
    return code


def format_amount(amount: Decimal, currency: str) -> str:
    """将金额格式化为可手算核对的展示字符串。"""
    q2 = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount == q2:
        text = "%.2f" % q2
    else:
        q4 = amount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        text = format(q4.normalize(), "f")
        if "." in text and len(text.split(".")[1]) < 2:
            text = "%.2f" % q4
    symbol = CURRENCY_SYMBOLS.get(currency)
    if symbol:
        if text.startswith("-"):
            return "-%s%s" % (symbol, text[1:])
        return "%s%s" % (symbol, text)
    return "%s %s" % (text, currency)


def _decimal_to_float(val: Decimal, places: int = 4) -> float:
    quant = Decimal("1." + "0" * places) if places > 0 else Decimal("1")
    return float(val.quantize(quant, rounding=ROUND_HALF_UP))


def check_currency_consistency(currency_map: Dict[str, str]) -> str:
    """校验所有参与计算的金额币种完全一致，严禁 CNY/USD 直接混算。"""
    distinct = sorted(set(currency_map.values()))
    if len(distinct) > 1:
        raise CurrencyMismatchError(
            currencies=currency_map,
            message=(
                "币种不一致（检测到 %s），禁止跨币种混算（例如人民币与美元不得直接相减）：%s"
                % (
                    " / ".join(distinct),
                    ", ".join("%s=%s" % (k, v) for k, v in currency_map.items()),
                )
            ),
        )
    return distinct[0]


def _resolve_compliance(compliance_flag: Any) -> Tuple[Optional[str], str, bool]:
    """解析商品合规标记；缺失绝不可写成已通过合规。"""
    if compliance_flag is None:
        return None, "missing", False
    if not isinstance(compliance_flag, str):
        raise ValidationError("商品合规标记 compliance_flag 必须是字符串：%r" % (compliance_flag,))
    norm = compliance_flag.strip().lower()
    if not norm:
        return None, "missing", False
    if norm not in _VALID_COMPLIANCE_FLAGS:
        raise ValidationError(
            "未知商品合规标记 compliance_flag=%r（仅支持 ok / review_needed / banned）"
            % compliance_flag
        )
    if norm == "ok":
        return "ok", "ok", True
    return norm, norm, False


def _resolve_extra_costs(
    profit_source: str,
    base_currency: str,
    units_per_order: Decimal,
    cost_coverage: Optional[Dict[str, Any]],
    extra_costs: Optional[Dict[str, Any]],
) -> Tuple[Decimal, Dict[str, Any], List[Dict[str, str]], List[Dict[str, Any]], List[str]]:
    """核对下游/按单固定费用覆盖状态：
    1. 已有来源覆盖（included，仅对非 profit_tool 有效）：不重复扣除。
    2. 明确标记为不适用（not_applicable）：跳过，不阻断正式结论。
    3. 另行给出具体数值：校验币种一致与非负后按原口径扣除（按单固定费除以每单件数）。
    4. 适用但未填，或是否适用未确认：绝不默认 0，记入 not_included_costs 并触发暂算/待补成本拦截。
    """
    coverage = cost_coverage if isinstance(cost_coverage, dict) else {}
    supplied = extra_costs if isinstance(extra_costs, dict) else {}
    is_profit_tool = profit_source == "mcp_server.tools.calculate_unit_profit_tool"

    applied_unit_total = Decimal("0")
    applied_breakdown: Dict[str, Any] = {}
    not_included: List[Dict[str, str]] = []
    coverage_details: List[Dict[str, Any]] = []
    coverage_warnings: List[str] = []

    for key, label in UNINCLUDED_COST_CATALOG.items():
        cov_raw = coverage.get(key)
        if cov_raw is None:
            cov_token = ""
        elif isinstance(cov_raw, str):
            cov_token = cov_raw.strip().lower()
        else:
            raise ValidationError("cost_coverage.%s 必须是字符串状态：%r" % (key, cov_raw))

        if (
            cov_token not in _COVERED_TOKENS
            and cov_token not in _NA_TOKENS
            and cov_token not in _APPLICABLE_TOKENS
            and cov_token not in _UNCONFIRMED_TOKENS
        ):
            raise ValidationError("cost_coverage.%s 状态无效：%r" % (key, cov_raw))

        raw_item = supplied.get(key)
        has_supplied_amount = False
        raw_amount: Any = None
        raw_curr: Any = base_currency
        if raw_item is not None:
            if isinstance(raw_item, dict):
                raw_amount = raw_item.get("amount")
                raw_curr = raw_item.get("currency", base_currency)
            else:
                raw_amount = raw_item
                raw_curr = base_currency
            if raw_amount is not None and not (isinstance(raw_amount, str) and not raw_amount.strip()):
                has_supplied_amount = True

        # 1. 已有来源覆盖：绝不重复扣除（profit_tool 本身不含这 5 项，禁止用 included 跳过）
        if cov_token in _COVERED_TOKENS:
            if not is_profit_tool:
                if has_supplied_amount:
                    coverage_warnings.append(
                        "成本项 %s 已由来源利润覆盖（included），未重复扣除 extra_costs 中另行提供的金额。"
                        % label
                    )
                coverage_details.append({
                    "field": key,
                    "cost_item": label,
                    "coverage_state": "included",
                    "status": "已包含（不重复扣）",
                    "note": "已由广告前贡献利润来源覆盖，不重复扣除",
                })
                continue
            coverage_warnings.append(
                "现有 calculate_unit_profit_tool 不包含 %s，已忽略无效的 included 声明；请另行提供金额或明确标记为 not_applicable。"
                % label
            )

        # 2. 明确标记为不适用：跳过扣除
        if cov_token in _NA_TOKENS:
            if has_supplied_amount:
                chk = parse_required_decimal(raw_amount, "extra_costs.%s" % key)
                if chk != 0:
                    raise ValidationError(
                        "成本项 %s 同时标记为不适用（not_applicable）又提供了非零金额 %s，请核对口径"
                        % (label, raw_amount)
                    )
            coverage_details.append({
                "field": key,
                "cost_item": label,
                "coverage_state": "not_applicable",
                "status": "不适用（已跳过）",
                "note": "已明确标记为不适用，跳过扣除",
            })
            continue

        # 3. 另行给出具体数值：校验币种并按原口径扣除
        if has_supplied_amount:
            item_currency = normalize_currency(raw_curr, "extra_costs.%s.currency" % key)
            check_currency_consistency({
                "基准币种": base_currency,
                "附加成本(%s)" % label: item_currency,
            })
            amount = parse_required_decimal(raw_amount, "extra_costs.%s" % key)
            if amount < 0:
                raise ValidationError("附加成本 %s 不能为负数：%s" % (label, amount))

            if key == "fixed_fee_per_order":
                per_unit = amount / units_per_order
                applied_breakdown[key] = {
                    "label": label,
                    "per_order_amount": _decimal_to_float(amount, 4),
                    "units_per_order": _decimal_to_float(units_per_order, 4),
                    "per_unit_amount": _decimal_to_float(per_unit, 4),
                    "currency": item_currency,
                }
            else:
                per_unit = amount
                applied_breakdown[key] = {
                    "label": label,
                    "per_unit_amount": _decimal_to_float(per_unit, 4),
                    "currency": item_currency,
                }
            applied_unit_total += per_unit
            coverage_details.append({
                "field": key,
                "cost_item": label,
                "coverage_state": "supplied",
                "status": "已另行扣除",
                "per_unit_amount": _decimal_to_float(per_unit, 4),
                "currency": item_currency,
                "note": "已按另行提供的实测/报价金额折算单件扣除",
            })
            continue

        # 4. 适用但没填，或是否适用未确认：绝不默认 0
        if cov_token in _APPLICABLE_TOKENS:
            cov_state = "applicable_missing"
            note = "已确认适用但未提供金额，未计入本次暂算（未默认按 0 计入）"
        else:
            cov_state = "unconfirmed"
            note = (
                "现有 calculate_unit_profit 未包含该成本项，且未提供独立数据或确认不适用（未默认按 0 计入）"
                if is_profit_tool
                else "是否适用未确认且未提供金额，未计入本次暂算（未默认按 0 计入）"
            )
        missing_entry = {
            "field": key,
            "cost_item": label,
            "coverage_state": cov_state,
            "status": "未计入",
            "note": note,
        }
        not_included.append(missing_entry)
        coverage_details.append(dict(missing_entry))

    return (
        applied_unit_total,
        applied_breakdown,
        not_included,
        coverage_details,
        coverage_warnings,
    )


def evaluate_ad_cost_increase(
    *,
    sku: str,
    pre_ad_unit_contribution_profit: Any,
    profit_currency: Any,
    profit_source: str,
    profit_source_note: str,
    ad_spend: Any,
    ad_currency: Any,
    attributed_units: Any,
    units_per_order: Any,
    attribution_window: Any,
    min_post_ad_unit_contribution: Any,
    threshold_currency: Any,
    attributed_orders: Any = None,
    cost_coverage: Optional[Dict[str, Any]] = None,
    extra_costs: Optional[Dict[str, Any]] = None,
    compliance_flag: Any = None,
) -> Dict[str, Any]:
    """核心确定性核算：
      每件广告成本 = 广告总花费 / 归因销量
      广告后单件贡献利润 = 调整后广告前单件贡献利润 - 每件广告成本
      若 广告后单件贡献利润 >= 门槛 -> 可进入人工试单评审
      否则 -> 暂停并复核
    """
    missing: List[str] = []

    def _require(val: Any, name: str) -> None:
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(name)

    _require(sku, "sku")
    _require(pre_ad_unit_contribution_profit, "pre_ad_unit_contribution_profit")
    _require(profit_currency, "profit_currency")
    _require(ad_spend, "ad_spend")
    _require(ad_currency, "ad_currency")
    _require(attributed_units, "attributed_units")
    _require(units_per_order, "units_per_order")
    _require(attribution_window, "attribution_window")
    _require(min_post_ad_unit_contribution, "min_post_ad_unit_contribution")
    _require(threshold_currency, "threshold_currency")

    if missing:
        raise MissingDataError(missing)

    p_curr = normalize_currency(profit_currency, "profit_currency")
    a_curr = normalize_currency(ad_currency, "ad_currency")
    t_curr = normalize_currency(threshold_currency, "threshold_currency")

    base_currency = check_currency_consistency({
        "广告前利润币种(profit_currency)": p_curr,
        "广告花费币种(ad_currency)": a_curr,
        "决策门槛币种(threshold_currency)": t_curr,
    })

    pre_ad_profit = parse_required_decimal(
        pre_ad_unit_contribution_profit, "pre_ad_unit_contribution_profit"
    )
    spend = parse_required_decimal(ad_spend, "ad_spend")
    units = parse_required_decimal(attributed_units, "attributed_units")
    upo = parse_required_decimal(units_per_order, "units_per_order")
    threshold = parse_required_decimal(
        min_post_ad_unit_contribution, "min_post_ad_unit_contribution"
    )

    if spend < 0:
        raise ValidationError("广告花费 ad_spend 不能为负数：%s" % spend)
    if units < 0:
        raise ValidationError("归因销量 attributed_units 不能为负数：%s" % units)
    if units != units.to_integral_value():
        raise ValidationError("归因销量 attributed_units 必须为整数：%s" % units)
    if upo <= 0:
        raise ValidationError("每单件数 units_per_order 必须大于 0：%s" % upo)
    if units == 0:
        raise ZeroAttributedUnitsError(
            "归因销量 attributed_units 为 0，无法计算每件广告成本（不能除以 0），需暂停并复核"
        )

    if attributed_orders is not None and not (
        isinstance(attributed_orders, str) and not attributed_orders.strip()
    ):
        orders = parse_required_decimal(attributed_orders, "attributed_orders")
        if orders <= 0:
            raise ValidationError("归因订单数 attributed_orders 必须大于 0：%s" % orders)
        expected_units = orders * upo
        if expected_units != units:
            raise ValidationError(
                "归因口径冲突：attributed_orders(%s) × units_per_order(%s) = %s，"
                "与 attributed_units(%s) 不一致" % (orders, upo, expected_units, units)
            )
    else:
        orders = units / upo

    norm_compliance_flag, compliance_status, compliance_passed = _resolve_compliance(
        compliance_flag
    )

    (
        extra_unit_total,
        applied_extra_costs,
        not_included_costs,
        cost_coverage_details,
        coverage_warnings,
    ) = _resolve_extra_costs(
        profit_source=profit_source,
        base_currency=base_currency,
        units_per_order=upo,
        cost_coverage=cost_coverage,
        extra_costs=extra_costs,
    )

    adjusted_pre_ad_profit = pre_ad_profit - extra_unit_total
    ad_cost_per_unit = spend / units
    post_ad_contribution = adjusted_pre_ad_profit - ad_cost_per_unit
    margin_vs_threshold = post_ad_contribution - threshold
    max_affordable_ad_cost_per_unit = adjusted_pre_ad_profit - threshold
    max_affordable_ad_spend = max_affordable_ad_cost_per_unit * units

    passed = post_ad_contribution >= threshold
    cost_coverage_complete = len(not_included_costs) == 0

    # 确定性决策优先级：合规硬门禁 > 成本覆盖门禁 > 利润门槛
    if compliance_status == "banned":
        status = STATUS_STOPPED_COMPLIANCE_BANNED
        recommendation = REC_COMPLIANCE_BANNED
        conclusion_type = "formal"
        is_provisional = False
    elif compliance_status == "review_needed":
        status = STATUS_PENDING_COMPLIANCE_REVIEW
        recommendation = REC_COMPLIANCE_REVIEW
        conclusion_type = "provisional"
        is_provisional = True
    elif compliance_status == "missing":
        status = STATUS_PENDING_COMPLIANCE_REVIEW
        recommendation = REC_COMPLIANCE_MISSING
        conclusion_type = "provisional"
        is_provisional = True
    elif not cost_coverage_complete:
        conclusion_type = "provisional"
        is_provisional = True
        if passed:
            status = STATUS_PENDING_COSTS
            recommendation = REC_PENDING_COSTS
        else:
            status = STATUS_PAUSE
            recommendation = REC_PAUSE
    else:
        conclusion_type = "formal"
        is_provisional = False
        status = STATUS_PROCEED if passed else STATUS_PAUSE
        recommendation = REC_PROCEED if passed else REC_PAUSE

    ad_cost_formula = "%s / %s = %s" % (
        format_amount(spend, base_currency),
        int(units),
        format_amount(ad_cost_per_unit, base_currency),
    )
    if extra_unit_total > 0:
        post_ad_formula = "%s - %s(附加成本) - %s(单件广告) = %s" % (
            format_amount(pre_ad_profit, base_currency),
            format_amount(extra_unit_total, base_currency),
            format_amount(ad_cost_per_unit, base_currency),
            format_amount(post_ad_contribution, base_currency),
        )
    else:
        post_ad_formula = "%s - %s = %s" % (
            format_amount(pre_ad_profit, base_currency),
            format_amount(ad_cost_per_unit, base_currency),
            format_amount(post_ad_contribution, base_currency),
        )

    cmp_op = ">=" if passed else "<"
    threshold_formula = "%s %s %s" % (
        format_amount(post_ad_contribution, base_currency),
        cmp_op,
        format_amount(threshold, base_currency),
    )

    warnings: List[str] = list(coverage_warnings)
    if not_included_costs:
        missing_labels = "、".join(item["cost_item"] for item in not_included_costs)
        warnings.append(
            "以下成本项因适用未填或是否适用未确认而未计入（未默认按 0 计入）：%s；"
            "当前数值仅为暂算，补齐实际金额后广告后单件贡献利润可能更低，不能直接输出可进入人工试单评审。"
            % missing_labels
        )
    if compliance_status == "banned":
        warnings.append(
            "商品合规标记为 banned（禁限售/高风险）：合规红线优先于利润测算，必须停止且不得进入试单评审。"
        )
    elif compliance_status == "review_needed":
        warnings.append(
            "商品合规标记为 review_needed：利润测算不能覆盖合规判定，须先完成人工合规复核。"
        )
    elif compliance_status == "missing":
        warnings.append(
            "缺少商品合规标记（compliance_flag 未提供）：不得视为已通过合规，须补齐合规结论并人工复核。"
        )
    if profit_source == "verified_fictional_sample":
        warnings.append(
            "本次广告前单件贡献利润（%s）为虚构样例给定值，不是仓库现有利润工具算出的全成本。"
            % format_amount(pre_ad_profit, base_currency)
        )

    return {
        "sku": sku,
        "currency": base_currency,
        "attribution_window": str(attribution_window).strip(),
        "attributed_units": int(units),
        "attributed_orders": _decimal_to_float(orders, 4),
        "units_per_order": _decimal_to_float(upo, 4),
        "profit_source": profit_source,
        "profit_source_note": profit_source_note,
        "compliance_flag": norm_compliance_flag,
        "compliance_status": compliance_status,
        "compliance_passed": compliance_passed,
        "cost_coverage_complete": cost_coverage_complete,
        "cost_coverage_details": cost_coverage_details,
        "conclusion_type": conclusion_type,
        "is_provisional": is_provisional,
        "pre_ad_unit_contribution_profit": _decimal_to_float(pre_ad_profit, 4),
        "extra_unit_costs_deducted": (
            _decimal_to_float(extra_unit_total, 4) if applied_extra_costs else None
        ),
        "applied_extra_costs": applied_extra_costs,
        "adjusted_pre_ad_unit_contribution": _decimal_to_float(adjusted_pre_ad_profit, 4),
        "ad_spend": _decimal_to_float(spend, 4),
        "ad_cost_per_unit": _decimal_to_float(ad_cost_per_unit, 4),
        "post_ad_unit_contribution": _decimal_to_float(post_ad_contribution, 4),
        "min_post_ad_unit_contribution": _decimal_to_float(threshold, 4),
        "margin_vs_threshold": _decimal_to_float(margin_vs_threshold, 4),
        "max_affordable_ad_cost_per_unit": _decimal_to_float(max_affordable_ad_cost_per_unit, 4),
        "max_affordable_ad_spend": _decimal_to_float(max_affordable_ad_spend, 4),
        "passed_threshold": passed,
        "status": status,
        "recommendation": recommendation,
        "formulas": {
            "ad_cost_per_unit": ad_cost_formula,
            "post_ad_unit_contribution": post_ad_formula,
            "threshold_check": threshold_formula,
        },
        "formatted": {
            "pre_ad_unit_contribution_profit": format_amount(pre_ad_profit, base_currency),
            "ad_spend": format_amount(spend, base_currency),
            "ad_cost_per_unit": format_amount(ad_cost_per_unit, base_currency),
            "post_ad_unit_contribution": format_amount(post_ad_contribution, base_currency),
            "min_post_ad_unit_contribution": format_amount(threshold, base_currency),
            "max_affordable_ad_cost_per_unit": format_amount(
                max_affordable_ad_cost_per_unit, base_currency
            ),
            "max_affordable_ad_spend": format_amount(max_affordable_ad_spend, base_currency),
        },
        "not_included_costs": not_included_costs,
        "warnings": warnings,
    }
