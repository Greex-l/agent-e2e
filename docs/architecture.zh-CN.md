# 架构说明

[English](architecture.md) · [快速开始](../README.zh-CN.md) · [工程设计](engineering.zh-CN.md) · [探索设计](exploration.zh-CN.md) · [检索设计](retrieval.zh-CN.md)

Agent E2E 是一个面向 Agent 驱动 E2E 工作流的公开合成实现。各层职责边界清晰，模型可以
参与编写和修复，而普通执行保持确定性。

## 数据流

```text
RequirementProvider
        │ 需求文本和验收条件
        ▼
Playwright CLI 探索
        │ exploration.json，包含命令和快照
        ▼
author 编排器
        │ 检索引用 + 生成 JSON
        ├── AST 契约检查
        ├── YAML 计划检查
        └── 成对 Python/YAML 用例归档
        ▼
pytest 插件和执行器
        │ 每用例独立浏览器上下文、独立尝试
        ├── 步骤和操作记录
        ├── 开启采集时的截图和 DOM 摘要
        └── 离线 HTML 和 JSON 报告
        ▼
triage 与 RAG
        │ 失败分类和 file#line 引用
        ▼
修复与 guard
        │ 仅定位器候选 + 负向对照
        ▼
维护与 Jenkins
        │ 分片、隔离候选、清理核对和连续通过计数
```

## 分层职责

| 层 | 公开实现 | 职责 |
| --- | --- | --- |
| Agent Skill 层 | `.agents/skills/` | 面向编写、修复和维护的可读规则 |
| Playwright CLI 探索 | `src/agent_e2e/explorer.py` | 有界的 `open`、`snapshot`、`close` 会话和本地转录 |
| author 编排器 | `src/agent_e2e/author.py` 和 `requirements.py` | 检索、生成、AST/YAML 校验和成对写出 |
| Python/YAML 用例层 | `src/agent_e2e/demo/` 和 `scenarios/` | 每个 Python/YAML 对只包含一个有序场景 |
| pytest 执行与证据 | `runner.py`、`plugin.py`、`evidence.py` | 独立进程、浏览器上下文、操作记录和报告 |
| RAG 层 | `retrieval.py`、`remote_index.py` | 离线 BM25、TF-IDF、确定性 SVD 和 RRF，加可选 embedding |
| API fixture 层 | `api.py` 和 `scenarios/` | 合成造数、归属和可验证清理 |
| 修复与 guard 层 | `guard.py`、`bench.py`、`maintenance.py` | 仅定位器修改、候选隔离和回归敏感验证 |
| 维护编排 | `shards.py`、`summary.py`、`maintenance.py` | LPT 分片、重试、复核队列、清理状态和连续通过 |
| Jenkins 调度 | `jenkins.py`、`Jenkinsfile` | 仅计数的构建轮询和严格摘要判定 |

## 私有能力映射

下表只列出能力类别，不暴露私有 URL、标识、账号、供应商、代码或效果指标。

| 私有能力 | 公开抽象 | 状态 | 边界 |
| --- | --- | --- | --- |
| 需求和测试步骤来源 | `RequirementProvider`、`FakeRequirementProvider` | 仅提供接口抽象 / Interface abstraction | fake provider 读取本地 Markdown 或 JSON，不包含 Jira 连接 |
| 需求到用例归档与回写 | 预留 `CaseArchive` 契约、本地成对文件和 `LocalRequirementStatus` | 公开版简化 / Simplified | `author-fake --writeback` 把 authored/automated/failed 状态记入本地 JSON，并在计划中保留需求 key/title/test steps；外部工单回写保持私有 |
| 交互式 Portal 探索 | `explorer.py` | 公开版简化 / Simplified | 公开探索器执行有界的 `open`、`snapshot`、`close`；私有探索状态机只在[探索设计](exploration.zh-CN.md)中描述 |
| 多 feature 编写 | `author.py`，每次调用输出一个用例目录 | 公开版简化 / Simplified | 公开命令每次只编写一条用例 |
| 环境、profile、租户和认证隔离 | loopback 商店和 `--base-url` 校验 | 私有环境不公开 / Private environment | 不附带企业 profile、登录系统或凭据，见[环境与数据层](environment.zh-CN.md) |
| API 造数与归属 | 预留 `DataFactory` 契约和 `api.seed_basket` | 公开版简化 / Simplified | 示例拥有合成购物篮，删除后验证 404 |
| UI 断言与 API 造数分离 | 场景 fixture 和浏览器断言 | 完整保留 / Completely retained | API 响应不能替代必需的 UI 检查 |
| 知识检索 | 形如 `KnowledgeProvider` 的本地索引和可选 embedding 适配器 | 公开版简化 / Simplified | 语料小且为合成内容，远程服务只是可选接口 |
| RAG 评测集与排序研究 | 检索分数和带 `file#line` 的引用结果 | 私有环境不公开 / Private environment | 不包含评测集、排序研究或私有指标，见[检索设计](retrieval.zh-CN.md) |
| 定位器修复 guard 与负向对照 | `guard.py` 和 `bench.py` | 完整保留 / Completely retained | 业务预期值不在编辑白名单内 |
| 不稳定失败根因分类 | 分片分类和 blocked 策略 | 公开版简化 / Simplified | 定位器、产品、交互、执行和 fixture 类别是合成示例 |
| 多 worker 套件执行 | `shards.py` 和 LPT 分区 | 完整保留 / Completely retained | worker 运行本地浏览器进程和冻结套件副本 |
| 父子 Jenkins job 与报告聚合 | `jenkins.py` 和仅计数的 `Jenkinsfile` | 公开版简化 / Simplified | 不包含私有 job 名、节点或报告服务，见 [CI 与无人值守](ci.zh-CN.md) |
| 小时级会话续跑 | 维护 checkpoint JSON | 公开版简化 / Simplified | 公开 checkpoint 是本地有限状态，不包含守护进程或跨会话续跑 |
| 双语报告、备份与企业发布 | 离线 HTML 和预留 `ReportPublisher` 契约 | 公开版简化 / Simplified | 不连接外部报告发布器或私有存储 |

状态标签含义明确：`完整保留` 表示公开机制；`公开版简化` 表示更小的合成版本；
`仅提供接口抽象` 表示只有契约而没有私有实现；`私有环境不公开` 表示依赖授权企业系统、
有意不公开的能力。这些标签都不声称公开 demo 具备私有部署的规模。

## 架构规则

生成用例刻意保持直接。它们使用 `ui.page` 和 author 校验器允许的少量操作。Page Object、
任意 import、sleep、子进程和网络调用都在契约之外。YAML 步骤必须和 Python
`with ui.step(...)` 块按顺序一一对应。

手写套件遵循同样的架构刹车：不使用 Page Object 或 UI Flow 类，不跨 feature import，
遵守两开法则。从用例的任一 UI 操作出发，最多打开两个文件就必须落到裸 Playwright 定位器
（case → helper → 裸定位器）。

修复边界比编写边界更窄。`guard.py` 比较原始和候选 AST，拒绝修改业务断言。内置 bench
让候选分别经过按钮改名对照和错误价格对照。只有当测试仍能抓住错误价格时，定位器修复
才有意义。

自定义套件维护有独立的清理状态。只有 setup 和 cleanup 信号核对一致的行才是
`verified`。没有任何 fixture 信号的行是 `unknown`，不一致是 `failed`。两种状态都会
阻止干净波次。自定义用例在计划中声明 `fixture`/`basket`/`data_factory`，或测试函数
除 `ui`/`page` 外还接收 fixture 参数时，会被视为需要清理；parametrize 参数不在此列。

维护流程把可修的定位器问题和产品、环境、blocked 等挂起问题分开。后续提案会收到上一次
候选代码及其失败证据。已验证的定位器补丁仍会进入下一轮组合复验，但挂起项会保持可见并
阻止给出通过结论；只剩挂起项时停止并报告。

## 生成链路边界

公开版有两条编写路径。Skill 路径中，编码 Agent 按 `author-e2e` 操作 Playwright CLI 并写出
用例对。CLI 路径中，`agent-e2e author` 根据验收条件、引用段落和可选探索快照做一次有界
模型调用，然后校验 AST/YAML 契约，并可选在 Chromium 中验证。带 `--verify` 时，失败运行
会整理成有界失败证据并回传模型重写；`--verify-retries` 默认为 1，最多 2 次。最后一次失败
会如实报告，并保留最后生成的用例对供检查。`author-fake` 只替换需求来源，在计划中保留
需求 key/title/test steps，并可用 `--writeback` 记录本地 `authored`/`automated`/`failed`
状态；它仍需要配置生成端点。

私有系统用需求系统读写与状态回写、原始 CLI 源码归档、多步探索和多用例编写闭合了整条
链路。这些能力保持私有，公开命令不暗示具备它们。

## 扩展点

公开 author 流程接受 `RequirementProvider`（`FakeRequirementProvider` 是内置本地实现）、
可选的 `KnowledgeProvider`（默认使用本地索引），并通过 `LocalRequirementStatus`
（`StatusWriter`）记录本地状态。`requirements.py` 中的其他协议（`CaseArchive`、
`DataFactory`、`ReportPublisher`）是留给私有集成的预留契约：公开 CLI 直接写文件系统
和离线报告。实现应把密钥放在环境变量或获批的密钥存储中，并在任何外部发布步骤之前让
合成测试通过相同的 AST、YAML、浏览器和清理检查。

## 延伸阅读

- [工程设计](engineering.zh-CN.md)：证据、失败策略、失败分类和隐私。
- [环境与数据层](environment.zh-CN.md)：profile、API 管数据、超时、遗留考古和基础设施加固。
- [工程约定与溯源](conventions.zh-CN.md)：需求映射、`cli_source` 归档、架构刹车和并行隔离。
- [CI 与无人值守](ci.zh-CN.md)：父子 job、verify/全量循环和小时级会话约束。
- [探索设计](exploration.zh-CN.md)：私有探索状态机及其公开边界。
- [检索设计](retrieval.zh-CN.md)：混合检索、排序研究和公开索引。
- [运行手册](operations.zh-CN.md)：分片、修复循环、Jenkins 和实测范围。
- [English versions](architecture.md): architecture, engineering, environment, conventions, CI, exploration, retrieval and operations.
