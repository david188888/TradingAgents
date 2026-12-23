# V10 研究质量与成本优化 — 实施方案

Status: In progress（2026-12-20 起草，用户确认后自 2026-12-22 起分任务实施）

**进度（截至 2026-12-23，PR 95）：**

- 已合并：T0.1（仅回放工具，基线样本运行仍需单独授权）、T1.1、T1.2、T1.5–T1.10、T2.2、T2.6。
- 暂缓：T1.3，回放工具目前不评估补证相关改动。
- 未开始：T1.4、T2.1、T2.3–T2.5、P3、P4。
- 当前行为以代码和现役文档为准；下文保留起草时的事实与行号。

> **For agentic workers:** 先读 [AGENTS.md](../../AGENTS.md)、[ARCHITECTURE.md](../../ARCHITECTURE.md)
> 和所改目录的 scoped `AGENTS.md`。按任务编号逐个实施，**一个任务一个 PR**。每个任务开工前核对本文
> 引用的 `文件:行号` 是否仍然成立；不成立时以代码为准，并在 PR 中说明。标有 **【停】** 的地方必须
> 先向用户确认再继续。任何真实模型调用、付费搜索、批量运行都需要用户单独授权，本文不构成该授权。
> 本文是计划，不是当前实现的证据；完成后在对应 PR 中更新现役文档，而不是改写本文的历史事实。

## 0. 目标

让 TradingAgents 对 A 股公司生成**更准确、可追溯、成本可控**的研究报告。本方案以 2026-12-20
的四项只读审计为依据（Token 成本、数据层、Agent 与 Pipeline、Web UI），不推翻 V9，按“先修复
已证实的问题，再加深研究能力”的顺序分阶段演进。

### 0.1 用户已确认的方向

| 维度 | 决定 |
| --- | --- |
| 产品定位 | 公司深度研究为核心，投资决策辅助为应用；不做自主研究 Agent |
| 时间尺度 | 长期价值、中期经营、短期市场风险分别判断，不强行合成单一评级 |
| 方法论 | 多研究范式融合，基本面为底座；通用框架 + 按公司特征和发现的问题按需加载方法 |
| 估值 | 有约束的情景估值 + 反向估值；所有计算由程序完成，模型只提出有依据的假设 |
| 研究深度 | Quick / Standard（默认）/ Deep 三档，同一条 pipeline，档内动态预算 |
| 持续跟踪 | 按需增量研究，不常驻运行，空闲期不消耗模型 |
| 数据 | 成本有限：以 [a-stock-data](https://github.com/simonlin1212/a-stock-data) 公开源为主力；不依赖 Wind 或新增付费权限；Tushare 只作最后兜底，不作争议裁决 |
| 联网搜索 | 专用数据与官方披露优先；Quick 不主动联网，Standard 按重要缺口联网，Deep 额外主动找反证 |
| 决策核验（Jev/Decider） | **默认关闭**，保留用户开关 |

## 1. 审计证据摘要

样本说明：成本数据来自 2026-12-13 两次完成的 Web 研究（同一标的 002130.SZ）和一次超时失败的运行。
样本小、单一标的，只能说明流程中的资源分配现象，不能代表所有公司的平均成本。

### 1.1 Token 与成本

| 发现 | 数据 |
| --- | --- |
| 一次完整研究的已记录 Token | 平均约 107 万（Run A 1,167,236；Run B 977,265），每次约 30 次模型调用，主流程约 6.5 分钟 |
| 输入占比 | **98.47%**：主要成本是反复读取上下文，而不是输出 |
| 阶段占比 | 补证后专项复核 37.88% · 决策核验 29.13% · 质疑与回应 16.89% · 初次专项 10.54% · 综合 3.99% · 通俗解读 1.57% |
| 补证复核重复 | 相邻轮次事实卡片 **74.37%** 重复（1,204 / 1,619）；新观点直接引用新增事实的比例只有 **40.68%**（24 / 59） |
| 失败运行 | 一次经营专项初次分析 + 修复已消耗约 19.8 万 Token、约 10 分钟，随后供应商超时 |

可复用工具：[`scripts/summarize_v9_usage.py`](../../scripts/summarize_v9_usage.py) 可读取已保存运行的用量。

### 1.2 Pipeline 结构问题

1. **市场专项几乎没有资料。** [`native_policy.py:49-50`](../../tradingagents/research/native_policy.py)
   在 `valuation=True` 时把估值快照、历史估值、机构预测、同行估值都放进 `operating_quality`。
   实测首次分析的事实卡片：经营 210–225 张、240 个数值；事件约 60 张；**市场 6 张、6 个数值**。
   市场专项因此大量产出“历史波动不能推断未来”一类空泛限制，经营专项上下文却过大。
2. **决策核验在产品规则下不可能放行。** 每条观点最多检查 126 张冲突候选
   （[`insight_research.py:46, 578-588`](../../tradingagents/graph/insight_research.py)），
   合并证据池实测为 488–496 张；只要截断就 `partial_coverage = True`，而产品规则要求
   `not partial_coverage` 才能 `jev_clear`（:648-656）。两次运行 30 次核验、0 次放行。
   另外冲突问题只给每张卡前 80 字（:598），全局证据只给前 50 张、每张 200 字（:612-614）。
3. **补证后整组重写。** 非实验路径在获得新资料后把该专项旧观点全部标记为 `excluded`，
   重新生成整组（:411-430）。增量方案 `insight-handoff-v4`（`insight_experiment` 字段，
   [`cli-research.md:31`](../operations/cli-research.md)）已实现但仅为显式开启，未见质量或成本评估记录。
4. **Challenge 已按目标限定证据（更正）。** 新运行默认 `insight_review_policy = targeted-v1`
   （[`decisions_client.py:24`](../../tradingagents/llm_clients/decisions_client.py)），每个目标只看
   被引证据、冲突项和最多 4 张相关卡（:758-788）。单次输入仍有约 7.7–8.1 万 Token，原因是所有目标的
   范围合并后在一次调用中发送并附带原文片段。修订率约 32%（28 条质疑中修订 9 条），说明这一阶段有效。
5. **修复会重读完整上下文。** 只有“未声明字段”这一类错误会缩小修复上下文（:232-246）；
   失败样本中修复输入（84,629）甚至超过初次分析（83,872）。

### 1.3 数据层问题（不新增付费数据）

| 问题 | 位置 |
| --- | --- |
| 长期历史估值主路径依赖 Tushare `daily_basic` | [`minimum_sources.py:271-285`](../../tradingagents/dataflows/minimum_sources.py)；baostock 能力已有（[`a_stock_v37.py:339`](../../tradingagents/dataflows/a_stock_v37.py)），但只用于补证卡（[`capability_gateway.py:312-318`](../../tradingagents/execution/capability_gateway.py)，180 天、最多 60 行） |
| 财务历史只保留 8 期 | [`native_sources.py:226, 241, 246`](../../tradingagents/dataflows/native_sources.py)、[`native_qualification.py:175`](../../tradingagents/dataflows/native_qualification.py)、[`native_record.py:93, 126`](../../tradingagents/research/native_record.py) |
| 分业务收入/成本/毛利解析存在但不在 V9 主链 | `operating_rows()` 在 [`disclosure_documents.py:81`](../../tradingagents/dataflows/disclosure_documents.py)；V9 实际调用的 [`disclosure_documents_v2.py:284-292`](../../tradingagents/dataflows/disclosure_documents_v2.py) 不调用它 |
| 财报正文覆盖有限 | 单次最多 4 份文档（v2 :68），每份最多 12 页、每页 4,000 字（:297-303）；历史时点研究不取原文 |
| 初始联网搜索无条件触发 | 6 个初始任务（[`search_coordinator.py:34-41`](../../tradingagents/execution/search_coordinator.py)，[`search_sources.py:113-114`](../../tradingagents/dataflows/search_sources.py)）；两次运行各 18–20 次 DeepSeek 与 Tavily 搜索 |
| 缺少的免费事件数据 | a-stock-data v3.11.2 已有：业绩预告 `earnings_forecast`、机构调研 `institution_survey`、回购 `share_buyback`、股权质押 `equity_pledge`、分红 `dividend_history`；fork 中未找到对应 V9 能力 |

### 1.4 Web 阅读体验

在本机只读打开报告实测（[`InsightReader.tsx`](../../frontend/src/components/reader/InsightReader.tsx)、[`AuditCenter.tsx`](../../frontend/src/components/reader/AuditCenter.tsx)）：

- 综合判断 6 个、判断依据 15 个 `[I*]` 引用**全部不可点击**；只有下方引用列表能跳转（编号核对一致）。
- “资料与流程限制”列出 32 条原始代码，**`...:qualified` 的已合格项也被当作限制**，另有逐网址的
  `publication_unverified_or_after_cutoff:https://...` 行。
- 证据显示原始字段名与未格式化数值（如 `cashflow.c_pay_acq_const_fiolta = 740401751.420000 CNY`）；
  数值元数据直接显示 JSON（:45）；联网摘录夹带网页残留（登录图标 Markdown、`javascript:;` 链接）。
- 标题只有代码、没有公司名；阅读时左栏仍是研究配置并显示红色“请输入股票代码”；删除按钮紧贴选中条目。
- 展开一条观点的依据后单卡约 1.2 万像素；审计中心不显示 Token、耗时或调用数（账本已有数据）。
- 390px 宽度无横向溢出（保持）。

## 2. 不变约束（所有任务适用）

1. 保留 V9 证据冻结、引用解析、数值绑定、发布屏障和断点恢复；不恢复任何已退役工作流。
2. **恢复兼容：** 已保存运行必须按原 identity 恢复。改变模型可见上下文或路由的任务，必须引入新的
   版本常量并冻结进 run identity（参见 [`native_runner.py:107-137`](../../tradingagents/execution/native_runner.py)、
   [`native_versions.py`](../../tradingagents/research/native_versions.py)），旧 checkpoint 继续走旧版本；
   注意 prompt 摘要变化会触发 `ResearchCheckpointConflict`（[`insight_model.py:172-174`](../../tradingagents/execution/insight_model.py)）。
3. CLI 与 Web 研究能力一致；改动请求、配置、执行或发布契约时运行 `tests/test_cli_web_parity.py`。
4. 数据源：不新增付费依赖；Tushare 只能是最后兜底；公开接口失败不等于“没有发生”。
5. 遵守 AGENTS.md 的代码简洁规则：不为罕见情况预先加防御、外部数据只在边界校验一次、不提前抽象。
6. 不删除或改写 `~/.tradingagents/` 下的用户数据。
7. 前端源码改动后运行 `npm --prefix frontend run build`，并在同一 PR 提交 `tradingagents/web/static/` 变更。
8. 验证按 [CONTRIBUTING.md 的分级矩阵](../../CONTRIBUTING.md#scoped-validation)；行为、配置或契约变化时同步更新现役文档和两份 README。

## 3. 阶段计划

阶段顺序：**P0 评估基线 → P1 已证实问题修复 → P2 数据层 → P3 研究深度 → P4 增量研究与公司视图。**
P1 的 UI 任务（T1.6–T1.9）与其他任务无依赖，可并行。

### P0 — 评估基线（其他 Pipeline 任务的前置）

#### T0.1 冻结输入回放评估工具

- **目标：** 同一份冻结证据，只改下游策略，离线比较质量与 Token。
- **做法：** 复用 [`tradingagents/experiments/fork.py`](../../tradingagents/experiments/fork.py)（`load_frozen_fork`）
  和 [`experiments/course_study/eval/`](../../experiments/course_study/eval/README.md)（L0 规则、盲评打包、
  评审校验、汇总）。新增一个面向产品策略的回放入口：输入父运行 ID 与策略变体，输出报告、Token 汇总
  （复用 `summarize_v9_usage.py` 的计数口径）和 L0 检查结果。产品代码不得导入 `experiments/`。
- **指标：** 已记录 Token（分阶段）、耗时、L0 违规数（引用/数值/时点）、被引观点数、暂不评级率；
  质量由盲评在以下维度打分：事实正确性、推理是否成立、关键问题覆盖、反证处理、研究增量。
- **样本：** 至少 6 家不同类型公司（成熟消费、成长制造、周期、科技研发、金融、多业务）。
- **验收：** 能对任意已保存 V9 运行离线重放下游阶段；离线测试覆盖回放入口。
- **【停】** 生成基线需要真实模型调用和付费搜索：先给用户样本名单和预计 Token，获得授权再跑。

### P1 — 已证实问题修复

#### T1.1 决策核验默认关闭（用户已确认）

- **改动：** 未指定时默认 `False`，不再跟随 `OPENROUTER_API_KEY` 是否存在。
  - 共用逻辑 [`decisions_client.py:17`](../../tradingagents/llm_clients/decisions_client.py)（`enabled = configured if enabled is None`）
  - Web 默认 [`web/api.py:840`](../../tradingagents/web/api.py)
  - 前端兜底 [`useConfig.ts:61`](../../frontend/src/hooks/useConfig.ts)
  - 文档：`README.md`、`README.en.md` 的决策核验描述，[`evidence-research.md:58`](../operations/evidence-research.md)
- **保留：** Web 复选框（[`ModelConfiguration.tsx:79`](../../frontend/src/components/controls/ModelConfiguration.tsx)）和 CLI `jev_verification_enabled` 开关；已保存运行按原设置恢复。
- **验收：** 有无 OpenRouter 密钥时新研究默认都不核验；显式开启仍可用；无密钥时显式开启仍报错。
- **验证：** `tests/test_decisions_client.py`、`tests/test_cli_web_parity.py`、相关前端测试、一次前端构建。

#### T1.2 专项证据重新分配

- **目标：** 估值快照、历史估值、机构预测、同行估值改由 `market_context` 使用；经营专项回归经营。
- **改动：** [`native_policy.py:27-59`](../../tradingagents/research/native_policy.py) 的 `fact_views`；
  数值锚点按角色事实过滤（[`insights.py:79-80`](../../tradingagents/research/insights.py)），确认估值锚点随之移动；
  同步 [`capability_catalog.py`](../../tradingagents/dataflows/capability_catalog.py) 中估值相关卡的可见角色；
  更新界面角色文案（“市场研究”可改为“估值与市场”）。
- **约束：** 引入新的证据视图版本并冻结进 identity；旧运行用旧分配恢复。
- **验收：** 回放中市场专项事实卡片显著增加，经营专项输入下降；市场专项不再以通用免责声明为主。
  质量不低于基线。
- **【停】** 是否把角色正式改名，以及是否给经营专项保留只读估值摘要，先确认。

#### T1.3 增量补证设为默认（先评估）

- **目标：** 处理约 38% 的补证复核成本。
- **做法：** 用 T0.1 对比 `insight-handoff-v3`（默认）与 `v4`（`compact`/`columnar`）。
  达标后把 v4 的增量语义设为新运行默认，保留旧版本恢复。
- **达标线：** 补证复核阶段 Token 明显下降；L0 违规不增加；盲评质量不低于基线；新增事实引用率提高。
- **【停】** 评估结果出来后先给用户看，再改默认。

#### T1.4 Challenge 上下文优化（降级，依据 T0.1）

- **现状：** 已按目标限定（见 1.2 第 4 条）。优化空间在于一次调用合并所有目标范围并附原文片段。
- **候选：** 按专项拆分 Challenge 调用、或对已有结构化事实的目标省略原文片段。只在 T0.1 显示收益且
  修订率不下降时实施。

#### T1.5 按错误类型缩小修复上下文

- **改动：** 扩展 [`insight_research.py:232-246`](../../tradingagents/graph/insight_research.py) 的缩减条件：
  引用编号错误、数值未绑定的修复，只提供出错条目涉及的证据、数值和允许的引用；经济逻辑类问题保持原范围。
- **验收：** 回放中修复阶段输入下降；修复成功率不下降；无法确定范围时回退到原路径。

#### T1.6 前端：正文引用可点击

- **改动：** `InsightReader.tsx` 综合判断、判断依据、研究限制、后续核查中的 `[I*]` 渲染为锚点，
  悬停显示观点标题和来源数；映射使用 `synthesis.reference_ids`。专项观点中的 `[E*]`/`[N*]` 同理（若可解析）。
- **验收：** 实测页面正文引用 100% 可点击；Vitest 覆盖映射；构建通过。

#### T1.7 前端：限制清单可读化

- **改动：** `gapLabel()`（`InsightReader.tsx:11` 起）为全部 `global_coverage:*`、`global_gap:*`、`capability_*`、
  `publication_unverified_or_after_cutoff:*`、`original_body_missing:*` 提供中文说明；**不展示 `qualified` 项**；
  逐网址条目合并为一行计数并可展开；按“影响结论 / 资料不全 / 技术细节”分组。
- **验收：** 实测报告中不再出现裸机器代码；已合格项不出现在限制中。

#### T1.8 前端：证据与数值格式化

- **改动：** 数值按单位格式化（亿元/万元、百分比、元/股），字段名显示中文标签（财务字段已有中文标签映射可复用）；
  JSON 元数据和血缘折叠到“计算细节”；证据改为侧边抽屉打开，不在卡片内无限展开。
- **验收：** 实测证据区不出现原始字段名和未格式化大数；展开证据不改变正文滚动位置。

#### T1.9 前端：阅读模式布局

- **改动：** 标题显示“公司名 + 代码”（公司名来自 `company_basics`）；打开报告时自动收起配置栏，
  且阅读状态不显示“请输入股票代码”；删除按钮移出点击热区并保留二次确认。
- **验收：** 1440px 与 390px 实测截图通过；无横向溢出。

#### T1.10 审计中心显示成本

- **改动：** 在技术排查页展示分阶段输入/输出/缓存 Token、调用次数和耗时；“观点数”区分有效观点与历史版本。
- **验收：** 与 `summarize_v9_usage.py` 对同一运行的统计一致；用量缺失显示为“未知”，不计为 0。

### P2 — 数据层（以 a-stock-data 为主）

每个数据任务都要：按 a-stock-data 对应章节移植并在代码注释标注版本（当前 v3.11.2）；只读实测
目标接口（含重试，结果与离线测试分开报告）；明确北交所等覆盖边界；保持“缺失不等于没有”。

#### T2.1 长期历史估值改由 baostock 优先

- **改动：** [`minimum_sources.py:271-285`](../../tradingagents/dataflows/minimum_sources.py) 的历史估值改为
  baostock → Tushare 最后兜底；保存实际窗口与有效样本数。
  [`valuation.py:180-200`](../../tradingagents/research/valuation.py) 的分位结果需带实际覆盖，
  样本不足时不得标为完整三年分位。
- **约束：** baostock 不支持北交所；不同来源的 PE/PB 口径要标明，不得混算。
- **验收：** 无 Tushare 凭证时，沪深标的仍能得到历史 PE/PB 分位与参考区间。
- **【停】** 这会改变估值输入的来源与 identity，确认后再实施。

#### T2.2 分业务收入与毛利接回 V9 主链

- **改动：** 把 `operating_rows()` 的表格解析能力适配到 `disclosure_documents_v2.parse_pages`，产出符合
  `OfficialNumericRowV1` 的行，进入现有数值目录（[`numeric_catalog.py:211-225`](../../tradingagents/research/numeric_catalog.py) 已有 `_operating`）。
  程序计算各业务毛利润及毛利润贡献；不同分类维度（产品/行业/地区）不得混加。
- **验收：** 对至少 3 份不同版式年报/半年报的离线 PDF 夹具解析正确；无法通过核对的表保持不可用。

#### T2.3 财务历史加深

- **改动：** 新浪三表 `num` 与各处 8 期上限（见 1.3）按研究深度配置：Quick 目标 4 期、Standard 目标 3–5 年年报
  + 8 个季度、Deep 目标 10 年或完整周期（以实际可得为准）。累计报表程序推导单季度
  （Q2 = H1 − Q1 等，仅限流量项目）。注意 `SourceContentV1` 4,000 字符限制，按需拆分证据记录。
- **验收：** 单季度推导有离线测试；资产负债表期末项和比率不参与相减。
- **【停】** 具体期数先按实测接口覆盖确认。

#### T2.4 新增免费事件数据能力

按优先级移植为结构化能力（补证卡或预取），每项都区分“预案/公告 / 已执行 / 已完成”：

| 能力 | 上游 | 优先级 |
| --- | --- | --- |
| 业绩预告 | `earnings_forecast`（`RPT_PUBLIC_OP_NEWPREDICT`） | P0 |
| 股份回购 | `share_buyback`（`RPTA_WEB_GETHGLIST_NEW`） | P1 |
| 机构调研 | `institution_survey`（`RPT_ORG_SURVEYNEW`） | P1 |
| 分红送转 | `dividend_history`（`RPT_SHAREBONUS_DET`） | P1 |
| 股权质押 | `equity_pledge`（`RPT_CSDC_LIST`，沪深） | P2，按风险线索触发 |

- 东财端点必须走已有限流 helper；空结果只有在分页与范围被证明完整时才能表示“无记录”。
- 不移植上游 `full_valuation()` 的结论，只复用取数；估值计算由 P3 的估值引擎负责。

#### T2.5 联网搜索按研究深度触发

- **改动：** 初始 6 个搜索任务不再无条件触发：Quick 默认不联网；Standard 只为专用数据无法回答的重要缺口
  联网；Deep 额外主动检索行业竞争与反证。保留双路搜索与来源资格校验；冻结进 identity。
- **依赖：** T3.4（研究深度档位）。

#### T2.6 联网摘录清洗

- **改动：** 在搜索准入层去除图片 Markdown、`javascript:` 链接、导航残留后再保存摘录；保留原始定位。
- **验收：** 离线夹具覆盖常见残留；不改变已保存运行。

### P3 — 研究深度

#### T3.1 第一批研究方法卡

- **目标：** 让专项拿到具体的研究方法，而不是只有一句通用指令（[`insight_model.py:91-92`](../../tradingagents/execution/insight_model.py)）。
- **第一批 5 项：** B02 收入与利润结构、F02 现金流与营运资金、G04 事件经济传导、G02 商业化兑现、R03 核心假设与证伪。
- **形式：** 程序负责选择条件、证据准备和计算；模型只接收精简的研究问题与判断边界（每张卡控制在短文本内）。
  可吸收 [`tradingagents/skills/library/`](../../tradingagents/skills/library/) 中 financial-statement-analyzer、
  event-driven-detector、serenity-alpha、tam-adj-peg、bayesian-intrinsic-growth-valuation 的有效内容；
  所有阈值标为参考，不作硬规则；“未披露”不等于负面证据。
- **约束：** AGENTS.md 规定 Markdown 方法库编辑不得改变角色选择——方法选择逻辑放在 Python 中，版本化并冻结进 identity。
- **验收：** T0.1 回放中关键问题覆盖和研究增量提升，Token 增幅可接受。
- **【停】** 方法卡文本先给用户审阅。

#### T3.2 研究问题清单

- **目标：** 让预算、补证和报告都围绕“研究问题”组织。
- **做法：** 每次研究生成 3–5 个核心问题（问题、为何重要、已有证据、缺口、可能改变的判断、当前状态），
  补证请求必须指向某个问题；保存在报告中，供后续增量研究复用。
- **验收：** 补证请求 100% 关联问题；报告展示问题覆盖矩阵（已回答 / 部分 / 待验证 / 公开数据不可得）。

#### T3.3 多维综合判断

- **改动：** `SynthesisProposal`/`SavedSynthesis`（[`_insight.py:160-213`](../../tradingagents/agents/schemas/_insight.py)）
  拆分为：公司质量、经营趋势、投资吸引力（含“无法判断”）、长/中/短期判断、核心投资逻辑与反方观点、证伪条件。
  区分“中性”（正反平衡）与“无法判断”（证据不足）。
- **约束：** 公共契约变更——从 schema 开始，更新所有生产者、投影、Markdown、Web 类型和读者；新版本 schema，旧报告保持可读。
- **【停】** 字段设计先确认。

#### T3.4 研究深度档位与动态预算

- **改动：** 请求增加 Quick / Standard / Deep（默认 Standard），映射到同一 pipeline 的数据范围、方法、补证预算和报告层次；
  预算从“调用次数”扩展为同时记录 Token（已有字段）与上下文规模；必须为核验与综合保留预算。
- **约束：** 不同档位只改范围与深度，不降低事实校验标准；不自动切换到更贵的模型。
- **【停】** 各档初始预算在 T0.1 基线出来后再定。

#### T3.5 情景估值与反向估值引擎

- **改动：** 在 [`research/valuation.py`](../../tradingagents/research/valuation.py) 旁新增确定性计算：情景 EPS/利润路径、
  退出倍数、折现、反向求解所需增长率与敏感性表；输入只接受已绑定数值和带依据的假设；
  假设被质疑修订后必须重算。先打通现有已实现但未传入的输入（同行估值、净资产基数、收盘价序列，见
  [`native_valuation.py:109-113`](../../tradingagents/research/native_valuation.py)）。
- **验收：** 公式与边界（亏损、负增长、样本不足）有离线测试；报告明确标注“条件性结果，不是目标价”。

### P4 — 增量研究与公司视图

- **T4.1 跨研究数据复用：** 已保存原文与历史财务按文档 ID、版本和内容摘要复用；新披露或更正产生新版本，不覆盖旧快照。
- **T4.2 更新研究：** 基于上次研究问题与证伪条件 + 新证据做增量更新；历史结论只用于对照，不作为新事实证据。
- **T4.3 公司视图：** 历史记录按公司聚合，支持两次研究对比（判断变化、假设兑现情况）。
- **【停】** P4 开始前需重新确认设计。

## 4. 不做的事

- 不新增付费数据商、向量数据库、常驻服务或微服务。
- 不移植 a-stock-data 中与公司研究无关的能力（打板、逐笔、ETF 申赎、期权等）。
- 不为增加 Agent 而增加 Agent；商业与财务专项是否拆分，待 P3 评估后再决定。
- 不放宽事实、引用、数值校验标准来换取成本。

## 5. 待决事项

| 事项 | 决策时点 |
| --- | --- |
| T0.1 基线样本名单与付费授权 | P0 开始前 |
| 角色改名与经营专项是否保留估值摘要 | T1.2 |
| v4 增量是否设为默认 | T1.3 评估后 |
| 决策核验是否改为“只检查相关证据”规则后重新启用 | 有回放评估结果后（当前保持默认关闭） |
| 方法卡文本、多维判断字段、各档预算 | T3.1 / T3.3 / T3.4 |
