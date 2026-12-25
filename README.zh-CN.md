# Agent E2E

[English](README.md) · [架构说明](docs/architecture.md) · [运行手册](docs/operations.zh-CN.md) · [编写 Skill](.agents/skills/author-e2e/SKILL.md) · [修复 Skill](.agents/skills/repair-e2e/SKILL.md) · [维护 Skill](.agents/skills/maintain-e2e/SKILL.md)

**面向用例编写、故障修复和无人值守维护的 Agent 驱动 E2E 测试框架。**

Agent E2E 将验收标准和浏览器探索结果转成成对的 Python 与 YAML 用例。
用例由 pytest 确定性执行并记录操作证据。受边界约束的修复流程可以调整定位器，
同时保留业务断言。维护流程会保留间歇性失败、隔离候选补丁，并在连续干净波次后
才报告成功。

仓库使用合成版画商店和本机 loopback 服务，因此不需要账号、远程测试系统或模型 Key
就能重现完整流程。公开版是更大型企业系统的有意抽象。[架构说明](docs/architecture.md)
列出了保留、简化、只提供接口以及不公开的能力。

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

## 探索和编写用例

交互探索需要单独安装 [Playwright CLI](https://github.com/microsoft/playwright-cli)。
只使用合成站点或明确授权的 origin。

```sh
agent-e2e serve --port 4173
agent-e2e explore http://127.0.0.1:4173 --session offer --out artifacts/explore
```

explore 会创建独立 session，打开 origin，执行 snapshot，关闭 session 并保存
`exploration.json`。浏览器状态不会复制进测试。

设置 `AE_GENERATION_URL`、`AE_GENERATION_MODEL` 和仅存在于环境中的 Key 后，可以生成并
验证用例。

```sh
agent-e2e author "重复应用 PAPER10 后折扣仍为 $4.00，总价仍为 $36.00" \
  --snapshot artifacts/explore/exploration.json \
  --db .agent-e2e/knowledge.npz --out cases --verify
```

author 会检索带引用的段落，请求一个 JSON 封装，检查 AST 和 YAML 契约，写出成对文件，
并可选地启动 Chromium 验证。`author-fake` 使用同一个生成端点，只替换需求来源：从本地
Markdown 或 JSON 文件读取需求而不接入 Jira，并保留需求 key 和 title。

```sh
agent-e2e author-fake examples/fake-requirement.md --out cases --verify
```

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
要求连续三轮全量通过。

已授权的 Jenkins 连接可以读取已有构建，也可以在明确要求时启动构建，具体见[运行手册](docs/operations.zh-CN.md)。
客户端会校验只包含计数的结果，矛盾的测试证据不能被传输成功覆盖。

## 证据和边界

每个操作可以保存前后截图、DOM 摘要、源码位置、耗时和追加写入的事件记录。自定义
origin 默认关闭采集。实验应使用合成输入和本地 artifacts。

公开版将这些规则做成可执行约束。

- 生成用例不使用 Page Object；任一 UI 操作最多打开两个文件就要落到裸 Playwright 定位器（两开法则）。
- YAML steps 和 Python steps 必须一一对应。
- 业务期望值不在修复白名单内。
- API fixture 负责造数和验证清理，UI 断言仍必须在浏览器中完成。
- 每条用例使用独立 browser context。
- 不能用 sleep 掩盖就绪问题。
- 产品问题、环境问题、缺失、跳过和 cleanup unknown 都会阻止放行。
- 内置演练中的定位器候选必须通过负向对照。

架构层次和私有能力到公开抽象的映射见[架构说明](docs/architecture.md)。证据和隐私说明见[工程设计](docs/engineering.md)，
并行运行和 Jenkins 说明见[运行手册](docs/operations.zh-CN.md)。仓库使用 MIT License，并附有[安全指引](SECURITY.md)。

## 开发检查

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python tools/release.py
```

本地流程不要发布运行产物，也不要修改外部 issue。
