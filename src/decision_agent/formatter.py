# -*- coding: utf-8 -*-
"""可复算决策结论与工具执行记录的文本 / JSON 格式化输出。"""
from __future__ import annotations

import json
from typing import List

from .models import BatchDecisionReport, DecisionReport


def _format_single_report(report: DecisionReport) -> str:
    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("【%s】跨境运营决策 Agent（离线 MVP）" % report.orchestration_mode)
    lines.append("编排说明：%s" % report.orchestration_detail)
    lines.append("数据边界：%s" % report.data_source_disclaimer)
    lines.append(
        "工具权限：仅暴露只读工具 %s；未暴露禁用工具 %s"
        % (", ".join(report.exposed_tools), ", ".join(report.blocked_tools))
    )
    lines.append("-" * 72)
    conclusion_text_map = {
        "formal": "正式结论",
        "provisional": "暂算结论（非正式评审结论）",
        "stopped": "已中止（无计算结论）",
        "refused": "已拒绝（越权写操作拦截）",
    }
    compliance_text_map = {
        "ok": "ok（已通过合规）",
        "review_needed": "review_needed（待人工合规复核）",
        "banned": "banned（禁限售红线，已停止）",
        "missing": "未提供（不得视为已通过合规）",
        None: "未进入合规判定",
    }

    lines.append("场景：%s（case_id=%s）" % (report.scenario_name, report.case_id))
    lines.append("SKU：%s" % (report.sku or "未提供"))
    lines.append("最终建议：%s" % report.recommendation)
    lines.append("结论性质：%s（conclusion_type=%s, is_provisional=%s）" % (
        conclusion_text_map.get(report.conclusion_type, report.conclusion_type),
        report.conclusion_type,
        "true" if report.is_provisional else "false",
    ))
    lines.append("决策状态：%s" % report.status)
    lines.append("商品合规：%s" % compliance_text_map.get(report.compliance_status, str(report.compliance_status)))
    if report.cost_coverage_complete is not None:
        cov_text = (
            "完整（5/5 项已覆盖或明确不适用）"
            if report.cost_coverage_complete
            else ("不完整（缺/未确认 %d 项，当前数值仅作暂算）" % len(report.not_included_costs))
        )
        lines.append("成本覆盖：%s" % cov_text)
    lines.append("是否执行写操作：%s（改价/上架/投放/调预算一律不执行）" % ("是" if report.action_executed else "否"))

    if report.metrics:
        m = report.metrics
        fmt = m["formatted"]
        formulas = m["formulas"]
        lines.append("")
        lines.append(
            "## 暂算明细（存在未补成本或待合规复核，非正式结论）"
            if report.is_provisional
            else "## 可复算明细（正式结论）"
        )
        lines.append("- 币种：%s" % m["currency"])
        lines.append(
            "- 归因口径：%s（归因销量 %d 件，每单 %g 件，折合 %g 单）"
            % (
                m["attribution_window"],
                m["attributed_units"],
                m["units_per_order"],
                m["attributed_orders"],
            )
        )
        lines.append(
            "- 广告前单件贡献利润：%s" % fmt["pre_ad_unit_contribution_profit"]
        )
        lines.append("  - 利润来源：%s（%s）" % (m["profit_source"], m["profit_source_note"]))
        if m.get("profit_tool_breakdown"):
            tb = m["profit_tool_breakdown"]
            cb = tb.get("cost_breakdown") or {}
            lines.append(
                "  - 现有利润工具明细：售价 %.2f | 保本价 %.2f | 采购 %.2f | 包装 %.2f | 头程 %.2f | 佣金 %.2f | 支付 %.2f | 退款准备 %.2f | 贡献利润 %.2f | Broke-even ROAS %s"
                % (
                    tb["price"],
                    tb["breakeven_price"],
                    cb.get("采购成本", 0.0),
                    cb.get("包装成本", 0.0),
                    cb.get("头程物流", 0.0),
                    cb.get("平台佣金", 0.0),
                    cb.get("支付手续费", 0.0),
                    cb.get("退款准备金", 0.0),
                    tb["contribution_profit"],
                    tb["breakeven_roas"],
                )
            )
        if m.get("applied_extra_costs"):
            lines.append(
                "- 已显式提供的附加单件成本合计：%.4f %s（明细：%s）"
                % (
                    m["extra_unit_costs_deducted"],
                    m["currency"],
                    json.dumps(m["applied_extra_costs"], ensure_ascii=False),
                )
            )
        lines.append("- 广告总花费：%s" % fmt["ad_spend"])
        lines.append("- 每件广告成本：%s（公式：%s）" % (fmt["ad_cost_per_unit"], formulas["ad_cost_per_unit"]))
        lines.append(
            "- 广告后单件贡献利润：%s（公式：%s）"
            % (fmt["post_ad_unit_contribution"], formulas["post_ad_unit_contribution"])
        )
        lines.append(
            "- 门槛数值对比：%s（综合结论：%s）" % (formulas["threshold_check"], report.recommendation)
        )
        lines.append(
            "- 达标广告上限（%s）：单件广告成本 <= %s（当前 %d 件对应总花费上限 %s）"
            % (
                "暂算口径" if report.is_provisional else "当前口径",
                fmt["max_affordable_ad_cost_per_unit"],
                m["attributed_units"],
                fmt["max_affordable_ad_spend"],
            )
        )

    if report.cost_coverage_details:
        lines.append("")
        lines.append("## 下游/固定成本覆盖明细（尾程/FBA/仓储/退货物流/按单固定费）")
        for item in report.cost_coverage_details:
            extra_info = ""
            if item.get("per_unit_amount") is not None:
                extra_info = "（单件 %.4f %s）" % (item["per_unit_amount"], item.get("currency", ""))
            lines.append(
                "- %s：%s%s —— %s"
                % (item["cost_item"], item["status"], extra_info, item["note"])
            )

    if report.missing_fields:
        lines.append("")
        lines.append("## 缺失字段（已中止计算，未默认为 0）")
        lines.append("- %s" % "、".join(report.missing_fields))

    if report.not_included_costs:
        lines.append("")
        lines.append("## 未计入成本项（缺少数据，未默认按 0 计入）")
        for item in report.not_included_costs:
            lines.append("- %s：%s —— %s" % (item["cost_item"], item["status"], item["note"]))

    if report.reasons:
        lines.append("")
        lines.append("## 决策依据")
        for idx, reason in enumerate(report.reasons, start=1):
            lines.append("%d. %s" % (idx, reason))

    if report.warnings:
        lines.append("")
        lines.append("## 风险与口径提示")
        for w in report.warnings:
            lines.append("- %s" % w)

    lines.append("")
    lines.append("## 执行记录（工具调用轨迹）")
    for rec in report.trace:
        lines.append(
            "- [Step %d | Attempt %d/%d] 工具=%s（权限=%s） 状态=%s"
            % (rec.step, rec.attempt, rec.max_attempts, rec.tool_name, rec.permission, rec.status)
        )
        lines.append("  编排理由：%s" % rec.adapter_rationale)
        lines.append("  输入：%s" % json.dumps(rec.tool_input, ensure_ascii=False))
        if rec.status == "ok":
            lines.append("  结果：%s" % json.dumps(rec.result, ensure_ascii=False))
        else:
            lines.append(
                "  错误：%s: %s（可重试=%s）"
                % (rec.error_type, rec.error_message, "是" if rec.retryable else "否")
            )

    return "\n".join(lines)


def format_batch_text(batch: BatchDecisionReport) -> str:
    sections = [_format_single_report(r) for r in batch.reports]
    if len(batch.reports) > 1:
        summary = [
            "",
            "=" * 72,
            "【%s】多场景汇总对比（共 %d 个场景）" % (batch.orchestration_mode, len(batch.reports)),
            "-" * 72,
        ]
        for r in batch.reports:
            tag = "暂算" if r.is_provisional else ("正式" if r.conclusion_type == "formal" else r.conclusion_type)
            if r.metrics:
                fmt = r.metrics["formatted"]
                summary.append(
                    "- [%s] %s | SKU=%s | 合规=%s | 广告花费=%s | 每件广告=%s | 广告后贡献=%s | 门槛=%s | 建议=%s"
                    % (
                        tag,
                        r.scenario_name,
                        r.sku,
                        r.compliance_status or "未知",
                        fmt["ad_spend"],
                        fmt["ad_cost_per_unit"],
                        fmt["post_ad_unit_contribution"],
                        fmt["min_post_ad_unit_contribution"],
                        r.recommendation,
                    )
                )
            else:
                summary.append(
                    "- [%s] %s | SKU=%s | 状态=%s | 建议=%s"
                    % (tag, r.scenario_name, r.sku or "未提供", r.status, r.recommendation)
                )
        sections.append("\n".join(summary))
    return "\n\n".join(sections)


def format_batch_json(batch: BatchDecisionReport) -> str:
    return json.dumps(batch.to_dict(), ensure_ascii=False, indent=2)
