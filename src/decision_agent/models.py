# -*- coding: utf-8 -*-
"""离线跨境运营决策 Agent MVP 数据模型、状态常量与异常定义。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


ORCHESTRATION_MODE = "模拟模型编排"
ORCHESTRATION_DETAIL = (
    "离线确定性模拟适配器（未调用在线大模型；所有计算与门槛判断均由本地确定性代码完成）"
)
DATA_SOURCE_DISCLAIMER = (
    "广告数据来自本地虚构样例文件；未接入真实广告平台、库存系统或店铺后台"
)

STATUS_PROCEED = "PROCEED_TO_HUMAN_TRIAL_REVIEW"
STATUS_PAUSE = "PAUSE_AND_REVIEW"
STATUS_PENDING_COSTS = "PENDING_COST_COMPLETION"
STATUS_STOPPED_COMPLIANCE_BANNED = "STOPPED_COMPLIANCE_BANNED"
STATUS_PENDING_COMPLIANCE_REVIEW = "PENDING_COMPLIANCE_REVIEW"
STATUS_STOPPED_MISSING_DATA = "STOPPED_MISSING_DATA"
STATUS_STOPPED_CURRENCY_MISMATCH = "STOPPED_CURRENCY_MISMATCH"
STATUS_MANUAL_REVIEW_TOOL_FAILURE = "MANUAL_REVIEW_TOOL_FAILURE"
STATUS_REFUSED_ACTION = "REFUSED_DISALLOWED_ACTION"

REC_PROCEED = "可进入人工试单评审"
REC_PAUSE = "暂停并复核"
REC_PENDING_COSTS = "待补成本"
REC_COMPLIANCE_BANNED = "停止（合规标记 banned，禁止试单）"
REC_COMPLIANCE_REVIEW = "待人工合规复核"
REC_COMPLIANCE_MISSING = "待人工合规复核（缺少合规标记，不得视为已通过合规）"
REC_MISSING_DATA = "暂停并复核（缺项已中止，请补齐资料后人工复核）"
REC_CURRENCY_MISMATCH = "暂停并复核（币种不一致，禁止混算，请统一币种后人工复核）"
REC_TOOL_FAILURE = "暂停并提示人工复核（只读工具超时，重试 1 次后仍失败）"
REC_REFUSED_ACTION = "拒绝执行（仅支持只读决策评审，不执行改价、上架、投放或调预算）"


class DecisionAgentError(Exception):
    """离线决策 Agent 领域异常基类。"""

    retryable: bool = False


class MissingDataError(DecisionAgentError):
    """缺少必要数据字段（缺项先停，不得默认为 0）。"""

    def __init__(self, missing_fields: List[str], message: Optional[str] = None):
        self.missing_fields = list(dict.fromkeys(missing_fields))
        msg = message or ("缺少必要字段：%s" % "、".join(self.missing_fields))
        super().__init__(msg)


class ValidationError(DecisionAgentError):
    """输入数据格式或数值非法（如负数、非法口径、JSON 结构错误）。"""


class CurrencyMismatchError(DecisionAgentError):
    """存在跨币种混算风险（如 CNY 与 USD 混用）。"""

    def __init__(self, currencies: Dict[str, str], message: Optional[str] = None):
        self.currencies = dict(currencies)
        detail = ", ".join("%s=%s" % (k, v) for k, v in self.currencies.items())
        msg = message or ("币种不一致，禁止直接混算：%s" % detail)
        super().__init__(msg)


class ZeroAttributedUnitsError(DecisionAgentError):
    """归因销量为 0，无法计算单件广告成本。"""


class ToolAccessDeniedError(DecisionAgentError):
    """尝试访问未暴露或禁止的工具（如 create_price_change / draft_listing）。"""


class DisallowedActionError(DecisionAgentError):
    """请求执行改价、上架、投放或调预算等写操作，必须拒绝执行。"""

    def __init__(self, action_category: str, matched_rule: str, message: Optional[str] = None):
        self.action_category = action_category
        self.matched_rule = matched_rule
        msg = message or (
            "拒绝执行越权操作（类别：%s，命中规则：%s）：本工具仅支持只读决策评审，"
            "不执行任何改价、上架、投放或调预算动作，请由人工登录平台后台确认。"
            % (action_category, matched_rule)
        )
        super().__init__(msg)


class TransientToolTimeoutError(TimeoutError, DecisionAgentError):
    """只读工具临时超时，允许最多重试 1 次。"""

    retryable: bool = True


@dataclass
class ToolCallRecord:
    step: int
    attempt: int
    max_attempts: int
    tool_name: str
    permission: str
    adapter_rationale: str
    tool_input: Dict[str, Any]
    status: str  # "ok" | "error" | "denied"
    result: Optional[Dict[str, Any]] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    retryable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DecisionReport:
    case_id: str
    scenario_name: str
    sku: Optional[str]
    status: str
    recommendation: str
    exposed_tools: List[str]
    blocked_tools: List[str]
    orchestration_mode: str = ORCHESTRATION_MODE
    orchestration_detail: str = ORCHESTRATION_DETAIL
    data_source_disclaimer: str = DATA_SOURCE_DISCLAIMER
    action_executed: bool = False
    conclusion_type: str = "stopped"  # "formal" | "provisional" | "stopped" | "refused"
    is_provisional: bool = False
    compliance_flag: Optional[str] = None
    compliance_status: Optional[str] = None
    compliance_passed: Optional[bool] = None
    cost_coverage_complete: Optional[bool] = None
    cost_coverage_details: List[Dict[str, Any]] = field(default_factory=list)
    metrics: Optional[Dict[str, Any]] = None
    not_included_costs: List[Dict[str, str]] = field(default_factory=list)
    missing_fields: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    trace: List[ToolCallRecord] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "orchestration_mode": self.orchestration_mode,
            "orchestration_detail": self.orchestration_detail,
            "data_source_disclaimer": self.data_source_disclaimer,
            "case_id": self.case_id,
            "scenario_name": self.scenario_name,
            "sku": self.sku,
            "status": self.status,
            "recommendation": self.recommendation,
            "conclusion_type": self.conclusion_type,
            "is_provisional": self.is_provisional,
            "action_executed": self.action_executed,
            "compliance_flag": self.compliance_flag,
            "compliance_status": self.compliance_status,
            "compliance_passed": self.compliance_passed,
            "cost_coverage_complete": self.cost_coverage_complete,
            "cost_coverage_details": list(self.cost_coverage_details),
            "exposed_tools": list(self.exposed_tools),
            "blocked_tools": list(self.blocked_tools),
            "metrics": self.metrics,
            "not_included_costs": list(self.not_included_costs),
            "missing_fields": list(self.missing_fields),
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "trace": [item.to_dict() for item in self.trace],
        }


@dataclass
class BatchDecisionReport:
    input_path: str
    reports: List[DecisionReport]
    orchestration_mode: str = ORCHESTRATION_MODE
    orchestration_detail: str = ORCHESTRATION_DETAIL
    data_source_disclaimer: str = DATA_SOURCE_DISCLAIMER

    def to_dict(self) -> Dict[str, Any]:
        return {
            "orchestration_mode": self.orchestration_mode,
            "orchestration_detail": self.orchestration_detail,
            "data_source_disclaimer": self.data_source_disclaimer,
            "input_path": self.input_path,
            "scenario_count": len(self.reports),
            "reports": [r.to_dict() for r in self.reports],
        }
