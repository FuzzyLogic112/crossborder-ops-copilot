# 使用指南 · Usage Guide

`crossborder-ops-copilot` 的完整使用文档。这套工具有 **5 种用法**，从简单到复杂：

| 用法 | 适合谁 | 需要 AI 吗 |
|---|---|---|
| 1️⃣ 命令行 CLI | 所有人；涉及商品/竞品的命令需先自备数据（见 1.5） | ❌ 不需要 |
| 2️⃣ Listing 生成 Skill | 要写多平台产品文案的人 | ✅ 需要 Claude / ChatGPT 等 |
| 3️⃣ MCP Server | 想用自然语言驱动工具的人 | ✅ 需要支持 MCP 的客户端 |
| 4️⃣ 自动化工作流 | 想每天自动出日报的人 | ❌ 不需要 |
| 4️⃣.5 供应商比价 | 要在多个供货平台间选货源的人 | ❌ 不需要 |

**可以只用其中一种，互不依赖。** 建议从 1️⃣ 开始。

面板流程顺序（抓取仅本地运行可用；仓库当前不附带竞品数据、竞品为空，须使用者自行准备）。**面板的 Tab 顺序就是这个流程顺序**：

```
① 抓取数据 → ② 竞品数据 → ③ 选品工作台 → ④ 供应商比价
→ ⑤ 选品评分 → ⑥ 定价计算器 → ⑦ 文案生成 → ⑧ 变化监控
额外：配置 | 数据存储 | 说明
```

## 数据可靠性分级

**用之前必须知道哪些数是什么来源、哪些是占位值。** 这个分级在代码注释和面板界面上都标了。

| 数据 | 可靠性 | 说明 |
|---|---|---|
| **竞品数据**（价格/评分/评价数/排名） | ⚠️ **仓库未附带** | 须使用者自行采集或准备（例如从 Amazon 公开 Best Sellers 榜单页，用自有工具 amzrank，Playwright，3 秒间隔），并遵守下文合规边界 |
| **平台佣金率 / 支付费率** | ⚠️ **第三方整理／演示** | 2026-09-10、2026-09-12 为第三方资料检索日，不是官方费率生效日；来源见 `data/platforms.yaml`。随仓 eBay 的 10.8% 为未核实的演示占位，不是已核费率。 |
| **类目 slug 可用性** | ⚠️ **作者自述** | 作者自述曾打开榜单页数商品卡片验证（美国站 20 个可用 / 7 个不可用）；日期与证据未随仓库提供，使用前请自行复核 |
| **退货率** `return_rate` | ⚠️ **估算占位值** | 无真实订单依据；平台不公布，只能用自己店铺历史订单统计后替换 |
| **物流费率** | ⚠️ **估算占位值** | 只有 10 个市场的头程估算，未写币种、来源和日期，也没有单独的尾程费率表；货代一对一议价、不公开挂牌，需向货代索取 rate card 后替换，使用前先统一币种 |
| **汇率** | ⚠️ **占位量级** | 不是实时汇率，用前须自行核实当日汇率 |
| **供应商报价** | ⚠️ **人工录入** | 工具不抓供货平台，原因见「为什么不自动抓取供货平台」 |
| `data/products.csv` / `data/suppliers.csv` 与竞品快照 | ⚠️ **空模板 / 未附带** | 前两者只有表头、是空模板；仓库未附带 `competitors_*.csv`，须使用者自备数据 |

**任何情况下都不代表真实店铺业绩、真实 GMV 或真实投放结果。**

### 两个已知的模型局限

**① 真实订单可能另有固定费。** eBay、Etsy 等平台可能按单或按 listing 另收固定费，真实口径请查适用的官方费表。
本模型只用输入售价乘配置比例，不计按单固定费，也不含真实 eBay 计费基数可能包含的买家运费、税费等。

**② 采购成本、重量、退货率抓不到。** 那是供应链与店铺自有数据，
只能靠供应商报价和历史订单填入。

### 整理时的一条费率记录（未核实）

以下为 2026-09 第三方整理时的记录，未逐字段核实官方口径，不应直接引用：
**Shopee 跨境比本地贵一倍多**：本地 2–8%，但新加坡跨境约 14%、马来西亚 18.36%，
且 2026-02 起新马泰越**再加 5% 技术服务费**。
已按该整理记录单独建配置项（`shopee_crossborder_sg` 19%、`shopee_crossborder_my` 23.4%）；使用前须查官方后台。

## 全部可自定义，不需要改代码

平台、市场、站点三类清单都在 `data/*.yaml`，本地面板「配置」页可直接编辑，
**本地保存即刻生效，无需重启**（配置保存仅本地，在线静态版不能保存配置）。写坏了会自动回滚。

| 配置 | 文件 | 已内置 |
|---|---|---|
| 销售平台费率 | `data/platforms.yaml` | **16 个**：Amazon（标准/电子/服饰）、TikTok Shop（常规/新卖家）、独立站（Stripe/PayPal）、eBay、Walmart（常规/低费率）、Etsy、Temu、Shopee（本地/新加坡跨境/马来跨境）、Lazada（第三方整理，见上；eBay 尚未确定） |
| 目的市场物流 | `data/logistics_rates.yaml` | **10 个市场的头程估算占位值**（未写币种、来源和日期，无单独尾程费率表）：US / EU / SEA / UK / JP / CA / AU / MX / BR / ME |
| 抓取站点 | `data/sites.yaml` | **4 个已配置**（us / jp / uk / de；已配置不等于当前可抓）+ 5 个已列出待启用 |
| 类目 slug | 不需配置 | **本来就自由填**，只校验格式不限取值 |

---

# 0. 安装

```bash
git clone <this-repo>
cd crossborder-ops-copilot
pip install pandas openpyxl pyyaml
```

想用 MCP（用法 3️⃣）再额外装：

```bash
pip install mcp anyio
```

验证测试（测试依赖版本锁定，不含仅 CLI 需要的 pandas）：

```bash
python -m pip install -r requirements-test.txt
python -m pytest -q
```

2026-12-13 本地 Linux、Python 3.12.3 与 [GitHub Actions 首跑 Tests #1](https://github.com/FuzzyLogic112/crossborder-ops-copilot/actions/runs/49069531489) 均为 123 passed；CI 在 push 到 `main` 或提交 pull request 时，于 Ubuntu、Python 3.12 下从仓库根目录运行 `python -m pytest -q`，后续状态以 Actions 为准。**核心评分、利润、比对与报告命令设计为离线运行，不需要注册任何账号、不需要 API Key**；前置采集公开榜单时需要联网，涉及商品/竞品的命令须先自备数据。

---

# 1️⃣ 命令行 CLI（最基础，推荐先用这个）

## 1.1 选品评分

给一批候选商品打分排序，并自动淘汰不该做的品。运行前须先在 `data/products.csv` 填入自己的商品（仓库当前只有表头、是空模板，字段见 1.5）。

```bash
python cli.py score-products --scenario standard
```

输出一张表 + 一个 Excel 文件（`reports/product_scores.xlsx`；`reports/` 由运行在本地生成，仓库未附带）。

**六维度评分模型**（总分 100）：

| 维度 | 权重 | 含义 |
|---|---|---|
| 需求稳定性 | 25 | 需求是否持续，而非一次性话题 |
| 竞争缺口 | 20 | 是否有可切入的差异化空间 |
| 贡献利润 | 20 | 由系统按配置费率（第三方整理）与退货/物流等估算值计算，不是已核实的客观项 |
| 物流履约 | 15 | 体积重量、时效、破损风险 |
| 合规与侵权风险 | 10 | 商标、专利、平台禁限售 |
| 内容展示空间 | 10 | 是否方便拍图拍视频 |

**硬性淘汰规则**（不等总分算完，直接出局）：
- `compliance_flag = banned`（禁限售 / 功效宣称风险）
- 贡献利润 ≤ 0（成本覆盖不了）

> ⚠️ 六项里只有「贡献利润」是系统算的，**另外四项需要你自己在 CSV 里打分**。
> 这个工具的定位是**把打分标准固定下来 + 按配置与估算测算利润 + 自动执行红线**，
> 不是替你做判断。

可选参数：

```bash
--scenario conservative   # 目标毛利 20%
--scenario standard       # 目标毛利 30%（默认）
--scenario aggressive     # 目标毛利 40%
--platform tiktok_shop | amazon_fba | amazon_fba_electronics | amazon_fba_apparel | independent_site | independent_site_paypal
--market US | EU | SEA
--input  自己的商品 CSV
--output 输出路径（.xlsx 或 .csv）
```

## 1.2 单品利润与定价测算

`<your-sku>` 换成你已在 `data/products.csv` 中自行添加的 SKU（仓库未附带示例商品）。

```bash
python cli.py profit --sku <your-sku> --platform tiktok_shop --scenario conservative
```

输出当前模型计入的费用：采购、包装、头程物流、平台佣金、支付手续费、退款准备金；另给出
**保本价、建议定价、贡献利润率、广告 Broke-even ROAS**。

想算「按某个具体售价能不能做」：

```bash
python cli.py profit --sku <your-sku> --price 59.9
```

**核心公式**：

```
固定成本 = 采购价 + 包装成本 + 头程物流
头程物流（估算） = 基础费 + 输入的计费重量（kg） × 每公斤费率
费率合计 = 平台佣金率 + 支付手续费率 + 退货准备金率

保本价   = 固定成本 ÷ (1 - 费率合计)
建议定价 = 固定成本 ÷ (1 - 费率合计 - 目标毛利率)
Broke-even ROAS = 1 ÷ 贡献利润率
```

金额统一折算为 CNY/件后录入；利润模块不自动换汇，不单计尾程／平台履约、仓储、退货物流和按单固定费。

> 💡 注意保本价是**除以** `(1 - 费率)`，不是乘以 `(1 + 费率)`——
> 因为本模型用输入售价乘以配置比例，不是按成本计算。真实平台的收费基数可能不同。
> 把成本直接乘以（1 + 费率）会低估本模型中的保本价。

## 1.3 竞品变化监控

比较两份竞品快照，输出变化日报。前提：两份竞品快照须使用者自行准备或在本机生成（仓库未附带 `competitors_*.csv`，下文带日期的路径只是输入示例；`reports/` 由运行在本地生成）：

```bash
python cli.py monitor --from data/competitors_2026-09-10.csv \
                      --to   data/competitors_2026-09-11.csv \
                      --output reports/change.md
```

能识别：降价 / 涨价 / 新品上榜 / 下架 / 促销变化 / 评分变化，
每类配一条规则化建议（观察 / 测试 / 立即处理）。

> ⚠️ **两份快照必须覆盖相同范围**（同类目、同页数）。
> 如果范围不同，多出来的商品会被误判成「新品上榜」。
> 工具会自动只在共同区间内比对并在报告顶部警告，但那部分数据等于白抓了。

## 1.4 历史数据入库

```bash
python cli.py ingest --input data/competitors_2026-09-10.csv --snapshot-date 2026-09-10
```

输入 CSV 须使用者自行准备或在本机生成（仓库未附带）。写入本地 SQLite（`data/history.db`，本地生成、仓库未附带）。主键是 `(日期, 平台, 商品ID)` 三列联合，
**同一天重复导入是覆盖而不是叠加**，方便纠错重跑。

比对时按平台和商品 ID 一起匹配。同日多个平台使用同一编号时，`get_competitor_snapshot` 会返回 `found=false`、`ambiguous=true` 和平台列表 `platforms`，请按平台核对原始快照。

## 1.5 接入你自己的数据

### 商品清单：`data/products.csv`

仓库当前只有表头、是空模板；以下为使用者自备数据的字段格式。

| 字段 | 含义 | 怎么填 |
|---|---|---|
| `sku` / `name` / `category` | 编号 / 名称 / 类目 | 类目要和 `platforms.yaml` 的退货率配置对得上 |
| `cost_price` / `packaging_cost` | 采购价 / 包装成本 | 数字 |
| `weight_kg` / `volume_l` | 计费重量 / 体积 | 影响物流成本 |
| `compliance_flag` | 合规标记 | `ok` / `review_needed` / `banned` |
| `demand_score` | 需求稳定性 | 0–25，**你自己判断打分** |
| `gap_score` | 竞争缺口 | 0–20 |
| `logistics_score` | 物流履约 | 0–15 |
| `content_score` | 内容展示空间 | 0–10 |
| `planned_price` | **计划售价** | 你自行核实后的参考售价 |

> ⚠️ `planned_price` 必须填**自行核实的参考价**，不要填「刚好达标」的价格。
> 否则所有商品的利润分都会是满分，评分失去区分能力。

### 竞品快照：`data/competitors_*.csv`

仓库当前不存在、未附带竞品快照；以下只是使用者自备或本地生成文件的格式。

必需字段：`platform, item_id, title, price, rating, review_count, promotion, url`

可选字段（会保留但不入库）：`rank, category, source, collected_date`

> 💡 编码用 **UTF-8**。如果是 Excel 导出的 CSV（带 BOM），工具已自动处理。

### 费率配置

- **`data/platforms.yaml`** — 平台佣金、支付手续费、分类目退货率
  ⚠️ 佣金与支付费率来自**第三方整理**，2026-09-10、2026-09-12 为检索日。随仓 eBay 的 10.8% 只用于演示，尚未按站点、类目与店铺套餐核实。
  🟡 退货率是**估算占位值**（无真实订单依据；平台不公布，只能用自己店铺历史订单统计）

- **`data/logistics_rates.yaml`** — 各市场头程物流费率
  🟡 **全是估算**：只有 10 个市场的头程估算占位值，未写币种、来源和日期，也没有单独的尾程费率表。货代报价一对一议价、不公开挂牌，
  请找货代要一份 rate card 后替换，**不需要改任何代码**

## 1.6 广告成本上升决策 Agent（离线 MVP · 模拟模型编排）

用于离线评估「同一款商品广告成本上升后，还值得继续小批量测试吗？」，输出可复算结论与完整只读工具调用轨迹（无需 API Key、无需 `pandas`、不接真实店铺或广告后台）。

```bash
# 1. 可手算美元对照样例（$120 通过 vs $180 暂停）
python cli.py ad-decision --input tests/fixtures/ad_decision/usd_ad_cost_rise_compare.json

# 2. 复用仓库现有利润工具（TRAVEL-001，固定 CNY）：缺下游成本 -> 暂算「待补成本」
python cli.py ad-decision --input tests/fixtures/ad_decision/fixture_profit_tool_cny.json

# 3. 成本覆盖完整 CNY 样例 -> 正式「可进入人工试单评审」
python cli.py ad-decision --input tests/fixtures/ad_decision/fixture_profit_tool_cny_complete.json

# 4. 其它边界演示：币种重标拦截 / 商品合规拦截 / 缺项先停 / 只读工具超时重试 1 次
python cli.py ad-decision --input tests/fixtures/ad_decision/cny_relabel_usd_blocked.json
python cli.py ad-decision --input tests/fixtures/ad_decision/compliance_gate_cases.json
python cli.py ad-decision --input tests/fixtures/ad_decision/missing_fields_case.json
python cli.py ad-decision --input tests/fixtures/ad_decision/tool_timeout_case.json
```

常用参数：
- `--scenario <scenario_id>`：多场景文件仅运行指定场景
- `--format text|json`：可读文本报告或结构化 JSON 记录（含 `conclusion_type`、`is_provisional`、`trace`）
- `--output <path>`：将报告保存到本地文件
- `--request "<text>"`：附带自然语言请求，校验改价/上架/投放/调预算写操作拦截
- `--simulate-timeout <tool>:<count>`：离线模拟只读工具超时（最多重试 1 次，仍失败转人工复核）

核心门禁规则：
1. **币种硬锁**：`profit_tool` 路径固定按 `CNY` 核算且不做换汇，拒绝重贴成 `USD` 等币种；`verified_sample` 保留美元样例支持。
2. **成本覆盖门禁**：尾程、FBA/履约、仓储、退货物流与按单固定费均不默认按 0 补全；已有来源覆盖的不重复扣，明确 `not_applicable` 可跳过，缺失或未确认时即使暂算达标也只能输出「待补成本」。
3. **合规优先于利润**：`compliance_flag = banned` 直接停止；`review_needed` 或缺失标记必须待人工合规复核，绝不把缺失合规写成已通过。
4. **只读隔离**：仅暴露 `load_decision_case` / `get_unit_profit` / `evaluate_ad_cost_decision`，不暴露 `create_price_change` / `draft_listing`，`action_executed` 始终为 `false`。

---

# 2️⃣ Listing 生成 Skill（需要 AI）

三层 Prompt 架构，为同一个产品生成多平台文案并做合规质检。

```
skills/listing/
  planning_layer.md      第 1 层 决策：产品信息 → 内容策略卡（JSON）
  execution_amazon.md    第 2 层 执行：策略卡 → 亚马逊标题 + 五点 + 后台关键词
  execution_shopify.md   第 2 层 执行：策略卡 → 独立站长文案 + SEO 元信息
  execution_tiktok.md    第 2 层 执行：策略卡 → TikTok 短标题 + 15 秒口播稿
  qa_layer.md            第 3 层 质检：扫合规风险 + 字数超限
```

## 用法 A：手动三轮（任何 AI 对话框都能用）

1. 复制 `planning_layer.md` 全文 → 粘到 AI 对话框 → 附上你的产品 JSON（格式见
   `examples/example_input.json`）→ 得到**内容策略卡**
2. 分别复制三个 `execution_*.md` → 各配上策略卡跑一次 → 得到三个平台的文案草稿
3. 复制 `qa_layer.md` → 把三份草稿一起贴上 → 得到风险提示 + 字数检查

参考结果见 `examples/example_output.md`。

## 用法 B：装成 Claude Code Skill（自动加载）

```bash
# macOS / Linux
cp -r skills/listing ~/.claude/skills/cross-border-listing

# Windows PowerShell
Copy-Item -Recurse skills\listing "$env:USERPROFILE\.claude\skills\cross-border-listing"
```

之后直接说「给这个产品生成三平台 Listing」，Claude Code 会自动加载这套 Prompt，
不用手动复制粘贴。

## 边界声明（重要）

- 质检层的规则**整理自公开可查的常见合规风险类型**（见 `data/common_risk_types.md`），
  **不是任何平台的官方违禁词库**。发布前必须人工核对目标平台最新政策。
- 执行层输出是**草稿**，不是可直接发布的文案。
- 决策层不会凭空新增卖点——它只对你输入的 `core_features` 排序。

---

# 3️⃣ MCP Server（需要支持 MCP 的客户端）

把 6 个业务函数暴露成 MCP 工具，让 AI 助手用自然语言驱动。

## 接入 Claude Code

项目自带 `.mcp.json`，在项目目录启动即可：

```bash
cd crossborder-ops-copilot
claude
```

首次会询问是否信任项目配置，同意后用 `/mcp` 确认 `crossborder-ops` 已连接。

先在 `data/products.csv` 自行添加商品后，然后就能直接问（`<your-sku>` 换成你填写的 SKU）：

> 「<your-sku> 在 tiktok_shop 和 amazon_fba 上的贡献利润分别是多少，哪个更值得做？」

它会自己调 `calculate_unit_profit` 两次再对比。

## 接入 Claude Desktop

编辑配置文件：
- Windows：`%APPDATA%\Claude\claude_desktop_config.json`
- macOS：`~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "crossborder-ops": {
      "command": "python",
      "args": ["/absolute/path/to/crossborder-ops-copilot/mcp_server/server.py"]
    }
  }
}
```

**Claude Desktop 必须用绝对路径。** 改完重启客户端。

## 手动启动（调试用）

```bash
python mcp_server/server.py
```

**会「卡住不动、没有任何输出」——这是正常的**，stdio 协议在等客户端连接。
`Ctrl+C` 退出。

## 6 个工具与审批分级

| 工具 | 作用 | 审批级别 |
|---|---|---|
| `get_competitor_snapshot` | 读取某日某竞品的标准化记录 | 只读 |
| `score_product` | 单品六维度评分 | 只读 |
| `calculate_unit_profit` | 单品利润明细 | 只读 |
| `build_weekly_report` | 生成周报事实摘要 | 只读 |
| `draft_listing` | 起草 Listing 策略骨架 | ⚠️ 需人工审核（**卖点字段刻意留空，不让 AI 编造产品特性**） |
| `create_price_change` | 改价建议与利润影响对比 | 🚫 **禁止自动执行** |

### 设计原则：能力上就不具备，而非靠开关控制

`create_price_change` 永远改不了价——**这个函数里根本没有调用任何店铺 API 的代码**。

**本项目不做**：自动改价、自动上架、自动投放广告、自动发送客户或达人消息。
这些永远需要人工在平台后台确认执行。Agent 编排规则见 `mcp_server/agent_policy.md`：
**报告里每个数字都必须来自工具返回结果，不得自行编造。**

---

# 4️⃣ 自动化工作流

一条命令跑完「导入 → 比对 → 评分摘要 → 落盘报告」。前提：输入的竞品 CSV 须使用者自行准备或在本机生成（仓库未附带，下文带日期的路径只是输入示例），商品数据亦须自备：

```bash
python automation/daily_workflow.py \
  --input data/competitors_2026-09-11.csv \
  --date 2026-09-11 \
  --prev-date 2026-09-10
```

产出在 `reports/daily_<date>.md`（`reports/` 与历史库均由运行在本地生成，仓库未附带）。

## 定时运行

脚本**本身不注册任何系统定时任务**（改系统设置需要你自己确认）。

Windows 任务计划程序：

```powershell
schtasks /create /tn "CrossBorderOpsDaily" /tr "python C:\path\to\automation\daily_workflow.py --input <今日CSV> --date <今日> --prev-date <昨日>" /sc daily /st 09:00
```

Linux / macOS crontab：

```
0 9 * * * cd /path/to/crossborder-ops-copilot && python automation/daily_workflow.py --input data/today.csv --date $(date +\%F) --prev-date $(date -d yesterday +\%F)
```

---

# 4.5 供应商比价：选出真正最便宜的货源

支持 1688、义乌购、阿里巴巴国际站、中国制造网、DHgate、拼多多、淘宝、速卖通、
线下档口、展会、工厂直联等渠道的报价录入与横向对比。

## ⚠️ 为什么不自动抓取供货平台

作者本地自述的结论（日期与证据未随仓库提供）：**抓不到，而且不该抓。**

| 平台 | 作者自述结果（真实浏览器，证据未随仓） |
|---|---|
| 1688 | 正文仅返回 97 字符，登录/验证墙 |
| 阿里巴巴国际站 | 89KB 页面但无价格，有登录墙 |
| AliExpress | 撞 `Sign in` 墙 |
| 义乌购 | 正文 236 字符，无价格 |
| DHgate | HTTP 403 直接拒绝 |
| 中国制造网 | HTTP 404（目录地址已变） |

更本质的原因：**B2B 采购价大量是「面议」——那本来就是谈出来的，不是挂出来的。**
而且项目边界规定：遇到登录墙、验证码、访问限制即停止自动访问。

所以报价靠**人工录入**或**平台自己的导出文件**导入。这也是真实采购的工作方式。

## 为什么不能直接比标价

以下 A/B 数字及后文场景数字均为构造示意算例，不是真实报价。

```
A：¥38/件 · MOQ 1000 · 不含税 · 不含运
B：¥42/件 · MOQ 100  · 含税   · 含运
```

直接比大小是错的。你只要 200 件时，**A 根本买不到**；就算被迫买 1000 件，
加上 13% 税和国内运费后，到仓成本可能比 B 更贵。

真正可比的是**到仓成本单价**：

```
到仓成本单价 = 适用阶梯单价（按需含税）+ （国内运费 + 打样费 + 模具费）÷ 实际采购量
实际采购量 = max(你的采购量, MOQ)
```

## 三步用法（面板「供应商比价」页）

报价保存与写回仅本地运行可用；在线静态页的保存/写回禁用。

1. **录入报价**：选候选品 → 逐条加报价（平台、供应商、标价、MOQ、阶梯价、
   是否含税含运、国内运费、打样费、模具费、交期、报价日期）
2. **比价**：填你的采购量，选「是否需要增值税专票」→ 点比价
3. **写回**：选中最优供应商 → 写入 `products.csv` 的 `cost_price` → 自动重算选品评分

同一批构造示意报价，结论会随场景翻转（构造示意算例，不是真实报价或实测结果）：

| 场景 | 最优 | 关键原因 |
|---|---|---|
| 300 件 + 要专票 | 深圳贸易商 ¥23.60 | 标价最低者因 MOQ 1000 被迫压货 + 加税，到仓 ¥24.30 |
| 300 件 + 不要专票 | 义乌购档口 ¥21.00 | 不加税后含运档口胜出 |
| 5000 件 + 要专票 | 义乌工厂 ¥19.66 | 量够了，阶梯价生效、一次性费用摊薄 |

**标价最低的那家在两个场景里都不是最优。** 这就是这个功能存在的理由。

## 会给出的警告

- MOQ 高于采购量 → 明确算出被迫多买几件、提示压货风险
- 报价不含税但你需要专票 → 计入增值税，并说明
- 报价不含税且不需要专票 → 提示「若要出口退税需重算」
- 标为不含运但运费填 0 → 提示到仓成本可能被低估
- 没填报价日期 → **报价会变，无日期的报价不能作为决策依据**
- 交期 > 30 天 → 提示断货与资金占用风险

## 关于 MOQ 不满足的报价

工具**不会悄悄剔除**它们——那可能仍是最优选择（只是要压货），
这个取舍应该留给人做。工具只负责把压货量算清楚并警告。

## 数据文件

`data/suppliers.csv` 当前只有表头、是空模板，字段见 `src/sourcing.py` 的 `QUOTE_COLUMNS`。
阶梯价格式：`1000:12.5;3000:11.2;10000:10.4`（起订量:单价，分号分隔）。

---

# 5. 接入你自己的抓取工具

`adapters/` 是数据源适配层。核心逻辑（`src/`）**不知道数据从哪来**，
所以换平台只需要新写一个 adapter。

## 现成的：amzrank 适配器

把抓取工具导出的 `.xlsx` 放进本地输入目录 `data/inbox/`（文件须使用者自行准备，仓库未附带抓取文件），然后：

```bash
python cli.py import-amzrank --collected-date 2026-09-11
```

自动取 `data/inbox/` 里**修改时间最新**的 xlsx（会跳过 Excel 的 `~$` 锁文件）。

也可以指定目录或文件：

```bash
export AMZRANK_OUT=/path/to/your/output      # 环境变量
python cli.py import-amzrank --input file.xlsx --collected-date 2026-09-11
```

## 自己写一个 adapter

在 `adapters/` 下新建文件，只需要输出满足这个契约的 CSV：

```python
SNAPSHOT_COLUMNS = ["platform", "item_id", "title", "price",
                    "rating", "review_count", "promotion", "url"]
EXTRA_COLUMNS = ["rank", "category", "source", "collected_date"]
```

照 `adapters/amzrank_adapter.py` 的结构写即可。
测试 `tests/test_amzrank_adapter.py::test_output_csv_satisfies_ingest_required_columns`
守的就是这个契约——**新 adapter 照抄这个测试就能确认接得上**。

## 数据采集的合规边界（请务必遵守）

- 只采集**公开可见的页面、官方 API、已授权账户导出、合法工具导出**的数据
- 遇到**登录墙、验证码、访问限制、站点条款不允许**的情况：
  **停止自动访问**，改用手工或授权导出
- 控制请求频率（建议**页面间隔 ≥ 3 秒**），不要给对方服务器造成压力
- **本仓库不包含任何抓取到的第三方平台数据**。
  `data/real/` 在 `.gitignore` 里、仓库未附带（本地生成）——请自己准备自己的数据，不要转发他人抓取结果

---

# 6. 数据真实性声明

这个项目里的数据来源与状态不同，**请不要混着引用**：

| | 内容 | 位置 |
|---|---|---|
| ⚠️ **第三方整理／演示** | 平台佣金、支付手续费率（2026-09-10、2026-09-12 检索；随仓 eBay 的 10.8% 未核实，仅用于演示） | `data/platforms.yaml` 文件头 |
| 🟡 **估算占位值** | 退货率（无真实订单依据）、10 个市场的头程物流费率（未写币种、来源和日期，无单独尾程费率表） | `platforms.yaml` / `logistics_rates.yaml` |
| ⚠️ **空模板 / 未附带** | `products.csv` 与 `suppliers.csv` 只有表头；仓库未附带竞品快照、`data/real/` 或历史快照数据库，须使用者自备数据 | `data/products.csv`、`data/suppliers.csv` |

**仓库不附带可直接用于经营命令的商品或竞品数据集**——clone 后须先自备商品与竞品数据，才能运行相应命令；测试于 2026-12-13 CI 首跑 123 passed（见 README），后续状态以 Actions 为准。

> ⚠️ 用于任何真实经营决策前，请把估算占位值换成你自己的数据，并按官方口径核实全部费率。
> 费率请以目标平台官方费率页为准（平台规则会变），物流请以货代实际报价为准。

---

# 7. 常见问题

**Q：报 `ModuleNotFoundError: No module named 'src'`**
在项目根目录运行命令。`conftest.py` 只负责测试时的路径，直接跑脚本要在根目录。

**Q：跑测试报 `pytest-current` 权限错误（Windows）**
Windows 符号链接限制。换个临时目录：`python -m pytest -q --basetemp=.pytest-tmp`

**Q：`import-amzrank` 报 PermissionError，路径里有 `~$`**
那是 Excel 锁文件。关掉 Excel 即可。新版本已自动跳过锁文件。

**Q：CSV 第一个列名前面多了奇怪字符，报缺字段**
Excel 导出的 CSV 带 BOM。工具用 `utf-8-sig` 读取已自动处理；
如果你自己写读取代码，注意别用 `utf-8`。

**Q：`monitor` 报出几十条「新品上榜」**
两份快照覆盖范围不同（页数不一样）。用相同类目、相同页数重抓。

**Q：MCP 启动后没反应**
正常。stdio 协议在等客户端连接，不是报错。

**Q：目标毛利率报「无法达成」**
费率合计 + 目标毛利率超过 100% 了。降低 `--scenario` 或检查 `platforms.yaml` 配置。

---

# 8. 项目结构

```
crossborder-ops-copilot/
├── cli.py                 命令行总入口
├── src/                   核心逻辑（纯函数，不碰网络）
│   ├── models.py          数据结构定义
│   ├── calculator.py      选品评分 + 利润测算  ← 核心
│   ├── monitor.py         竞品快照比对
│   ├── ingest.py          CSV → SQLite
│   └── decision_agent/    广告成本上升离线决策 Agent（模拟模型编排 + 确定性门禁）
├── adapters/              数据源适配层（外部格式 → 标准格式）
├── skills/listing/        Listing 生成三层 Prompt
├── mcp_server/            MCP 工具（6 个，含审批分级）
├── automation/            每日自动化工作流
├── data/                  配置（费率）+ 空模板（products/suppliers）；快照/历史库由使用者准备或本地生成
│   └── inbox/             本地输入目录（文件由使用者准备）
├── reports/               运行在本地生成（仓库未附带）
└── tests/                 178 个用例（含 fixtures/ad_decision/ 离线决策虚构样例）
```

---

# 9. License 与免责

本项目代码由 AI 编码工具辅助生成，需求拆解、数据结构与业务逻辑设计由作者完成。

**免责**：本工具提供的是计算框架，不构成经营建议。
所有费率、退货率、物流成本都需要使用者用自己的真实数据替换后才具备决策价值。
随仓 eBay 的 10.8% 及物流估算不得作为对外报价或真实经营依据；尾程及按单固定费没有单列计入。使用本工具采集数据时，请自行确保遵守目标平台的服务条款与所在地法律法规。
