# ADR：LLM-first Agent 的四项边界决策

- 日期：2026-08-08
- 状态：Accepted
- 权威规格：`docs/superpowers/specs/2026-08-08-experimentops-llm-first-agent-design.md`

## 决策 1：五类阶段不是固定五步

Preflight 的 `triage` 和 `data_quality` 是确定性安全前置条件；`segmentation` 与 `correlation` 由 LLM 按证据缺口跳过、重复或交错；`resolution` 由 Evidence Gate 约束。这样既保留可审计的业务阶段，又避免把 Agent 伪装成固定工作流。

## 决策 2：主链禁止 heuristic 静默回退

DeepSeek 是默认模型，主链必须配置 LLM。传输与格式错误经过有限重试/修复后进入 `needs_human`。Heuristic 只在显式 baseline/test 模式使用。静默回退会让系统在模型失效时仍给出看似正常的硬编码结论，无法证明 LLM 真正参与。

## 决策 3：预制 Runbook 必须离线写入 Qdrant

预制文档在部署阶段由独立命令构建 dense+sparse 索引并切换 alias。API/Worker 运行时只读，缺索引时 readiness 失败。本地内存实现仅用于测试、mock 和后续 baseline。这样把内容发布、索引构建和在线查询分成可审计的三个生命周期。

## 决策 4：框架重构期间冻结 benchmark

旧评测基于固定动作空间、旧状态向量、隐藏真值耦合环境和 heuristic 路径，与新框架不可比。本轮只保留历史结果并更新训练/评测接口，不生成新 benchmark。框架完成后由用户另行确认评测问题、数据切分、基线、指标和成本口径。
