# 给其他聊天的接手指令

将下面整段复制给负责后续步骤的聊天，并把 `<LATEST_STEP_COMMIT>` 替换成上一步汇报的实际 commit hash。

```text
你正在接手 D:\python-projects\research-copilot 的 ExperimentOps Agent 深度重构。

权威文件：
1. docs/superpowers/specs/2026-08-08-experimentops-llm-first-agent-design.md
2. docs/superpowers/plans/2026-08-08-experimentops-agent-framework-refactor.md
3. docs/architecture-decisions/2026-08-08-llm-first-agent-boundaries.md
4. docs/handoffs/2026-08-08-current-worktree-handoff.md

预期起点：
- branch: codex/experiment-ops-agent
- HEAD: <LATEST_STEP_COMMIT>

开始时必须重新读取以上文件、git log -3 --oneline、git status --short 和当前步骤相关源码。不要依赖旧聊天记忆。

严格规则：
- 一次只完成计划中最早未完成的一个 Step，不得顺带实现后续 Step。
- 当前主目标是 LLM-first；不要保留“LLM 失败后自动 heuristic 完成调查”作为生产行为。
- 五类阶段是标签，不是固定五次动作；Preflight 强制，中间调查自适应。
- Qdrant Runbook 索引必须由服务启动前的独立命令构建；运行时不得自动创建或回填预制索引。
- 不生成 benchmark、不训练 SFT/DPO/IQL、不写任何未经实际测量的提升数字。
- 所有用户已有改动必须保留。不得使用 git reset --hard、git checkout -- 或 git add -A。
- 先写/更新测试，再实现；测试失败不得提交完成 commit。
- 只显式暂存本步骤文件，并创建独立 commit。
- 完成后汇报：修改位置、目的、测试命令与结果、commit hash、已知限制、下一步；然后停止，等待用户说“继续”。
- 不提交 .env、密钥、虚拟环境、模型权重、缓存、数据库或生成评测产物。

如果 HEAD 与用户给出的 commit 不一致，或工作树出现无法归属的修改，先停止开发并汇报差异，不要覆盖。
```
