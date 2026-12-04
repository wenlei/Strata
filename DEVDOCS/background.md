# 背景 — 为什么做 Strata

## 问题陈述

Qwen3.8-Flash-Next 是 125B 参数的 MoE 模型，通常需要服务器才能运行。普通游戏 PC 的显存放不下整个模型，
但 RAM + VRAM 合起来通常够用。Strata 把专家权重放在系统 RAM、把热路径留在 GPU，让一台 32 GB 起步的
Windows / Linux / Mac 电脑也能本地聊天、写代码、看图和使用工具。

来源：`README.md`（产品说明）、`docs/DETAILS.md`（引擎原理与实测数字）、`docs/SAFETY.md`（隐私边界）。

## 目标用户

| 用户 | 入口 | 需要什么 |
| --- | --- | --- |
| 不想开终端的人 | Strata App（`apps/desktop` + `apps/host`） | 安装包、选模型、聊天、设置 |
| 脚本 / 服务器 / AI agent | Terminal（`strata.py`、`strata_cli/`、`strata_control/`） | `strata launch`、OpenAI/Anthropic 兼容 API |
| 现有编码工具 | API / `strata connect` | Claude Code、Codex CLI、OpenCode 等直接连本地端口 |

## 核心功能

- 本地推理：一个模型家族，多种量化尺寸（Q2_0、IQ2_XS、IQ3_XXS、IQ3_S、Coder、Gyro、NVFP4 等）。
- 兼容接口：OpenAI Chat Completions、OpenAI Responses、Anthropic Messages；MCP 工具。
- 看图：默认开启；CPU/GPU 由 `strata_control/vision_reader.py` 统一决定。
- App 与 Terminal 共用同一套安装、profile、runtime、telemetry 和引擎，不各带一份引擎。
- 多 GPU：同品牌 2–3 张卡可共享模型；不跨 NVIDIA/AMD 拆分。
- 本地优先：无账号、无遥测；联网只发生在用户发起的下载、更新、web 搜索/网页、外部模型服务或隧道。

## 约束

- 平台：Windows 10/11、Linux、Apple Silicon macOS 15+；NVIDIA RTX 20–50、AMD RX 6000+ / RDNA3/4、
  Intel Arc（实验性）、Ryzen AI Max。
- 内存：官方最低 32 GB（RAM + VRAM 合计）；更大模型需要 64 GB 或更多。
- 磁盘：首次安装约 80 GB 可用空间（模型 40–70 GB，另有辅助文件）。
- 许可证：MIT；不分发模型权重，模型按各自许可证下载。
- 可验证性：性能数字必须带测量环境；缺失的遥测值必须是 `unavailable`，不能填 0 或猜测。

## 成功标准

已写入产品文档、可直接验证的部分：

1. `strata launch --model q2_0 --yes --no-tui` 能在支持的机器上完成下载、校验、启动并返回可用地址。
2. App 安装包在目标平台可安装、启动、加载模型；打包构建没有 demo 成功路径。
3. OpenAI / Anthropic / Responses 三种接口通过各自的契约测试；`strata connect <app> --check` 能发一次
   prompt 和一次 tool call。
4. 同一台机器上 App、Terminal、Monitor 看到同一个实例、同一份 profile 和同一份遥测。
5. 文档中的速度数字都能追溯到 `bench/results/` 或 `docs/DETAILS.md` 记录的环境。

**仍需用户确认**：商业/社区层面的成功标准（例如下载量、留存、支持平台优先级）在现有文档中没有定义，
不替用户编造；确认后补进本节。

## Out of Scope（明确不做）

- 不做云端账号、云同步、遥测或崩溃上报（`docs/SAFETY.md`）。
- 不做通用模型托管：引擎按一个模型家族的几何形状编译，其他形状在加载时拒绝
  （`include/strata/core/geometry.hpp`）。
- 不把模型拆分到不同品牌的显卡上（`README.md`）。
- 不支持 macOS x86_64；Windows SYCL 是明确的 gated 项，没有原生路径（`packaging/README.md`）。
- 不在 Monitor 里合成 YASD 有、Strata 没有的指标（KV 量化、专家缓存占用等），缺失就显示不可用
  （`docs/TERMINAL_IMPLEMENTATION_STATUS.md`）。
- 不把 fixture 截图或脚本动画当作真实硬件/模型结果（`CONTRIBUTING.md`、`docs/work/IMPLEMENTATION_STATUS.md`）。
