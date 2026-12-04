# 决策记录（ADR）

> 每条决策：日期 / 状态 / 背景 / 候选方案（含被否决项与 trade-off）/ 决策 / 后续影响。
> 只记「选了什么」价值有限；记下「否决了什么、为什么」才能阻止后人重走老路。

## ADR-007 — 用户为每个服务账号选择登录方式

- **日期与状态**　2026-11-26，用户已确认支持两种方式，并按服务选择。
- **背景与取舍**　网页登录能沿用扫码、短信等站点交互，需要保存独立浏览器资料。密码模式适用于已有凭据的站点，需要可连接的 Secrets MCP。只提供其中一种会排除另一类使用场景。
- **决策**　用户新增账号时指定服务、网址和登录方式。浏览器账号绑定独立资料目录，密码账号绑定本页新建的 Secrets 条目。更换网址或方式需新建账号，以便使用者明确选择新的绑定。
- **后续影响**　受权主机工具用账号 ID 获取绑定。浏览器最近打开时间只代表启动过该窗口，站点登录结果由用户在窗口中确认。[本机使用指引](deploy.md#8090-服务账号)

## ADR-006 — 把 Settings 的 API/cron 页面并入 App（进行中，待确认）

- **日期**：2026-10
- **状态**：进行中（工作区未提交）
- **背景**：`feat/strata-settings-embed` 分支连续提交 Settings 的插件/权限、目录引用、重启不阻塞、API/cron 页面；
  工作区同时出现 shadcn/Radix/Tailwind 组件层与 `apps/host/src/styles/globals.css`、`serve/web/shadcn.css` 等新文件。
- **候选**：
  1. 继续把 Settings 扩展为完整的 App 内配置中心（当前走向）。
  2. 只保留只读展示，写操作仍回 Terminal。
  3. 把 Settings 拆成独立的本地 Web 控制台。
- **决策**：暂按方案 1 推进；**动机与最终范围需用户确认**，未确认前不改默认路径。
- **影响**：需要 `npm test`、`npm run typecheck`、Settings 路由契约测试；需要同步 `docs/` 中用户可见的设置说明。

## ADR-005 — 用 Tauri 2，不用 Electron

- **日期**：2026-10
- **状态**：已采纳
- **背景**：桌面外壳需要携带 App Host、UI 和私有 Node runtime，但不能拥有第二个 supervisor、对话存储或 agent loop。
- **候选**：
  1. Electron：生态成熟，但 webview 是打包的 Chromium，运行时会隐式依赖外壳的 Node；打包体积大。
  2. Tauri 2：系统 WKWebView/WebView2，Rust 外壳只做生命周期；显式 sidecar Node；产物更小。
- **决策**：Tauri 2。外壳只启动 Host、开窗口、退出时停止 Host；UI 从 `http://127.0.0.1:<port>` 加载，保持与浏览器构建同源。
- **影响**：Electron 实现已移除（`main.cjs`、`preload.cjs`、`build-resources/`、`scripts/smoke.mjs`）；
  需要 `fetch-node.sh` 固定并校验 Node sidecar；跨平台打包各自在本平台构建。来源：`docs/work/IMPLEMENTATION_STATUS.md` §1.6。

## ADR-004 — 一个共享 Python API 服务器 + 一个引擎，不为每个前端复制

- **日期**：2026-10-11
- **状态**：已采纳
- **背景**：Desktop、Terminal、Monitor、编码 agent 都需要同一模型实例和同一套操作/遥测；复制引擎会带来两个 supervisor、两套状态。
- **候选**：
  1. 每个前端自带引擎和对话存储（启动简单，状态分裂）。
  2. 一个 owner runtime + 一个 API 服务器，所有前端附着（当前方案）。
- **决策**：方案 2。App 与 Terminal 共用 `strata_control.management` 的 typed local JSON 契约；
  Monitor 只读 `/v1/telemetry`；`strata code` 与 Desktop Chat 共用 harness session/approval 服务。
- **影响**：owner 身份、instance ID、lease、profile revision、source digest 都要在操作前校验；
  App 不能把浏览器字段直接传给引擎。来源：`docs/DEVELOPER_INTEGRATION_HANDOFF.md` §2、`docs/MANAGEMENT_PROTOCOL.md`。

## ADR-003 — 本地优先、无遥测、启动不下载

- **日期**：2026 年发布期
- **状态**：已采纳
- **背景**：用户要求聊天、文件、图片和模型留在本机；产品承诺无需账号。
- **候选**：
  1. 云端账号 + 使用分析（便于运营，违背隐私承诺）。
  2. 本地优先，下载/更新/联网行为显式且可审计（当前方案）。
- **决策**：默认只监听 loopback；无遥测、无崩溃上报、无账号；启动和服务不下载；
  只对用户发起的下载、更新、web 搜索/网页、外部模型服务、隧道联网。
- **影响**：所有网络入口必须能在 `docs/SAFETY.md` 中逐项列出；严格离线模式会把策略传给子进程，
  但无法阻止忽略环境、直接开 socket 的子进程（已在 `strata_control/offline.py` 记录限制）。

## ADR-002 — 缺失的遥测值必须显示为不可用

- **日期**：Terminal/Monitor 建设期
- **状态**：已采纳
- **背景**：早期原型在 `STRATA_REAL_ENGINE !== '1'` 时生成随机 GPU 利用率、温度和 VRAM，
  还把脚本动画当作 Time-skip 结果；这是生产成功路径上的假数据。
- **候选**：
  1. 缺失时填 0、平均值或估算值（界面好看，误导用户）。
  2. 缺失时显示 `unavailable` / `--`，并说明原因（当前方案）。
- **决策**：方案 2。`null`、`--`、`unavailable` 是合法结果；不合成 YASD 有而 Strata 没有的指标；
  打包构建没有 demo 成功路径。
- **影响**：Monitor、App、文档必须能渲染「不可用」；测试要断言缺失值没有被 0 替代。
  来源：`docs/work/IMPLEMENTATION_STATUS.md` §1.7、`docs/TERMINAL_TELEMETRY_FIELDS.md`。

## ADR-001 — 引擎包用 manifest + 签名 feed，安装器自带引擎

- **日期**：2026 年发布期
- **状态**：已采纳
- **背景**：用户不应为了启动模型而安装编译器或手动找 DLL；引擎更新又必须可验证、可回滚。
- **候选**：
  1. 用户自行编译/下载引擎（灵活，但对普通用户不可行）。
  2. 安装包携带引擎 + 后续走签名 feed（当前方案）。
- **决策**：每个引擎包有 `engine-component.json`（平台、backend、archs、min_driver、每个文件的 SHA-256）；
  feed 用 Ed25519 签名；安装器自带引擎；更新前校验签名、manifest、每个文件、本机适配和 test-start。
- **影响**：`packaging/package_engine.py` 必须与读取端 `strata_control/engine_component.py` 同步改；
  私钥离线保管；不匹配/未签名包不能作为正式发布。来源：`packaging/ENGINE-COMPONENT.md`、`packaging/UPDATES.md`。

## ADR-000 — HyperCore-Tune 是候选优化器，不是 Strata 的调优器

- **日期**：2026-10
- **状态**：已采纳
- **背景**：交接要求评估 HyperCore-Tune 的可移植性，而不是假定可用。
- **候选**：
  1. 直接把 HyperCore-Tune 当作调优器（它的搜索空间偏 CUDA/HIP 参数；在 Metal 上只能记录 `FAIL_BOOT`；
     它会从自身目录向上找 Strata，且把产物写在活动 profile 旁边）。
  2. Strata 拥有 job、lease、证据和 apply 步骤，HyperCore-Tune 作为候选优化器插在测量函数处（当前方案）。
- **决策**：方案 2。维度只在「后端概念 + 真实引擎 `--help` 接受」时开放；不能测的组合带原因排除；
  推荐只在验证导出的配置后成立。
- **影响**：调优报告必须写 `combinations_total`、`trials_are_a_prefix`、drift 和未测量项；
  应用是独立命令，sweep 永不写活动 profile。来源：`docs/work/IMPLEMENTATION_STATUS.md` §1.12、§1.16、§1.18。

## 待确认的候选决策

- Settings 的最终范围与写权限（ADR-006）。
- shadcn/Radix/Tailwind 4 组件层是否成为唯一 UI 基础，还是仅用于 Settings 页面。
- 产品版本号如何统一：`PRODUCT_VERSION = 0.2.9`、`Cargo.toml = 0.2.1`、`README = 0.2.1`、
  `VERSION = 0.1.55`、`CMakeLists.txt = 0.1.46.3`（见 `terms.md` 的版本命名债）。
