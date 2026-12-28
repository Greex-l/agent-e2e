# Agent E2E

[English](README.md) · [架构说明](docs/architecture.md) · [工程设计](docs/engineering.md) · [探索设计](docs/exploration.md) · [检索设计](docs/retrieval.md) · [运行手册](docs/operations.zh-CN.md)

Skills：[编写 Skill](.agents/skills/author-e2e/SKILL.md) · [修复 Skill](.agents/skills/repair-e2e/SKILL.md) · [维护 Skill](.agents/skills/maintain-e2e/SKILL.md) · [贡献指南](CONTRIBUTING.md)

**面向用例编写、故障修复和无人值守维护的 Agent 驱动 E2E 测试框架。**

Agent E2E 将验收标准和浏览器探索结果转成成对的 Python 与 YAML 用例。
用例由 pytest 确定性执行并记录操作证据。受边界约束的修复流程可以调整定位器，
同时保留业务断言。维护流程会保留间歇性失败、隔离候选补丁，并在连续干净波次后
才报告成功。

仓库使用合成版画商店和本机 loopback 服务，因此不需要账号、远程测试系统或模型 Key
就能重现完整流程。它是受更大型有状态企业 E2E 系统启发的独立公开实现：合成环境保留
问题结构（多租户 profile 与 SSO、遗留 Page Object 债务、数据时序与清理、flaky 根因
分诊和分布式 CI 聚合），但不复制内部服务。[架构说明](docs/architecture.md) 记录了
保留、简化、接口抽象和有意不移植的能力。

## 有无模型时分别演示什么

默认命令使用确定性策略和参考规则，因此整条流水线可以离线运行，用来验证工程约束：
AST/YAML 契约、确定性证据采集、分诊与根因诊断、带负向对照的 guard 修复、连续干净波次
和只聚合计数。模型在环能力是可选项，只通过环境变量配置：`--model-provider openai` 配合
`AE_EXPLORATION_*` 驱动探索状态机；`AE_GENERATION_*` 驱动用例编写和修复提案。仓库不内置
模型 Key。API 路径默认使用逻辑模型名 `deepseek-v4.1-flash`，也可以通过对应的
`AE_*_MODEL` 覆盖。

## 三个闭环与两条保证

| 闭环 | 做什么 |
| --- | --- |
| 编写 | 需求与探索结果转成 Python/YAML 用例对，经 AST 和 YAML 契约检查；`--verify` 回传有界失败证据重写。 |
| 修复 | 失败证据形成诊断和受 guard 约束的定位器候选，并接受负向对照检查。 |
| 维护 | 分片波次、隔离候选、挂起非脚本问题，连续干净波次后才给出通过结论。 |

两条保证：不弱化业务断言；跳过、缺失、混合结果、挂起和 cleanup unknown 都不会变成通过。

## 目录

- [三个闭环与两条保证](#三个闭环与两条保证)
- [有无模型时分别演示什么](#有无模型时分别演示什么)
- [概念与术语](#概念与术语)
- [完整流程](#完整流程)
- [快速开始](#快速开始)
- [仓库结构](#仓库结构)
- [探索和编写用例](#探索和编写用例)
- [执行、诊断、修复和维护](#执行诊断修复和维护)
- [你会看到什么](#你会看到什么)
- [实测结果](#实测结果)
- [证据和边界](#证据和边界)
- [设计说明与延伸阅读](#设计说明与延伸阅读)
- [开发检查](#开发检查)

## 概念与术语

- **用例对**：同名 Python 测试和 YAML 计划描述一个场景。YAML 步骤 ID 和
  `with ui.step(...)` 块必须按顺序对应。
- **Snapshot**：探索期间对页面的有界 Playwright CLI 观察。临时 ref 和浏览器状态
  不会复制进测试。
- **AST 与 YAML 契约**：author 校验器检查只有一个测试函数、只使用允许的操作、
  不包含 import、类或 sleep，并且步骤 ID 对齐。
- **Guard**：AST diff 检查，只允许修改已知 UI 调用里的字面量定位器。预期值、控制流
  和 helper 都不在编辑白名单内。
- **负向对照**：候选修复还要在故意出错的 app 版本上运行，并且必须仍在预期业务检查处失败。
- **知识索引（RAG）**：统一 `KnowledgeProvider` 契约覆盖词法、可选 embedding、合成实时和可选 rerank 路由。
  每个结果都保留稳定的 `file#line` 行号范围、指纹、路由和分数；显式启用的路由不可用时进入
  blocked 或明确标记 fallback。
- **Triage**：把运行证据转成复核队列。失败后通过的历史标记为 `unstable`，不算通过。
  维护流程还会为每个问题记录基于证据的 `FlakyDiagnosis` 类别、置信度和修复策略。
- **波次与连续通过**：一次全量运行是一轮波次。维护要求连续干净波次；挂起项会阻止给出通过结论。
- **Variant、drift、bug、intermittent、slow、dropped、pagination 和 error500**：
  合成商店的运行模式，用于复现 UI 漂移、总价缺陷、重试后通过、加载遮罩竞态、
  搜索请求丢失、分页行漂移和页面不可用；`bench` 用这些对照运行原始和候选用例。
- **探索命令**：`explore` 是 author Skill 使用的有界 Playwright CLI 会话封装
  （`open`、`snapshot`、`close`）。`explore-agent` 是独立的有界状态机，包含页面摘要压缩、
  确定性登录、被动轮次熔断、完成门和交接校验；它不会在 `explore` 内部运行。
- **探索模型与混合检索**：`explore_agent/` 和 `hybrid.py` 是可选的离线移植，
  不需要模型 Key 或远端服务即可复现受限状态机和双路检索设计。探索模型适配器接受
  OpenAI 兼容 tool-call，并且只有通过 handoff 校验的结果才能进入 author。

## 完整流程

```mermaid
flowchart LR
    subgraph Assisted [Agent 辅助编写]
        R[需求与验收标准] --> E[探索<br/>Playwright CLI 或受限状态机]
        E --> A[编写<br/>AST 与 YAML 契约校验]
    end

    K[统一 KnowledgeProvider<br/>词法、embedding、实时、重排<br/>稳定行号引用，blocked 或显式 fallback]
    K -.-> A

    subgraph Deterministic [确定性执行]
        P[pytest 与 Playwright 隔离执行器<br/>步骤、截图、DOM 摘要和浏览器信号]
    end

    subgraph Maintenance [证据驱动维护]
        T[分诊与根因诊断<br/>FlakyDiagnosis 与带引用检索]
        T -->|定位器漂移| G[受 Guard 约束修复<br/>定位器候选与负向对照]
        T -->|其他原因| S[挂起问题<br/>产品、Fixture、环境或阻塞]
        G --> W[维护波次<br/>保留全部尝试与连续通过]
        S --> W
        W --> J[Jenkins 父子任务<br/>只聚合计数]
    end

    A --> P --> T
    K -.-> T
```

普通回归执行期间不会调用模型。生成 provider 是可选项，只能通过环境变量配置。
URL 和 Key 不会写入源码、测试数据、报告或命令示例。

## 快速开始

需要 Python 3.11 或更新版本，以及 Chromium。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
agent-e2e run
```

Linux 镜像缺少浏览器依赖时，可以在安装命令中加入 `--with-deps`。运行会在本机随机
loopback 端口启动合成商店，并生成离线 `index.html` 报告。

## 仓库结构

```text
.agents/skills/      author-e2e、repair-e2e 和 maintain-e2e 规则
src/agent_e2e/       CLI、author/explore、explore_agent、runner/plugin/evidence、
                     guard/bench、maintenance/shards、aggregate、ci_loop、mcp_server、
                     portal、hybrid、knowledge/retrieval、triage、report、demo、
                     scenarios、flaky、web
docs/                architecture、decisions、engineering、exploration、retrieval、
                     operations（英文和中文版本）
examples/            假需求、MCP 配置、CI 闭环样例、探索 manifest 和精选用例结果 results/
tests/               单元、浏览器和集成测试
tools/               本地/OpenAI 兼容适配器、CI 驱动和发布检查
Jenkinsfile          单 job 定时维护流水线
Jenkinsfile.parallel 参考父 job 并发分发与聚合示例
pyproject.toml       包元数据和工具配置
```

## 探索和编写用例

交互探索需要单独安装 [Playwright CLI](https://github.com/microsoft/playwright-cli)。
只使用合成站点或明确授权的 origin。

```sh
agent-e2e serve --port 4173
agent-e2e explore http://127.0.0.1:4173 --session offer --out artifacts/explore
```

explore 会创建独立 session，打开 origin，执行 snapshot，关闭 session 并保存
`exploration.json`。浏览器状态不会复制进测试，也不会运行模型或状态机。下面的
`explore-agent` 才是独立命令，用来运行有界状态机（恒定上下文预算、页面摘要压缩、
行动熔断和完成门）；详见[探索设计](docs/exploration.md)。

设置 `AE_GENERATION_URL` 和仅存在于环境中的 Key 后，可以生成并验证用例。
未设置 `AE_GENERATION_MODEL` 时默认使用 `deepseek-v4.1-flash`。

```sh
agent-e2e author "重复应用 PAPER10 后折扣仍为 $4.00，总价仍为 $36.00" \
  --snapshot artifacts/explore/exploration.json \
  --db .agent-e2e/knowledge.npz --out cases --verify
```

author 通过统一 `KnowledgeProvider` 检索带引用的段落（`--knowledge-mode lexical|embedding|hybrid`，
可选 `--rerank`；embedding 和 rerank 服务只从环境变量读取配置），请求一个 JSON 封装，
检查 AST 和 YAML 契约，写出成对文件，并可选地启动 Chromium 验证。生成结果保留检索路由、
引用、分数和配置的逻辑模型名，但不保存 URL、Key 或请求头。`author-local`
（兼容别名：`author-fake`）使用同一个生成端点，只替换需求来源：从本地 Markdown 或
JSON 文件读取 key、title、component、priority 和可选 test steps。生成、校验和可选的
浏览器验证都是真实的，只有工单来源是本地文件。含多个测试步骤的需求会按步骤生成独立的
Python/YAML 用例对（`KEY-01`、`KEY-02`……），仍然保持一个场景一个文件一个函数，并在
计划中保留原需求 key、原始措辞和步骤序号。`--writeback` 记录本地
`authored`/`automated`/`partial`/`failed` 状态以及 `automated_steps`、`manual_steps`。
`--cli-source DIR` 会把原始探索产物只追加写入 `DIR/cli_source/<KEY>/`，测试永远不会
导入该目录。外部工单回写是公开演示之外的扩展点。

```sh
agent-e2e author-local examples/fake-requirement.md --out cases --verify \
  --writeback .agent-e2e/requirement-status.json \
  --snapshot artifacts/explore/exploration.json --cli-source .agent-e2e
```

带 `--verify` 时，失败运行会整理成有界失败证据并回传给模型重写；`--verify-retries`
默认为 1，最多 2 次。`--handoff DIR` 只接受通过 `validate_handoff` 校验的探索输出
（报告状态 done、trace 已 finalize 且动作块已归档）作为 snapshot 输入。外部需求系统
读写与回写是公开演示之外的扩展点，详见[生成链路边界](docs/architecture.md#generation-boundaries)。

可选的探索 Agent 是受限状态机：manifest 上下文、恒定预算消息重建、紧凑
页面摘要、确定性双语登录与条款处理、被动轮次熔断、防幻觉完成门以及交接文件。使用
`--model-provider openai` 时通过 OpenAI 兼容探索模型和进程内 Playwright 适配器运行。
未设置 `AE_EXPLORATION_MODEL` 时默认使用 `deepseek-v4.1-flash`。

```sh
agent-e2e explore-agent examples/explore-agent/manifest.json --portal \
  --out artifacts/explore-agent
```

本地探索中断后，如果 manifest 配置了稳定的 `origin`，可以使用 `--resume` 从
checkpoint 继续。checkpoint 只保存有界的状态机状态，恢复时会创建新的 browser context；
`--portal` 每次进程启动都会使用新的随机回环 origin，因此不能跨进程恢复。

```sh
agent-e2e explore-agent context/manifest.json --out artifacts/explore-agent --resume
```

命令会启动合成 loopback Portal，用仅存在于进程内的随机凭据登录（凭据不会进入提示词
或报告），探索 studio 工作区并写出 `report.md`、`trace.jsonl` 和
`cli_source/<KEY>/cli_generated.md`。加上 `--model-provider openai` 后，同一个状态机
可以通过环境变量 `AE_EXPLORATION_URL` 和仅存在于环境中的 Key 调用 OpenAI 兼容
tool-call 端点。未设置 `AE_EXPLORATION_MODEL` 时默认使用 `deepseek-v4.1-flash`。
模型响应必须通过工具 schema 校验，原始内容和推理内容
不会写入报告。状态机与交接契约见[探索设计](docs/exploration.md)。

## 执行、诊断、修复和维护

```sh
agent-e2e run cases/test_offer.py --repeat 3
agent-e2e triage artifacts/run-YYYYMMDD-HHMMSS-xxxxxx
agent-e2e seed .agent-e2e/round-1
agent-e2e run .agent-e2e/round-1/test_offer.py --variant drift
agent-e2e guard src/agent_e2e/demo/test_offer.py .agent-e2e/round-1/test_offer.py
agent-e2e bench --candidate .agent-e2e/round-1/test_offer.py
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz
agent-e2e maintain --suite src/agent_e2e/flaky --variant slow --workers 1 --shards 1 --probe 1
agent-e2e aggregate --collect-root artifacts/demo-103 --out artifacts/aggregate
```

seed 只用于创建临时副本，原始 demo 用例保持不变。guard 只允许定位器范围内的修改。
bench 同时包含按钮改名对照和错误价格对照。隐藏预期价格失败的候选会被拒绝。
maintain 保留每次尝试，把缺失或跳过的用例标为 blocked，检查自定义清理证据，并默认
要求连续三轮全量通过。产品、交互、环境和 blocked 用例会记为 `suspended`；已验证的定位器
补丁仍会推进，但挂起项会阻止给出通过结论。[失败分类](docs/engineering.md#failure-taxonomy)
列出了公开版会分类哪些失败，以及哪些有意留给人工或 Agent 复核。

`run`、`bench` 和 `maintain` 默认保留最新 5 份报告目录（`--keep N`），把
`<out>/latest/` 更新为小型跳转页和 `pointer.json`，并轮转同类型的旧时间戳目录。
运行报告和维护报告是离线 HTML，支持 EN/中文切换、按 YAML 可选 `owner` 字段筛选、
尝试/重试表和用例分页，并写出包含计划步骤、操作和证据路径的 `execution.md`。

内置 `flaky` 套件展示：
按钮改名得到 `locator-review`，加载遮罩（`slow`）得到 `interaction-review`，搜索丢失和
分页漂移得到 `product-review`，页面不可用得到 `execution`。维护还会记录 `FlakyDiagnosis`
及证据（例如由 `requestfailed` 信号识别 dropped request，由网络/5xx 证据识别 outage）
和修复策略；分页漂移因现有证据不足以可靠区分，保守地保留为 `product-review`。只有
`locator-review` 会自动修复，其余挂起并如实报告。

统一知识 provider 为 author 和 maintenance 提供词法、embedding、合成实时和可选 rerank
路由，并保留稳定引用。`agent-e2e index` 写入包含语料、分块和模型指纹的 manifest，复用未变
分块的 embedding 向量，从部分 checkpoint 继续批次，`--check` 可以在不调用模型的情况下
检测过期索引。rerank 默认关闭；显式启用后路由失败会 blocked 或明确标记 fallback。原有
混合检索消融继续作为 smoke regression：

```sh
agent-e2e index --embedding --output .agent-e2e/knowledge.npz
agent-e2e index --check --output .agent-e2e/knowledge.npz --embedding-model "$AE_EMBEDDING_MODEL"
agent-e2e search "cleanup basket" --db .agent-e2e/knowledge.npz --knowledge-mode embedding
agent-e2e hybrid-search "returns policy within 30 days receipt"
agent-e2e hybrid-eval --out artifacts/hybrid-eval
agent-e2e retrieval-eval --out artifacts/retrieval-eval \
  --min-hit-at-k 0.8 --min-mrr 0.7
```

`retrieval-eval` 使用选定的 `KnowledgeProvider` 运行合成 golden query 集。
默认查询位于 `examples/retrieval-eval/queries.json`，也可以用 `--queries` 指定另一个
JSON 文件。命令会写出逐条引用和指标的离线报告，质量门槛不满足时返回非零状态码。
默认查询和语料都是公开合成内容。内部部署可以通过 `--queries` 使用已授权的内部评测集，
不要把该评测集提交到本仓库。

已授权的 Jenkins 连接可以读取已有构建，也可以在明确要求时启动构建，具体见[运行手册](docs/operations.zh-CN.md)。
客户端会校验只包含计数的结果，矛盾的测试证据不能被传输成功覆盖。`agent-e2e aggregate`
可以把多个 run 或 maintenance 目录合并成一份离线计数报告；加上 `--require-manifests`
和 `--expected-commit` 后会校验每个子目录的 `child-manifest.json`（commit、feature、
计数之和、清理状态和本地相对报告路径）。缺失、计数不一致、blocked 或清理状态未知的子任务
都不会变成 SUCCESS。`maintain --child-manifest PATH --commit SHA` 负责写出该摘要；
[Jenkinsfile.parallel](Jenkinsfile.parallel) 是参考父 job 并发示例，会固定 commit、
回收子构建产物并调用该命令。

### 只读 MCP 桥接

```sh
agent-e2e mcp-server --report artifacts/maintenance/latest \
  --knowledge-root src/agent_e2e/knowledge
```

`mcp-server` 通过标准输入输出的换行分隔 JSON-RPC 提供 MCP 服务，不依赖额外 SDK。
它暴露只读工具 `get_run_summary`、`list_unstable_cases`、`get_case_evidence` 和
`search_knowledge`，只读取配置的本地报告和可选知识语料。证据文本有长度上限，
类似凭据的元数据键会被剥离；不提供 shell、写文件、CI 触发或工单写入。
客户端配置示例见 [examples/mcp-config.json](examples/mcp-config.json)。

### 本地 CI 报告闭环

```sh
agent-e2e ci-loop --collect-root examples/ci-loop/initial \
  --resolutions examples/ci-loop/resolutions.json \
  --after-collect-root examples/ci-loop/after \
  --expected-commit demo1234 --out artifacts/ci-loop
```

`ci-loop` 用 `aggregate` 校验子任务 manifest 和报告，从 failed、blocked、unstable
和重试后通过（retry-then-passed）用例生成维护队列，并写出
`aggregate-initial/`、`queue.json`、`gate.json` 和 `report.md`。
`verified` 处理结果必须声明 `attempts: 1` 且 `reruns: 0`，且只有定位器范围内的
条目可以被验证为通过。挂起或被拒绝的处理结果会阻塞门禁；即使所有条目都验证通过，
仍必须通过 `--after-collect-root DIR` 证明维护后的全量父任务回归干净，才能返回
`verified`（退出码 0）。缺少 manifest、计数不一致、commit 不一致或清理失败会让父任务
变成 FAILURE 并阻塞闭环。该命令只是基于产物的门禁模拟器，浏览器验证和修复仍由
`maintain` 与 `run` 负责。可运行示例见 [examples/ci-loop](examples/ci-loop/README.md)。

## 你会看到什么

成功运行会打印报告路径并写出 `summary.md`：

```text
# Passed

Attempts: 1

- PRINT-01 · passed · passed

pytest exits: [0]
```

失败尝试会保留每个操作以及预期值和实际值：

```text
# Review required

Attempts: 1

- PRINT-01 · failed · failed
  - receipt / op-008 · check_text at test_offer.py:16 · assertion · evidence: attempt-01/case-001/op-008-after.json

pytest exits: [1]
```

离线报告不需要服务器即可打开。第一张图是故意错误价格对照的复核报告，第二张是收敛后的
维护报告。

![离线运行报告，显示总价检查失败](docs/report.png)

![维护报告，显示连续通过和维护队列](docs/maintenance.png)

一小份精选的本地输出（报告 HTML/JSON/summary/执行日志、失败截图和 DOM 摘要、
维护复核、混合检索消融和探索交接）保存在 [examples/results](examples/results/README.md)。

## 实测结果

2026-12-25 至 2026-12-27 使用内置合成商店、Chromium 和项目虚拟环境得到的本地实测。
这些是可复现的演示数据，不是企业部署指标。

| 演练 | 结果 |
| --- | --- |
| `python -m pytest -q` | 196 个测试通过 |
| `agent-e2e bench` | 5/5 对照全部匹配：基线通过、drift 失败、候选通过、drift 重跑 3 次通过、错误价格回归被捕获 |
| 103 用例 base 维护（`--baskets 100 --workers 4 --shards 8 --streak 1 --probe 1 --rounds 0`） | 单波次 103/103 通过，50.64 s；创建并清理 100 个 basket，103 行 cleanup 全部验证 |
| intermittent 维护（`--variant intermittent --baskets 1 --streak 2`） | 4 用例、3 波次、修复 1 个不稳定用例、60.55 s、verified |
| `agent-e2e hybrid-eval` | vector top-1 0.75 / hit@3 0.875 / MRR 0.812 / 新页面 0；hybrid 0.875 / 0.875 / 0.896 / 新页面 1；hybrid+rerank 0.75 / 0.875 / 0.833 / 新页面 1 |
| `agent-e2e retrieval-eval` | 合成 golden set：top-1 0.8 / hit@K 1.0 / MRR 0.9 / blocked 0 |
| `agent-e2e ci-loop` 示例 | 重试后通过用例进入队列（queued）；挂起处理阻塞（blocked）；只有零重跑验证且维护后父任务干净时才 verified |
| `agent-e2e explore-agent ... --portal` | 状态 done、登录成功、5 步、写出交接文件 |

重排开关默认关闭：在这组小语料上，它让一条歧义查询的 top-1 变差，与[检索设计](docs/retrieval.md)
中的结论一致。精选输出见 [examples/results](examples/results/README.md)。

## 证据和边界

每个操作可以保存前后截图、DOM 摘要、源码位置、耗时和追加写入的事件记录。自定义
origin 默认关闭采集。实验应使用合成输入和本地 artifacts。每次尝试的 `console.jsonl`
和 `network.jsonl` 只保留级别、状态码、方法和资源类型，不保存 URL、请求头、响应体或
console 文本。公开版报告是离线 HTML 加 JSON/Markdown，支持 EN/中文切换、负责人筛选、
尝试/重试与分页、`execution.md`，以及本地 `latest/` 跳转和 `--keep` 轮转。不包含视频、
远端报告服务或外部发布器；`aggregate` 只合并计数。详见
[报告边界](docs/engineering.md#reporting-boundaries)。

公开版将这些规则做成可执行约束。

- 生成用例不使用 Page Object；任一 UI 操作最多打开两个文件就要落到裸 Playwright 定位器（两开法则）。
- YAML steps 和 Python steps 必须一一对应。
- 业务期望值不在修复白名单内。
- API fixture 负责造数和验证清理，UI 断言仍必须在浏览器中完成。
- 每条用例使用独立 browser context。
- 不能用 sleep 掩盖就绪问题。
- 产品问题、交互问题、环境问题、缺失、跳过和 cleanup unknown 都会阻止放行。
- 内置演练中的定位器候选必须通过负向对照。

架构层次和企业能力到公开抽象的映射见[架构说明](docs/architecture.md)，工程取舍见
[架构决策](docs/decisions.md)。证据和隐私
说明见[工程设计](docs/engineering.md)，混合检索背景见[检索设计](docs/retrieval.md)，
并行运行和 Jenkins 说明见[运行手册](docs/operations.zh-CN.md)。仓库使用 MIT License，
并附有[安全指引](SECURITY.md)和[贡献指南](CONTRIBUTING.md)。

## 设计说明与延伸阅读

| 主题 | 文档 |
| --- | --- |
| 架构、能力映射、环境/约定/CI 设计背景 | [architecture](docs/architecture.md) |
| 证据、失败分类与隐私 | [engineering](docs/engineering.md) |
| 探索状态机设计 | [exploration](docs/exploration.md) |
| 混合检索与排序研究 | [retrieval](docs/retrieval.md) |
| 分片、修复循环与 Jenkins | [运行手册](docs/operations.zh-CN.md) · [English](docs/operations.md) |
| 架构决策：冷启动运行时、RAG 与微调、修复边界、只读工具 | [decisions](docs/decisions.md) |

探索和检索说明描述设计背景，不包含内部 URL、数据或效果指标。企业部署的效果指标有意
不发布。中文文档覆盖 README 和运行手册，设计说明为英文。

## 开发检查

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
agent-e2e hybrid-eval --out artifacts/hybrid-eval
agent-e2e retrieval-eval --out artifacts/retrieval-eval
python tools/release.py
```

本地流程不要发布运行产物，也不要修改外部 issue。
