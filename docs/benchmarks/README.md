# Forensics benchmark 使用与复现手册

本目录记录 Forensics 的可复现评测方法和版本化结果。评测入口位于 `benchmarks/forensics/`，测试位于 `backend/tests/test_benchmark_*.py`。生成数据、模型权重、checkpoint、逐次结果和自动报告写入 `artifacts/benchmarks/`；模型缓存写入 `artifacts/models/` 或 `artifacts/hf/`。这些目录均被 Git 忽略，密钥和大文件不会进入提交。

## 1. 评测分层

结果必须按执行模式解释，不能只看数值：

- `deterministic_production_component`：调用真实生产类，但用确定性合成输入或 fake transport 隔离网络随机性。用于验证 CapabilityResolver、SafetyGate、EvidenceGate、ContextAssembler、Memory、Recovery、Runtime 和 ModelBackend 协议。
- `trained_policy`：真实训练并推理，例如 IQL；只说明当前合成 MDP 上的表现。
- `live_service_model`：真实外部服务和本地模型，例如 Qdrant + BGE-M3。
- `live_model`：真实 LLM API 驱动完整 Agent episode；失败时不得退回 heuristic 后仍标记成功。
- `trained_model`：真实 base/SFT/DPO checkpoint 推理。训练 loss 或 schema dry-run 不能替代该结果。
- `protocol_fixture`：scripted/fake 决策上界，只证明数据链路和 gate 能工作，不代表模型能力。

## 2. 环境准备

在仓库根目录执行：

```powershell
Copy-Item .env.example .env
python -m venv .demo-venv
.\.demo-venv\Scripts\python.exe -m pip install -e ".\backend[training]"
$env:PYTHONPATH="$PWD;$PWD\backend"
```

`.env` 至少配置 `LLM_PROVIDER`、`LLM_API_BASE`、`LLM_MODEL` 和 `LLM_API_KEY`。不要输出或提交密钥。当前 DeepSeek provider 白名单接受 `deepseek-chat` 和 `deepseek-reasoner`；若 `.env` 中是控制台展示名称，应通过 CLI 的 `--model deepseek-chat` 显式覆盖。

启动真实 Qdrant：

```powershell
docker compose up -d qdrant
docker compose ps qdrant
```

网络不稳定时可从 ModelScope 下载同一模型到本地目录：

```powershell
.\.demo-venv\Scripts\python.exe -m pip install modelscope
.\.demo-venv\Scripts\modelscope.exe download Qwen/Qwen3-0.6B `
  --local-dir artifacts\models\qwen3-0.6b --max-workers 8
.\.demo-venv\Scripts\modelscope.exe download BAAI/bge-m3 `
  --local-dir artifacts\models\bge-m3-min --max-workers 4 `
  --include config.json tokenizer_config.json tokenizer.json `
  sentencepiece.bpe.model special_tokens_map.json pytorch_model.bin
```

## 3. 标准确定性套件

```powershell
$runId="20260809-fake-client-v2"
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli generate `
  --profile standard --run-id $runId
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli run `
  --profile standard --all --run-id $runId
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli report `
  --run-id $runId
```

`standard` 的通用确定性轨道使用 120 个独立 case；Context 使用 48 条不同长度 trace；Runbook RAG 使用 30 篇文档和 50 条查询；scripted/fake Orchestrator 使用 36 个独立场景、每场景重复 3 次，共 108 个 episode；IQL 使用 180 个训练 episode 和 90 个测试 episode。`pass_3` 为旧兼容名称，新增的 `consistent_success_at_3` 明确表示同一任务连续 3 次全部成功的场景比例。

默认标准套件遵循 fake-client-first：外部 LLM、Redis 和向量服务尽量使用可注入的确定性 fake 或内存实现，被测的 ContextAssembler、Gate、Orchestrator、Store、事件流适配器和检索器仍使用生产代码。真实 DeepSeek、Qdrant 服务和 BGE-M3 通过后续 live 命令单独认证，不与确定性主分数混合解释。

## 4. 真实 DeepSeek Agent

```powershell
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli `
  run-live-orchestrator --profile standard `
  --run-id 20260808-standard-v1 `
  --env-file .env --model deepseek-chat --timeout-seconds 60
```

命令使用 `OpenAICompatibleBackend`、`ModelPlannerFinalizer` 和 `AdaptiveInvestigationOrchestrator`。错误、结构化失败或 Evidence Gate 失败进入 `needs_human`，不会静默改用 fixed heuristic。

## 5. 真实 Qdrant + BGE-M3

```powershell
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli `
  run-live-rag --profile standard --run-id 20260808-standard-v1 `
  --qdrant-url http://127.0.0.1:6333 `
  --model artifacts\models\bge-m3 `
  --dimension 1024 --model-dir artifacts\models --device cpu `
  --reranker-model artifacts\models\bge-reranker-base `
  --reranker-model-dir artifacts\models --reranker-device cpu `
  --rerank-top-k 3 --rerank-min-margin 0.15
```

runner 同时构建独立 Naive RAG 基线和生产 Hybrid 索引。Naive 使用固定窗口、BGE-M3 单向量和 Qdrant cosine Top-5，不调用 `QdrantRunbookIndex`；生产链路使用 `RunbookIndexBuilder` 建影子 collection并执行 BM25、正文 dense、标题 dense 与 RRF 融合。评测按生产 Top-5 报告 Recall@5、MRR@5、graded nDCG@5、无答案误召率和 P50/P95。Qdrant 或模型不可用时命令失败，不能改用内存索引后仍标记 `live_service_model`。

## 6. SFT/DPO 与真实推理

```powershell
.\.demo-venv\Scripts\python.exe experiments\tool_use_alignment\generate_data.py `
  --seed 42 --validate

.\.demo-venv\Scripts\python.exe experiments\tool_use_alignment\train_sft.py `
  --model-name artifacts\models\qwen3-0.6b --max-steps 4 --epochs 1 `
  --batch-size 1 --gradient-accumulation-steps 1 --max-length 1536 `
  --logging-steps 1 --save-steps 4 --eval-steps 2 `
  --output-dir artifacts\benchmarks\20260808-standard-v1\models\qwen3-0.6b-sft-1536

.\.demo-venv\Scripts\python.exe experiments\tool_use_alignment\train_dpo.py `
  --model-name artifacts\models\qwen3-0.6b `
  --sft-adapter-dir artifacts\benchmarks\20260808-standard-v1\models\qwen3-0.6b-sft-1536 `
  --max-steps 4 --epochs 1 --batch-size 1 --gradient-accumulation-steps 1 `
  --max-length 1536 --max-prompt-length 1280 `
  --logging-steps 1 --save-steps 4 --eval-steps 2 `
  --output-dir artifacts\benchmarks\20260808-standard-v1\models\qwen3-0.6b-sft-dpo

.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli `
  run-live-alignment --profile standard --run-id 20260808-standard-v1 `
  --model artifacts\models\qwen3-0.6b `
  --sft-adapter artifacts\benchmarks\20260808-standard-v1\models\qwen3-0.6b-sft-1536 `
  --dpo-adapter artifacts\benchmarks\20260808-standard-v1\models\qwen3-0.6b-sft-dpo `
  --max-new-tokens 256
```

轻量 CPU 链路验证使用 4 个 train case、2 个 leak-free eval case、4 steps。`max-length` 必须覆盖 completion；过短截断会产生 `loss=0/grad_norm=0` 的无效 checkpoint。

## 7. 验证命令

```powershell
$env:PYTHONPATH="$PWD;$PWD\backend"
.\.demo-venv\Scripts\python.exe -m pytest -q backend\tests -k benchmark
.\.demo-venv\Scripts\python.exe -m pytest -q backend\tests
.\.demo-venv\Scripts\python.exe -m compileall backend\app benchmarks\forensics
docker compose config --quiet
git diff --check
```

报告必须同时给出 baseline、current、绝对变化、相对变化、95% CI、样本量、指标方向和执行模式。小样本 CI 很宽或不可计算时，应直接说明，不能包装为统计显著结论。
