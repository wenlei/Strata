# 术语表与命名债

> 每个术语：含义 + 绑定的代码标识符。概念和代码里的名字必须对得上。
> 名字起错但暂不改的，登记在「命名债」，不要偷偷改名。

## 核心术语

| 术语 | 含义 | 代码标识符 / 位置 |
| --- | --- | --- |
| **Strata App** | 普通用户安装的桌面应用，含 UI、App Host、Control 和引擎包 | `apps/desktop`（Tauri 外壳）、`apps/host`（UI + Host） |
| **App Host** | Node 进程，服务 UI、代理 API、管理下载/设置/chat/monitor | `apps/host/server/index.mjs` |
| **Terminal** | `strata` 命令，面向脚本、服务器和 AI agent | `strata.py`、`strata_cli/` |
| **Control** | Terminal 与 App 共用的本地运维层：profile、runtime、组件、调优、更新 | `strata_control/` |
| **Engine** | C++ 推理引擎，按固定模型几何形状编译 | `src/`、`include/`、`metal/`、`sycl/` |
| **Server / API** | Python HTTP 服务器，OpenAI/Anthropic/Responses 兼容层与 telemetry | `serve/server.py` |
| **Run config** | `setup.py` 写出的 `strata-*.json`，含模型路径、args、env、端口等 | 仓库根目录 `strata-*.json` |
| **Profile** | Control 保存的 serving 覆盖层；引用一个 run config，可版本化/回滚 | `strata_control/profiles.py`、`strata profile` |
| **Connection** | 只读监控连接：URL、可选反代前缀、凭据**环境变量名**（不存值） | `strata_cli/connections.py`、`strata connection` |
| **Owner** | 管理引擎生命周期的本地进程；POSIX socket 或 Windows loopback + token | `strata_control/runtime.py`、`posix_owner.py`、`owner_transport.py` |
| **Instance** | 一次 owner 启动的服务实例，有 instance ID、ready file 和活动 lease | `serve/ready.py`、`strata_control/runtime.py` |
| **Lease** | 防止两个操作同时占用引擎/设备的独占标记 | `strata_control/tuning.py`、`serve/` 活动 lease |
| **Component** | 可安装的引擎/运行时/agent/tuning 包，带 manifest 和文件哈希 | `strata_control/components.py`、`engine_component.py` |
| **Feed** | 签名更新源 `strata-feed.json` + `.sig` | `strata_control/feed.py`、`updater.py` |
| **Telemetry** | 只读 `/v1/telemetry` 快照；缺失值是 `null`/`--`/`unavailable` | `serve/telemetry.py`、`strata_cli/monitor.py` |
| **Monitor** | Terminal 的六视图/Overview 监控界面 | `strata_cli/monitor.py`、`overview.py`、`detail_dashboard.py` |
| **Launch** | `strata launch` 的引导式安装/启动界面 | `strata_cli/launch/` |
| **Tune / Sweep** | 有界搜索引擎参数，输出 recommendation，不自动改配置 | `strata_control/tuning.py`、`tune_engine.py`、`tune_apply.py` |
| **Time-skip** | 真实状态机：checkpoint → generate → check → decision → apply，不是脚本动画 | `strata_control/time_skip.py` |
| **Harness** | DeepSeek Harness 派生的编码 agent；通过 Gateway 接入 | `integrations/harness/`、`apps/host/server/agent/` |
| **Lum** | 配置 UI 的页面名（旧名 Lumen） | `tools/config_ui.html`、`tools/strata_config_ui.py` |
| **MoE** | Mixture of Experts；本模型 512 experts，每 token 路由到部分专家 | `include/strata/core/geometry.hpp`、`src/` |
| **Prefill / Decode** | 提示处理阶段 / 逐 token 生成阶段 | `src/program/generate.cpp` |
| **TTFT** | Time To First Token；Monitor 区分服务端观测与客户端观测 | `serve/telemetry.py`、`strata_cli/` |
| **MTP / draft layer** | 多 token 预测的草稿层，用于 speculative decoding | `strata_control/draft_layer.py` |
| **N-gram table** | 放在 SSD 上的 n-gram 辅助表，不计入模型显存 | `strata_control/`、`docs/DETAILS.md` |
| **Vision reader** | 图片编码器；CPU/GPU 选择规则集中在一处 | `strata_control/vision_reader.py` |
| **Backend** | `cuda` / `hip` / `sycl` / `metal` / `cpu` | `strata_cli/cli.py` 的 `BACKENDS`、`packaging/ENGINE-COMPONENT.md` |
| **YASD** | Monitor 布局参考的 MIT 项目；只借布局，不合成它独有的指标 | `docs/TERMINAL_IMPLEMENTATION_STATUS.md` |

## 版本命名债

当前版本号有三个轴，容易混淆：

| 名称 | 当前值 | 来源 | 含义 |
| --- | --- | --- | --- |
| Product / Terminal | `0.2.9` | `strata_cli/__init__.py` 的 `PRODUCT_VERSION`（工作区已改） | 告诉用户的 Terminal 版本 |
| App | `0.2.1` | `apps/desktop/src-tauri/Cargo.toml` | 桌面 App 版本 |
| 用户文档 | `0.2.1` | `README.md` 第 36 行 | 最近一次公开发布 |
| 引擎 `VERSION` | `0.1.55` | 仓库根 `VERSION` | 引擎/构建号（供兼容性检查读取） |
| CMake 项目版本 | `0.1.46.3` | `CMakeLists.txt` | 引擎构建版本 |
| 打包文档 | `0.2.0` | `packaging/README.md` 开头 | 文档撰写时的版本，可能滞后 |

**规则**：`tests/terminal/test_tuiqa_version.py` 要求 Product 与 App 版本相等，但 Terminal-only 发布可以不同
（例如 App 保持 0.2.3、Terminal 为 0.2.3.1 或 0.2.4）。发布前必须明确本次是 App 发布、Terminal-only 发布还是引擎发布，
再统一对应轴；不要把所有数字强行改成同一个。

## 其他命名/文档债

| 现象 | 事实 | 为什么不立刻改 |
| --- | --- | --- |
| `docs/` 与 `DEVDOCS/` 两套文档根 | `docs/` 面向用户，`DEVDOCS/` 面向开发者/进度 | 合并会破坏大量用户链接；先保持分工 |
| `strata_control/__init__.py` 说「future Desktop clients」 | Desktop 已存在并调用 Control | 一句话注释，改动会碰无关文件；下次整理时改 |
| `docs/work/IMPLEMENTATION_STATUS.md` 使用 `/Users/nikoveit/...` 绝对路径 | 来自另一台 Mac 的历史记录 | 是证据，不是当前操作手册；在 `deploy.md` 已标注 |
| `docs/DEVELOPER_INTEGRATION_HANDOFF.md`、`docs/TERMINAL_IMPLEMENTATION_STATUS.md` 标注 historical | 写于 2026-10-11 前后，早于 0.2.0 | 保留历史；当前行为以 `TERMINAL*.md` 和代码为准 |
| `serve/server.py --port` 开发默认 8095，用户文档默认 8080 | 源码服务器与 setup/App 的默认入口不同 | 不是 bug，但文档必须写清「源码开发」与「用户入口」 |
| `VERSION` 0.1.55 与 CMake 0.1.46.3 不一致 | 两个构建号的来源/用途不同，尚未在文档中说明 | 需要 owner 确认版本发布流程后再统一 |
