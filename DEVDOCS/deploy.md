# 部署 — 安装、发布与回滚

<a id="settings-reload-20261128"></a>

## 2026-11-28 · 8090 设置页上线

21:21 单独切换设置服务，使用原 Strata 虚拟环境及工作目录，仍以 `--port 8090 --host 0.0.0.0 --no-browser` 监听。旧工作进程的子进程中有日常模型与本地路由，切换时仅结束已核实的设置工作进程。新启动器 75400、工作进程 48844 已通过健康检查，服务登记文件的 `settings` 已更新。重启前打开的页面刷新后使用新令牌。

旧版 sidecar 的记忆读取接受 `page_size`、`cursor`，却仅返回 `limit` 条及分类计数。设置服务遇到这种响应，使用旧接口读取全局清单，用创建时间与 ID 的组合作为续读位置，每次最多 12 条。原生游标响应直接透传。候选版连日常数据核对 65 条全局记忆，共六页，未混入 23 条会话记忆。合成库已验证单条与批量写入、冲突回滚和重放。三个日常入口六轮共 24 个 HTTP 响应均为 200，日常错误页恢复导出通过。[三个缺陷](bugs.md#settings-errors-20261128)

## 排查手机空闲后首次访问 8080

Android 建任务时生成随机 16 位诊断号。以手机显示的诊断号查询指标的 `recent_probes` 或 `pending_probe_ids`，并对照 `listener_instance` 和时间。近期记录保留 32 条，不包含原请求内容。

更新监听器后，可通过带现有认证的 `GET /metrics` 读取 `http_connections`。复测前后保存两份指标和时间；探针也会产生连接，且其他客户端的流量会累计在同一组指标内。记录手机网络、使用的入口、首个请求的时间和错误类型，再对照主服务与 sidecar 的退出或恢复日志。TCP 建连失败、本机已接受但尚未发出响应头、代理已返回 502 是三个不同的观测结果。

## 2026-11-26 记忆整理上线验证

本机 8080（含 sidecar）、8090 与 8099 已按原配置重启，从包含 Strata `ef5665bf` 和 Agent `10e2dc5` 的现有工作树加载。三个健康检查均返回 200。Agent 生产数据库已升至 v19，迁移前的 v18 一致性备份通过 `quick_check`。

使用线上合成记忆验证了 8090 的冲突反馈和重放。Wiki 编辑后再提交旧预览，8090 返回 HTTP 400，新值保留。新预览首次应用返回 200，带相同 `request_id` 再次提交后仍报告 `updated=1`。数据库只记录一次成功回执，Wiki 修订数保持不变。测试条目随后已删除。

## 8090 记忆整理

应用 8090 的记忆整理预览需要 sidecar 支持 `POST /v1/agent/memories/batch`。更新 sidecar 和 8090 后，重新打开设置页并生成预览。条目在预览后发生变更时重新生成；如果页面明确提示“记忆修改已保存”，再次应用同一预览即可继续刷新分类索引。

## 8090 服务账号

在运行 Strata 的电脑上打开 [本机账号设置](http://127.0.0.1:8090/#accounts)，新增账号。可选淘宝、盒马，或输入自定义 HTTPS 服务网址。为每个账号选择登录方式。

- **浏览器登录**　点击打开后，系统在此账号专属的 Edge、Chrome 或 Chromium 资料目录中打开服务网页。在站点内完成扫码、短信或其他登录步骤。下次打开同一个账号会沿用此目录。最近打开时间记录浏览器启动时间，登录是否有效以站点显示为准。删除前先关闭此账号的浏览器；删除会一并清理专属资料。
- **账号密码**　从设置页新建的密码存入 Secrets MCP，密码留空的编辑保留原值。已存在的凭据可由受信任的本机适配器通过 `ServiceAccounts.link_existing(name, url, entry_id)` 按条目 ID 关联，平台名须匹配。此操作只读取条目元数据。删除本页创建的账号会删除它拥有的凭据；解绑外部条目会保留保险库原记录。在本机打开账号后，用户在网站或 App 中完成密码登录。
- **短信登录**　打开账号专用浏览器，在服务页面接收并输入验证码。设置页不保存验证码，以后可沿用该账号的浏览器会话。
- **MCP 服务**　填写目标服务提供的 HTTP(S) MCP 地址及打开工具名称。如果工具接受字符串 `url` 参数，可填写服务网址。工具没有必填参数时也可以不填网址。设置页先读取工具目录，再调用配置的工具，不传递账号密码、Cookie 或授权令牌。打开请求成功后，在服务界面确认登录状态。

本机 MCP 客户端可以直接连接 `http://127.0.0.1:8095/mcp/accounts`，用 `account_open` 打开在设置页配置的服务。例如，传入 `{"service":"盒马"}`。同名账号使用设置页提供的本地账号 ID 指定。8095 网关和 8090 Settings 均需运行。此端点只发布账号打开工具。填写 MCP 服务模式的表单时，请使用**目标服务提供的连接器地址**。打开本机浏览器即可沿用专属资料，密码和短信验证在站点中完成；某些服务可能要求手机 App。

账号元数据位于 `<agent-data>/service-accounts/accounts.db`，浏览器资料位于 `<agent-data>/service-accounts/profiles/<账号ID>`。Windows 默认数据目录为 `%LOCALAPPDATA%\lite-strata-agent`，可用 `STRATA_AGENT_DATA_DIR` 指定。密码模式使用 `STRATA_SECRETS_MCP_CONFIG` 指定的可信 MCP 配置，默认查找 Strata 同级 `Secrets/.mcp.json` 的 `mcpServers.local-secrets`。创建的凭据带有当前工作区的标记，更新和删除时核对归属。设置页和受权工具应使用相同的账号数据目录与 `STRATA_AGENT_WORKSPACE`（默认 `~/lumWorkspace`）。

2026-11-26 通过专属 MCP 实际打开盒马，验证了 8090 显示外部凭据关联、Edge 使用账号专属资料打开预设网址，以及页面记录最近打开时间。该链接通过元数据建立，打开过程无需传输凭据或短信。站点显示了盒马窗口，本次未验证站点登录。

受权的主机工具可在 Strata 仓库根目录运行以下命令，先列出可选账号，再用输出中的实际 ID 解析绑定。

```text
python tools/settings_accounts.py --list
python tools/settings_accounts.py --binding ID
```

浏览器和短信模式的绑定含 `profile`，密码模式含 `entry_id`，MCP 模式含 `mcp_url` 和 `mcp_tool`。CLI 不输出密码。账号列表显示展示字段；直接调用 `account_open` 无需取得资料目录或凭据 ID。

## 生产拓扑

Strata 是**本地单机服务**，没有常驻云端主机：

```text
用户 PC
├── Strata App（Tauri 外壳）── App Host（Node，loopback）── Control / 引擎
├── Terminal（strata）─────── Control ──────────────────── 引擎
└── 浏览器 / 编码 agent ────── http://127.0.0.1:8080（OpenAI/Anthropic API）
```

| 项 | 位置 / 默认值 |
| --- | --- |
| 监听地址 | 默认 `127.0.0.1`；`--access lan|cloudflare|tailscale` 才对外开放 |
| 用户入口 | `http://127.0.0.1:8080`（安装器/setup 默认） |
| 源码服务器开发默认端口 | `--port 8095`（`serve/server.py`） |
| 模型/配置/会话 | 用户目录：`~/.strata`、`%LOCALAPPDATA%\Strata`、`$XDG_DATA_HOME/strata` |
| 引擎组件 | `%LOCALAPPDATA%\Strata\components`、`~/.local/share/strata/components` 或 `STRATA_COMPONENTS_DIR` |
| Terminal 安装 | `%LOCALAPPDATA%\Strata\terminal`、`~/.local/share/strata/terminal` |
| App 安装 | 用户目录（安装器询问；默认 `%LOCALAPPDATA%\Programs\Strata`） |

## 获取与安装

用户路径（详见 `README.md`、`docs/INSTALL.md`、`docs/AI_SETUP.md`）：

```sh
strata launch --plan --model q2_0          # 只检查，不改变任何东西
strata launch --model q2_0 --yes --no-tui  # 下载引擎与模型，启动并返回
strata launch --status
strata launch --stop
strata launch --show-key
```

App 路径：从 GitHub Releases 下载对应平台/显卡的安装包；首次启动读取硬件、推荐模型、下载并启动。
Terminal 路径：`install.sh` / `install.ps1` 一行安装（校验 SHA-256，无需管理员权限）。

## 构建

```sh
# App UI + App Host
cd apps/host
npm install
npm run build
npm test

# Desktop 外壳（按平台）
cd apps/desktop
./scripts/fetch-node.sh                 # 固定 Node sidecar；校验 SHA-256
cargo tauri build --bundles app         # macOS .app
cargo tauri build --bundles nsis        # Windows per-user NSIS
cargo tauri build --bundles appimage deb
./scripts/make-dmg.sh                   # macOS 无 Finder 会话时用这个
```

引擎按平台构建：CUDA / HIP / SYCL / Metal 的配方在 `setup.py`、`metal/`、`sycl/`、`packaging/`。
目标矩阵和每个目标是否真正构建/测试过，以 `packaging/README.md` 为准；不要把「能构建」写成「已支持」。

## 发布与更新

- 更新源：`strata-feed.json` + `.sig`，引擎包 manifest 与 feed 用 Ed25519 feed key 签名；
  App 安装包用 Tauri updater 的 minisign key。两把私钥都由 owner 离线保管，**不在 git 里**。
- 公开信任的 key id 在 `strata_control/update_keys.json`；测试可用 `STRATA_UPDATE_TRUSTED_KEYS`。
- 安装包自带引擎；后续引擎包单独更新。App-only 更新下载 0 字节引擎数据；模型和调优 preset 不会被更新删除。
- 更新顺序：下载/续传 → 校验 SHA-256 → 解包到 staging → 校验 manifest、签名、每个文件 → 适配本机 →
  用真实启动路径 test-start → 才切换到新版本；失败保持旧版本不变。
- 服务中不更新引擎：活动 lease 会阻止；`--wait SECONDS` 或退出码 7 表示稍后重试。
- 回滚：`strata components rollback`；调优回滚用 `strata tune rollback <job>`；App 回滚走上一版安装包/更新源。
- 详细契约：`packaging/UPDATES.md`、`packaging/ENGINE-COMPONENT.md`、`docs/CLOSING.md`。

## 密钥与凭据位置

- **不要把密钥写进本文件、`DEVDOCS/`、日志、截图、recipe 或 URL。**
- API key：`strata launch --api-key-env NAME` 让用户从环境变量读取；`strata launch --show-key` 只在本机显示。
- 更新签名私钥：owner 离线保管；仓库只放公钥/信任列表（`strata_control/update_keys.json`）。
- Tauri updater 私钥：owner 离线保管；仓库只放公钥配置。
- 监控连接只保存凭据**环境变量名**（`--credential-env`），不保存值。

## 部署/发布坑

| 坑 | 事实 | 处理 |
| --- | --- | --- |
| Windows 未签名 | 安装器未做代码签名，SmartScreen 会拦 | 文档写明「More info → Run anyway」；签名是发布门槛 |
| macOS 未公证 | 当前 DMG 未签名/未公证，不能作为正式发布 | 走 `packaging/mac/sign-and-notarize.sh`，需要 Apple 凭据 |
| 无 Finder 的 DMG 构建 | Tauri 默认 AppleScript 会超时 | 用 `apps/desktop/scripts/make-dmg.sh`（`--skip-jenkins`） |
| 引擎与 App 版本不同步 | 产品版本、App 版本、引擎版本是三条线 | 发布前按 `terms.md` 的版本清单核对 |
| 历史文档路径 | `docs/work/IMPLEMENTATION_STATUS.md` 记录了另一台 Mac 的绝对路径 | 只作历史证据；不要照抄命令 |
| 硬件未覆盖 | HIP/某些 Linux/RX 7000 目标已构建但未在真卡运行 | 发布说明必须写「未验证」，不能写「支持」 |

## 发布前验证清单

```sh
python -m pytest tests/terminal
npm --prefix apps/host test
python tools/test_setup_choices.py        # 以及相关的 tools/test_setup_*.py
strata launch --plan --model q2_0         # 用户路径的 dry-run
```

硬件相关验收以 `docs/TEST_REQUESTS.md`、`docs/COMMUNITY_BENCHMARKS.md` 和 `docs/work/QUALIFICATION-KIT.md` 为准。
