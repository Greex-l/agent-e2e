# 无人值守运行手册

[English](operations.md) · [安装](../README.zh-CN.md#快速开始) · [架构说明](architecture.md) · [批量维护 Skill](../.agents/skills/maintain-e2e/SKILL.md)

## 一次回归是怎样完成的

```mermaid
flowchart TD
    A[验收条件和知识库] --> B[编码 Agent 用 Playwright CLI 探索页面]
    B --> C[生成 Python 和 YAML]
    C --> D[冻结用例副本并按耗时分片]
    E[Jenkins 定时任务或手动命令] --> D
    D --> F[多进程 pytest 和 Chromium]
    G[API 造数与回收] --> F
    F --> H[保留首轮失败和所有重试记录]
    H --> I{全部通过且记录完整}
    I -- 是 --> J{连续通过轮数达标}
    J -- 否 --> D
    J -- 是 --> K[输出验收报告]
    I -- 否 --> L[根据失败步骤检索知识库]
    L -- 断言或环境异常 --> M[阻止放行并保留证据]
    L -- 定位超时 --> N[并行生成候选补丁]
    N --> O{语法树检查和浏览器复验通过}
    O -- 否 --> M
    O -- 是 --> P[汇总到临时副本并重置连续通过计数]
    P --> D
```

本地默认使用可重复的示例规则。编写用例时由编码 Agent 通过 Playwright CLI 探索页面。
批量维护时由 pytest 负责执行，只有符合条件的定位失败才会进入修复步骤。需要模型参与时，显式指定提案脚本。

## 先跑完整流程

在已安装项目的虚拟环境中执行以下命令。

```sh
agent-e2e index
agent-e2e search "造数与清理" --db .agent-e2e/knowledge.npz
agent-e2e run src/agent_e2e/scenarios/test_basket.py
agent-e2e maintain --variant intermittent --workers 5 --shards 10 --baskets 100 --probe 2 --streak 3 --db .agent-e2e/knowledge.npz
```

每个分片使用单独的商店实例。`intermittent` 在首次直接打开商店时显示新版按钮，重试时显示旧版。
首轮一红一绿会被标记为 `unstable`。默认规则要求失败操作与原始脚本吻合，且现场只有一个满足条件的按钮。
关闭采集后没有 DOM 证据，规则会放弃提案。

再运行 `agent-e2e maintain --variant bug --baskets 2 --probe 1 --rounds 1`。
命令应返回 1。即使定位器已经恢复，错误的实付总价仍会让单例复验失败。
原始断言、其他失败用例和现场都保留。只想诊断时用 `--rounds 0`。

`slow`、`dropped`、`pagination` 和 `error500` 用于演练挂起类失败。内置 `flaky/` 套件在
`base` 上通过，在对应故障版本上分别得到预期分类：`slow` 的点击被遮罩拦截
（`interaction-review`），`dropped` 和 `pagination` 断言失败（`product-review`），
`error500` 页面打开失败（`execution`）。可以直接运行该套件，或运行
`agent-e2e maintain --suite src/agent_e2e/flaky --variant slow --workers 1 --shards 1 --probe 1`
观察不自动修复的挂起流程。

`agent-e2e aggregate --collect-root <父目录> --out <输出目录>` 会把多个子 run 或 maintenance
目录合并为一份离线计数报告（`status.json`、`features.json`、`report.md`、`index.html`）。
缺失或不可读的子报告记为 `FAILURE`，混合结果记为 `UNSTABLE`，只有全部子报告成功才是 `SUCCESS`。

### 如何读报告

打开命令打印的 `index.html`，选择第一轮，把筛选框切到 `unstable`。
点击分片可看每次操作的时间线。右侧有诊断材料、补丁、单例复验和价格缺陷对照。
内置单件用例还要求原始版本能通过，错误版本只能在总价处出现预期 $36、实际 $40 的失败。
接入其他系统时，需要自行提供相应的已知缺陷版本做反向验证。运行报告和维护报告支持
EN/中文切换、按 YAML 可选 `owner` 字段筛选、带分页的尝试/重试视图，并链接
`execution.md`。`--keep` 控制输出父目录下保留多少份时间戳报告，`latest/` 指向最新一份。

产品问题、交互问题、环境故障和 blocked 用例会记为 `suspended`。已验证的定位器补丁仍会进入下一轮
组合复验，但只要存在挂起项就不会给出通过结论；只剩挂起项时停止并如实报告。后续提案
轮次会收到上一次候选代码及其失败证据。

| 文件 | 用途 |
| --- | --- |
| `maintenance.json` 和 `progress.md` | 整体进度、问题列表、各用例耗时 |
| `wave-*/wave.json` | 本轮每条用例的结果、造数清理和异常分片 |
| `wave-*/shard-*/run.json` | 每次尝试、步骤和操作证据 |
| `attempt-*/events.jsonl`、`console.jsonl`、`network.jsonl` | 操作记录和脱敏后的浏览器信号 |
| `execution.md` | 计划步骤、操作、预期/实际值和证据路径的可读日志 |
| `review-*/brief.json` | 失败动作、计划、DOM 摘要、知识库原文和出处 |
| `review-*/candidate-*/change.diff` | 通过单例复验的候选改动 |
| `--ci-summary ci-summary.json` | 用于 CI 的运行参数、计数和结论 |
| `<out>/latest/` | 指向最新报告的跳转页和 `pointer.json`；`--keep N` 轮转旧的 `run-*`、`bench-*`、`maintenance-*` 目录 |

`agent-e2e triage <报告目录>` 同时支持单次执行和整套维护。退出码 0 表示通过，1 表示待复核，2 表示配置或执行错误。
每轮和每次修复决策都会保存进度。中断后重新执行，`--history` 只复用耗时，不沿用旧补丁和通过次数。

## 检索与引用

更完整的私有混合检索设计、排序取舍和公开索引边界见[检索设计](retrieval.md)。

`agent-e2e index notes --output .agent-e2e/team.npz` 会读取指定目录的 Markdown。
之后在 `search` 和 `maintain` 上加 `--db .agent-e2e/team.npz`。修改知识库后重新建索引。
单独搜索时不指定文件会在内存构建示例库。自定义用例默认不会混入商店知识。

[检索实现](../src/agent_e2e/retrieval.py) 按标题分块，支持英文单词和中文双字切分，
融合 BM25 关键词排序和 TF-IDF/SVD 向量相似度排序。结果保留文件、起止行、正文指纹和各项分数。
单个索引限制为 2,048 个片段、8,192 个词项。索引中有原文，需按原始文档的敏感等级保管。
检索到的材料和页面文本只用于核对证据。

## 本地模型

[示例提案脚本](../tools/local_model.py) 用 `llama-cpp-python` 直接在本机读取 GGUF 聊天模型。
本次实验用的是 [Qwen2.5-Coder 0.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF)
和 Windows CPU 版 `llama-cpp-python` 0.3.2。模型文件和推理库均为可选项，不随仓库分发。
请使用兼容本机指令集的推理库，将 `AE_MODEL_FILE` 指向已有可信模型的绝对路径。

```powershell
$env:AE_MODEL_FILE = (Resolve-Path .agent-e2e/model.gguf).Path
agent-e2e index
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz --proposer tools/local_model.py
python tools/parallel_demo.py .agent-e2e/retired
agent-e2e maintain --suite .agent-e2e/retired --variant drift --workers 3 --repair-workers 3 --db .agent-e2e/knowledge.npz --proposer tools/local_model.py
```

最后两行会在新目录里准备三条使用同一旧定位器的不同流程，再并行修复。每个提案进程独立加载模型，
内存不足时先用 `--repair-workers 1`。再次生成演练用例时换一个新目录。

执行器通过标准输入发送诊断材料、原始脚本和轮次。示例适配器只将相关步骤、失败定位器、
知识片段和候选控件送入模型。模型可以选择 DOM 中唯一且有知识库依据的测试 ID，也可以选择 `REVIEW`。
适配器根据源码位置替换这一处定位器，主进程再做 AST 比较和真实浏览器复验。
模型拒绝或异常时会阻止通过，不会悄悄换回规则。

接入其他编码 Agent 时，用 `--proposer` 指定可信 Python 脚本，标准输出只能有一个 JSON 对象。
放弃时返回 `{"decision":"review"}`，建议修复时返回 `{"decision":"repair","candidate":"完整 Python 源码"}`。
脚本拥有本地执行权限，语法树检查仅限制候选改动范围。计划和源码可能包含敏感信息，关闭截图也要保护这些文件。

## OpenAI 兼容接口

可选 HTTP 适配器使用 OpenAI 兼容的 `/embeddings` 和 `/chat/completions`
路径。RAG 索引可以通过获批网关使用 `Qwen3-Embedding-4B`。修复提案可以
使用另一个 OpenAI 兼容的生成服务，例如本机 `deepseek-v4.1-flash`。两个
端点独立配置。

下面的变量应通过进程环境或 Jenkins 凭据绑定注入。不要把 key 写进命令、源码、
用例计划、报告或索引。

```powershell
$env:AE_EMBEDDING_API_KEY = $env:MY_APPROVED_EMBEDDING_KEY
$env:AE_GENERATION_API_KEY = $env:MY_APPROVED_GENERATION_KEY
$env:AE_EMBEDDING_URL = 'https://your-approved-gateway.example/v1'
$env:AE_EMBEDDING_MODEL = 'Qwen3-Embedding-4B'
$env:AE_GENERATION_URL = 'http://127.0.0.1:7864/v1'
$env:AE_GENERATION_MODEL = 'deepseek-v4.1-flash'
agent-e2e index --embedding-url $env:AE_EMBEDDING_URL --embedding-model $env:AE_EMBEDDING_MODEL
agent-e2e maintain --db .agent-e2e/knowledge.npz --proposer tools/openai_model.py
```

客户端只接受 HTTPS 或回环 HTTP，限制请求和响应大小，校验 embedding 维度并解析结构化 JSON。
没有配置可选地址时不会发送任何请求。远程语义检索必须使用构建索引时的同一 embedding 设置。
公开示例和 CI 默认使用离线索引，以便复现。

## API 造数与并行隔离

[造数示例](../src/agent_e2e/api.py) 在发请求前生成唯一资源 ID，PUT 创建购物篮，由浏览器恢复并断言实付金额。
即使用例失败，清理逻辑也只删除本次创建的资源，再 GET 验证 404。创建冲突返回 409 时保留已有数据。
演示接口仅限本机。实际服务还要考虑进程被强制终止时的资源过期或定期回收。
私有的 profile、超时、fixture 顺序和设备时区约定见[架构说明](architecture.md#environment-and-data-layer)。

| 参数 | 行为 |
| --- | --- |
| `--workers` | 1 至 16 个并发 pytest 进程，每进程独立 Chromium，每用例独立浏览器上下文 |
| `--shards` | 1 至 512 个分片，最多等于用例数。根据历史耗时优先把长用例分配给预计负载最低的分片 |
| `--history` | 指向上一次的 `maintenance.json` |
| `--repair-workers` | 默认 1，最多 8 且不能超过 workers。每个任务都读取同一轮的独立副本 |
| `--job-timeout` | 单次 pytest 或提案进程的秒级超时 |
| `--rounds` | 最多 3 轮修复，每条用例最多 3 次提案 |
| `--probe` 与 `--streak` | 首轮独立采样次数与连续全量通过轮数。首轮即使采样多次也最多计一轮 |

只有当前问题都通过单例复验，协调进程才将补丁汇总到临时副本。之后整套回归重新计数。
命令不会改写原始脚本、自动提交或推送。

接入授权测试环境时先运行 `agent-e2e maintain --suite cases --base-url http://127.0.0.1:8080 --rounds 0`。
每个 `test_*.py` 只保留一条测试函数，配同名 YAML 和唯一 ID。工作区只复制 Python 和用例 YAML，
其他依赖需提前安装。自定义站点默认不采集截图、DOM 和断言值。确认账号和数据可隔离后再加并发。
用例在计划中声明 `fixture`/`basket`/`data_factory`，或测试函数除 `ui`/`page` 外还接收
fixture 参数时，必须核对 setup 与 cleanup 信号；否则 cleanup 为 `unknown` 并阻止该波次。

## Jenkins 调度

创建从可信源码仓库读取 [Jenkinsfile](../Jenkinsfile) 的 Pipeline，准备 Python 3.11+ 节点，
Linux 需预装 Chromium 系统依赖。首次执行后注册参数和每日 `H H * * *` 计划。
任务禁止重叠运行，90 分钟超时，保留最近 14 次构建。当前为**单 Jenkins 节点、多进程浏览器并行**。
私有父子 job 拓扑、verify→全量循环和小时级会话约束见[架构说明](architecture.md#ci-and-unattended-maintenance)。
[Jenkinsfile.parallel](../Jenkinsfile.parallel) 是脱敏的父 job 并发示例：固定 commit，带
`GIT_REF` 触发子分组，回收 `artifacts/**`，调用 `agent-e2e aggregate` 并发布合并报告。

[阶段执行脚本](../tools/ci.py) 支持 Windows 和 Unix。默认 `PREPARE=true` 建立虚拟环境并安装项目与 Chromium。
已配置好当前项目、浏览器和推理库的节点可选 `PREPARE=false`，使用 `MODEL_PROVIDER=local` 或
`MODEL_PROVIDER=openai` 开启对应的本地模型或接口。
定时任务默认使用示例规则。运行参数包括 `VARIANT`、`WORKERS`、`SHARDS`、`REPAIR_WORKERS`、
`BASKETS`、`GOAL` 和 `PROBE`。归档只包含 `ci-summary.json`，应单独管理工作区访问权限和证据保留时间。

需要连接已有服务时，通过凭据管理器注入 `AE_JENKINS_URL`、`AE_JENKINS_USER`、`AE_JENKINS_TOKEN`。
除回环地址外只允许 HTTPS。下方第一条命令只读取指定构建，第二条会向真实服务提交任务。

```sh
agent-e2e jenkins --job lab/shop --build 15
agent-e2e jenkins --job lab/shop --start --workers 5 --baskets 100
```

配置好模型的节点可以给 `--start` 加 `--use-model`。[客户端](../src/agent_e2e/jenkins.py)
依据 [Jenkins 远程 API](https://www.jenkins.io/doc/book/using/remote-access-api/) 跟踪队列号和对应构建号，
同时检查构建状态、归档摘要和请求参数。队列取消、构建号错误、摘要缺失、清理不一致都会阻止放行。
轮询超时不会终止远端任务，重新提交前先核对已有任务。

## 本地实测范围

| 实验 | 结果 |
| --- | --- |
| 本地模型、5 个并发进程、10 个分片、加载历史耗时 | 103 条用例，识别 1 条间歇性失败，修复后连续 3 轮全部通过，耗时 94.39 秒 |
| 同一按钮改名，3 个模型提案并行 | 3 个独立补丁，合并后连续 3 轮全绿 |
| 故意让折扣不计入总价 | 拒绝放行，保留价格断言和失败证据 |
| [Jenkinsfile Runner](https://github.com/jenkinsci/jenkinsfile-runner) 与已配置的 Windows 环境 | 12 条通过，45 份数据清理成功，摘要归档成功 |
| 103 用例 base 运行，4 并发、8 分片、单波次 | 103/103 通过，50.64 秒，创建并清理 100 个购物篮，103 行 cleanup 全部验证 |
| intermittent 运行，2 并发、2 分片、1 个 basket、连续 2 轮 | 4 用例、3 波次、修复 1 个不稳定用例、60.55 秒、verified |
| 合成语料混合检索消融 | vector top-1 0.75 / 新页面 0；hybrid 0.875 / 新页面 1；rerank 0.75 |
| 离线探索 Agent 连接 loopback Portal | done、登录成功、5 步、写出交接文件 |

上述本地运行的精简输出见 [examples/results](../examples/results/README.md)。103 条由 3 条手写流程和
50 种数量 × 2 种优惠码状态组成。旧模型实验首轮执行两次，再做三轮全量复验，共创建并清理 500 份购物篮。
现场仅有一个满足知识库条件的候选按钮。这个实验用于验证各模块能否协同工作，不能推算通用模型的修复成功率。
远端 API 通过本地 HTTP 测试服务验证，未接入托管 Jenkins 或多机集群。
