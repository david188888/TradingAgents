简体中文 | [English](README.en.md)

# TradingAgents

面向中国 A 股的本地多 Agent 研究工作台，源自 [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)。它把公司资料、公告、财务和行情组织成可复核的研究记录，帮助研究者看清**关键依据、主要疑点和下一步需要验证什么**。

新建研究统一判断公司的投资吸引力，综合经营、当前估值、事件与市场风险，给出理由、反证与改变判断的条件；Web 支持批量公司研究，CLI 与 Web 共用 V9 Insight 执行器。系统不生成订单或目标仓位，也不构成投资建议。

[![观看 TradingAgents 25 秒演示](https://david188888.github.io/images/tradingagents-demo-poster-20261213.jpg)](https://david188888.github.io/videos/tradingagents-demo-20261213.mp4)

25 秒演示：英文旁白与字幕，展示 `2026-12-13` 在 Web 工作台真实运行的 002130.SZ V9 研究（ChatGPT 订阅模型，开启决策核验 Decider Flash）；点击封面播放。

## 项目亮点

- **A 股证据链与可核查数值**：身份与量化数据优先使用专用公开接口，交易日历按官方月历→指数日期与通达信见证→Tushare 备源的顺序核对，来源、时点与覆盖限制随证据保留。模型只挑选短证据编号和数值标记，引用由程序解析，数值由程序计算并按主体、单位、期间与来源确定性渲染；未绑定的数量不能通过核验。详见[A 股数据能力](docs/operations/a-share-data-capabilities.md)与[研究合同](docs/contracts/research-record.md#insight-first-v9)。
- **隔离分工的多 Agent V9 研究与分阶段模型路由**：经营、事件、估值与市场专项各自独立提案，互不读取他人草稿；需要质疑的观点最多经过一轮质疑与回应，再由综合 Agent 权衡依据与反证。专项、质疑、综合等阶段可分别指定供应商、模型与思考／推理强度，除默认 DeepSeek 与 ChatGPT 订阅外，还支持 OpenAI、Anthropic、Google、xAI、阿里云百炼、通义千问、智谱、MiniMax、腾讯混元、小米 MiMo、OpenRouter、Azure 与 Ollama，避免单一模型视角。
- **受限补证：结构化能力目录 + 双路联网搜索**：专项 Agent 可在证据缺口明确时请求结构化能力目录——CNINFO 公告检索、股东户数、互动问答、估值历史、北向资金、龙虎榜、增减持、一致预期；该通道独立于联网搜索开关，失败或拒绝会作为类型化缺口保留。新闻、行业、政策与竞争材料则由 DeepSeek/Tavily 双路检索。补证有轮次与调用预算，结果合格后才重开受影响专项。详见[双路搜索](docs/contracts/dual-search-research.md)。
- **决策核验与可追溯阅读**：新研究默认不核验；配置 `OPENROUTER_API_KEY` 并手动开启后，用 Perplexity Decider Flash 核验证据、推理与冲突，主备模型依次尝试，达标观点跳过质疑；核验无法完成时研究不进入综合。Web Reader、审计中心、独立通俗解读与 Markdown 共用同一份保存记录，研究中即可查看各环节通过校验的产物，阅读不重新取数或调用模型。详见 [Web 操作](docs/operations/evidence-research.md)与[阅读边界](docs/contracts/report-explanation.md)。
- **稳健交付与本地边界**：基础资料与合格观点独立保留，坏条目只修复一次、不拖累同组观点；综合依据不足时暂不评级，资料缺口必须明示。CLI 与 Web 共用同一个 V9 执行器，Web 支持批量公司与断点恢复。产品只做本地研究：Web 仅绑定 `127.0.0.1`，运行记录保存在 `~/.tradingagents/`，不生成订单或目标仓位。

## 整体架构与 Agent 设计

```mermaid
flowchart LR
    A[公开数据源] --> B[资格校验与证据冻结]
    B --> C[隔离专项 Insight<br/>经营 · 事件 · 估值与市场]
    C --> D[有限补证<br/>能力目录 · 双路搜索]
    D -->|仅重开受影响专项| C
    C --> E[决策核验<br/>Decider Flash / Jev]
    E -->|需质疑的观点| F[独立质疑与回应]
    F --> G[综合判断与本地持久化]
    G --> H[Web Reader · 审计 · Markdown]
```

| 角色／层 | 职责 |
| --- | --- |
| 经营、事件、估值与市场专项 Agent | 使用各自的证据视图提出四项 Insight，互不读取其它专项草稿；估值快照与历史、机构预测和同行估值归估值与市场专项。 |
| 独立挑战 Agent | 质疑判断、证据充分性和替代解释；如实记录未发现有效反证。 |
| 被质疑专项 Agent | 依据限定事实回应一次，可维持、修正、撤回或承认无法回答。 |
| 综合 Agent | 综合证据、反证与回应，判断证据是否充分，形成有依据的总体判断与局限。 |
| 代码宿主 | 控制数据准入与运行边界，计算数字，解析引用，保存和核验有效版本。 |

基础研究先独立完成并保存，再按需回应用户关注点；补充回应不能改写基础结论。完整执行、恢复和模块边界见[系统架构](ARCHITECTURE.md)。

## 快速开始

需要 Python 3.10+。模型可使用所选供应商的 API Key，或通过官方登录授权使用 ChatGPT 订阅额度。默认模型为 DeepSeek V4.1 Flash（`deepseek-flash`）。

```bash
git clone https://github.com/david188888/TradingAgents.git
cd TradingAgents
# 环境由 uv 管理（uv sync 会自动装 Python 3.13.18 与全部依赖）
uv sync --all-extras

cp .env.example .env
# 在 .env 中填写 DEEPSEEK_API_KEY；双路搜索另配 TAVILY_API_KEY。
# 研究模型也可启动后选择 ChatGPT 订阅并登录。

uv run tradingagents web --port 8765 --open
```

依赖由 `uv.lock` 锁定到官方 PyPI 源，避免镜像差异。V9 使用通达信日线包核对交易日历，无需安装 mootdx。既有环境修复见 [A 股数据能力](docs/operations/a-share-data-capabilities.md)。

订阅登录后，模型列表随账户官方目录更新；权限和额度由官方服务确认。详见 [ChatGPT 订阅配置](docs/operations/chatgpt-subscription.md)。
新建 ChatGPT 研究支持显式推理投入配置，并保持历史恢复的原请求语义；登录刷新具备按账户的暂时故障退避。

Web 仅绑定 `127.0.0.1`，自带前端，运行时无需 Node.js；运行记录保存在 `~/.tradingagents/`。凭据仅放在被 Git 忽略的本地配置中。数据权限与配置见 [.env.example](.env.example) 和 [Web 操作说明](docs/operations/evidence-research.md)。

## 终端研究

```bash
uv run tradingagents analyze --ticker 002130 --show
uv run tradingagents analyze --resume RUN_ID
```

终端与 Web 使用同一个 V9 执行器。终端进度、证据及报告保存在 `~/.tradingagents/cli/runs/`，与 Web 的运行目录分别持有写锁。使用 `--config` 读取本地 JSON、`--focus` 添加关注问题，或用 `--output report.md` 导出 Markdown。用 `--plan` 先预检，或用 `--json` 无交互输出事件；额外导出可选 `--citation-style numbered`。V9 自动保存进度，不再选择多空轮次或交易阶段。详见 [终端操作](docs/operations/cli-research.md)。

## 当前限制

- **覆盖有限**：公开来源可能缺失、限流或无法验证历史时点；部分历史估值能力依赖 Tushare 凭据和权限。交易日历优先使用深交所官方月历，结合指数日期与通达信见证，Tushare 仅作最后备源。
- **研究质量仍需验证**：运行完成后仍可能只有部分研究结果或暂不评级；证据核查通过不代表经济原因或合理价值已确定，也未证明预测准确率提升。
- **产品范围明确**：CLI 与本地 Web 共用 V9 Insight 公司研究；仅支持 A 股普通股票。旧多空、旧催化及 V1–V8 的执行、读取和恢复代码已退役；磁盘上的历史数据不自动删除或升级。

## 深入了解

| 想了解什么 | 文档入口 |
| --- | --- |
| 当前目标、研究流程、模块职责与扩展入口 | [系统架构](ARCHITECTURE.md) |
| 创建、阅读、模型配置与恢复 | [Web 操作](docs/operations/evidence-research.md) |
| 开发环境、修改路由与验证 | [开发指南](CONTRIBUTING.md)；编码 Agent 另读 [AGENTS.md](AGENTS.md) |
| 按需技术参考与历史追溯 | [文档索引](docs/README.md) |
| 课程研究实验（A/B/C 审查策略对照，独立于产品流程） | [实验说明](experiments/course_study/README.md) |

编码 Agent 从 [AGENTS.md](AGENTS.md) 开始；当前行为以代码、契约和当前状态文档为准，历史计划不是实现证据。


## 致谢与许可

感谢 [TauricResearch](https://github.com/TauricResearch/TradingAgents) 的多 Agent 框架、[Simon Lin](https://github.com/simonlin1212/a-stock-data) 的 A 股数据参考，以及数据服务与开源库维护者。本 fork 在上游基础上发展了上述证据研究与本地工作台设计。许可见 [LICENSE](LICENSE)。
