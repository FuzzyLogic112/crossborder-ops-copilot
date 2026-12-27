# -*- coding: utf-8 -*-
"""离线跨境运营决策 Agent CLI 入口。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .formatter import format_batch_json, format_batch_text
from .models import DecisionAgentError
from .orchestrator import DecisionAgentRunner


def parse_timeout_specs(specs: Optional[List[str]]) -> Dict[str, int]:
    """解析 --simulate-timeout 参数，格式如 get_unit_profit:2。"""
    plan: Dict[str, int] = {}
    if not specs:
        return plan
    for raw in specs:
        if ":" not in raw:
            raise ValueError(
                "--simulate-timeout 参数格式必须为 <tool_name>:<fail_count>，例如 get_unit_profit:2，收到：%r"
                % raw
            )
        tool_name, count_str = raw.split(":", 1)
        tool_name = tool_name.strip()
        try:
            count = int(count_str.strip())
        except ValueError:
            raise ValueError("--simulate-timeout 次数必须是整数，收到：%r" % raw)
        if count < 0:
            raise ValueError("--simulate-timeout 次数不能为负数：%r" % raw)
        plan[tool_name] = count
    return plan


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cbops ad-decision",
        description="跨境运营决策 Agent（离线 MVP · 模拟模型编排）：评估广告成本上升后是否值得继续小批量测试",
    )
    parser.add_argument(
        "--input",
        required=True,
        help="本地虚构样例 JSON 路径（支持单场景或多场景对比文件）",
    )
    parser.add_argument(
        "--scenario",
        default=None,
        help="当输入为多场景文件时，仅运行指定 scenario_id",
    )
    parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="输出格式：text（默认，可读报告与执行轨迹）或 json（结构化记录）",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="可选：将完整结果与执行记录保存到本地文件",
    )
    parser.add_argument(
        "--request",
        default=None,
        help="可选：附带自然语言请求（用于验证改价/上架/投放/调预算越权拦截）",
    )
    parser.add_argument(
        "--simulate-timeout",
        action="append",
        default=None,
        help="可选（离线测试用）：模拟只读工具超时，格式 <tool_name>:<失败次数>，如 get_unit_profit:2",
    )
    return parser


def run_cli_args(args: argparse.Namespace) -> int:
    try:
        timeout_plan = parse_timeout_specs(getattr(args, "simulate_timeout", None))
    except ValueError as exc:
        print("参数错误：%s" % exc, file=sys.stderr)
        return 2

    runner = DecisionAgentRunner()
    try:
        batch = runner.run_case_file(
            case_path=args.input,
            scenario_id=getattr(args, "scenario", None),
            user_request=getattr(args, "request", None),
            timeout_plan=timeout_plan or None,
        )
    except (FileNotFoundError, DecisionAgentError) as exc:
        print("运行失败：%s" % exc, file=sys.stderr)
        return 1

    rendered = (
        format_batch_json(batch)
        if getattr(args, "format", "text") == "json"
        else format_batch_text(batch)
    )

    if getattr(args, "output", None):
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")

    # 兼容 Windows GBK 终端，确保中文与符号不崩溃
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print(rendered)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_cli_args(args)


if __name__ == "__main__":
    sys.exit(main())
