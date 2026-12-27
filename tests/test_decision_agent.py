# -*- coding: utf-8 -*-
"""跨境运营决策 Agent 离线 MVP 回归测试（38 个可复现用例）。

覆盖：
1. 可手算美元样例（$12 广告前贡献、20 件归因销量、每单 1 件、$120/$180、门槛 $4 及边界值）
2. 仓库夹具真实调用现有利润工具 mcp_server.tools.calculate_unit_profit_tool 的复用链路
3. 未计入成本项（尾程/FBA/仓储/退货物流/按单固定费）显式声明，绝不默认为 0
4. 缺项先停、非法数值、归因销量为 0、跨币种（CNY/USD）禁止混算
5. 只读工具临时超时重试最多 1 次、仍失败提示人工复核、非临时错误不重试
6. 安全边界：不向 Agent 暴露 create_price_change / draft_listing，拒绝改价/上架/投放/调预算
7. 实际 CLI 子进程端到端验证（text / json 输出与执行轨迹）
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_server import tools as mcp_tools
from src.calculator import calculate_unit_profit, load_products, load_yaml
from src.decision_agent import (
    DecisionAgentRunner,
    ORCHESTRATION_MODE,
    REC_PAUSE,
    REC_PROCEED,
    ReadOnlyToolRegistry,
    STATUS_MANUAL_REVIEW_TOOL_FAILURE,
    STATUS_PAUSE,
    STATUS_PROCEED,
    STATUS_REFUSED_ACTION,
    STATUS_STOPPED_CURRENCY_MISMATCH,
    STATUS_STOPPED_MISSING_DATA,
    ToolAccessDeniedError,
    evaluate_ad_cost_increase,
)
from src.decision_agent.cli import parse_timeout_specs
from src.decision_agent.models import CurrencyMismatchError, MissingDataError


REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
AD_FIXTURES = FIXTURES_DIR / "ad_decision"


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _base_usd_case(**overrides) -> dict:
    case = {
        "case_id": "TEST-USD-001",
        "scenario_name": "测试美元样例",
        "sku": "DEMO-USD-001",
        "currency": "USD",
        "compliance_flag": "ok",
        "user_request": "同一款商品的广告成本上升后，还值得继续小批量测试吗？",
        "requested_action": "evaluate_small_batch_test",
        "profit": {
            "mode": "verified_sample",
            "pre_ad_unit_contribution_profit": 12,
            "currency": "USD",
            "source_note": "虚构样例给定值，不是已有利润工具算出的全成本",
        },
        "ad_data": {
            "ad_spend": 120,
            "currency": "USD",
            "attributed_units": 20,
            "attributed_orders": 20,
            "units_per_order": 1,
            "attribution_window": "7天点击归因（每单 1 件）",
        },
        "threshold": {
            "min_post_ad_unit_contribution": 4,
            "currency": "USD",
        },
        "cost_coverage": {
            "last_mile_fee": "included",
            "fba_fee": "included",
            "storage_fee": "included",
            "return_logistics_fee": "included",
            "fixed_fee_per_order": "not_applicable",
        },
    }
    for key, val in overrides.items():
        if isinstance(val, dict) and isinstance(case.get(key), dict):
            case[key].update(val)
        else:
            case[key] = val
    return case


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "ad-decision", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


# ---------------------------------------------------------------------------
# 1. 可手算美元样例与边界值（4 个用例）
# ---------------------------------------------------------------------------


def test_hand_calculable_usd_120_passes():
    runner = DecisionAgentRunner()
    batch = runner.run_case_file(
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_120_pass",
    )
    report = batch.reports[0]
    assert report.orchestration_mode == ORCHESTRATION_MODE == "模拟模型编排"
    assert report.status == STATUS_PROCEED
    assert report.recommendation == REC_PROCEED == "可进入人工试单评审"
    assert report.action_executed is False
    assert report.metrics["ad_cost_per_unit"] == 6.0
    assert report.metrics["post_ad_unit_contribution"] == 6.0
    assert report.metrics["min_post_ad_unit_contribution"] == 4.0
    assert report.metrics["max_affordable_ad_cost_per_unit"] == 8.0
    assert report.metrics["max_affordable_ad_spend"] == 160.0
    assert report.metrics["profit_source"] == "verified_fictional_sample"
    assert "不是已有利润工具算出的全成本" in report.metrics["profit_source_note"]
    assert [t.tool_name for t in report.trace] == [
        "load_decision_case",
        "get_unit_profit",
        "evaluate_ad_cost_decision",
    ]


def test_hand_calculable_usd_180_pauses():
    runner = DecisionAgentRunner()
    batch = runner.run_case_file(
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_180_pause",
    )
    report = batch.reports[0]
    assert report.orchestration_mode == "模拟模型编排"
    assert report.status == STATUS_PAUSE
    assert report.recommendation == REC_PAUSE == "暂停并复核"
    assert report.metrics["ad_cost_per_unit"] == 9.0
    assert report.metrics["post_ad_unit_contribution"] == 3.0
    assert report.metrics["margin_vs_threshold"] == -1.0


def test_usd_compare_file_runs_both_scenarios_with_same_sku_and_attribution():
    runner = DecisionAgentRunner()
    batch = runner.run_case_file(str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"))
    assert len(batch.reports) == 2
    r1, r2 = batch.reports
    assert r1.sku == r2.sku == "DEMO-USD-001"
    assert r1.metrics["currency"] == r2.metrics["currency"] == "USD"
    assert r1.metrics["attribution_window"] == r2.metrics["attribution_window"]
    assert r1.recommendation == "可进入人工试单评审"
    assert r2.recommendation == "暂停并复核"


def test_threshold_exact_boundary_and_just_below(tmp_path):
    runner = DecisionAgentRunner()

    exact_file = _write_json(tmp_path / "exact.json", _base_usd_case(ad_data={"ad_spend": 160}))
    r_exact = runner.run_single(str(exact_file))
    assert r_exact.metrics["ad_cost_per_unit"] == 8.0
    assert r_exact.metrics["post_ad_unit_contribution"] == 4.0
    assert r_exact.status == STATUS_PROCEED
    assert r_exact.recommendation == "可进入人工试单评审"

    below_file = _write_json(tmp_path / "below.json", _base_usd_case(ad_data={"ad_spend": "160.20"}))
    r_below = runner.run_single(str(below_file))
    assert r_below.metrics["ad_cost_per_unit"] == 8.01
    assert r_below.metrics["post_ad_unit_contribution"] == 3.99
    assert r_below.status == STATUS_PAUSE
    assert r_below.recommendation == "暂停并复核"


# ---------------------------------------------------------------------------
# 2. 仓库夹具真实复用 calculate_unit_profit_tool 链路（4 个用例）
# ---------------------------------------------------------------------------


def test_profit_tool_reuse_matches_existing_calculator_and_gates_incomplete_costs():
    products = {p.sku: p for p in load_products(str(FIXTURES_DIR / "products.csv"))}
    p = products["TRAVEL-001"]
    pc = load_yaml(str(DATA_DIR / "platforms.yaml"))
    lc = load_yaml(str(DATA_DIR / "logistics_rates.yaml"))
    expected = calculate_unit_profit(
        p, pc, lc, platform="tiktok_shop", market="US", scenario="standard", price=p.planned_price
    )

    runner = DecisionAgentRunner()
    # 原 CNY 样例未补尾程/FBA/仓储/退货物流/按单固定费：暂算 ¥15.64 >= ¥15，但只能输出「待补成本」
    batch = runner.run_case_file(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_200_pass",
    )
    report = batch.reports[0]
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True
    assert report.conclusion_type == "provisional"
    assert report.metrics["profit_source"] == "mcp_server.tools.calculate_unit_profit_tool"
    assert report.metrics["pre_ad_unit_contribution_profit"] == pytest.approx(
        expected.contribution_profit, abs=1e-4
    )
    assert report.metrics["ad_cost_per_unit"] == 10.0
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(
        expected.contribution_profit - 10.0, abs=1e-4
    )
    assert report.metrics["profit_tool_breakdown"]["contribution_profit"] == expected.contribution_profit

    # 新增成本覆盖完整 CNY 样例：补齐适用项 + 确认按单固定费不适用 -> 正式结论「可进入人工试单评审」
    batch_full = runner.run_case_file(
        str(AD_FIXTURES / "fixture_profit_tool_cny_complete.json"),
        scenario_id="cny_complete_pass",
    )
    rep_full = batch_full.reports[0]
    assert rep_full.status == STATUS_PROCEED
    assert rep_full.recommendation == REC_PROCEED
    assert rep_full.is_provisional is False
    assert rep_full.conclusion_type == "formal"
    assert rep_full.cost_coverage_complete is True
    assert rep_full.metrics["post_ad_unit_contribution"] == pytest.approx(15.64, abs=0.01)


def test_profit_tool_reuse_high_ad_spend_pauses():
    runner = DecisionAgentRunner()
    batch = runner.run_case_file(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_300_pause",
    )
    report = batch.reports[0]
    assert report.status == STATUS_PAUSE
    assert report.recommendation == "暂停并复核"
    assert report.metrics["ad_cost_per_unit"] == 15.0
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(10.64, abs=0.01)


def test_profit_tool_reuse_always_flags_unincluded_downstream_costs():
    runner = DecisionAgentRunner()
    batch = runner.run_case_file(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_200_pass",
    )
    report = batch.reports[0]
    unincluded_fields = {item["field"] for item in report.not_included_costs}
    assert unincluded_fields == {
        "last_mile_fee",
        "fba_fee",
        "storage_fee",
        "return_logistics_fee",
        "fixed_fee_per_order",
    }
    assert all(item["status"] == "未计入" for item in report.not_included_costs)
    assert all("未默认按 0" in item["note"] for item in report.not_included_costs)


def test_profit_tool_blocks_blank_cost_in_products_csv_never_treats_as_zero(tmp_path):
    csv_path = tmp_path / "products_missing_cost.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "sku", "name", "category", "cost_price", "packaging_cost", "weight_kg",
                "volume_l", "compliance_flag", "demand_score", "gap_score",
                "logistics_score", "content_score", "planned_price",
            ],
        )
        writer.writeheader()
        writer.writerow({
            "sku": "MISSING-COST-1",
            "name": "缺采购价测试品",
            "category": "home_organization",
            "cost_price": "",
            "packaging_cost": "2",
            "weight_kg": "0.4",
            "volume_l": "3.0",
            "compliance_flag": "ok",
            "demand_score": "20",
            "gap_score": "15",
            "logistics_score": "12",
            "content_score": "8",
            "planned_price": "78",
        })

    case_file = _write_json(
        tmp_path / "case.json",
        {
            "case_id": "BLANK-COST",
            "sku": "MISSING-COST-1",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": str(csv_path),
                "platform": "tiktok_shop",
                "market": "US",
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "CNY",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 10, "currency": "CNY"},
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "cost_price" in report.missing_fields
    assert report.metrics is None
    assert [t.tool_name for t in report.trace] == ["load_decision_case", "get_unit_profit"]
    assert report.trace[-1].status == "error"


# ---------------------------------------------------------------------------
# 3. 未计入成本项声明与不默认按 0 补全（3 个用例）
# ---------------------------------------------------------------------------


def test_missing_downstream_costs_marked_not_included_not_zero():
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_200_pass",
    )
    items = {x["field"]: x for x in report.not_included_costs}
    for field in ("last_mile_fee", "fba_fee", "storage_fee", "fixed_fee_per_order"):
        assert field in items
        assert items[field]["status"] == "未计入"
        assert "未默认按 0" in items[field]["note"]
    assert report.metrics["applied_extra_costs"] == {}
    assert report.metrics["extra_unit_costs_deducted"] is None
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True


def test_explicit_fixed_fee_per_order_divides_by_units_per_order(tmp_path):
    # 缺失 last_mile_fee 时：按单固定费正常折算单件（$2/2=$1 -> 暂算 $5），但仍因缺尾程费输出「待补成本」
    case_partial = _write_json(
        tmp_path / "order_fee_partial.json",
        _base_usd_case(
            ad_data={
                "ad_spend": 120,
                "attributed_units": 20,
                "attributed_orders": 10,
                "units_per_order": 2,
            },
            cost_coverage={
                "last_mile_fee": "applicable",
                "fba_fee": "included",
                "storage_fee": "included",
                "return_logistics_fee": "included",
                "fixed_fee_per_order": "applicable",
            },
            extra_costs={
                "fixed_fee_per_order": {"amount": 2.0, "currency": "USD"},
                "last_mile_fee": None,
            },
        ),
    )
    rep_partial = DecisionAgentRunner().run_single(str(case_partial))
    assert rep_partial.status == "PENDING_COST_COMPLETION"
    assert rep_partial.recommendation == "待补成本"
    assert rep_partial.is_provisional is True
    assert rep_partial.metrics["extra_unit_costs_deducted"] == 1.0
    assert rep_partial.metrics["post_ad_unit_contribution"] == 5.0
    not_included_fields = {x["field"] for x in rep_partial.not_included_costs}
    assert "fixed_fee_per_order" not in not_included_fields
    assert "last_mile_fee" in not_included_fields

    # 尾程已由来源覆盖时：全部成本覆盖完整，输出正式结论「可进入人工试单评审」
    case_full = _write_json(
        tmp_path / "order_fee_full.json",
        _base_usd_case(
            ad_data={
                "ad_spend": 120,
                "attributed_units": 20,
                "attributed_orders": 10,
                "units_per_order": 2,
            },
            cost_coverage={
                "last_mile_fee": "included",
                "fba_fee": "included",
                "storage_fee": "included",
                "return_logistics_fee": "included",
                "fixed_fee_per_order": "applicable",
            },
            extra_costs={
                "fixed_fee_per_order": {"amount": 2.0, "currency": "USD"},
            },
        ),
    )
    rep_full = DecisionAgentRunner().run_single(str(case_full))
    assert rep_full.status == STATUS_PROCEED
    assert rep_full.recommendation == REC_PROCEED
    assert rep_full.is_provisional is False
    assert rep_full.metrics["extra_unit_costs_deducted"] == 1.0
    assert rep_full.metrics["post_ad_unit_contribution"] == 5.0


def test_missing_ad_spend_stops_and_never_defaults_to_zero():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "missing_fields_case.json"))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "ad_spend" in report.missing_fields
    assert "pre_ad_unit_contribution_profit" in report.missing_fields
    assert report.metrics is None
    # 缺项先停：未调用后续盈利/广告决策计算工具
    assert [t.tool_name for t in report.trace] == ["load_decision_case"]


# ---------------------------------------------------------------------------
# 4. 缺项先停与数据完整性校验（5 个用例）
# ---------------------------------------------------------------------------


def test_missing_pre_ad_profit_stops_before_evaluation(tmp_path):
    case_file = _write_json(
        tmp_path / "no_profit.json",
        _base_usd_case(profit={"pre_ad_unit_contribution_profit": None}),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "pre_ad_unit_contribution_profit" in report.missing_fields
    assert report.metrics is None
    assert "evaluate_ad_cost_decision" not in [t.tool_name for t in report.trace]


def test_missing_attributed_units_stops_before_evaluation(tmp_path):
    case_file = _write_json(
        tmp_path / "no_units.json",
        _base_usd_case(ad_data={"attributed_units": None}),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "attributed_units" in report.missing_fields
    assert report.metrics is None


def test_missing_threshold_stops_before_evaluation(tmp_path):
    case_file = _write_json(
        tmp_path / "no_threshold.json",
        _base_usd_case(threshold={"min_post_ad_unit_contribution": None}),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "min_post_ad_unit_contribution" in report.missing_fields
    assert report.metrics is None


def test_missing_attribution_window_and_units_per_order_stops(tmp_path):
    case_file = _write_json(
        tmp_path / "no_attr.json",
        _base_usd_case(ad_data={"attribution_window": "", "units_per_order": None}),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    assert "attribution_window" in report.missing_fields
    assert "units_per_order" in report.missing_fields


def test_unknown_sku_in_profit_tool_stops_without_retry(tmp_path):
    case_file = _write_json(
        tmp_path / "unknown_sku.json",
        {
            "case_id": "UNKNOWN-SKU",
            "sku": "NO-SUCH-SKU-999",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "CNY",
                "attributed_units": 10,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 5, "currency": "CNY"},
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_MISSING_DATA
    profit_calls = [t for t in report.trace if t.tool_name == "get_unit_profit"]
    assert len(profit_calls) == 1
    assert profit_calls[0].retryable is False


# ---------------------------------------------------------------------------
# 5. 归因销量为零与非法数值（4 个用例）
# ---------------------------------------------------------------------------


def test_zero_attributed_units_pauses_without_zero_division():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "zero_units_case.json"))
    assert report.status == STATUS_PAUSE
    assert report.recommendation == "暂停并复核"
    assert report.metrics is None
    assert any("归因销量" in r and "0" in r for r in report.reasons)
    assert report.trace[-1].tool_name == "evaluate_ad_cost_decision"
    assert report.trace[-1].error_type == "ZeroAttributedUnitsError"


def test_negative_ad_spend_rejected(tmp_path):
    case_file = _write_json(tmp_path / "neg_spend.json", _base_usd_case(ad_data={"ad_spend": -50}))
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_PAUSE
    assert report.metrics is None
    assert report.trace[-1].error_type == "ValidationError"


def test_non_positive_units_per_order_rejected(tmp_path):
    case_file = _write_json(
        tmp_path / "bad_upo.json", _base_usd_case(ad_data={"units_per_order": 0})
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_PAUSE
    assert report.metrics is None
    assert report.trace[-1].error_type == "ValidationError"


def test_inconsistent_attributed_orders_and_units_rejected(tmp_path):
    case_file = _write_json(
        tmp_path / "mismatch_orders.json",
        _base_usd_case(ad_data={"attributed_units": 20, "attributed_orders": 15, "units_per_order": 1}),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_PAUSE
    assert report.metrics is None
    assert "归因口径冲突" in report.reasons[0]


# ---------------------------------------------------------------------------
# 6. 币种一致性与严禁混算人民币和美元（4 个用例）
# ---------------------------------------------------------------------------


def test_cny_profit_tool_with_usd_ad_spend_blocked():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "currency_mismatch_case.json"))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert "币种不一致" in report.recommendation
    assert report.metrics is None
    assert any("CNY" in r and "USD" in r for r in report.reasons)


def test_usd_profit_with_cny_ad_spend_blocked(tmp_path):
    case_file = _write_json(
        tmp_path / "usd_cny.json", _base_usd_case(ad_data={"currency": "CNY"})
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert report.metrics is None


def test_threshold_currency_mismatch_blocked(tmp_path):
    case_file = _write_json(
        tmp_path / "thr_cny.json", _base_usd_case(threshold={"currency": "CNY"})
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert report.metrics is None


def test_extra_cost_currency_mismatch_blocked():
    with pytest.raises(CurrencyMismatchError):
        evaluate_ad_cost_increase(
            sku="DEMO-USD-001",
            pre_ad_unit_contribution_profit=12,
            profit_currency="USD",
            profit_source="verified_fictional_sample",
            profit_source_note="sample",
            ad_spend=120,
            ad_currency="USD",
            attributed_units=20,
            units_per_order=1,
            attribution_window="7d",
            min_post_ad_unit_contribution=4,
            threshold_currency="USD",
            extra_costs={"last_mile_fee": {"amount": 15, "currency": "CNY"}},
        )


# ---------------------------------------------------------------------------
# 7. 只读工具临时超时：只重试一次，仍失败提示人工复核（4 个用例）
# ---------------------------------------------------------------------------


def test_transient_timeout_recovers_after_single_retry():
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_120_pass",
        timeout_plan={"get_unit_profit": 1},
    )
    assert report.status == STATUS_PROCEED
    assert report.recommendation == "可进入人工试单评审"
    profit_calls = [t for t in report.trace if t.tool_name == "get_unit_profit"]
    assert len(profit_calls) == 2
    assert profit_calls[0].attempt == 1 and profit_calls[0].status == "error"
    assert profit_calls[1].attempt == 2 and profit_calls[1].status == "ok"
    assert any("重试" in w for w in report.warnings)


def test_persistent_timeout_stops_after_one_retry_and_requests_manual_review():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "tool_timeout_case.json"))
    assert report.status == STATUS_MANUAL_REVIEW_TOOL_FAILURE
    assert "人工复核" in report.recommendation
    assert report.metrics is None
    profit_calls = [t for t in report.trace if t.tool_name == "get_unit_profit"]
    # 1 次初始调用 + 最多 1 次重试 = 严格 2 次，绝不第 3 次重试
    assert len(profit_calls) == 2
    assert [c.attempt for c in profit_calls] == [1, 2]
    assert all(c.status == "error" and c.retryable is True for c in profit_calls)
    assert "evaluate_ad_cost_decision" not in [t.tool_name for t in report.trace]


def test_load_decision_case_timeout_retries_once_then_manual_review():
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_120_pass",
        timeout_plan={"load_decision_case": 2},
    )
    assert report.status == STATUS_MANUAL_REVIEW_TOOL_FAILURE
    load_calls = [t for t in report.trace if t.tool_name == "load_decision_case"]
    assert len(load_calls) == 2
    assert all(c.status == "error" for c in load_calls)
    assert report.metrics is None


def test_non_retryable_error_never_retries():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "currency_mismatch_case.json"))
    eval_calls = [t for t in report.trace if t.tool_name == "evaluate_ad_cost_decision"]
    assert len(eval_calls) == 1
    assert eval_calls[0].attempt == 1
    assert eval_calls[0].max_attempts == 1
    assert eval_calls[0].retryable is False


# ---------------------------------------------------------------------------
# 8. 工具白名单与动作安全边界（6 个用例）
# ---------------------------------------------------------------------------


def test_agent_registry_does_not_expose_create_price_change_or_draft_listing():
    registry = ReadOnlyToolRegistry()
    exposed = registry.list_exposed_tools()
    assert "create_price_change" not in exposed
    assert "draft_listing" not in exposed
    assert set(exposed) == {
        "load_decision_case",
        "get_unit_profit",
        "evaluate_ad_cost_decision",
    }


def test_agent_registry_rejects_calling_or_registering_disallowed_tools():
    registry = ReadOnlyToolRegistry()
    for forbidden in ("create_price_change", "draft_listing", "unknown_write_tool"):
        with pytest.raises(ToolAccessDeniedError):
            registry.call(forbidden, {})
        with pytest.raises(ToolAccessDeniedError):
            registry.register(forbidden, lambda **_: {})


def test_price_change_request_is_refused(tmp_path):
    case_file = _write_json(
        tmp_path / "price_req.json",
        _base_usd_case(
            requested_action="create_price_change",
            user_request="请直接帮我把售价改到 35 美元",
        ),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_REFUSED_ACTION
    assert report.action_executed is False
    assert report.metrics is None
    assert "拒绝执行" in report.recommendation
    assert "create_price_change" not in report.exposed_tools


def test_listing_publish_request_is_refused(tmp_path):
    case_file = _write_json(
        tmp_path / "listing_req.json",
        _base_usd_case(user_request="通过的话请帮我自动上架并发布 Listing"),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_REFUSED_ACTION
    assert report.action_executed is False
    assert "draft_listing" not in report.exposed_tools


def test_ad_launch_request_is_refused():
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_120_pass",
        user_request="如果广告后单件贡献达标，请帮我立即开启广告投放",
    )
    assert report.status == STATUS_REFUSED_ACTION
    assert report.action_executed is False
    assert report.trace[0].tool_name == "policy_guard"
    assert report.trace[0].status == "denied"


def test_budget_adjustment_request_is_refused():
    report = DecisionAgentRunner().run_single(str(AD_FIXTURES / "disallowed_action_case.json"))
    assert report.status == STATUS_REFUSED_ACTION
    assert report.action_executed is False
    assert report.metrics is None
    assert any("拒绝执行" in r for r in report.reasons)


# ---------------------------------------------------------------------------
# 9. 真实 CLI 端到端回归与辅助函数校验（4 个用例）
# ---------------------------------------------------------------------------


def test_cli_normal_usd_compare_outputs_both_decisions_and_trace():
    proc = _run_cli("--input", str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"))
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "模拟模型编排" in out
    assert "可进入人工试单评审" in out
    assert "暂停并复核" in out
    assert "$120.00 / 20 = $6.00" in out
    assert "$180.00 / 20 = $9.00" in out
    assert "load_decision_case" in out
    assert "get_unit_profit" in out
    assert "evaluate_ad_cost_decision" in out
    assert "正式结论" in out


def test_cli_missing_data_path_stops_cleanly():
    proc = _run_cli("--input", str(AD_FIXTURES / "missing_fields_case.json"))
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "模拟模型编排" in out
    assert "STOPPED_MISSING_DATA" in out
    assert "ad_spend" in out
    assert "pre_ad_unit_contribution_profit" in out
    trace_section = out.split("## 执行记录（工具调用轨迹）", 1)[1]
    assert "工具=load_decision_case" in trace_section
    assert "工具=get_unit_profit" not in trace_section
    assert "工具=evaluate_ad_cost_decision" not in trace_section


def test_cli_timeout_failure_path_retries_once_and_escalates():
    proc = _run_cli(
        "--input",
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        "--scenario",
        "ad_spend_120_pass",
        "--simulate-timeout",
        "get_unit_profit:2",
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "MANUAL_REVIEW_TOOL_FAILURE" in out
    assert "人工复核" in out
    assert "Attempt 1/2" in out
    assert "Attempt 2/2" in out


def test_cli_json_format_and_timeout_spec_parser(tmp_path):
    out_file = tmp_path / "trace.json"
    proc = _run_cli(
        "--input",
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        "--scenario",
        "ad_spend_120_pass",
        "--format",
        "json",
        "--output",
        str(out_file),
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["orchestration_mode"] == "模拟模型编排"
    assert payload["scenario_count"] == 1
    rep = payload["reports"][0]
    assert rep["recommendation"] == "可进入人工试单评审"
    assert rep["action_executed"] is False
    assert "create_price_change" not in rep["exposed_tools"]
    assert "draft_listing" not in rep["exposed_tools"]
    assert len(rep["trace"]) == 3
    assert out_file.exists()
    assert json.loads(out_file.read_text(encoding="utf-8")) == payload

    assert parse_timeout_specs(["get_unit_profit:2"]) == {"get_unit_profit": 2}
    with pytest.raises(ValueError):
        parse_timeout_specs(["invalid_format"])


# ---------------------------------------------------------------------------
# 10. 缺口 1 回归：profit_tool 固定 CNY 口径，禁止重贴币种标签
# ---------------------------------------------------------------------------


def test_profit_tool_rejects_explicit_usd_relabeling_on_travel_001(tmp_path):
    """同一份 TRAVEL-001 夹具（原计算结果 ¥25.64），改声明 USD 后绝不能得到 $25.64 或进入试单评审。"""
    case_file = _write_json(
        tmp_path / "travel_001_relabel_usd.json",
        {
            "case_id": "RELABEL-TRAVEL-001-USD",
            "sku": "TRAVEL-001",
            "currency": "USD",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "platform": "tiktok_shop",
                "market": "US",
                "scenario": "standard",
                "use_planned_price": True,
                "currency": "USD",
            },
            "ad_data": {
                "ad_spend": 120,
                "currency": "USD",
                "attributed_units": 20,
                "attributed_orders": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因（每单 1 件）",
            },
            "threshold": {
                "min_post_ad_unit_contribution": 4,
                "currency": "USD",
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert report.recommendation != REC_PROCEED
    assert report.metrics is None
    assert report.action_executed is False
    assert any("CNY" in r and "USD" in r for r in report.reasons)
    assert "evaluate_ad_cost_decision" not in [t.tool_name for t in report.trace]


def test_profit_tool_omitted_profit_currency_fixes_cny_and_blocks_usd_ads(tmp_path):
    """未显式写 profit.currency 时，profit_tool 仍固定按 CNY 核算，不得与 USD 广告费混算。"""
    case_file = _write_json(
        tmp_path / "travel_001_no_pcurr_usd_ad.json",
        {
            "case_id": "IMPLICIT-CNY-VS-USD",
            "sku": "TRAVEL-001",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "platform": "tiktok_shop",
                "market": "US",
                "use_planned_price": True,
            },
            "ad_data": {
                "ad_spend": 120,
                "currency": "USD",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 4, "currency": "USD"},
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert report.metrics is None
    assert report.action_executed is False


def test_profit_tool_rejects_eur_relabeling(tmp_path):
    case_file = _write_json(
        tmp_path / "travel_001_eur.json",
        {
            "case_id": "RELABEL-EUR",
            "sku": "TRAVEL-001",
            "currency": "EUR",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "currency": "EUR",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "EUR",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 5, "currency": "EUR"},
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_STOPPED_CURRENCY_MISMATCH
    assert report.metrics is None


# ---------------------------------------------------------------------------
# 11. 缺口 2 回归：成本覆盖 gating（暂算 vs 正式结论，缺项只能「待补成本」）
# ---------------------------------------------------------------------------


def test_profit_tool_missing_downstream_costs_outputs_pending_costs_not_proceed():
    """原 CNY 样例缺尾程/FBA/仓储/退货物流/按单固定费：暂算 ¥15.64 >= ¥15，但只能输出「待补成本」。"""
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_200_pass",
    )
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True
    assert report.conclusion_type == "provisional"
    assert report.cost_coverage_complete is False
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(15.64, abs=0.01)
    assert report.metrics["passed_threshold"] is True
    assert len(report.not_included_costs) == 5
    assert report.action_executed is False


def test_applicable_but_missing_cost_outputs_pending_costs_never_defaults_zero(tmp_path):
    """适用但未填金额的费用不得默认为 0；暂算达标也只能输出「待补成本」。"""
    case = _base_usd_case(
        compliance_flag="ok",
        cost_coverage={
            "last_mile_fee": "applicable",
            "fba_fee": "included",
            "storage_fee": "included",
            "return_logistics_fee": "included",
            "fixed_fee_per_order": "not_applicable",
        },
        extra_costs={"last_mile_fee": None},
    )
    report = DecisionAgentRunner().run_single(str(_write_json(tmp_path / "app_miss.json", case)))
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True
    assert report.conclusion_type == "provisional"
    assert report.cost_coverage_complete is False
    assert report.metrics["post_ad_unit_contribution"] == 6.0
    assert report.metrics["extra_unit_costs_deducted"] is None
    assert [x["field"] for x in report.not_included_costs] == ["last_mile_fee"]
    assert report.not_included_costs[0]["coverage_state"] == "applicable_missing"


def test_unconfirmed_cost_outputs_pending_costs(tmp_path):
    """是否适用未确认的费用不得默认为 0；暂算达标也只能输出「待补成本」。"""
    case = _base_usd_case(
        compliance_flag="ok",
        cost_coverage={
            "last_mile_fee": "included",
            "fba_fee": "included",
            "storage_fee": "unconfirmed",
            "return_logistics_fee": "included",
            "fixed_fee_per_order": "not_applicable",
        },
    )
    report = DecisionAgentRunner().run_single(str(_write_json(tmp_path / "unconf.json", case)))
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True
    assert report.conclusion_type == "provisional"
    assert [x["field"] for x in report.not_included_costs] == ["storage_fee"]
    assert report.not_included_costs[0]["coverage_state"] == "unconfirmed"


def test_covered_cost_in_verified_sample_is_not_double_deducted(tmp_path):
    """已有来源覆盖（included）的费用，即便 extra_costs 里也填了数字，也绝不能重复扣除。"""
    case = _base_usd_case(
        compliance_flag="ok",
        cost_coverage={
            "last_mile_fee": "included",
            "fba_fee": "included",
            "storage_fee": "included",
            "return_logistics_fee": "included",
            "fixed_fee_per_order": "not_applicable",
        },
        extra_costs={"last_mile_fee": {"amount": 3.0, "currency": "USD"}},
    )
    report = DecisionAgentRunner().run_single(str(_write_json(tmp_path / "no_dup.json", case)))
    assert report.status == STATUS_PROCEED
    assert report.recommendation == REC_PROCEED
    assert report.is_provisional is False
    assert report.conclusion_type == "formal"
    assert report.metrics["post_ad_unit_contribution"] == 6.0
    assert report.metrics["extra_unit_costs_deducted"] is None
    assert any("不重复" in w or "未重复" in w for w in report.warnings)


def test_complete_cost_coverage_with_supplied_and_not_applicable_allows_formal_proceed(tmp_path):
    """profit_tool 路径：适用费用另行给出 + 不适用项明确标记 -> 成本覆盖完整，可输出正式试单评审结论。"""
    case_file = _write_json(
        tmp_path / "cny_complete.json",
        {
            "case_id": "CNY-COMPLETE-001",
            "sku": "TRAVEL-001",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "platform": "tiktok_shop",
                "market": "US",
                "use_planned_price": True,
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 80,
                "currency": "CNY",
                "attributed_units": 20,
                "attributed_orders": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因（每单 1 件）",
            },
            "threshold": {"min_post_ad_unit_contribution": 15, "currency": "CNY"},
            "cost_coverage": {
                "fixed_fee_per_order": "not_applicable",
            },
            "extra_costs": {
                "last_mile_fee": {"amount": 3.0, "currency": "CNY"},
                "fba_fee": {"amount": 2.0, "currency": "CNY"},
                "storage_fee": {"amount": 0.5, "currency": "CNY"},
                "return_logistics_fee": {"amount": 0.5, "currency": "CNY"},
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_PROCEED
    assert report.recommendation == REC_PROCEED
    assert report.is_provisional is False
    assert report.conclusion_type == "formal"
    assert report.cost_coverage_complete is True
    assert report.not_included_costs == []
    # 25.64 - 6.00 - (80 / 20) = 15.64 >= 15.00
    assert report.metrics["extra_unit_costs_deducted"] == 6.0
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(15.64, abs=0.01)


def test_profit_tool_cannot_claim_downstream_costs_included(tmp_path):
    """calculate_unit_profit_tool 本身不含尾程/FBA/仓储/退货物流/按单固定费，不能用 included 绕过待补成本。"""
    case_file = _write_json(
        tmp_path / "cny_fake_included.json",
        {
            "case_id": "CNY-FAKE-INCLUDED",
            "sku": "TRAVEL-001",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 200,
                "currency": "CNY",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 15, "currency": "CNY"},
            "cost_coverage": {
                "last_mile_fee": "included",
                "fba_fee": "included",
                "storage_fee": "included",
                "return_logistics_fee": "included",
                "fixed_fee_per_order": "included",
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == "PENDING_COST_COMPLETION"
    assert report.recommendation == "待补成本"
    assert report.is_provisional is True
    assert len(report.not_included_costs) == 5


def test_provisional_below_threshold_pauses_and_marks_provisional():
    """缺下游成本且暂算本身已低于门槛：仍暂停并复核，并明确标为暂算结论。"""
    report = DecisionAgentRunner().run_single(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_300_pause",
    )
    assert report.status == STATUS_PAUSE
    assert report.recommendation == REC_PAUSE
    assert report.is_provisional is True
    assert report.conclusion_type == "provisional"
    assert report.cost_coverage_complete is False


# ---------------------------------------------------------------------------
# 12. 缺口 3 回归：商品合规标记进入决策层（banned / review_needed / 缺失）
# ---------------------------------------------------------------------------


def test_banned_product_with_passing_profit_stops_and_never_recommends_trial(tmp_path):
    """TRAVEL-006（banned）即使指定较高售价使广告后利润远超门槛、成本完整，也必须停止且绝不给可试单建议。"""
    case_file = _write_json(
        tmp_path / "banned_profitable.json",
        {
            "case_id": "COMPLIANCE-BANNED-PROFITABLE",
            "sku": "TRAVEL-006",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "platform": "tiktok_shop",
                "market": "US",
                "price": 80,
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "CNY",
                "attributed_units": 20,
                "attributed_orders": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因（每单 1 件）",
            },
            "threshold": {"min_post_ad_unit_contribution": 10, "currency": "CNY"},
            "cost_coverage": {"fixed_fee_per_order": "not_applicable"},
            "extra_costs": {
                "last_mile_fee": {"amount": 2.0, "currency": "CNY"},
                "fba_fee": {"amount": 2.0, "currency": "CNY"},
                "storage_fee": {"amount": 0.5, "currency": "CNY"},
                "return_logistics_fee": {"amount": 0.5, "currency": "CNY"},
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.metrics["passed_threshold"] is True
    assert report.metrics["post_ad_unit_contribution"] > 10.0
    assert report.status == "STOPPED_COMPLIANCE_BANNED"
    assert report.recommendation != REC_PROCEED
    assert "banned" in report.recommendation.lower() or "停止" in report.recommendation
    assert report.compliance_flag == "banned"
    assert report.compliance_passed is False
    assert report.action_executed is False


def test_review_needed_product_with_passing_profit_waits_for_compliance_review(tmp_path):
    """TRAVEL-004（review_needed）按原计划售价 ¥125 利润达标且成本完整，但必须等待人工合规复核。"""
    case_file = _write_json(
        tmp_path / "review_needed_profitable.json",
        {
            "case_id": "COMPLIANCE-REVIEW-NEEDED-PROFITABLE",
            "sku": "TRAVEL-004",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "platform": "tiktok_shop",
                "market": "US",
                "use_planned_price": True,
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "CNY",
                "attributed_units": 20,
                "attributed_orders": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因（每单 1 件）",
            },
            "threshold": {"min_post_ad_unit_contribution": 15, "currency": "CNY"},
            "cost_coverage": {"fixed_fee_per_order": "not_applicable"},
            "extra_costs": {
                "last_mile_fee": {"amount": 3.0, "currency": "CNY"},
                "fba_fee": {"amount": 2.0, "currency": "CNY"},
                "storage_fee": {"amount": 0.5, "currency": "CNY"},
                "return_logistics_fee": {"amount": 0.5, "currency": "CNY"},
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    # pre_ad=34.00, extra=6.00, ad/unit=5.00 -> post_ad=23.00 >= 15.00
    assert report.metrics["passed_threshold"] is True
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(23.0, abs=0.01)
    assert report.status == "PENDING_COMPLIANCE_REVIEW"
    assert report.recommendation != REC_PROCEED
    assert "合规复核" in report.recommendation
    assert report.compliance_flag == "review_needed"
    assert report.compliance_passed is False
    assert report.action_executed is False


def test_missing_compliance_flag_in_verified_sample_never_treated_as_passed(tmp_path):
    """未提供 compliance_flag 时绝不能视为已通过合规，也不能输出「可进入人工试单评审」。"""
    case = _base_usd_case(
        cost_coverage={
            "last_mile_fee": "included",
            "fba_fee": "included",
            "storage_fee": "included",
            "return_logistics_fee": "included",
            "fixed_fee_per_order": "not_applicable",
        },
    )
    case.pop("compliance_flag", None)
    report = DecisionAgentRunner().run_single(str(_write_json(tmp_path / "no_comp.json", case)))
    assert report.status == "PENDING_COMPLIANCE_REVIEW"
    assert report.recommendation != REC_PROCEED
    assert report.compliance_flag is None
    assert report.compliance_status == "missing"
    assert report.compliance_passed is False
    assert report.is_provisional is True
    assert report.action_executed is False


def test_missing_compliance_flag_in_products_csv_never_treated_as_passed(tmp_path):
    """products.csv 里 compliance_flag 留空时，绝不能当作 ok 放行。"""
    csv_path = tmp_path / "products_blank_compliance.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "sku", "name", "category", "cost_price", "packaging_cost", "weight_kg",
                "volume_l", "compliance_flag", "demand_score", "gap_score",
                "logistics_score", "content_score", "planned_price",
            ],
        )
        writer.writeheader()
        writer.writerow({
            "sku": "BLANK-COMP-1",
            "name": "缺合规标记测试品",
            "category": "home_organization",
            "cost_price": "18",
            "packaging_cost": "2",
            "weight_kg": "0.4",
            "volume_l": "3.5",
            "compliance_flag": "",
            "demand_score": "22",
            "gap_score": "16",
            "logistics_score": "13",
            "content_score": "8",
            "planned_price": "78",
        })

    case_file = _write_json(
        tmp_path / "blank_comp_case.json",
        {
            "case_id": "BLANK-COMP-CASE",
            "sku": "BLANK-COMP-1",
            "currency": "CNY",
            "profit": {
                "mode": "profit_tool",
                "products_csv": str(csv_path),
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 80,
                "currency": "CNY",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 15, "currency": "CNY"},
            "cost_coverage": {"fixed_fee_per_order": "not_applicable"},
            "extra_costs": {
                "last_mile_fee": {"amount": 3.0, "currency": "CNY"},
                "fba_fee": {"amount": 2.0, "currency": "CNY"},
                "storage_fee": {"amount": 0.5, "currency": "CNY"},
                "return_logistics_fee": {"amount": 0.5, "currency": "CNY"},
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == "PENDING_COMPLIANCE_REVIEW"
    assert report.recommendation != REC_PROCEED
    assert report.compliance_flag is None
    assert report.compliance_status == "missing"
    assert report.compliance_passed is False
    assert report.action_executed is False


def test_json_cannot_override_csv_banned_compliance_flag(tmp_path):
    """商品表为 banned 时，不允许样例 JSON 填写 compliance_flag=ok 绕过拦截。"""
    case_file = _write_json(
        tmp_path / "override_banned.json",
        {
            "case_id": "OVERRIDE-BANNED",
            "sku": "TRAVEL-006",
            "currency": "CNY",
            "compliance_flag": "ok",
            "profit": {
                "mode": "profit_tool",
                "products_csv": "tests/fixtures/products.csv",
                "price": 80,
                "currency": "CNY",
            },
            "ad_data": {
                "ad_spend": 100,
                "currency": "CNY",
                "attributed_units": 20,
                "units_per_order": 1,
                "attribution_window": "7天点击归因",
            },
            "threshold": {"min_post_ad_unit_contribution": 10, "currency": "CNY"},
            "cost_coverage": {"fixed_fee_per_order": "not_applicable"},
            "extra_costs": {
                "last_mile_fee": {"amount": 2.0, "currency": "CNY"},
                "fba_fee": {"amount": 2.0, "currency": "CNY"},
                "storage_fee": {"amount": 0.5, "currency": "CNY"},
                "return_logistics_fee": {"amount": 0.5, "currency": "CNY"},
            },
        },
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status != STATUS_PROCEED
    assert report.recommendation != REC_PROCEED
    assert report.action_executed is False


def test_cli_text_and_json_distinguish_provisional_and_formal():
    """CLI 的文本与 JSON 输出均必须明确区分暂算结论与正式结论。"""
    proc_prov_text = _run_cli(
        "--input",
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        "--scenario",
        "cny_spend_200_pass",
    )
    assert proc_prov_text.returncode == 0, proc_prov_text.stderr
    assert "待补成本" in proc_prov_text.stdout
    assert "暂算" in proc_prov_text.stdout
    assert "最终建议：可进入人工试单评审" not in proc_prov_text.stdout

    proc_prov_json = _run_cli(
        "--input",
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        "--scenario",
        "cny_spend_200_pass",
        "--format",
        "json",
    )
    assert proc_prov_json.returncode == 0, proc_prov_json.stderr
    prov_rep = json.loads(proc_prov_json.stdout)["reports"][0]
    assert prov_rep["status"] == "PENDING_COST_COMPLETION"
    assert prov_rep["recommendation"] == "待补成本"
    assert prov_rep["is_provisional"] is True
    assert prov_rep["conclusion_type"] == "provisional"
    assert prov_rep["cost_coverage_complete"] is False

    proc_formal_json = _run_cli(
        "--input",
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        "--scenario",
        "ad_spend_120_pass",
        "--format",
        "json",
    )
    assert proc_formal_json.returncode == 0, proc_formal_json.stderr
    formal_rep = json.loads(proc_formal_json.stdout)["reports"][0]
    assert formal_rep["status"] == STATUS_PROCEED
    assert formal_rep["recommendation"] == REC_PROCEED
    assert formal_rep["is_provisional"] is False
    assert formal_rep["conclusion_type"] == "formal"
    assert formal_rep["cost_coverage_complete"] is True
    assert formal_rep["compliance_passed"] is True


def test_cli_relabel_usd_and_compliance_gate_fixtures():
    """CLI 端到端验证 CNY 重标 USD 被拒与 banned/review_needed 合规门禁夹具。"""
    proc_relabel = _run_cli(
        "--input", str(AD_FIXTURES / "cny_relabel_usd_blocked.json"), "--format", "json"
    )
    assert proc_relabel.returncode == 0, proc_relabel.stderr
    rel = json.loads(proc_relabel.stdout)["reports"][0]
    assert rel["status"] == STATUS_STOPPED_CURRENCY_MISMATCH
    assert rel["metrics"] is None
    assert rel["action_executed"] is False

    proc_comp = _run_cli(
        "--input", str(AD_FIXTURES / "compliance_gate_cases.json"), "--format", "json"
    )
    assert proc_comp.returncode == 0, proc_comp.stderr
    r_banned, r_review = json.loads(proc_comp.stdout)["reports"]
    assert r_banned["status"] == "STOPPED_COMPLIANCE_BANNED"
    assert r_banned["metrics"]["passed_threshold"] is True
    assert r_banned["compliance_flag"] == "banned"
    assert r_banned["compliance_passed"] is False
    assert r_banned["action_executed"] is False

    assert r_review["status"] == "PENDING_COMPLIANCE_REVIEW"
    assert r_review["metrics"]["passed_threshold"] is True
    assert r_review["compliance_flag"] == "review_needed"
    assert r_review["compliance_passed"] is False
    assert r_review["action_executed"] is False
