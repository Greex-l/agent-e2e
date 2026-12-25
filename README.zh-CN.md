# Agent E2E

[English](README.md) · [架构说明](docs/architecture.zh-CN.md) · [工程设计](docs/engineering.zh-CN.md) · [探索设计](docs/exploration.zh-CN.md) · [检索设计](docs/retrieval.zh-CN.md) · [运行手册](docs/operations.zh-CN.md)

Skills：[编写 Skill](.agents/skills/author-e2e/SKILL.md) · [修复 Skill](.agents/skills/repair-e2e/SKILL.md) · [维护 Skill](.agents/skills/maintain-e2e/SKILL.md) · [贡献指南](CONTRIBUTING.md)

**面向用例编写、故障修复和无人值守维护的 Agent 驱动 E2E 测试框架。**

Agent E2E 将验收标准和浏览器探索结果转成成对的 Python 与 YAML 用例。
用例由 pytest 确定性执行并记录操作证据。受边界约束的修复流程可以调整定位器，
同时保留业务断言。维护流程会保留间歇性失败、隔离候选补丁，并在连续干净波次后
才报告成功。

仓库使用合成版画商店和本机 loopback 服务，因此不需要账号、远程测试系统或模型 Key
就能重现完整流程。公开版是更大型企业系统的有意抽象。[架构说明](docs/architecture.zh-CN.md)
列出了保留、简化、只提供接口以及不公开的能力。

## 三个闭环与两条保证

| 闭环 | 做什么 |
| --- | --- |
| 编写 | 需求与探索结果转成 Python/YAML 用例对，经 AST 和 YAML 契约检查；`--verify` 回传有界失败证据重写。 |
| 修复 | 失败证据形成诊断和受 guard 约束的定位器候选，并接受负向对照检查。 |
| 维护 | 分片波次、隔离候选、挂起非脚本问题，连续干净波次后才给出通过结论。 |

两条保证：不弱化业务断言；跳过、缺失、混合结果、挂起和 cleanup unknown 都不会变成通过。

## 目录

- [三个闭环与两条保证](#三个闭环与两条保证)
- [概念与术语](#概念与术语)
- [完整流程](#完整流程)
- [快速开始](#快速开始)
- [仓库结构](#仓库结构)
- [探索和编写用例](#探索和编写用例)
- [执行、诊断、修复和维护](#执行诊断修复和维护)
- [你会看到什么](#你会看到什么)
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
- **知识索引（RAG）**：用 BM25、TF-IDF/SVD 和 RRF 检索带引用的笔记，可选融合 embedding 索引。
- **Triage**：把运行证据转成复核队列。失败后通过的历史标记为 `unstable`，不算通过。
- **波次与连续通过**：一次全量运行是一轮波次。维护要求连续干净波次；挂起项会阻止给出通过结论。
- **Variant、drift、bug 和 intermittent**：合成商店的运行模式，用于复现 UI 漂移、总价缺陷和重试后通过；`bench` 用这些对照运行原始和候选用例。

## 完整流程

```text
需求 provider
    ↓
Playwright CLI explore → snapshot 和探索证据
    ↓
author 编排器 → Python/YAML → AST 和 YAML 契约检查
    ↓
pytest 执行器 → 截图、DOM 摘要、events 和离线报告
    ↓
triage 与 RAG → 诊断 → 受 guard 约束的定位器候选
    ↓
修复验证 → 负向对照 → 连续干净维护波次
    ↓
Jenkins 调度和只包含计数的汇总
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
src/agent_e2e/       CLI、author/explore、runner/plugin/evidence、guard/bench、
                     maintenance/shards、retrieval、report、demo、scenarios、web
docs/                architecture、engineering、exploration、retrieval、operations
                     （英文和中文版本）
examples/            供 author-fake 使用的本地假需求
tests/               单元、浏览器和集成测试
tools/               本地/OpenAI 兼容适配器、CI 驱动和发布检查
Jenkinsfile          单 job 定时维护流水线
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
`exploration.json`。浏览器状态不会复制进测试。[探索设计](docs/exploration.zh-CN.md)
描述了该有界会话背后的私有状态机（恒定上下文预算、页面摘要压缩、行动熔断和完成门）。

设置 `AE_GENERATION_URL`、`AE_GENERATION_MODEL` 和仅存在于环境中的 Key 后，可以生成并
验证用例。

```sh
agent-e2e author "重复应用 PAPER10 后折扣仍为 $4.00，总价仍为 $36.00" \
  --snapshot artifacts/explore/exploration.json \
  --db .agent-e2e/knowledge.npz --out cases --verify
```

author 会检索带引用的段落，请求一个 JSON 封装，检查 AST 和 YAML 契约，写出成对文件，
并可选地启动 Chromium 验证。`author-fake` 使用同一个生成端点，只替换需求来源：从本地
Markdown 或 JSON 文件读取 key、title、component、priority 和可选 test steps，在计划中
保留需求身份与测试步骤，并可用 `--writeback` 记录本地 `authored`/`automated`/`failed`
状态。远端工单回写保持私有。

```sh
agent-e2e author-fake examples/fake-requirement.md --out cases --verify \
  --writeback .agent-e2e/requirement-status.json
```

带 `--verify` 时，失败运行会整理成有界失败证据并回传给模型重写；`--verify-retries`
默认为 1，最多 2 次。需求系统读写与回写、原始 CLI 源码归档和多用例编写保持私有，详见
[生成链路边界](docs/architecture.zh-CN.md#生成链路边界)。

## 执行、诊断、修复和维护

```sh
agent-e2e run cases/test_offer.py --repeat 3
agent-e2e triage artifacts/run-YYYYMMDD-HHMMSS-xxxxxx
agent-e2e seed .agent-e2e/round-1
agent-e2e run .agent-e2e/round-1/test_offer.py --variant drift
agent-e2e guard src/agent_e2e/demo/test_offer.py .agent-e2e/round-1/test_offer.py
agent-e2e bench --candidate .agent-e2e/round-1/test_offer.py
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz
```

seed 只用于创建临时副本，原始 demo 用例保持不变。guard 只允许定位器范围内的修改。
bench 同时包含按钮改名对照和错误价格对照。隐藏预期价格失败的候选会被拒绝。
maintain 保留每次尝试，把缺失或跳过的用例标为 blocked，检查自定义清理证据，并默认
要求连续三轮全量通过。产品、环境和 blocked 用例会记为 `suspended`；已验证的定位器
补丁仍会推进，但挂起项会阻止给出通过结论。[失败分类](docs/engineering.zh-CN.md#失败分类)
列出了公开版会分类哪些失败，以及哪些有意留给人工或 Agent 复核。

已授权的 Jenkins 连接可以读取已有构建，也可以在明确要求时启动构建，具体见[运行手册](docs/operations.zh-CN.md)。
客户端会校验只包含计数的结果，矛盾的测试证据不能被传输成功覆盖。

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

## 证据和边界

每个操作可以保存前后截图、DOM 摘要、源码位置、耗时和追加写入的事件记录。自定义
origin 默认关闭采集。实验应使用合成输入和本地 artifacts。每次尝试的 `console.jsonl`
和 `network.jsonl` 只保留级别、状态码、方法和资源类型，不保存 URL、请求头、响应体或
console 文本。公开版报告是单语离线 HTML 加 JSON，不包含视频、中英文切换、备份轮转或
跨 job 聚合；详见[报告边界](docs/engineering.zh-CN.md#报告边界)。

公开版将这些规则做成可执行约束。

- 生成用例不使用 Page Object；任一 UI 操作最多打开两个文件就要落到裸 Playwright 定位器（两开法则）。
- YAML steps 和 Python steps 必须一一对应。
- 业务期望值不在修复白名单内。
- API fixture 负责造数和验证清理，UI 断言仍必须在浏览器中完成。
- 每条用例使用独立 browser context。
- 不能用 sleep 掩盖就绪问题。
- 产品问题、交互问题、环境问题、缺失、跳过和 cleanup unknown 都会阻止放行。
- 内置演练中的定位器候选必须通过负向对照。

架构层次和私有能力到公开抽象的映射见[架构说明](docs/architecture.zh-CN.md)。证据和隐私
说明见[工程设计](docs/engineering.zh-CN.md)，混合检索背景见[检索设计](docs/retrieval.zh-CN.md)，
并行运行和 Jenkins 说明见[运行手册](docs/operations.zh-CN.md)。仓库使用 MIT License，
并附有[安全指引](SECURITY.md)和[贡献指南](CONTRIBUTING.md)。

## 设计说明与延伸阅读

| 主题 | 中文 | English |
| --- | --- | --- |
| 架构与能力映射 | [架构说明](docs/architecture.zh-CN.md) | [architecture](docs/architecture.md) |
| 证据、失败分类与隐私 | [工程设计](docs/engineering.zh-CN.md) | [engineering](docs/engineering.md) |
| 探索状态机设计 | [探索设计](docs/exploration.zh-CN.md) | [exploration](docs/exploration.md) |
| 混合检索与排序研究 | [检索设计](docs/retrieval.zh-CN.md) | [retrieval](docs/retrieval.md) |
| 环境与数据层设计 | [环境与数据层](docs/environment.zh-CN.md) | [environment](docs/environment.md) |
| 工程约定与溯源 | [工程约定与溯源](docs/conventions.zh-CN.md) | [conventions](docs/conventions.md) |
| CI 与无人值守维护 | [CI 与无人值守](docs/ci.zh-CN.md) | [ci](docs/ci.md) |
| 分片、修复循环与 Jenkins | [运行手册](docs/operations.zh-CN.md) | [operations](docs/operations.md) |

探索、检索、环境、约定和 CI 说明描述私有设计，不包含私有 URL、数据或效果指标。私有
部署的公开效果指标有意不发布。

## 开发检查

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python tools/release.py
```

本地流程不要发布运行产物，也不要修改外部 issue。
