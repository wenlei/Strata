# TODO

> `[ ]` 待做 · `[x]` 完成 · `[~]` 进行中 · `[!]` 阻塞。
> 每个「先这样绕过去」的临时方案都要进「技术债」，否则会无声消失。

## 进行中

- [~] **Settings 页面收尾**：API 与 cron 页面（`d61e2937`）、重启不阻塞（`8588cefb`）、
  目录引用（`0a91520c`）、插件/权限（`722a63c4`）。确认最终范围后补路由/权限测试。
- [~] **工作区变更分组**：152 条未提交状态，横跨 GUI、`strata_cli/`、`strata_control/`、`serve/web/`、`tools/`。
  按「GUI / Terminal-Control / Web / Tools」分组审查，避免 `git add -A` 把无关改动混进提交。
- [~] **UI 组件层**：工作区已有 shadcn/Radix/Tailwind 4 组件和 `globals.css`、`shadcn.css`；
  确认是否替换旧组件，再决定是否保留 `apps/host/src/components/ui.tsx` 与 legacy 样式。

## 待做 — 开发

- [ ] 跑测试并记录结果：`python -m pytest tests/terminal`、`npm --prefix apps/host test`、
  `python tools/test_setup_choices.py` 及相关 setup 测试。
- [ ] 复核 `apps/host/tests/request-flow.test.mjs` 的 cancel 测试 flake（见 `bugs.md`）。
- [ ] 复核 Metal `moe_mm_parity`：缺少 `mm_gu_42_16_64_16_2` 实例化（见 `bugs.md`）。
- [ ] Windows owner transport 的 ACL / named pipe 方案（历史记录中的 known gap）。
- [ ] 真实硬件验收：按 `docs/TEST_REQUESTS.md` 和 `docs/COMMUNITY_BENCHMARKS.md` 记录平台、驱动、模型、上下文。
- [ ] HIP/RX 7000、Windows SYCL、macOS x86_64 的发布说明保持「未验证/不支持」的准确措辞。

## 待做 — 文档与发布

- [x] 初始化 `DEVDOCS/` 并在 `AGENTS.md` 加指针。
- [ ] 统一版本轴：Product / App / 引擎 / README / packaging 的数字关系写进 `terms.md` 和 release notes。
- [ ] 更新 `README.md` 的版本行（当前写 0.2.1，工作区 `PRODUCT_VERSION` 是 0.2.9）。
- [ ] 把 `docs/DEVELOPER_INTEGRATION_HANDOFF.md`、`docs/TERMINAL_IMPLEMENTATION_STATUS.md` 的
  historical 标记保持醒目；必要时迁到 `DEVDOCS/archive/` 或在 `docs/` 加索引。
- [ ] 每次行为/默认值/契约变化时同步 `DEVDOCS/NOW.md`、`tracks.json`、`changelog.md` 和受影响的架构/部署/ADR。

## 技术债

- [ ] **版本命名债**：六处版本数字并存，未解释各自轴（详见 `terms.md`）。
- [ ] **双文档根**：`docs/`（用户）与 `DEVDOCS/`（开发者）并存，需要在 `README`/`AGENTS` 中持续说明分工。
- [ ] **历史文档路径**：`docs/work/*` 含另一台机器的绝对路径，易被误用。
- [ ] **UI 测试 flake**：`request-flow` 的 cancel 用例依赖 200ms 窗口，应该轮询状态而不是假设。
- [ ] **未提交大树**：152 条状态长期留在工作区会增加冲突和误提交风险。
- [ ] **默认端口表述**：源码 `--port 8095` 与用户入口 8080 需要在每处文档写清场景。
