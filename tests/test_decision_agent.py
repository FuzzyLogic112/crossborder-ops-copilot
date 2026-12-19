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


def test_profit_tool_reuse_matches_existing_calculator_and_passes():
    products = {p.sku: p for p in load_products(str(FIXTURES_DIR / "products.csv"))}
    p = products["TRAVEL-001"]
    pc = load_yaml(str(DATA_DIR / "platforms.yaml"))
    lc = load_yaml(str(DATA_DIR / "logistics_rates.yaml"))
    expected = calculate_unit_profit(
        p, pc, lc, platform="tiktok_shop", market="US", scenario="standard", price=p.planned_price
    )

    runner = DecisionAgentRunner()
    batch = runner.run_case_file(
        str(AD_FIXTURES / "fixture_profit_tool_cny.json"),
        scenario_id="cny_spend_200_pass",
    )
    report = batch.reports[0]
    assert report.status == STATUS_PROCEED
    assert report.recommendation == "可进入人工试单评审"
    assert report.metrics["profit_source"] == "mcp_server.tools.calculate_unit_profit_tool"
    assert report.metrics["pre_ad_unit_contribution_profit"] == pytest.approx(
        expected.contribution_profit, abs=1e-4
    )
    assert report.metrics["ad_cost_per_unit"] == 10.0
    assert report.metrics["post_ad_unit_contribution"] == pytest.approx(
        expected.contribution_profit - 10.0, abs=1e-4
    )
    assert report.metrics["profit_tool_breakdown"]["contribution_profit"] == expected.contribution_profit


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
        str(AD_FIXTURES / "usd_ad_cost_rise_compare.json"),
        scenario_id="ad_spend_120_pass",
    )
    items = {x["field"]: x for x in report.not_included_costs}
    for field in ("last_mile_fee", "fba_fee", "storage_fee", "fixed_fee_per_order"):
        assert field in items
        assert items[field]["status"] == "未计入"
        assert "未默认按 0" in items[field]["note"]
    assert report.metrics["applied_extra_costs"] == {}
    assert report.metrics["extra_unit_costs_deducted"] is None


def test_explicit_fixed_fee_per_order_divides_by_units_per_order(tmp_path):
    case_file = _write_json(
        tmp_path / "order_fee.json",
        _base_usd_case(
            ad_data={
                "ad_spend": 120,
                "attributed_units": 20,
                "attributed_orders": 10,
                "units_per_order": 2,
            },
            extra_costs={
                "fixed_fee_per_order": {"amount": 2.0, "currency": "USD"},
                "last_mile_fee": None,
            },
        ),
    )
    report = DecisionAgentRunner().run_single(str(case_file))
    assert report.status == STATUS_PROCEED
    # 按单固定费 $2 / 每单 2 件 = $1/件；$12 - $1 - $6 = $5 >= $4
    assert report.metrics["extra_unit_costs_deducted"] == 1.0
    assert report.metrics["post_ad_unit_contribution"] == 5.0
    not_included_fields = {x["field"] for x in report.not_included_costs}
    assert "fixed_fee_per_order" not in not_included_fields
    assert "last_mile_fee" in not_included_fields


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
    assert "未计入" in out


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
