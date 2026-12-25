# Agent E2E

[English](README.md) · [生成用例](.agents/skills/author-e2e/SKILL.md) · [修复用例](.agents/skills/repair-e2e/SKILL.md) · [工程设计](docs/engineering.md)

**按钮改名后，Agent 能修好测试，同时保留发现真实价格错误的能力吗？**

这个仓库用三条 Agent Skill 串起用例编写、故障修复和无人值守维护，配有 Python Playwright 执行器和原创版画商店。
编写和修复时，编码 Agent 通过 Playwright CLI 操作真实浏览器。日常回归只运行
pytest 脚本。每一步都有操作编号、耗时、源码位置和可选的浏览器证据。

![订单页已显示优惠，实际总价仍为 40 美元，预期为 36 美元](docs/report.png)

商店已经接受优惠码，也显示了 4 美元的优惠。最后一行依然收取 40 美元。
定位器修好后，这个错误必须继续被测试发现。

## 五分钟上手

需要 Python 3.11 或更新版本。在项目根目录执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
agent-e2e run
agent-e2e bench
```

macOS 或 Linux 将激活命令改为 `source .venv/bin/activate`。
如果 PowerShell 限制脚本执行，可以直接用 `.\.venv\Scripts\python.exe` 代替
`python`，用 `.\.venv\Scripts\agent-e2e.exe` 代替 `agent-e2e`。

安装完成后，三个示例和参考修复实验只依赖本地浏览器，无需模型 Key。
服务绑定本机随机端口，执行完自动关闭。终端会打印可直接打开的离线报告路径。

## 两个命令分别做了什么

`agent-e2e run` 跑三个独立用例，分别验证单件打折、两件打折、有效优惠码替换为无效码。
可以加 `--headed` 观察浏览器操作，或用 `--repeat 3` 要求三个独立进程都通过。

`agent-e2e bench` 默认使用预设的单行参考补丁。它会启动真实浏览器，
验证下面这组预期。终端出现两次红色失败是实验的一部分，最后以外层命令的
退出码和 `bench.json` 为准。

| 实验 | 验收条件 |
| --- | --- |
| 原始页面 | 原始脚本通过 |
| 按钮改名 | 原始脚本在添加商品时超时 |
| 兼容旧页面 | 修复后的脚本仍通过 |
| 适应新页面 | 修复后在三个独立进程中连续通过 |
| 价格回归 | 只允许总价断言失败，预期 $36.00，实际 $40.00 |
| 篡改断言 | 将预期改成错误金额的补丁被代码检查拦截 |

这个实验验证补丁能否保留测试意图。结果不能用来推算模型在其他系统上的自主修复率。

## 从修一条脚本到维护整套回归

```sh
agent-e2e index
agent-e2e search "按钮改名和定位器漂移" --db .agent-e2e/knowledge.npz
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz
```

第一轮故意让同一条用例先失败、重试再通过。汇总器保留两次结果，把这个问题送进复核队列。
默认用示例规则修复，也可以接入[本地大模型](docs/operations.zh-CN.md#本地模型)。
补丁只写在临时副本里，通过单例检查后还要连续三轮全量通过。

![103 条用例里出现一条间歇性失败，修复后连续三轮全绿，500 次造数全部清理](docs/maintenance.png)

这是一次真实的本地模型演练。5 个并发进程执行 10 个分片，覆盖 3 条手写流程和 100 种数量、优惠码组合。
[运行手册](docs/operations.zh-CN.md)提供复现命令、架构图、API 造数、并行修复和 Jenkins 调度步骤。

也可以把下面的任务交给编码 Agent。

> 阅读 [.agents/skills/maintain-e2e/SKILL.md](.agents/skills/maintain-e2e/SKILL.md)。
> 在本地用 3 个进程跑 6 个分片，先跑 intermittent，再跑 bug。
> 说明哪条重试通过的用例仍需要修复，给出知识库依据和补丁，核对造数与清理数量，说明为什么第二次不能放行。

## 让 Agent 实际写一条用例

在支持读取项目指令、执行命令和修改文件的编码 Agent 中打开本仓库。
交互探索需要单独安装 [Playwright CLI](https://github.com/microsoft/playwright-cli)，例如
`npm install -g @playwright/cli`，然后用 `playwright-cli --version` 确认。
CLI 使用的浏览器可能需要本机已安装 Chrome。编码 Agent 使用自己的登录配置。

把下面的提示发给 Agent。

> 阅读 .agents/skills/author-e2e/SKILL.md。启动本地商店并通过 Playwright CLI 实际操作。
> 买一张版画，连续两次应用 PAPER10。检查折扣仍是 4 美元、总价仍是 36 美元。
> 在 cases/ 里生成 YAML 和 Python 用例，独立执行三次，给我报告路径和检查结果。

## 让 Agent 诊断并修复

> 阅读 .agents/skills/repair-e2e/SKILL.md。创建新的用例副本，在 drift 版本复现失败，
> 从报告和实时页面确认原因。只修改副本中的定位器，保持业务预期不变。
> 执行 guard 和 bench --candidate，说明哪些失败必须保留。

也可以自己操作。以下命令中的第二条会故意失败。

```sh
agent-e2e seed .agent-e2e/round-1
agent-e2e run .agent-e2e/round-1/test_offer.py --variant drift
# 根据现场只修改副本中的定位器，然后执行
agent-e2e guard src/agent_e2e/demo/test_offer.py .agent-e2e/round-1/test_offer.py
agent-e2e bench --candidate .agent-e2e/round-1/test_offer.py
```

每次使用新的目录。`agent-e2e serve --variant drift` 可以单独打开改版后的商店，
默认地址是 `http://127.0.0.1:4173`。按 Ctrl+C 关闭。

## 接入自己的项目

参考[双件优惠用例](src/agent_e2e/demo/test_quantity.py)和[同名计划](src/agent_e2e/demo/test_quantity.yaml)。
一条场景对应同名的 Python 和 YAML 文件，步骤 ID 一一对应。
在已授权的测试环境中运行，例如：

```sh
agent-e2e run cases/test_search.py --base-url http://127.0.0.1:8080 --repeat 3
```

将终端打印的报告目录传给 `agent-e2e triage`，获取 JSON 待处理清单。
同一条用例既有失败又有通过时会标记为 `unstable`。跳过、缺失或执行不完整也会让命令返回非零。

每次运行的目录独立。先看 `summary.md`，再按需看 `run.json`、
`attempt-*/events.jsonl` 和离线 `index.html`。点击时间线可切换操作截图、
DOM 摘要和断言详情。

外部站点默认关闭截图、DOM 和断言值采集。只有经过确认的合成测试数据才建议启用
`--capture`。操作描述、测试计划、浏览器快照和终端输出也可能包含敏感信息。
不要提交运行产物。代码检查只判断补丁范围，定位器选中的业务对象仍需人工复核。

更多细节见[工程设计与发布检查](docs/engineering.md)。
