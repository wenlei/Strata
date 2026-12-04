# 架构 — Strata 是什么

## 总览

```mermaid
flowchart TD
  USER[用户] --> APP[Strata App<br/>apps/desktop Tauri 外壳]
  USER --> TERM[Terminal<br/>strata.py + strata_cli]
  AGENT[编码 agent / 脚本] --> API[OpenAI / Anthropic / Responses API]

  APP --> HOST[App Host<br/>apps/host/server Node]
  HOST --> CTRL[strata_control<br/>profiles / runtime / components / tune]
  TERM --> CTRL
  CTRL --> SRV[serve/server.py<br/>API + 队列 + telemetry]
  SRV --> ENG[C++ 引擎<br/>src/ + include/]
  ENG --> KERN[CUDA / HIP / SYCL / Metal kernels]
  SETUP[setup.py + packaging] --> ENG
  SETUP --> CTRL
  SRV --> API
  APP --> API
  TERM --> API
  SRV --> TEL[/v1/telemetry /metrics]
  TEL --> MON[Monitor / App 监控页]
```

安装与更新是独立步骤：安装包携带引擎；模型由 `setup.py` / `strata launch` / App 下载并校验；
引擎、Terminal、Control 的后续版本走签名更新源（`packaging/UPDATES.md`）。

## 组件职责

| 组件 | 做什么 | 刻意不做什么 |
| --- | --- | --- |
| C++ 引擎（`src/`、`include/`、`metal/`、`sycl/`） | 按固定模型几何形状做 prefill/decode、MoE 路由、量化 kernel、MTP/speculative decoding、KV 管理 | 不提供 HTTP API、不读用户配置、不安装自己、不管理 UI |
| API 服务器（`serve/`） | OpenAI/Anthropic/Responses 兼容层、请求队列、并发/批处理、取消、图片、MCP、`/metrics` 与 `/v1/telemetry` | 不做 GPU kernel；不替 App 保存会话；不合成缺失的遥测值 |
| Terminal/Control（`strata_cli/`、`strata_control/`） | 命令行文法、`launch` 引导、profile/connection 存储、owner runtime、组件/引擎校验、tune、Time-skip、doctor、更新 | 不推理；不实现第二套引擎；不把密钥写进日志或文档 |
| App Host（`apps/host/server`） | Node 进程：静态 UI、API 代理、模型/引擎下载、设置、chat、agent bridge、monitor、本地文件夹对话框 | 不拥有第二个 supervisor，不另起一套对话存储或 agent loop |
| App UI（`apps/host/src`） | React UI：聊天、设置、模型、监控、Access、Lum、Time-skip 等 | 不直接启动引擎；所有操作走 App Host / Control 契约 |
| Desktop 外壳（`apps/desktop`） | Tauri 2：启动 App Host、打开窗口、退出时停止 Host；携带固定 Node sidecar | 不承载业务逻辑；不复制 Host；不自己管理引擎 |
| 安装/打包（`setup.py`、`packaging/`、`apps/desktop/scripts`） | 首次安装、引擎包 manifest、更新源、Terminal/Control 打包、平台构建 | 不在启动/服务期间下载；不把未签名或未校验产物当作正式发布 |
| 文档（`docs/`、`DEVDOCS/`） | `docs/` 面向用户；`DEVDOCS/` 面向开发者与进度 | 不把历史记录当当前状态；不写没有测量的数字 |

## 8090 服务账号

`tools/strata_config_ui.py` 提供本机账号接口。`tools/settings_accounts.py` 管理账号元数据、独立浏览器资料和打开动作。`settings_account_vault.py` 通过可信的 `local-secrets` 保存新凭据或读取外部条目的元数据，`settings_account_connector.py` 调用账号配置的 MCP 工具。桌面打开请求统一经过 8090，8095 的账号 MCP 对客户端返回打开回执。[绑定用法](deploy.md#8090-服务账号)

请求 8080 时，8090 从 agent sidecar 读取插件目录和调度配置。旧 sidecar 的插件保存响应缺少目录，8090 会补读一次。编辑延时任务时提交绝对执行时刻，兼容既有接口。

## 8090 记忆整理

8090 记忆整理的预览记录条目的原值、分类、会话、作用域、期限和更新时间。应用时向 sidecar 的 `POST /v1/agent/memories/batch` 提交原始快照和预览 ID，sidecar 在同一事务里比较快照、写入事实和保存结果。同一预览重试时复用该 ID。分类索引在主批次成功后独立刷新。

## 关键设计规则

1. **一个模型家族，一个引擎。** 几何形状在编译期固定（`n_embd 2560`、`n_layers 48`、`n_expert 512`、
   `n_vocab 248320`、`n_ff 640`），其他形状加载时拒绝；这换来普通 PC 上的可预测性能。
2. **本地优先。** 默认只监听 `127.0.0.1`；跨设备访问需要 API key；没有遥测和账号。
3. **单一 owner runtime。** 引擎由 owner 进程管理（POSIX socket / Windows loopback + 256-bit token），
   App 与 Terminal 附着到同一实例，不各自拉起引擎。
4. **缺失就是不可用。** telemetry 字段没有测量时是 `null` / `--` / `unavailable`，不是 0，也不是四卡平均。
5. **打包构建没有 demo 成功路径。** 没有真实引擎时返回 `unavailable` 和可操作的错误；
   `STRATA_FORCE_DEMO=1` 只能用于未打包的开发运行。
6. **文档与代码同批。** 行为、契约、默认值变化必须同步测试和文档；性能声明必须带测量环境。

## 代码地图

| 路径 | 内容 |
| --- | --- |
| `src/program/generate.cpp` | 引擎主程序与 `READY` / `PP` / `T` / `DONE` 协议 |
| `include/strata/core/geometry.hpp` | 模型几何形状与加载校验 |
| `serve/server.py` | API 服务器入口、`--engine mock|strata`、端口 8095 的开发默认值 |
| `serve/telemetry.py` | `/v1/telemetry` 契约 |
| `strata_control/management.py` | CLI 与 Desktop 共用的本地 JSON 管理契约 |
| `strata_control/runtime.py` / `posix_owner.py` / `owner_transport.py` | owner runtime 与 IPC |
| `strata_control/components.py` / `engine_component.py` | 组件 manifest、校验、解包与激活 |
| `strata_cli/cli.py` | `strata` 命令文法与稳定退出码 |
| `strata_cli/launch/` | `strata launch` 屏幕、预设、下载、启动 |
| `apps/host/server/index.mjs` | App Host 路由与静态服务 |
| `apps/host/src/app/App.tsx` | UI 路由与页面骨架 |
| `apps/desktop/src-tauri/src/main.rs` | Tauri 外壳生命周期 |
| `setup.py` | 一键安装（Windows/Linux/Mac） |
| `packaging/package_engine.py` | 引擎组件 manifest 与打包 |

## 部署环境

- 本地单机：App 安装到用户目录；模型/配置/会话在安装目录之外（`~/.strata` 及平台状态目录）。
- 端口：用户文档的默认入口是 `http://127.0.0.1:8080`；源码服务器开发默认 `--port 8095`。
- 远程访问：`--access lan|cloudflare|tailscale`，由 `strata launch` 选择；默认保持 loopback。
- GPU 后端：CUDA 12/13、HIP（RDNA3/4）、SYCL（实验性）、Metal（Apple Silicon）、CPU 兜底。
- 更多：`docs/DETAILS.md`、`packaging/README.md`、`docs/MULTI_GPU.md`、`docs/MAC.md`。
