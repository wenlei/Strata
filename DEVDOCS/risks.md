# 风险 — 未来可能坏

> 还没坏（不是 bug）、没计划做（不是 todo），但压在某个可能崩的假设上。
> 每条：假设 / 触发条件 / 一旦成真的影响 / 依赖的 ADR / 缓解。

## R-007 — 152 条未提交状态在切换/合并时丢失

- **假设**：当前工作区的大范围改动是用户有意保留的，不会在下次操作前丢失。
- **触发**：切换分支、`git stash`、`git clean`、或与上游合并时冲突。
- **影响**：GUI、Terminal/Control、Web、Tools 的未提交工作可能被覆盖或拆散；难以还原意图。
- **依赖**：ADR-006（Settings 范围未确认）。
- **缓解**：按目录分组审查并提交；提交前 `git diff` 逐块检查；不要用 `git add -A`（历史记录里已因此把测试需求
  写进产品 profile）。

## R-006 — 历史文档被当作当前状态

- **假设**：`docs/work/IMPLEMENTATION_STATUS.md`、`docs/DEVELOPER_INTEGRATION_HANDOFF.md`、
  `docs/TERMINAL_IMPLEMENTATION_STATUS.md` 只作证据，不直接指导当前操作。
- **触发**：新贡献者/agent 搜索到旧段落，照抄绝对路径、测试数量或硬件结论。
- **影响**：重复已解决的调查、在错误机器上跑命令、把已修复项当 open，或把历史 fixture 当真实测量。
- **依赖**：ADR-002（缺失/未验证必须标注）。
- **缓解**：三份文档已加 historical 标记；`DEVDOCS/` 的 `NOW.md` 和 `deploy.md` 明确指向当前文档；
  新结论只写进 `DEVDOCS/` 或 `docs/TERMINAL*.md`。

## R-005 — 版本号不一致导致用户/发布判断错误

- **假设**：Product 0.2.9、App 0.2.1、`VERSION` 0.1.55、CMake 0.1.46.3 是不同发布轴，发布流程能正确区分。
- **触发**：发布前一键改版本、CI 比较错误、用户按 README 0.2.1 判断功能。
- **影响**：更新器可能拒绝/接受错误版本；release notes 与安装包不一致；兼容性检查误判。
- **依赖**：ADR-005（打包/更新契约）。
- **缓解**：发布前按 `terms.md` 的版本表逐项确认；`tests/terminal/test_tuiqa_version.py` 只覆盖 Product/App 相等；
  在 CI 或发布脚本中增加版本轴检查。

## R-004 — 未签名/未公证产物被当作正式发布

- **假设**：Windows/macOS 安装包只在内部或测试渠道使用，不会作为正式 release 宣传。
- **触发**：直接把当前 DMG/EXE 上传到公开 release；用户遇到 SmartScreen 或 Gatekeeper 拦截。
- **影响**：用户无法安装、信任受损、可能被误认为恶意软件。
- **依赖**：ADR-005。
- **缓解**：发布说明明确「unsigned/unnotarized」；走 `packaging/mac/sign-and-notarize.sh` 和 Windows 签名流程；
  未签名的包不进入 stable feed。

## R-003 — 真实硬件覆盖不足被误读为「已支持」

- **假设**：`packaging/README.md` 的构建状态与「已测试」是两件事；未在真卡运行的平台不能声称支持。
- **触发**：HIP/RX 7000、Windows SYCL、某些 Linux 发行版、Windows owner ACL 等未验证路径被写进宣传。
- **影响**：用户按「支持」购买/安装后失败；issue 无法复现；维护者失去可信度。
- **依赖**：ADR-002。
- **缓解**：发布矩阵保留 `built but never run on real hardware` / `gated` / `unsupported` 的原文；
  新平台先在 `docs/TEST_REQUESTS.md` 征集硬件证据，再改状态。

## R-002 — Settings/shadcn 迁移扩大范围

- **假设**：当前 Settings 工作只影响 `apps/host`，不会改变默认路径或旧 UI 行为。
- **触发**：shadcn/Radix/Tailwind 4 组件替换旧样式，导致主题、本地化、可访问性或既有测试变化。
- **影响**：用户界面回归；`npm test`、`npm run typecheck`、对比度/动效脚本可能失败；发布延期。
- **依赖**：ADR-006（待确认）。
- **缓解**：先确认组件层范围；保留 legacy 样式直到迁移完成；每步跑 `npm test` 和视觉/对比度检查。

## R-001 — 严格离线模式不能阻止所有子进程联网

- **假设**：用户理解「strict offline」是环境变量 + 预检，不是 OS 沙箱。
- **触发**：某个子进程忽略 `HF_HUB_OFFLINE`/`NO_PROXY` 等环境变量，直接打开 socket。
- **影响**：在承诺离线的场景下仍可能联网；隐私承诺受损。
- **依赖**：ADR-003。
- **缓解**：`strata_control/offline.py` 的 `limits()` 明确记录这个限制；验收要求做网络隔离运行；
  不要把「strict offline」写成「已阻止一切网络」。
