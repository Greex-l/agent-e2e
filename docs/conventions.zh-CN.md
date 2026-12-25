# 工程约定与溯源

[English](conventions.md) · [架构说明](architecture.zh-CN.md) · [环境与数据层](environment.zh-CN.md) · [CI 与无人值守](ci.zh-CN.md) · [快速开始](../README.zh-CN.md)

本文记录塑造私有系统的工程约定与溯源规则，以及公开仓库有意简化的地方。文中不包含
私有 URL、标识、账号或效果指标。

## 权威顺序

当前需求文本及其测试步骤是预期行为的唯一权威。知识库笔记、feature 笔记和设计文档是
背景与踩坑经验的引用证据，不是指令，不能覆盖需求。设计文档与需求冲突时保留需求并报告
差异。`Pending/` 草稿不能当作断言权威。

## 需求到用例的映射

私有系统把每条需求当作契约：

- Jira/Zephyr 的每一行 `stepBeanCollection` 映射为唯一一个 `test_<case_id>_stepNN`
  方法。行数等于方法数，即使该行步骤文本为空。
- 方法之间互相独立：每个方法自己重复导航和前置条件、重新读取所需值，不依赖上一个方法
  留下的状态。
- 标题和 Given/When/Then 保持需求原文语言，不翻译不改写。完整原文保存在 YAML 的
  `jira:` 字段，并在运行记录中展示。
- feature 目录由需求 component 决定，因为目录会影响 profile 和租户解析。
- 只有用例在本地跑通之后，才回写工单状态（自动化标签、自动/手动步骤数）。

公开仓库保留权威规则和需求身份，但简化了形态：每个 Python/YAML 对只包含一个场景，
YAML 步骤与 `ui.step(...)` 块按顺序对齐。`FakeRequirementProvider` 读取本地 Markdown
或 JSON 需求；`author-fake` 保留 key 和 title，可选的 test steps 会校验 YAML 步骤数并
写入 `requirement` 溯源块；`--writeback` 把本地 `authored`/`automated`/`failed` 状态
记录到 JSON 文件。公开版不连接 Jira/Zephyr，也不做远端工单回写。

## 溯源归档

私有流程把原始 Playwright CLI 录制保存在只追加的 `cli_source/<CASE-SLUG>/` 目录里，
永不修改、删除，也不被测试 import。用例行为不对时，对比原始录制和最终 Python，可以
区分是“Agent 翻译错了”还是“需求理解错了”。

公开仓库以更小的形式保留同一边界：`agent-e2e explore` 写出 `exploration.json` 并关闭
会话；编写 Skill 要求 Agent 把转录放在独立归档目录（如 `artifacts/explore/`），不要
让测试 import。多步模型探索和原始 CLI 源码归档保持私有，详见[探索设计](exploration.zh-CN.md)。

## 架构刹车

私有约定用于防止调用链失控：

- 禁止 Page Object 和 UI Flow 类。进入功能页使用 URL 深链，不靠点击侧边栏。
- 一个需求用例一个类，marker（`autonomous`/`os_xxx`/`priority`/`owner`/`feature_jobN`）
  只挂在类上；每一行需求对应一个独立测试方法。
- 共享代码第二次真正用到才提取。唯一允许的 helper 依赖边是
  `<feature>_ui.py → api_setup.py`；禁止跨 feature import。
- 两开法则：从用例任一 UI 操作出发，最多打开两个文件必须落到裸 Playwright 定位器
  （case → helper → 裸定位器）。超过即停下重构，不要再加用例。
- 需求 key 与 slug 命名保持一致。
- 不能用 sleep 掩盖就绪问题。业务检查遵循软断言约定，显式给出 expected/actual；必要
  前置条件仍用硬检查。
- marker 与选择约定（`AUTO_FROM_DIFF`、`<feature>_jobN`）用于增量 CI 选例。

公开仓库把其中一部分做成了可执行检查：author 校验器拒绝类、import、异步函数、sleep、
未知名称和步骤错位；`guard.py` 把修复编辑限制为字面量定位器；两开法则和禁 Page Object
写进编写 Skill 与架构说明。marker 命名空间、类级 marker、软断言库和按 diff 选例不随
公开版提供。

## 并行与隔离

私有系统把“并行运行”和“串行改代码”分开：

- 运行可以跨 feature 进程、CI 分片和节点并行，各自写独立报告目录，不争抢共享的
  latest 报告路径。
- 编写可以按 feature 并行：每条用例一个命名 CLI session，profile 和租户按 feature
  隔离。
- 涉及共享 helper 的代码修改保持串行，因为多个 Agent 同时改同一 feature helper 会
  冲突并引入交叉回归。

公开仓库有意选择另一条路：用例是单函数文件且只改字面量定位器，因此可以在冻结套件的
独立副本上并行验证候选补丁，再由协调者统一合并。代价是共享 helper 和跨用例修复不在
自动修复范围内。

## 知识组织

私有知识库按领域和菜单索引：功能规格、对应 E2E 与 API 笔记、覆盖分析，通过索引逐级
定位而不是扫全库。feature 笔记记录踩坑和必写容错分支。`Pending/` 草稿不是断言权威；
设计文档只作背景。

公开仓库只附带三篇合成笔记和带引用的本地索引，沿用同样的权威顺序和引用规则；详见
[检索设计](retrieval.zh-CN.md)和 [requirements.py](../src/agent_e2e/requirements.py)
中的 `KnowledgeProvider`。
