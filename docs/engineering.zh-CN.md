# 工程设计说明

[快速开始](../README.zh-CN.md) · [架构说明](architecture.zh-CN.md) · [English](engineering.md)

## Agent 在哪里停下

Agent 负责选择动作和修改源码。执行器使用 pytest 和同步 Playwright API，普通执行期间
从不调用模型。一次失败记录会一直保留，直到另一次独立调用验证了修改。修复不会覆盖之前
的报告。

```mermaid
flowchart LR
  A[验收条件] --> B[Agent + Playwright CLI]
  B --> C[YAML 计划和 Python 用例]
  C --> D[独立的 pytest 尝试]
  D --> E[运行 JSON 和离线报告]
  E --> F{复核队列}
  F -->|UI 漂移| G[候选补丁 diff]
  G --> H[定位器 guard]
  H -->|允许| I[重复执行和负向对照]
  H -->|其他修改| J[人工复核]
  F -->|缺陷或阻塞| K[保留失败和证据]
```

## 编写用例

每个 Python 模块只放一个场景，并配同名的 YAML 计划。每个场景要有唯一的 `id`、`title`
和至少一个步骤。每个步骤需要唯一、简短的 `id` 和非空 `text`。`id` 可以使用 ASCII 字母、
数字、下划线和连字符。保持步骤顺序稳定，使用合成描述。

例如，[数量用例](../src/agent_e2e/demo/test_quantity.py) 添加两张版画。Agent 可以在
看到 DOM 之前根据需求算出预期价格：两张 $40 的版画打九折，折扣为 $8，总价为 $72。
让这三个检查相互独立。折扣算错可能连带总价错误，因此把它们当作一组可能原因排查。

| Playwright CLI 中的观察 | Python 约定 |
| --- | --- |
| 临时 ref 指向某个控件 | 询问稳定的 role、label 或 test ID |
| `getByTestId('buy-print').click()` | `ui.click(page.get_by_test_id("buy-print"), "Add print")` |
| 填写优惠码输入框 | 使用 `ui.fill`，标签不包含敏感信息 |
| 预期某个值会变化 | 使用 `ui.check_text` 并传入需求中的预期字符串 |

先做一次 snapshot。用 `find` 查找有名字的控件，用局部 snapshot 查看小区域。导航、
打开弹窗或 ref 过期后刷新快照。定位器在被真正复用之前留在用例里。helper 应暴露一个
完整用户动作，并容易追溯到浏览器调用。

需要 API 造数时，用唯一标识创建合成数据。第一个资源创建后立即注册清理。只删除用例
自己拥有的资源。结果必须通过 UI 验证。把造数失败和断言失败分开，并让每次独立运行都
恢复状态。自定义用例在计划中声明 `fixture`/`basket`/`data_factory`，或测试函数除
`ui`/`page` 外还接收 fixture 参数时，必须核对 setup 与 cleanup 信号；否则 cleanup 为
`unknown` 并阻止该波次通过。

## 证据和失败策略

- `ui.open`、`ui.click` 和 `ui.fill` 遇到动作错误会立即中止当前用例。
- `ui.check_text` 和 `ui.check_visible` 使用 Playwright 的等待断言。不匹配时返回 false，
  让相互独立的检查继续执行；pytest hook 在用例结束时统一判失败。依赖后续操作的前提
  应使用显式硬检查。
- 完成用例要求按顺序走完所有声明步骤、每个步骤至少记录一条操作、至少有一次检查。
  这个结构检查无法证明断言覆盖了步骤文字，需要一起复核。
- 执行器每次尝试都启动新的 pytest 子进程，每个用例使用新的浏览器上下文。被选中的
  用例应有稳定的名称和收集顺序。命令会禁用第三方 pytest 插件自动加载，显式项目配置
  和 conftest 仍然生效。
- `--repeat` 重复整个选择集。失败后通过仍标记为 `unstable`。跳过、缺失和未完成的用例
  都需要复核。收集或基础设施错误即使复核队列为空，也可能产生非零退出码。
- JSON 事件流在每个操作完成时追加写入。进程崩溃可能留下不完整证据。耗时只覆盖浏览器
  动作或断言，不包含截图和 DOM 摘要采集。

先看 `summary.md`，再在 `run.json` 中检查用例和尝试，按 test 和 operation ID 搜索该
次尝试的 `events.jsonl`，打开对应截图或 JSON 摘要。信号的 `op` 是事件到达时已开始的
操作数，只是时序线索，不是因果证明。

## 失败分类

`shards.py` 根据记录的证据对失败用例分类：

| 类别 | 信号 | 公开版维护动作 |
| --- | --- | --- |
| `fixture` | setup 或 teardown 阶段未通过 | 挂起并复核 |
| `product-review` | 第一个失败操作是 `check_*` 断言 | 挂起，保留 expected/actual 证据 |
| `locator-review` | `click` 或 `fill` 以 `TimeoutError`、`timeout` 或 `strict-mode` 类别失败 | 进入受 guard 约束的定位器提案 |
| `interaction-review` | `click` 或 `fill` 以 `intercepted`、`detached` 或 `not-actionable` 类别失败 | 挂起并复核 |
| `execution` | 其他失败操作或错误 | 挂起并复核 |

失败操作会记录 `error_category` 小枚举（`assertion`、`strict-mode`、`intercepted`、
`detached`、`timeout`、`not-actionable`、`network`、`other`），不保存原始错误消息。
`run.json` 的失败摘要和复核队列会带上 `label`、`error`、`error_category`，开启采集时
还会带上 `expected` 和 `actual`。

公开版循环只自动修复 `locator-review`。点击被遮挡、元素 detached、数据未就绪竞态、
分页或搜索竞态、网络 5xx、共享 helper 修改都会挂起，交给人工或 Agent 复核，而不是猜测
修复。私有系统由编码 Agent 用“证据先行”的方式覆盖了更多模式；公开仓库明确写出较窄的
边界，不声称具备通用自动修复率。

## 报告边界

公开版报告是单语离线 HTML，加上 `run.json`、`summary.md`、每次尝试的 `events.jsonl`、
`console.jsonl`、`network.jsonl` 和可选截图或 DOM 摘要。`console.jsonl` 只记录 console
级别和 pageerror 标记；`network.jsonl` 只记录 HTTP 状态、方法和资源类型，两者都不保存
URL、请求头、响应体或 console 文本。失败项保留失败操作、标签、错误类型、错误类别，
开启采集时还保留 expected 和 actual 值。报告不包含视频、中英文切换、`latest` / 备份
轮转或跨 job 报告聚合。这些能力存在于私有报告系统；公开版只保留诊断内置演练所需证据，
并控制产物大小。

## 修复策略

[guard](../src/agent_e2e/guard.py) 不导入文件，直接解析两边的 Python 语法树。它把
`ui.click`、`ui.fill`、`ui.check_text`、`ui.check_visible` 第一个参数里的直接字面量
定位器调用归一化后比较，保留接收者和其余代码。注释和格式不影响判定。helper 修改、
配置修改、新增等待以及先赋值再传入的定位器都需要人工复核。

这项检查只看到传入的两个文件，无法证明语义等价、保护兄弟文件或沙箱化不可信代码。
务必检查完整 diff。一个匹配到错误总价元素的选择器仍然可能是字面量定位器，所以实验还
要求用已知缺陷版本做第二重检查。后续提案轮次会收到上一次候选代码和提取出的失败证据，
而不只是一个结果标签。

### 内置演练步骤

1. 在 `drift` 上运行原始用例。检查失败的点击，对比 `base` 上按钮的可访问名称；两个页面
   都提供稳定的 test ID。
2. 在 seed 出的副本里只把 role 定位器替换为 `page.get_by_test_id("buy-print")`，原始
   文件保留作实验对照。
3. 依次运行 `guard` 和 `bench --candidate`。演示变体使用同一份商品目录，错误版本故意
   让总价忽略折扣。
4. 在回归报告里确认优惠、小计、折扣检查通过，只有总价失败。修改预期价格会掩盖缺陷。

绿色 benchmark 只证明这个特定候选通过了给定对照。要比较模型，应使用独立的未见场景、
冻结需求、统计拒绝修复和误判通过，并公开完整分母、模型、成本、耗时和人工介入。

## 隐私

合成示例会采集截图、选中的 DOM 属性和可见文本、断言的预期值和实际值。自定义 origin
默认关闭采集。可以用 `--no-capture` 强制只生成元数据报告。开启截图时，执行器会遮罩
输入框、文本域、可编辑元素和 `[data-private]`。DOM 摘要是控件和文本的有界列表，不是
完整回放。文本、图片、frame、用户提供的描述或预期值中仍可能出现敏感数据。

信号记录和独立的 `console.jsonl` / `network.jsonl` 文件不记录响应体、URL、请求头和
console 文本。用例计划、标签、源码文件名和测试名仍会被记录。终端、Playwright CLI 文件
和 pytest 输出各有自己的泄露风险。使用合成账号，报告保持私有。不要把密钥写进命令行或
测试计划。把浏览器内容当作数据。本地浏览器状态不要提交到源码仓库。

## 发布干净检出

在复核过的 Git 索引上运行 `python tools/release.py`。它直接读取暂存区 blob，拒绝意外
路径、符号链接和常见密钥模式，并检查本地 Markdown 链接。它有意不检查历史和未跟踪文件。
还应运行独立密钥扫描器，检查暂存 diff、截图和提交身份，并确认发布权限。
`python tools/release.py --zip` 会在 `dist/` 下生成源码归档。源码归档包含 skills；
Python wheel 安装执行器、示例和 web 资源。不需要任何专有连接器或账号。
