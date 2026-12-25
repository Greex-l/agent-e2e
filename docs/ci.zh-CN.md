# CI 与无人值守维护

[English](ci.md) · [架构说明](architecture.zh-CN.md) · [运行手册](operations.zh-CN.md) · [环境与数据层](environment.zh-CN.md) · [快速开始](../README.zh-CN.md)

本文说明 Agent E2E 背后的私有 CI 拓扑和无人值守维护闭环，以及公开仓库保留的部分。
文中不包含私有 job 名、节点、URL、凭据或效果指标。

## 公开版边界

公开仓库把维护核心保留为本地可复现循环：

- `agent-e2e maintain` 冻结套件、按历史耗时分区、启动独立 pytest/Chromium 进程、保留
  每次尝试、分类失败、隔离候选修复、挂起产品/环境/blocked 问题，并要求连续干净波次
  才给出通过结论。
- `agent-e2e jenkins` 跟踪已有构建或显式触发一次构建，检查构建结果并校验只包含计数的
  `ci-summary.json`；矛盾计数永远不能变成通过。
- 公开版 [Jenkinsfile](../Jenkinsfile) 是单 job，在单节点顺序执行 prepare、index 和
  maintain。
- `agent-e2e triage` 只读取本地 `run.json` 和 `maintenance.json`。

公开版不包含父子 job 编排、远端报告聚合、git commit/push、触发 verify job，也不包含
能跨小时轮询的 LLM 会话。

## 私有 CI 拓扑

私有 CI 有两层并行：

- **父 job**：按 feature 或 feature 组合拆成子 job，限制最大并发，分配到不同节点或
  pod，并钉定同一个 commit ref。每个子 job 拿到自己的 profile 和分片 marker 并发布
  报告；父 job 把子报告拉回聚合成一份报告。
- **子 job**：按 git diff 推导 marker（`AUTO_FROM_DIFF`），支持 `<feature>_jobN`
  分片 marker 和按 feature 拆 pytest 进程；并行运行写入各自唯一的报告目录，不争抢
  共享的 latest 路径。

并行编写时每条用例使用独立命名的 Playwright CLI session（`-s=<CASE-SLUG>`），profile
和租户按 feature 隔离；严禁全局 `close-all`/`kill-all`，否则会误杀其他作者的会话。
修改共享 feature helper 的代码保持串行，运行可以并行。

## 无人值守维护闭环

1. 拉取父 job 全量报告，把 failed 和 retry-then-passed 都放进缺陷清单。重试后通过是
   缺陷，不算通过。
2. 本地以零重试复现。retry-passed 用例直接对比失败和通过两次尝试的证据。一次只修一条
   用例；改代码前交叉分析错误栈、DOM、截图、网络状态、console 级别和时序，先写下根因。
3. 只提交本轮修改的文件并推送到维护分支。触发任何构建前先确认
   `git log origin/$MAINTENANCE_BRANCH..HEAD` 为空。严禁 revert、stash 或
   `git add -A` 无关的工作区改动。
4. 触发 verify job 时强制关闭重试；用例必须首次尝试即通过。等待期间在允许并发内继续
   处理下一个 feature。verify 失败则消耗该用例一轮并回到修复。
5. 所有 feature verify 通过后，显式传入维护分支触发全量父 job。要求连续三次全量运行
   中每条用例都首次尝试通过。
6. 产品、环境、硬件或其他非脚本阻塞项挂起，继续修其余用例，并如实报告挂起项。存在
   挂起项时不能声称收敛。循环上限预先固定（每条用例三轮、父 job 基础设施失败重试一次、
   父 job 超时）。

## 小时级会话约束

私有流程由编码 Agent 会话驱动，而不是普通进程：

- 不能结束当前 turn 等后台完成通知，Agent 自己不会醒。长构建必须在同一 turn 内用有界
  命令阻塞轮询。
- 持续更新 `progress.md` 和任务列表，便于上下文压缩后从磁盘恢复。
- 保护工作区里无关的未提交改动：不 revert、不 stash、不暂存。
- 凭据放在环境变量或凭据绑定中，不进入命令、报告或模型上下文。

## 公开映射

| 私有能力 | 公开实现 | 状态 |
| --- | --- | --- |
| 分片、尝试、分类、隔离候选、挂起与连续通过 | `maintain` 和 `shards.py` | 本地保留/简化 |
| 只计数摘要校验与 Jenkins 构建轮询 | `jenkins.py` 和 `ci-summary.json` | 公开版简化 |
| 父子 job、节点分配和报告聚合 | 无 | 仅私有设计 |
| `AUTO_FROM_DIFF` 和 `<feature>_jobN` 选例 | 无 | 仅私有设计 |
| git push 校验与 verify/全量 job 触发 | 无；`maintain` 从不提交或推送 | 仅私有设计 |
| 小时级会话轮询与恢复 | 仅本地 checkpoint | 仅私有设计 |

私有 CI 集成可以按分片运行 `agent-e2e maintain`，或使用 `jenkins` 客户端对接专用流水线。
只计数摘要必须保持严格：缺失、跳过、混合、挂起或 cleanup unknown 都不能变成通过。
