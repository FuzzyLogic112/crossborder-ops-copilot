# -*- coding: utf-8 -*-
"""离线决策 Agent 的只读工具实现与白名单注册表。

重要边界：
- 仅注册只读工具：load_decision_case / get_unit_profit / evaluate_ad_cost_decision。
- 严禁向 Agent 注册或暴露 create_price_change 与 draft_listing。
- 复用仓库现有的 mcp_server.tools.calculate_unit_profit_tool 与 src.calculator.load_products。
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from mcp_server import tools as mcp_tools
from src.calculator import COST_CRITICAL_FIELDS, load_products

from .calculator import (
    evaluate_ad_cost_increase,
    normalize_currency,
    parse_required_decimal,
)
from .models import (
    CurrencyMismatchError,
    MissingDataError,
    TransientToolTimeoutError,
    ValidationError,
)
from .policy import ALLOWED_READ_ONLY_TOOLS, DISALLOWED_TOOLS, assert_tool_allowed


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PROFIT_TOOL_FIXED_CURRENCY = "CNY"

_CRITICAL_FIELD_LABELS = {
    "cost_price": "采购价(cost_price)",
    "packaging_cost": "包装成本(packaging_cost)",
    "weight_kg": "计费重量(weight_kg)",
    "planned_price": "计划售价(planned_price)",
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = deepcopy(v)
    return merged


def inspect_case_scenarios(case_path: str) -> List[Optional[str]]:
    """读取样例文件，返回包含的 scenario_id 列表；单场景文件返回 [None]。"""
    path = Path(case_path)
    if not path.exists():
        raise FileNotFoundError("找不到输入样例文件：%s" % case_path)
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValidationError("样例 JSON 解析失败（%s）：%s" % (case_path, exc))
    if not isinstance(raw, dict):
        raise ValidationError("样例文件顶层必须是 JSON 对象：%s" % case_path)
    scenarios = raw.get("scenarios")
    if isinstance(scenarios, list) and scenarios:
        ids: List[Optional[str]] = []
        for idx, item in enumerate(scenarios):
            if not isinstance(item, dict):
                raise ValidationError("scenarios[%d] 必须是 JSON 对象" % idx)
            ids.append(str(item.get("scenario_id") or ("scenario_%d" % (idx + 1))))
        return ids
    return [None]


def load_decision_case(case_path: str, scenario_id: Optional[str] = None) -> Dict[str, Any]:
    """只读工具 1：读取本地虚构样例 JSON，解析并归一化场景字段（绝不把缺失值补成 0）。"""
    path = Path(case_path)
    if not path.exists():
        raise MissingDataError(["input_file"], "找不到本地样例文件：%s" % case_path)

    try:
        with path.open("r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValidationError("样例 JSON 解析失败（%s）：%s" % (case_path, exc))

    if not isinstance(raw, dict):
        raise ValidationError("样例文件顶层必须是 JSON 对象")

    if isinstance(raw.get("scenarios"), list) and raw["scenarios"]:
        shared = {k: v for k, v in raw.items() if k != "scenarios"}
        selected = None
        if scenario_id is None:
            selected = raw["scenarios"][0]
        else:
            for idx, item in enumerate(raw["scenarios"]):
                cand_id = str(item.get("scenario_id") or ("scenario_%d" % (idx + 1)))
                if cand_id == scenario_id:
                    selected = item
                    break
            if selected is None:
                available = [
                    str(item.get("scenario_id") or ("scenario_%d" % (i + 1)))
                    for i, item in enumerate(raw["scenarios"])
                ]
                raise ValidationError(
                    "找不到指定场景 scenario_id=%r（可选：%s）" % (scenario_id, available)
                )
        merged = _deep_merge(shared, selected)
    else:
        if scenario_id is not None and raw.get("scenario_id") not in (None, scenario_id):
            raise ValidationError(
                "单场景文件中不包含 scenario_id=%r" % scenario_id
            )
        merged = deepcopy(raw)

    # 统一归一化结构（保留原始 None / 缺失，绝不默认为 0）
    ad_block = merged.get("ad_data") if isinstance(merged.get("ad_data"), dict) else {}
    profit_block = merged.get("profit") if isinstance(merged.get("profit"), dict) else {}
    threshold_block = merged.get("threshold") if isinstance(merged.get("threshold"), dict) else {}

    default_currency = merged.get("currency")
    profit_currency = profit_block.get("currency", merged.get("profit_currency", default_currency))
    ad_currency = ad_block.get("currency", merged.get("ad_currency", default_currency))
    threshold_currency = threshold_block.get(
        "currency", merged.get("threshold_currency", default_currency)
    )

    profit_mode = profit_block.get("mode", merged.get("profit_mode", "verified_sample"))
    pre_ad_profit = profit_block.get(
        "pre_ad_unit_contribution_profit",
        merged.get("pre_ad_unit_contribution_profit"),
    )

    ad_spend = ad_block.get("ad_spend", merged.get("ad_spend"))
    attributed_units = ad_block.get("attributed_units", merged.get("attributed_units"))
    attributed_orders = ad_block.get("attributed_orders", merged.get("attributed_orders"))
    units_per_order = ad_block.get("units_per_order", merged.get("units_per_order"))
    attribution_window = ad_block.get("attribution_window", merged.get("attribution_window"))

    min_contrib = threshold_block.get(
        "min_post_ad_unit_contribution",
        merged.get("min_post_ad_unit_contribution"),
    )

    normalized = {
        "case_id": str(merged.get("case_id") or merged.get("scenario_id") or path.stem),
        "scenario_name": str(
            merged.get("scenario_name")
            or merged.get("title")
            or merged.get("scenario_id")
            or path.stem
        ),
        "case_path": str(path),
        "sku": merged.get("sku"),
        "product_name": merged.get("product_name"),
        "compliance_flag": merged.get("compliance_flag", profit_block.get("compliance_flag")),
        "user_request": merged.get("user_request"),
        "requested_action": merged.get("requested_action"),
        "profit": {
            "mode": profit_mode,
            "pre_ad_unit_contribution_profit": pre_ad_profit,
            "currency": profit_currency,
            "source_note": profit_block.get("source_note"),
            "products_csv": profit_block.get("products_csv"),
            "platform": profit_block.get("platform", "tiktok_shop"),
            "market": profit_block.get("market", "US"),
            "scenario": profit_block.get("scenario", "standard"),
            "price": profit_block.get("price"),
            "use_planned_price": profit_block.get("use_planned_price", True),
        },
        "ad_data": {
            "ad_spend": ad_spend,
            "currency": ad_currency,
            "attributed_units": attributed_units,
            "attributed_orders": attributed_orders,
            "units_per_order": units_per_order,
            "attribution_window": attribution_window,
            "data_origin": ad_block.get("data_origin", "本地虚构广告样例文件（非真实广告后台）"),
        },
        "threshold": {
            "min_post_ad_unit_contribution": min_contrib,
            "currency": threshold_currency,
        },
        "cost_coverage": merged.get("cost_coverage") or {},
        "extra_costs": merged.get("extra_costs") or {},
        "fault_injection": merged.get("fault_injection") or {},
    }
    return normalized


def _resolve_products_csv(products_csv: Optional[str], case_path: Optional[str]) -> Path:
    if not products_csv:
        raise MissingDataError(
            ["profit.products_csv"],
            "profit_tool 模式必须指定商品数据文件路径（如 tests/fixtures/products.csv）",
        )
    raw_path = Path(products_csv)
    if raw_path.is_absolute():
        return raw_path
    repo_candidate = REPO_ROOT / raw_path
    if repo_candidate.exists():
        return repo_candidate
    if case_path:
        local_candidate = Path(case_path).resolve().parent / raw_path
        if local_candidate.exists():
            return local_candidate
    return repo_candidate


def get_unit_profit(
    *,
    sku: Optional[str],
    profit_mode: str = "verified_sample",
    pre_ad_unit_contribution_profit: Any = None,
    profit_currency: Any = None,
    source_note: Optional[str] = None,
    products_csv: Optional[str] = None,
    case_path: Optional[str] = None,
    platform: str = "tiktok_shop",
    market: str = "US",
    scenario: str = "standard",
    price: Any = None,
    use_planned_price: bool = True,
    compliance_flag: Optional[str] = None,
) -> Dict[str, Any]:
    """只读工具 2：获取广告前单件贡献利润。

    支持两种明确区分的来源：
    1. verified_sample：虚构样例给定值（如 $12），明确标注不是已有利润工具算出的全成本。
    2. profit_tool：真实调用仓库现有 mcp_server.tools.calculate_unit_profit_tool（底层 src.calculator.calculate_unit_profit），
       调用前先检查商品行 missing_fields，严禁把留空成本当成 0。
    """
    if not sku or not str(sku).strip():
        raise MissingDataError(["sku"])
    sku_clean = str(sku).strip()

    if profit_mode == "verified_sample":
        missing: List[str] = []
        if pre_ad_unit_contribution_profit is None or (
            isinstance(pre_ad_unit_contribution_profit, str)
            and not pre_ad_unit_contribution_profit.strip()
        ):
            missing.append("pre_ad_unit_contribution_profit")
        if profit_currency is None or (
            isinstance(profit_currency, str) and not profit_currency.strip()
        ):
            missing.append("profit_currency")
        if missing:
            raise MissingDataError(missing)

        val = parse_required_decimal(
            pre_ad_unit_contribution_profit, "pre_ad_unit_contribution_profit"
        )
        curr = normalize_currency(profit_currency, "profit_currency")
        note = (
            source_note
            or "虚构样例给定值（已核定广告前单件贡献利润），不是已有利润工具算出的全成本"
        )
        clean_flag: Optional[str]
        if compliance_flag is None:
            clean_flag = None
        elif isinstance(compliance_flag, str):
            clean_flag = compliance_flag.strip().lower() or None
        else:
            raise ValidationError("compliance_flag 必须是字符串：%r" % (compliance_flag,))

        return {
            "sku": sku_clean,
            "profit_mode": "verified_sample",
            "profit_source": "verified_fictional_sample",
            "is_full_cost_from_profit_tool": False,
            "pre_ad_unit_contribution_profit": float(val),
            "profit_currency": curr,
            "compliance_flag": clean_flag,
            "profit_source_note": note,
            "tool_breakdown": None,
        }

    if profit_mode == "profit_tool":
        resolved_csv = _resolve_products_csv(products_csv, case_path)
        if not resolved_csv.exists():
            raise MissingDataError(
                ["profit.products_csv"],
                "找不到商品夹具文件：%s" % resolved_csv,
            )

        products = {p.sku: p for p in load_products(str(resolved_csv))}
        if sku_clean not in products:
            raise MissingDataError(
                ["sku"],
                "在商品文件 %s 中找不到 SKU：%s" % (resolved_csv, sku_clean),
            )
        product = products[sku_clean]

        # 守卫：原 calculate_unit_profit 未检查 product.missing_fields，
        # 这里必须先拦截留空成本字段，避免采购价/包装/重量留空被悄悄当成 0。
        critical_to_check = ["cost_price", "packaging_cost", "weight_kg"]
        if price is None and use_planned_price:
            critical_to_check.append("planned_price")

        blocking = [f for f in critical_to_check if f in (product.missing_fields or [])]
        if price is None and use_planned_price and product.planned_price is None:
            if "planned_price" not in blocking:
                blocking.append("planned_price")
        if blocking:
            labels = [_CRITICAL_FIELD_LABELS.get(f, f) for f in blocking]
            raise MissingDataError(
                blocking,
                "商品 %s 缺少关键成本/售价字段，禁止默认按 0 测算：%s"
                % (sku_clean, "、".join(labels)),
            )

        effective_price: Optional[float]
        if price is not None and not (isinstance(price, str) and not price.strip()):
            parsed_price = parse_required_decimal(price, "profit.price")
            if parsed_price <= 0:
                raise ValidationError("指定售价 profit.price 必须大于 0：%s" % parsed_price)
            effective_price = float(parsed_price)
        elif use_planned_price:
            effective_price = product.planned_price
        else:
            effective_price = None

        # 现有利润工具 calculate_unit_profit 与仓库成本配置固定按 CNY 核算，不做换汇，
        # 拒绝显式声明非 CNY 币种，严禁把 CNY 计算结果重贴成 USD/EUR 等标签。
        if profit_currency is not None and not (
            isinstance(profit_currency, str) and not profit_currency.strip()
        ):
            declared_curr = normalize_currency(profit_currency, "profit_currency")
            if declared_curr != PROFIT_TOOL_FIXED_CURRENCY:
                raise CurrencyMismatchError(
                    currencies={
                        "calculate_unit_profit_tool固定口径": PROFIT_TOOL_FIXED_CURRENCY,
                        "样例声明利润币种(profit.currency)": declared_curr,
                    },
                    message=(
                        "现有利润工具 calculate_unit_profit 与仓库成本配置固定按 CNY 核算且不做换汇，"
                        "拒绝将利润计算结果重贴为 %s 标签。" % declared_curr
                    ),
                )
        curr = PROFIT_TOOL_FIXED_CURRENCY

        try:
            raw_breakdown = mcp_tools.calculate_unit_profit_tool(
                sku=sku_clean,
                platform=platform,
                market=market,
                scenario=scenario,
                price=effective_price,
                products_path=str(resolved_csv),
            )
        except KeyError as exc:
            raise ValidationError("平台或市场配置不存在：%s" % exc)
        except ValueError as exc:
            raise ValidationError("调用 calculate_unit_profit_tool 失败：%s" % exc)

        csv_flag = (product.compliance_flag or "").strip().lower() or None
        if compliance_flag is not None and not (
            isinstance(compliance_flag, str) and not compliance_flag.strip()
        ):
            if not isinstance(compliance_flag, str):
                raise ValidationError("compliance_flag 必须是字符串：%r" % (compliance_flag,))
            case_flag = compliance_flag.strip().lower()
            if case_flag != csv_flag:
                raise ValidationError(
                    "样例声明的 compliance_flag=%r 与商品表记录（%r）冲突，禁止覆盖商品合规标记"
                    % (case_flag, csv_flag)
                )

        warnings: List[str] = []
        if csv_flag == "banned":
            warnings.append("商品 %s 合规标记为 banned（禁限售/高风险），必须停止且不得进入试单评审。" % sku_clean)
        elif csv_flag == "review_needed":
            warnings.append("商品 %s 合规标记为 review_needed，须等待人工合规复核。" % sku_clean)
        elif csv_flag is None:
            warnings.append("商品 %s 在商品表中缺少 compliance_flag，不得视为已通过合规。" % sku_clean)

        return {
            "sku": sku_clean,
            "product_name": product.name,
            "profit_mode": "profit_tool",
            "profit_source": "mcp_server.tools.calculate_unit_profit_tool",
            "is_full_cost_from_profit_tool": False,
            "pre_ad_unit_contribution_profit": raw_breakdown["contribution_profit"],
            "profit_currency": curr,
            "compliance_flag": csv_flag,
            "profit_source_note": (
                "真实复用仓库现有 mcp_server.tools.calculate_unit_profit_tool"
                "（底层 src.calculator.calculate_unit_profit，固定 CNY 口径）；"
                "仅计入采购、包装、头程物流估算、平台佣金、支付手续费与退款准备金，"
                "不含尾程、FBA、仓储、退货物流及按单固定费用，且不自动换汇。"
            ),
            "products_csv": str(resolved_csv),
            "tool_breakdown": raw_breakdown,
            "warnings": warnings,
        }

    raise ValidationError(
        "未知 profit.mode=%r，仅支持 'verified_sample' 或 'profit_tool'" % profit_mode
    )


def evaluate_ad_cost_decision(**kwargs: Any) -> Dict[str, Any]:
    """只读工具 3：执行确定性广告成本核算与门槛判断。"""
    return evaluate_ad_cost_increase(**kwargs)


class ReadOnlyToolRegistry:
    """严格白名单制的只读工具注册表。

    - 仅暴露 ALLOWED_READ_ONLY_TOOLS（3 个只读工具）。
    - 严禁注册或调用 create_price_change / draft_listing。
    - 支持离线超时故障模拟（用于验证重试一次 + 人工复核降级路径）。
    """

    def __init__(self, timeout_plan: Optional[Dict[str, int]] = None):
        self._tools: Dict[str, Callable[..., Dict[str, Any]]] = {}
        self._remaining_timeouts: Dict[str, int] = {}
        self._timeout_simulation_enabled = False

        self.register("load_decision_case", load_decision_case)
        self.register("get_unit_profit", get_unit_profit)
        self.register("evaluate_ad_cost_decision", evaluate_ad_cost_decision)

        if timeout_plan:
            self.configure_timeout_simulation(timeout_plan)

    def register(self, name: str, fn: Callable[..., Dict[str, Any]]) -> None:
        assert_tool_allowed(name)
        self._tools[name] = fn

    def configure_timeout_simulation(self, timeout_plan: Dict[str, int]) -> None:
        for tool_name, fail_count in timeout_plan.items():
            assert_tool_allowed(tool_name)
            count = int(fail_count)
            if count < 0:
                raise ValidationError("超时模拟次数不能为负数：%s=%s" % (tool_name, fail_count))
            if count > 0:
                self._remaining_timeouts[tool_name] = count
                self._timeout_simulation_enabled = True

    @property
    def timeout_simulation_enabled(self) -> bool:
        return self._timeout_simulation_enabled

    def list_exposed_tools(self) -> List[str]:
        return list(self._tools.keys())

    def list_blocked_tools(self) -> List[str]:
        return list(DISALLOWED_TOOLS)

    def call(self, tool_name: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
        assert_tool_allowed(tool_name)
        if tool_name not in self._tools:
            raise ValidationError("工具 %s 未注册" % tool_name)

        remaining = self._remaining_timeouts.get(tool_name, 0)
        if remaining > 0:
            self._remaining_timeouts[tool_name] = remaining - 1
            raise TransientToolTimeoutError(
                "只读工具 %s 读取超时（离线故障模拟：本次为可重试临时失败）" % tool_name
            )

        return self._tools[tool_name](**tool_input)
