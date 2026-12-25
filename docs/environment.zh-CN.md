# 环境与数据层

[English](environment.md) · [架构说明](architecture.zh-CN.md) · [工程约定与溯源](conventions.zh-CN.md) · [CI 与无人值守](ci.zh-CN.md) · [快速开始](../README.zh-CN.md)

本文说明启发 Agent E2E 的私有企业环境层设计，是设计参考，不包含私有 URL、标识、账号、
profile、凭据或效果指标。公开仓库改用 loopback 商店和一个自有购物篮 fixture 作为替代。

## 为什么公开示例是合成的

私有系统运行在共享、慢速、有状态的企业环境中，需要 VPN、测试租户、组织账号、设备
profile 和认证服务。这些内容无法公开，外部读者也无法复现。公开仓库保留“API 管数据、
UI 管断言”的分工，但把环境换成 loopback 商店和确定性变体，因此不需要凭据就能跑通
完整流程。

## Profile 与隔离

- profile 放在主仓库，API 代码放在独立子模块。切换 API checkout 不能顺带切走 profile
  目录。
- profile 名称由环境和 feature 组成，例如 `<env>/<feature>_jobN`。`_jobN` 是 CI 分片
  marker，不会偷偷切换本地 profile；缺失的组合回退到 feature 默认值。
- profile 环境变量必须在 collection 或 import API 模块之前设置：遗留模块在 import 时
  就会读取它。一个进程只服务一个 profile；CI 分片和并行编写使用独立进程。
- 并行编写时，每条用例使用独立命名的 Playwright CLI session，profile 和租户状态按
  feature 隔离。清理只能关闭自己的命名 session；全局 close 或 kill 会误杀其他作者的
  会话。

## API 管数据，UI 管断言

造数和清理属于 API flow，可观察结果留在浏览器断言里。API 响应不能替代必需的 UI 检查。

- 用唯一运行标识创建合成数据。
- 第一个资源创建后立即注册清理，只删除用例自己拥有的资源。
- 显式验证清理结果，包括造数部分失败后的清理。
- API 造数 fixture 要排在浏览器登录之前，避免浏览器先登录后空等数据准备而超时。
- 使用与环境匹配的超时。慢速环境需要更长的导航和断言预算；直接套用 demo 的短超时会
  制造大量超时，并被分类器误判成定位器漂移。
- 计划时间按设备时区计算，不能用运行机器时钟。本地 `+08:00` 能过，UTC CI pod 可能失败。
- feature 笔记可以标记必须写的容错分支，即使本次探索没有遇到；一次探索会话只能看到
  环境的一种状态（已连接、新条款页、语言差异等）。

## 对遗留套件的受控考古

既有自动化既不盲目重写，也不继承其 UI 架构：

1. 当前 feature 的 `api_setup.py` 已经提供造数能力时直接复用。
2. 否则只查看遗留套件的 setup 和 teardown 阶段，确认调用了哪些 API flow 和 client。
3. 严禁复制遗留 UI 步骤、Page Object 或 UI Flow 类。

这样继承数据准备经验，同时隔离 UI 架构债。公开仓库没有遗留框架可供考古；这里记录
该规则是因为它决定了分层边界。

## 基础设施加固

真实环境暴露过公开示例不需要的故障模式：

- 底层 HTTP client 没设默认超时会永久挂死，因此包装请求并注入有界默认超时。
- token 服务可能是单点；认证在失败时降级到身份提供方 password grant，并按 realm 规则
  补齐组织 token 和租户 header。
- 遗留轮询在失败状态后空转，通过外部补丁修复，而不是修改子模块。
- 凭据只放在进程环境或获批的密钥存储中，不进入命令、源码、计划、报告或模型上下文。

## 公开映射

| 私有能力 | 公开实现 | 状态 |
| --- | --- | --- |
| Profile、租户和 CI 分片 marker | loopback 商店和显式 `--base-url` 目标 | 不公开 |
| 认证与 token 降级 | 无登录系统，仅合成本地 origin | 不公开 |
| API 造数 | `api.seed_basket`：UUID 归属的 PUT、DELETE 和 GET 404 校验 | 公开版简化 |
| API 响应不能替代 UI 断言 | 场景 fixture 加浏览器断言 | 保留 |
| fixture 顺序、慢环境超时和设备时区 | 合成默认值；本文说明 | 私有设计 |
| 遗留数据层考古 | 不包含遗留套件 | 私有设计 |
| `DataFactory` 扩展契约 | `requirements.py` 中的预留协议 | 仅契约 |

私有集成可以实现预留的 `DataFactory` 契约和 profile 解析器。在接入授权环境前，先让
合成测试通过相同的 AST、YAML、浏览器和清理检查。
