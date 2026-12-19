# Ops Copilot · 跨境选品与定价

[打开定价面板](https://fuzzylogic112.github.io/crossborder-ops-copilot/) · [使用手册](USAGE.md) · [计算模型](#评分与利润模型)

**试算一件旅行收纳包。** 点击页首的虚构商品按钮，载入采购价 32 元、包装 3 元、重量 0.35 kg、售价 129 元。将重量改为 0.6 kg，观察保本价和贡献利润变化。示例沿用当前平台、市场与类目，费率需自行核对。

[![虚构商品定价、贡献利润及费用构成](pricing.png)](https://fuzzylogic112.github.io/crossborder-ops-copilot/)

## 项目范围

跨境电商运营决策支持工具。输入候选商品与竞品快照 CSV，输出六维度选品评分、贡献利润测算、广告成本上升小批量试单决策（离线 MVP）、快照变化日报和 Listing 策略草稿；CLI、MCP Server 与本地面板共用同一套逻辑。核心评分、利润、决策 Agent、比对、报告与 MCP 命令设计为离线运行，无需账号和 API Key；只有前置采集公开榜单时需要联网。

这是个人项目，不是店铺运营系统。本项目不接入真实店铺，不自动改价、上架、投放广告或发送消息，也不代表真实 GMV、店铺业绩或投放结果。所有平台动作都须人工审核后手动执行。

**AI 辅助披露：本项目代码由 Codex / Claude Code 等 AI 编码工具辅助生成；需求拆解、数据结构与业务逻辑设计由作者完成，作者负责测试与验收。**

**数据分类：**平台佣金与支付费率来自第三方整理的公开费率页，来源链接按平台分组写在 `data/platforms.yaml` 文件头注释中，检索日期为 2026-09-10 与 2026-09-12；这不是逐字段核对过的官方费率，权威口径以各平台官方后台为准。退货率是估算值，头程物流费率是估算占位值。仓库当前不附带 `data/real/`、竞品快照 CSV 或历史快照数据库，`data/products.csv` 与 `data/suppliers.csv` 只有表头、是空模板；下文带日期的竞品文件和 SKU 都是使用者自行准备或在本机生成后的输入示例，不应理解为仓库内现成的真实或虚构数据集。`tests/fixtures/` 下仅存放供自动化测试与离线决策 CLI 复现使用的虚构样例夹具。详见 [`USAGE.md` 的「数据可靠性分级」](USAGE.md#数据可靠性分级)。

## 广告成本决策 Agent（离线 MVP）

聚焦单一运营问题：**同一款商品的广告成本上升后，还值得继续小批量测试吗？**

![广告成本上升离线决策 Agent 运行效果](ad_decision_demo.png)

```bash
# 直接运行内置虚构美元样例（无需 API Key，不依赖 pandas）
python cli.py ad-decision --input tests/fixtures/ad_decision/usd_ad_cost_rise_compare.json
```

| 虚构样例（`tests/fixtures/ad_decision/`） | 口径与核心计算 | 结论性质 | 最终建议 |
|---|---|---|---|
| `usd_ad_cost_rise_compare.json`（$120） | 广告前 $12 − 单件广告 $6（$120/20）= $6 ≥ $4 | 正式结论 | `可进入人工试单评审` |
| `usd_ad_cost_rise_compare.json`（$180） | 广告前 $12 − 单件广告 $9（$180/20）= $3 < $4 | 正式结论 | `暂停并复核` |
| `fixture_profit_tool_cny.json`（¥200） | 复用 `calculate_unit_profit_tool` 得 ¥25.64，缺 5 项下游成本 | 暂算结论 | `待补成本`（绝不默认按 0 放行） |
| `fixture_profit_tool_cny_complete.json`（¥80） | 补齐适用下游成本 ¥6 + 确认按单固定费不适用 → ¥15.64 ≥ ¥15 | 正式结论 | `可进入人工试单评审` |
| `compliance_gate_cases.json` | 利润达标但商品为 `banned` / `review_needed` | 正式 / 暂算 | `停止` / `待人工合规复核` |
| `cny_relabel_usd_blocked.json` | 把固定 CNY 的 `TRAVEL-001` 夹具重标 USD | 已中止 | `币种不一致` 拦截 |

- **离线编排声明**：输出明确标注「模拟模型编排」，使用本地确定性适配器选择只读工具，全部数值核算、币种核对、成本覆盖与合规门禁由本地 Python 代码执行；**离线回放不代表真实在线大模型 Agent 已验证**。
- **权限与安全边界**：仅向 Agent 暴露 3 个只读工具（`load_decision_case` / `get_unit_profit` / `evaluate_ad_cost_decision`），**不暴露** `create_price_change` 与 `draft_listing`；缺失字段先停、归因销量为 0 不除零、只读工具临时超时最多重试 1 次、任何改价/上架/投放/调预算请求一律拒绝（`action_executed = false`）。详细用法见 [`USAGE.md` 第 1.6 节](USAGE.md#16-广告成本上升决策-agent离线-mvp--模拟模型编排)。

## 文档

| 文档 | 内容 |
|---|---|
| [`USAGE.md`](USAGE.md) | 完整参考：8 步流程、参数、公式、数据可靠性分级、FAQ |
| [`skills/README.md`](skills/README.md) | 4 个运营 SOP：选品初筛 / 跟价决策 / Listing 文案 / 产品图 |

## 在线演示与本地运行

在线静态版：https://fuzzylogic112.github.io/crossborder-ops-copilot/（当前为空数据状态，需使用者自行输入或导入；静态页面不能抓取竞品数据）

| 功能 | 在线版 | 本机运行 |
|---|---|---|
| 定价计算器 | 是 | 是 |
| 选品评分与硬性淘汰可视化 | 是 | 是 |
| Listing 三层 Prompt 生成 | 是 | 是 |
| 供应商比价 | 浏览器内计算 | 可落盘、可写回采购价 |
| 浏览器本地存储 / 自建数据库推送 | 是 | 是 |
| 取得真实竞品公开数据 | 否 | 是（须遵守下文边界） |
| 每日工作流、快照入库、跨快照对比 | 否 | 是 |
| CLI / MCP Server | 否 | 是 |

在线页面受浏览器同源策略（CORS）和本地网络访问限制约束，不能直接请求 Amazon 等站点，也不能连接本机 `serve.py`。完整链路须在本机运行：

```bash
git clone https://github.com/FuzzyLogic112/crossborder-ops-copilot
cd crossborder-ops-copilot
pip install pandas openpyxl pyyaml
python serve.py --open        # 打开 http://127.0.0.1:8911
```

## 安装

```bash
# 运行依赖（pandas 仅 CLI 需要；mcp / anyio 供 MCP Server）
pip install pandas openpyxl pyyaml mcp anyio

# 测试依赖（版本锁定，不含 pandas）
python -m pip install -r requirements-test.txt

# 仅前置采集公开竞品数据时需要
pip install playwright
python -m playwright install chromium
```

## 命令

以下竞品 CSV 路径均为输入示例，运行前须按 `USAGE.md` 自行准备，或先用前置工具在本机生成；仓库当前不附带这些快照文件。

```bash
# 导入竞品快照 CSV 到本地 SQLite 历史库
python cli.py ingest --input data/competitors_2026-09-10.csv --snapshot-date 2026-09-10
python cli.py ingest --input data/competitors_2026-09-11.csv --snapshot-date 2026-09-11

# 六维度评分与硬性淘汰，导出 Excel 报告
python cli.py score-products --scenario standard

# 单个 SKU 的贡献利润、保本价、建议定价与广告盈亏平衡 ROAS
python cli.py profit --sku <你在 data/products.csv 中填写的 SKU> --scenario conservative

# 比较两次竞品快照，生成变化日报
python cli.py monitor --from data/competitors_2026-09-10.csv --to data/competitors_2026-09-11.csv

# 公开榜单数据：先在 amzrank 项目采集，再转换并入库
python cli.py import-amzrank --collected-date 2026-09-11
python cli.py ingest --input data/real/competitors_real.csv --snapshot-date 2026-09-11

# 手动触发的日常工作流：导入 -> 比对 -> 评分摘要 -> 落盘报告
python automation/daily_workflow.py --input data/competitors_2026-09-11.csv --date 2026-09-11 --prev-date 2026-09-10

# 广告成本上升小批量试单决策 Agent（离线 MVP · 模拟模型编排，开箱可跑内置虚构夹具）
python cli.py ad-decision --input tests/fixtures/ad_decision/usd_ad_cost_rise_compare.json
python cli.py ad-decision --input tests/fixtures/ad_decision/fixture_profit_tool_cny.json --format json

# 本地 MCP Server（stdio）
python mcp_server/server.py

# 测试
python -m pytest -q
```

测试验证：
- 2026-12-13（`main` 基线）：`tests/` 下 10 个 `test_*.py` 文件，123 passed（[GitHub Actions Tests #1](https://github.com/FuzzyLogic112/crossborder-ops-copilot/actions/runs/49069531489)）。
- 2026-12-19（离线决策 Agent MVP）：新增 `tests/test_decision_agent.py`（55 个回归用例），共 11 个 `test_*.py` 文件、**178 passed**（0 failed / skipped / errors），已于 Ubuntu / Python 3.12 GitHub Actions 验证通过；后续状态以 Actions 为准。

## MCP 工具

| 工具 | 审批级别 |
|---|---|
| `get_competitor_snapshot` / `score_product` / `calculate_unit_profit` / `build_weekly_report` | 只读 |
| `draft_listing` | 只出策略骨架，人工审核后才可使用 |
| `create_price_change` | 禁止自动执行；只计算利润影响，不接入真实店铺 |

Agent 编排规则见 `mcp_server/agent_policy.md`：报告数字必须来自工具返回结果，不得自行编造，也不得暗示自动改价、上架、投放或发消息已经执行。

## 定时运行

`automation/daily_workflow.py` 不自行调度，也不注册系统任务。使用者如需定时运行，须自行确认路径、日期参数和系统计划任务；本项目不会代为修改系统设置。

## 目录结构

```text
crossborder-ops-copilot/
  data/              平台与物流费率等配置、输入目录；快照与数据库由使用者在本机准备或生成
  src/               评分器、利润计算器、竞品监控、数据导入与离线决策 Agent（src/decision_agent/）
  adapters/          数据源适配层（amzrank -> 标准竞品快照格式）
  skills/            4 个运营 SOP
  （reports/ 等输出目录由运行生成，仓库当前不附带）
  tests/             178 个用例（含 tests/fixtures/ad_decision/ 离线决策虚构夹具）
  cli.py             命令行入口（含 ad-decision 子命令）
```

## 评分与利润模型

六维度：需求稳定性 25 + 竞争缺口 20 + 贡献利润 20 + 物流履约 15 + 合规与侵权风险 10 + 内容展示空间 10 = 100。`compliance_flag = banned` 或贡献利润不大于 0 的商品直接淘汰，不参与总分排序。

```text
贡献利润（演示） = 售价 - 采购 - 包装 - 头程物流（估算） - 平台佣金 - 支付手续费 - 退款准备金
```

示例按统一的人民币（CNY/件）录入，核心利润计算不会自动换汇或检查混币。结果不含尾程／平台履约（如 FBA）、仓储、退货物流及按单固定费用，仅用于展示计算流程，不能作为真实报价或实际利润。

## 数据与合规边界

- 平台佣金与支付费率来自第三方整理的公开费率页，来源与 2026-09-10、2026-09-12 检索日期见 `data/platforms.yaml`；检索日不是费率生效日。随仓 eBay 保留 10.8% 作为未核实的演示占位，不使用旧注释的 13% 代替；真实费率和固定费以目标站点、类目和店铺套餐的官方说明为准。
- 退货率是估算值；`data/logistics_rates.yaml` 只有 10 个市场的头程估算占位值，未写币种、来源和日期，也没有单独的尾程费率表。采购成本、重量、物流报价和真实退货率须来自供应商报价与自有订单，使用前先统一币种。
- 仓库当前不附带 `data/real/` 或竞品快照；如在本机生成真实公开快照，应与虚构演示数据分开存放，虚构数据不能当作真实结论。
- 数据获取只限公开且允许访问的页面、官方 API、已授权账户导出或合法工具导出，并须遵守站点条款、robots 和频率限制。遇到登录、验证码、访问限制或条款不允许时，必须停止自动访问，改用手工或授权导出；不得绕过限制。
- Listing 质检规则整理自公开常见风险类型，不是平台官方违禁词库，发布前须人工核对目标平台最新政策。
- 不自动改价、上架、投放广告或发送客户/达人消息。

## License

MIT，见 [`LICENSE`](LICENSE)。

---
[查看跨境电商项目集](https://github.com/FuzzyLogic112) · [体验运营工作台](https://fuzzylogic112.github.io/xborder-workbench-demo/)
