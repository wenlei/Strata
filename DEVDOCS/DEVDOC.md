# Strata — 项目入口（canonical）

> 本目录是**开发者文档与进度的唯一事实源**。仓库根目录的 `AGENTS.md` 是给 AI 工具读的协作规则，
> 用户文档仍在 `docs/`。两者分工：`docs/` 面向用户，`DEVDOCS/` 面向实现与进度。
>
> 先看：`DEVDOCS/index.html`（项目看板）或 `make dash`。

## 这个项目是什么

Strata 在普通 PC 上本地运行 Qwen3.8-Flash-Next（125B MoE，含 Coder、Swift 1.5、Unsloth、Gyro、NVFP4 变体，
以及 Qwen3.6-35B-A3B）。它由四层组成：C++ 推理引擎、Python API 服务器、Terminal/Control 运维层、
以及 App（Tauri 外壳 + Node/React App Host）。目标用户是不想开终端的人（App）、脚本与 AI agent（Terminal），
以及需要 OpenAI/Anthropic 兼容接口的现有工具。

详见 [background.md](background.md)、[architecture.md](architecture.md) 和 [../README.md](../README.md)。

---

## 开工协议（每次进入项目）

1. 读 `DEVDOCS/NOW.md`，确认当前游标、下一步和阻塞。
2. 看 `DEVDOCS/tracks.json` 的任务链（`make dash` 生成图，`make view` 实时图）。
3. 有疑问先问用户，并按 `AGENTS.md` / `CONTRIBUTING.md` 的约定执行。
4. 有文档影响的提交，收尾时同步：`NOW.md`、`tracks.json`、`changelog.md`、`todo.md`、`architecture.md`、
   `decisions.md`、`deploy.md` 中受影响的部分。纯格式或机械重排不制造日志噪声。

## 协作规矩（仓库硬约束）

1. **需求不清 → 停下问**，不猜。
2. **路径不优 → 给替代方案 + trade-off**，让用户确认。
3. **追根因，不打补丁**；bug 记录区分「真相/误判」与「根因」。
4. **变更影响评估**：改核心模块前说明影响哪些测试、文档、打包目标。
5. **决策留痕**：写进 `decisions.md`；返工或推翻旧功能必须配 ADR。
6. **命名债显式化**：代码名与实际含义不一致时，登记在 `terms.md`，不偷偷改名。
7. **schema 与读写代码同批上**。
8. **事实自动、意图必问**：代码/git 能证明的事实可自动总结；「为什么/假设/成功标准」只能问用户，绝不替用户编。
9. **有文档影响的提交要收尾**：功能、行为、架构、部署、决策或进度变化，提交前同步受影响文档，并与代码同批提交。

## 任务链

- 刻度是**游标**：`NOW` = 现在，前方 = todo，分支 = 临时 fork，已完成 = 线上节点，返工 = 旧节点划灰 + 新节点 `supersedes`。
- 当前只承诺游标后的 1–2 步；里程碑之外整体重裁时再改计划。
- 计划变化：routine 记 `changelog.md` 的 `🔄`；结构性/返工写一条 ADR。

## 文档地图

| 文件 | 角色 |
| --- | --- |
| `NOW.md` | 当前游标（每次开工/收工覆盖重写） |
| `tracks.json` | 多轨任务链机器源；渲染成 `index.html` / `tracks.html` |
| `background.md` | 为什么做：问题、用户、约束、成功标准、Out of Scope |
| `architecture.md` | 是什么：组件职责表（含「不做什么」）+ 架构图 |
| `deploy.md` | 怎么安装/发布/回滚：拓扑、构建、更新、密钥位置、部署坑 |
| `decisions.md` | ADR：背景、候选、决策、否决方案与影响 |
| `terms.md` | 术语表 + 代码标识符绑定 + 命名债 |
| `changelog.md` | 改了什么：完成 / 问题发现 / 待跟进 |
| `todo.md` | 接下来做什么：文档 / 开发 / 技术债 |
| `bugs.md` | 坏在哪：触发 → 真相/误判 → 根因 → 已做 |
| `risks.md` | 未来可能坏：假设、触发条件、影响、缓解 |
| `archive/` | 归档区：卷起的旧日志、已关 bug、过时 todo |
| `tools/` | 可移植渲染/扫描脚本（`--vendor`） |

## 现有用户文档入口

- `docs/DETAILS.md`：工作原理、API、全部设置、实测数字。
- `docs/TERMINAL.md`、`docs/TERMINAL_LAUNCH.md`：Terminal 命令与 `strata launch`。
- `docs/INSTALL.md`、`docs/MAC.md`、`docs/AMD_HIP.md`、`docs/MULTI_GPU.md`：平台安装。
- `packaging/README.md`、`packaging/UPDATES.md`：构建、打包、更新源。
- `CONTRIBUTING.md`、`AGENTS.md`：提交规范与 AI 协作规则。
