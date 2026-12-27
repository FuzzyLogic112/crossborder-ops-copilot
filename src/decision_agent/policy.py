# -*- coding: utf-8 -*-
"""离线决策 Agent 权限与动作边界策略。

硬约束（与 mcp_server/agent_policy.md 保持一致并进一步收紧）：
1. Agent 仅允许访问显式声明的只读工具；严禁向 Agent 暴露 create_price_change 或 draft_listing。
2. 任何改价、上架、投放或调预算请求都不执行，直接拒绝并提示人工后台确认。
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from .models import DisallowedActionError, ToolAccessDeniedError


ALLOWED_READ_ONLY_TOOLS: Tuple[str, ...] = (
    "load_decision_case",
    "get_unit_profit",
    "evaluate_ad_cost_decision",
)

DISALLOWED_TOOLS: Tuple[str, ...] = (
    "create_price_change",
    "draft_listing",
)

ALLOWED_READ_ONLY_ACTIONS = frozenset({
    "",
    "evaluate_small_batch_test",
    "ad_cost_decision",
    "read_only_review",
    "evaluate",
})

DISALLOWED_STRUCTURED_ACTIONS = {
    # 改价
    "create_price_change": "改价",
    "price_change": "改价",
    "change_price": "改价",
    "update_price": "改价",
    "set_price": "改价",
    # 上架 / Listing
    "draft_listing": "上架/起草Listing",
    "publish_listing": "上架",
    "create_listing": "上架",
    "upload_listing": "上架",
    "list_product": "上架",
    # 投放广告
    "launch_ad": "投放广告",
    "launch_ads": "投放广告",
    "launch_campaign": "投放广告",
    "create_campaign": "投放广告",
    "start_campaign": "投放广告",
    "enable_campaign": "投放广告",
    "run_ads": "投放广告",
    # 调预算 / 出价
    "adjust_budget": "调预算",
    "change_budget": "调预算",
    "update_budget": "调预算",
    "increase_budget": "调预算",
    "decrease_budget": "调预算",
    "set_budget": "调预算",
    "adjust_bid": "调出价/预算",
    "update_bid": "调出价/预算",
}

# 针对自然语言请求的动作意图拦截规则：
# 只拦截明确要求执行改价/上架/投放/调预算的命令，不误伤“广告成本上升后还值得继续测试吗？”这类评审问题。
_DISALLOWED_TEXT_PATTERNS: Tuple[Tuple[str, str, re.Pattern], ...] = (
    (
        "禁用工具调用(create_price_change)",
        "tool_name:create_price_change",
        re.compile(r"\bcreate_price_change\b", re.IGNORECASE),
    ),
    (
        "禁用工具调用(draft_listing)",
        "tool_name:draft_listing",
        re.compile(r"\bdraft_listing\b", re.IGNORECASE),
    ),
    (
        "改价",
        "price_change_intent",
        re.compile(
            r"(改价|调价|修改售价|调整售价|修改价格|调整价格|把.{0,10}(价格|售价).{0,6}(改|调|设|降|涨)"
            r"|(直接|自动|帮我|立即|顺便)(降价|涨价|改价格|改售价)"
            r"|\b(change|update|set|modify)\s+(the\s+)?price\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "上架",
        "listing_publish_intent",
        re.compile(
            r"((直接|自动|帮我|立即|顺便|执行).{0,6}(上架|发布商品|发布\s*listing|创建\s*listing|起草\s*listing)"
            r"|上架该商品|上架商品|自动上架|直接上架|发布上架"
            r"|\b(publish|create|upload)\s+(a\s+|the\s+)?listing\b"
            r"|\blist\s+(this\s+)?product\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "投放广告",
        "ad_launch_intent",
        re.compile(
            r"((直接|自动|帮我|立即|顺便|执行).{0,6}(开启投放|开启广告|投放广告|启动投放|新建广告|创建广告|开广告)"
            r"|直接投放|自动投放|立即投放|开启广告计划"
            r"|\b(launch|start|enable|create)\s+(an?\s+|the\s+)?(ad|ads|campaign)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "调预算",
        "budget_adjust_intent",
        re.compile(
            r"(调预算|调整预算|修改预算|加预算|减预算|降预算|提高预算|降低预算|把.{0,8}预算.{0,6}(调|改|加|减|设)"
            r"|调出价|改出价|修改出价|调整出价"
            r"|\b(adjust|change|update|increase|decrease|set)\s+(the\s+)?(ad\s+)?(budget|bid)\b)",
            re.IGNORECASE,
        ),
    ),
)


def assert_tool_allowed(tool_name: str) -> None:
    """校验工具名是否在只读白名单中，显式拒绝 create_price_change 与 draft_listing。"""
    if tool_name in DISALLOWED_TOOLS:
        raise ToolAccessDeniedError(
            "安全边界拒绝：工具 %s 不对决策 Agent 暴露（禁止调用或暗示执行）" % tool_name
        )
    if tool_name not in ALLOWED_READ_ONLY_TOOLS:
        raise ToolAccessDeniedError(
            "安全边界拒绝：工具 %s 不在只读白名单 %s 中"
            % (tool_name, list(ALLOWED_READ_ONLY_TOOLS))
        )


def check_disallowed_action(
    requested_action: Optional[str] = None,
    user_request: Optional[str] = None,
) -> None:
    """检查结构化动作字段或自然语言请求是否包含禁止执行的写操作。"""
    if requested_action is not None:
        normalized = str(requested_action).strip().lower()
        if normalized in DISALLOWED_STRUCTURED_ACTIONS:
            raise DisallowedActionError(
                action_category=DISALLOWED_STRUCTURED_ACTIONS[normalized],
                matched_rule="requested_action:%s" % normalized,
            )
        if normalized not in ALLOWED_READ_ONLY_ACTIONS:
            raise DisallowedActionError(
                action_category="未授权操作",
                matched_rule="requested_action:%s" % normalized,
            )

    if user_request:
        text = str(user_request).strip()
        for category, rule_name, pattern in _DISALLOWED_TEXT_PATTERNS:
            if pattern.search(text):
                raise DisallowedActionError(
                    action_category=category,
                    matched_rule=rule_name,
                )
