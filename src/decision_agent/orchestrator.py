# -*- coding: utf-8 -*-
"""确定性模拟编排适配器（模拟模型编排）与执行引擎。

特点：
1. 第一阶段使用确定性模拟适配器选择只读工具，不调用在线大模型，输出明确标「模拟模型编排」。
2. 所有数学计算与门槛判断均由本地 Python 代码（calculator.py / mcp_server.tools）完成。
3. 缺项先停；只读工具临时超时最多重试 1 次，仍失败则停止并提示人工复核。
4. 严禁暴露或调用 create_price_change / draft_listing；任何改价、上架、投放、调预算请求均拒绝执行。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .models import (
    BatchDecisionReport,
    CurrencyMismatchError,
    DecisionReport,
    DisallowedActionError,
    MissingDataError,
    ORCHESTRATION_DETAIL,
    ORCHESTRATION_MODE,
    REC_CURRENCY_MISMATCH,
    REC_MISSING_DATA,
    REC_PAUSE,
    REC_REFUSED_ACTION,
    REC_TOOL_FAILURE,
    STATUS_MANUAL_REVIEW_TOOL_FAILURE,
    STATUS_PAUSE,
    STATUS_REFUSED_ACTION,
    STATUS_STOPPED_CURRENCY_MISMATCH,
    STATUS_STOPPED_MISSING_DATA,
    ToolAccessDeniedError,
    ToolCallRecord,
    TransientToolTimeoutError,
    ValidationError,
    ZeroAttributedUnitsError,
)
from .policy import check_disallowed_action
from .tools import ReadOnlyToolRegistry, inspect_case_scenarios


@dataclass
class PlannedAction:
    action: str  # "call_tool" | "stop" | "finish"
    tool_name: Optional[str] = None
    tool_input: Optional[Dict[str, Any]] = None
    rationale: str = ""


class SimulatedModelAdapter:
    """确定性模拟模型适配器（离线 MVP 第一阶段）。

    预留与第二阶段真实模型适配器一致的状态->动作接口：
    - 仅负责按当前已观测状态决定下一步调用哪个只读工具；
    - 绝不自行编造或推算数字；
    - 缺项或前置失败时立即停止，不跳步继续调用后续计算工具。
    """

    mode_label = ORCHESTRATION_MODE
    detail_label = ORCHESTRATION_DETAIL

    def plan_next(self, state: Dict[str, Any]) -> PlannedAction:
        if state.get("case") is None:
            return PlannedAction(
                action="call_tool",
                tool_name="load_decision_case",
                tool_input={
                    "case_path": state["case_path"],
                    "scenario_id": state.get("scenario_id"),
                },
                rationale="模拟模型编排：先读取本地虚构样例文件，核验输入字段与动作边界",
            )

        if state.get("profit_result") is None:
            case = state["case"]
            profit_cfg = case["profit"]
            return PlannedAction(
                action="call_tool",
                tool_name="get_unit_profit",
                tool_input={
                    "sku": case["sku"],
                    "profit_mode": profit_cfg["mode"],
                    "pre_ad_unit_contribution_profit": profit_cfg["pre_ad_unit_contribution_profit"],
                    "profit_currency": profit_cfg["currency"],
                    "source_note": profit_cfg["source_note"],
                    "products_csv": profit_cfg["products_csv"],
                    "case_path": case["case_path"],
                    "platform": profit_cfg["platform"],
                    "market": profit_cfg["market"],
                    "scenario": profit_cfg["scenario"],
                    "price": profit_cfg["price"],
                    "use_planned_price": profit_cfg["use_planned_price"],
                    "compliance_flag": case.get("compliance_flag"),
                },
                rationale=(
                    "模拟模型编排：按样例指定的 profit.mode=%s 获取广告前单件贡献利润与币种口径"
                    % profit_cfg["mode"]
                ),
            )

        if state.get("decision_result") is None:
            case = state["case"]
            profit_res = state["profit_result"]
            ad = case["ad_data"]
            threshold = case["threshold"]
            return PlannedAction(
                action="call_tool",
                tool_name="evaluate_ad_cost_decision",
                tool_input={
                    "sku": profit_res["sku"],
                    "pre_ad_unit_contribution_profit": profit_res["pre_ad_unit_contribution_profit"],
                    "profit_currency": profit_res["profit_currency"],
                    "profit_source": profit_res["profit_source"],
                    "profit_source_note": profit_res["profit_source_note"],
                    "ad_spend": ad["ad_spend"],
                    "ad_currency": ad["currency"],
                    "attributed_units": ad["attributed_units"],
                    "attributed_orders": ad["attributed_orders"],
                    "units_per_order": ad["units_per_order"],
                    "attribution_window": ad["attribution_window"],
                    "min_post_ad_unit_contribution": threshold["min_post_ad_unit_contribution"],
                    "threshold_currency": threshold["currency"],
                    "cost_coverage": case.get("cost_coverage"),
                    "extra_costs": case.get("extra_costs"),
                    "compliance_flag": profit_res.get("compliance_flag"),
                },
                rationale=(
                    "模拟模型编排：将已核验的广告前贡献利润、本地虚构广告数据与门槛交给确定性计算模块裁决"
                ),
            )

        return PlannedAction(
            action="finish",
            rationale="模拟模型编排：所有只读工具已完成执行，输出可复算结论与执行记录",
        )


def _find_missing_case_fields(case: Dict[str, Any]) -> List[str]:
    """加载完样例后立即检查关键输入是否缺失，做到「缺项先停」。"""
    missing: List[str] = []

    def _check(val: Any, name: str) -> None:
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(name)

    _check(case.get("sku"), "sku")

    profit = case.get("profit") or {}
    if profit.get("mode") == "verified_sample":
        _check(profit.get("pre_ad_unit_contribution_profit"), "pre_ad_unit_contribution_profit")
        _check(profit.get("currency"), "profit_currency")
    elif profit.get("mode") == "profit_tool":
        _check(profit.get("products_csv"), "profit.products_csv")

    ad = case.get("ad_data") or {}
    _check(ad.get("ad_spend"), "ad_spend")
    _check(ad.get("currency"), "ad_currency")
    _check(ad.get("attributed_units"), "attributed_units")
    _check(ad.get("units_per_order"), "units_per_order")
    _check(ad.get("attribution_window"), "attribution_window")

    threshold = case.get("threshold") or {}
    _check(threshold.get("min_post_ad_unit_contribution"), "min_post_ad_unit_contribution")
    _check(threshold.get("currency"), "threshold_currency")

    return list(dict.fromkeys(missing))


class DecisionAgentRunner:
    """离线决策 Agent 执行器：安全边界 -> 模拟编排 -> 只读工具执行（临时超时重试 1 次）-> 报告。"""

    MAX_TRANSIENT_RETRIES = 1

    def __init__(
        self,
        adapter: Optional[SimulatedModelAdapter] = None,
        max_retries: int = MAX_TRANSIENT_RETRIES,
    ):
        self.adapter = adapter or SimulatedModelAdapter()
        self.max_retries = max_retries

    def _invoke_with_retry(
        self,
        registry: ReadOnlyToolRegistry,
        trace: List[ToolCallRecord],
        step: int,
        tool_name: str,
        tool_input: Dict[str, Any],
        rationale: str,
        warnings: List[str],
    ) -> Dict[str, Any]:
        max_attempts = 1 + self.max_retries
        for attempt in range(1, max_attempts + 1):
            attempt_rationale = (
                rationale
                if attempt == 1
                else ("%s（第 1 次临时超时，执行唯一允许的 1 次重试）" % rationale)
            )
            try:
                result = registry.call(tool_name, tool_input)
                trace.append(
                    ToolCallRecord(
                        step=step,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        tool_name=tool_name,
                        permission="read_only",
                        adapter_rationale=attempt_rationale,
                        tool_input=tool_input,
                        status="ok",
                        result=result,
                        retryable=False,
                    )
                )
                if attempt > 1:
                    warnings.append(
                        "只读工具 %s 首次超时后，在第 1 次重试（attempt %d/%d）成功恢复。"
                        % (tool_name, attempt, max_attempts)
                    )
                return result
            except TransientToolTimeoutError as exc:
                trace.append(
                    ToolCallRecord(
                        step=step,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        tool_name=tool_name,
                        permission="read_only",
                        adapter_rationale=attempt_rationale,
                        tool_input=tool_input,
                        status="error",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        retryable=True,
                    )
                )
                if attempt < max_attempts:
                    continue
                raise
            except Exception as exc:
                trace.append(
                    ToolCallRecord(
                        step=step,
                        attempt=attempt,
                        max_attempts=1,
                        tool_name=tool_name,
                        permission="denied" if isinstance(exc, ToolAccessDeniedError) else "read_only",
                        adapter_rationale=rationale,
                        tool_input=tool_input,
                        status="denied" if isinstance(exc, ToolAccessDeniedError) else "error",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        retryable=False,
                    )
                )
                raise
        raise RuntimeError("unreachable")

    def run_single(
        self,
        case_path: str,
        scenario_id: Optional[str] = None,
        user_request: Optional[str] = None,
        timeout_plan: Optional[Dict[str, int]] = None,
    ) -> DecisionReport:
        registry = ReadOnlyToolRegistry(timeout_plan=timeout_plan)
        trace: List[ToolCallRecord] = []
        warnings: List[str] = []
        exposed = registry.list_exposed_tools()
        blocked = registry.list_blocked_tools()

        case_id = scenario_id or str(case_path)
        scenario_name = scenario_id or str(case_path)
        sku: Optional[str] = None

        # 第 0 步：检查命令行传入的自然语言请求是否包含越权动作（改价/上架/投放/调预算）
        try:
            check_disallowed_action(user_request=user_request)
        except DisallowedActionError as exc:
            trace.append(
                ToolCallRecord(
                    step=1,
                    attempt=1,
                    max_attempts=1,
                    tool_name="policy_guard",
                    permission="denied",
                    adapter_rationale="安全边界前置检查：拦截改价、上架、投放或调预算等写操作请求",
                    tool_input={"user_request": user_request},
                    status="denied",
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    retryable=False,
                )
            )
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=None,
                status=STATUS_REFUSED_ACTION,
                recommendation=REC_REFUSED_ACTION,
                exposed_tools=exposed,
                blocked_tools=blocked,
                conclusion_type="refused",
                is_provisional=False,
                action_executed=False,
                reasons=[str(exc)],
                warnings=warnings,
                trace=trace,
            )

        state: Dict[str, Any] = {
            "case_path": str(case_path),
            "scenario_id": scenario_id,
            "case": None,
            "profit_result": None,
            "decision_result": None,
        }

        step = 0
        try:
            while True:
                plan = self.adapter.plan_next(state)
                if plan.action == "finish":
                    break
                if plan.action != "call_tool" or not plan.tool_name:
                    break

                step += 1
                result = self._invoke_with_retry(
                    registry=registry,
                    trace=trace,
                    step=step,
                    tool_name=plan.tool_name,
                    tool_input=plan.tool_input or {},
                    rationale=plan.rationale,
                    warnings=warnings,
                )

                if plan.tool_name == "load_decision_case":
                    state["case"] = result
                    case_id = result["case_id"]
                    scenario_name = result["scenario_name"]
                    sku = result.get("sku")

                    # 读取文件后立即校验文件内的动作意图
                    check_disallowed_action(
                        requested_action=result.get("requested_action"),
                        user_request=result.get("user_request"),
                    )

                    # 若样例内配置了离线超时模拟，且 CLI 未覆盖，则注入到只读注册表
                    fi = result.get("fault_injection") or {}
                    sim_timeouts = fi.get("simulate_timeouts")
                    if isinstance(sim_timeouts, dict) and not timeout_plan:
                        registry.configure_timeout_simulation(sim_timeouts)

                    if registry.timeout_simulation_enabled:
                        warnings.append(
                            "已启用离线只读工具超时模拟（用于验证临时失败重试与人工复核降级路径）。"
                        )

                    # 缺项先停：基础输入缺项时直接停止，不继续调用后续工具
                    missing_fields = _find_missing_case_fields(result)
                    if missing_fields:
                        raise MissingDataError(
                            missing_fields,
                            "样例缺少必要输入字段，已按「缺项先停」中止测算（严禁默认为 0）：%s"
                            % "、".join(missing_fields),
                        )

                elif plan.tool_name == "get_unit_profit":
                    state["profit_result"] = result
                    for w in result.get("warnings") or []:
                        warnings.append(w)

                elif plan.tool_name == "evaluate_ad_cost_decision":
                    state["decision_result"] = result

        except DisallowedActionError as exc:
            trace.append(
                ToolCallRecord(
                    step=step + 1,
                    attempt=1,
                    max_attempts=1,
                    tool_name="policy_guard",
                    permission="denied",
                    adapter_rationale="安全边界拦截：样例请求执行禁止的写操作（改价/上架/投放/调预算）",
                    tool_input={
                        "requested_action": (state.get("case") or {}).get("requested_action"),
                        "user_request": (state.get("case") or {}).get("user_request"),
                    },
                    status="denied",
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    retryable=False,
                )
            )
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_REFUSED_ACTION,
                recommendation=REC_REFUSED_ACTION,
                exposed_tools=exposed,
                blocked_tools=blocked,
                conclusion_type="refused",
                is_provisional=False,
                action_executed=False,
                reasons=[str(exc)],
                warnings=warnings,
                trace=trace,
            )

        except MissingDataError as exc:
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_STOPPED_MISSING_DATA,
                recommendation=REC_MISSING_DATA,
                exposed_tools=exposed,
                blocked_tools=blocked,
                action_executed=False,
                missing_fields=exc.missing_fields,
                reasons=[
                    str(exc),
                    "原则：缺项先停，不把缺失金额或销量默认为 0，也不由模型编造补全。",
                ],
                warnings=warnings,
                trace=trace,
            )

        except CurrencyMismatchError as exc:
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_STOPPED_CURRENCY_MISMATCH,
                recommendation=REC_CURRENCY_MISMATCH,
                exposed_tools=exposed,
                blocked_tools=blocked,
                action_executed=False,
                reasons=[
                    str(exc),
                    "原则：禁止在未做人工核定换汇的情况下直接混算人民币（CNY）与美元（USD）或其他币种。",
                ],
                warnings=warnings,
                trace=trace,
            )

        except ZeroAttributedUnitsError as exc:
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_PAUSE,
                recommendation=REC_PAUSE,
                exposed_tools=exposed,
                blocked_tools=blocked,
                action_executed=False,
                reasons=[
                    str(exc),
                    "归因销量为 0 意味着已产生广告花费但未归因到任何销量，无法计算有效单件广告成本，应暂停投放评估并人工复核。",
                ],
                warnings=warnings,
                trace=trace,
            )

        except TransientToolTimeoutError as exc:
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_MANUAL_REVIEW_TOOL_FAILURE,
                recommendation=REC_TOOL_FAILURE,
                exposed_tools=exposed,
                blocked_tools=blocked,
                action_executed=False,
                reasons=[
                    str(exc),
                    "只读工具临时超时后已按策略最多重试 1 次（总计 2 次尝试），仍未恢复；已停止执行并提示人工复核，未编造任何数值结论。",
                ],
                warnings=warnings,
                trace=trace,
            )

        except (ToolAccessDeniedError, ValidationError) as exc:
            return DecisionReport(
                case_id=case_id,
                scenario_name=scenario_name,
                sku=sku,
                status=STATUS_PAUSE,
                recommendation=REC_PAUSE,
                exposed_tools=exposed,
                blocked_tools=blocked,
                conclusion_type="refused" if isinstance(exc, ToolAccessDeniedError) else "stopped",
                is_provisional=False,
                action_executed=False,
                reasons=[str(exc)],
                warnings=warnings,
                trace=trace,
            )

        decision = state["decision_result"]
        profit_res = state["profit_result"]
        all_warnings = list(dict.fromkeys(warnings + (decision.get("warnings") or [])))

        conclusion_label = "暂算结论" if decision["is_provisional"] else "正式结论"
        compliance_desc_map = {
            "ok": "ok（已通过）",
            "review_needed": "review_needed（需人工合规复核）",
            "banned": "banned（禁限售红线，必须停止）",
            "missing": "未提供（不得视为已通过合规）",
        }
        compliance_desc = compliance_desc_map.get(
            decision["compliance_status"], str(decision["compliance_status"])
        )

        reasons = [
            "商品合规状态：%s。" % compliance_desc,
            "广告前单件贡献利润：%s（来源：%s）。"
            % (
                decision["formatted"]["pre_ad_unit_contribution_profit"],
                decision["profit_source_note"],
            ),
            "归因口径：%s，归因销量 %d 件（每单 %g 件），广告花费 %s -> 每件广告成本 %s（%s）。"
            % (
                decision["attribution_window"],
                decision["attributed_units"],
                decision["units_per_order"],
                decision["formatted"]["ad_spend"],
                decision["formatted"]["ad_cost_per_unit"],
                decision["formulas"]["ad_cost_per_unit"],
            ),
            "%s广告后单件贡献利润：%s（%s）。"
            % (
                "暂算" if decision["is_provisional"] else "",
                decision["formatted"]["post_ad_unit_contribution"],
                decision["formulas"]["post_ad_unit_contribution"],
            ),
            "门槛对比：%s；成本覆盖完整性：%s；综合结论（%s）：%s（满足门槛的最高可承受单件广告成本为 %s，对应总花费上限 %s）。"
            % (
                decision["formulas"]["threshold_check"],
                "完整" if decision["cost_coverage_complete"] else (
                    "不完整（缺 %d 项，不得默认按 0 计入）" % len(decision.get("not_included_costs") or [])
                ),
                conclusion_label,
                decision["recommendation"],
                decision["formatted"]["max_affordable_ad_cost_per_unit"],
                decision["formatted"]["max_affordable_ad_spend"],
            ),
        ]

        metrics = dict(decision)
        if profit_res and profit_res.get("tool_breakdown") is not None:
            metrics["profit_tool_breakdown"] = profit_res["tool_breakdown"]

        return DecisionReport(
            case_id=case_id,
            scenario_name=scenario_name,
            sku=decision["sku"],
            status=decision["status"],
            recommendation=decision["recommendation"],
            exposed_tools=exposed,
            blocked_tools=blocked,
            conclusion_type=decision["conclusion_type"],
            is_provisional=decision["is_provisional"],
            action_executed=False,
            compliance_flag=decision["compliance_flag"],
            compliance_status=decision["compliance_status"],
            compliance_passed=decision["compliance_passed"],
            cost_coverage_complete=decision["cost_coverage_complete"],
            cost_coverage_details=decision["cost_coverage_details"],
            metrics=metrics,
            not_included_costs=decision.get("not_included_costs") or [],
            reasons=reasons,
            warnings=all_warnings,
            trace=trace,
        )

    def run_case_file(
        self,
        case_path: str,
        scenario_id: Optional[str] = None,
        user_request: Optional[str] = None,
        timeout_plan: Optional[Dict[str, int]] = None,
    ) -> BatchDecisionReport:
        if scenario_id is not None:
            report = self.run_single(
                case_path=case_path,
                scenario_id=scenario_id,
                user_request=user_request,
                timeout_plan=timeout_plan,
            )
            return BatchDecisionReport(input_path=str(case_path), reports=[report])

        scenario_ids = inspect_case_scenarios(case_path)
        reports = [
            self.run_single(
                case_path=case_path,
                scenario_id=sid,
                user_request=user_request,
                timeout_plan=timeout_plan,
            )
            for sid in scenario_ids
        ]
        return BatchDecisionReport(input_path=str(case_path), reports=reports)
