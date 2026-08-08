# ExperimentOps benchmark 使用与复现手册

本目录记录 ExperimentOps Agent 的可复现评测方法和版本化结果。评测入口位于 `benchmarks/experimentops/`，测试位于 `backend/tests/test_benchmark_*.py`。生成数据、模型权重、checkpoint、逐次结果和自动报告写入 `artifacts/benchmarks/`；模型缓存写入 `artifacts/models/` 或 `artifacts/hf/`。这些目录均被 Git 忽略，密钥和大文件不会进入提交。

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
$runId="20260808-standard-v1"
.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli generate `
  --profile standard --run-id $runId
.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli run `
  --profile standard --all --run-id $runId
.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli report `
  --run-id $runId
```

`standard` 的确定性轨道通常使用 60 cases；端到端 LLM 使用 6 类场景、每类重复 3 次；IQL 使用 60 个训练 episode 和 30 个测试 episode。`pass_3` 按场景聚类，表示同一任务连续 3 次全部成功的场景比例。

## 4. 真实 DeepSeek Agent

```powershell
.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli `
  run-live-orchestrator --profile standard `
  --run-id 20260808-standard-v1 `
  --env-file .env --model deepseek-chat --timeout-seconds 60
```

命令使用 `OpenAICompatibleBackend`、`ModelPlannerFinalizer` 和 `AdaptiveInvestigationOrchestrator`。错误、结构化失败或 Evidence Gate 失败进入 `needs_human`，不会静默改用 fixed heuristic。

## 5. 真实 Qdrant + BGE-M3

```powershell
.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli `
  run-live-rag --profile standard --run-id 20260808-standard-v1 `
  --qdrant-url http://127.0.0.1:6333 `
  --model artifacts\models\bge-m3-min `
  --dimension 1024 --model-dir artifacts\models --device cpu
```

runner 用 `RunbookIndexBuilder` 建影子 collection，创建 payload index，原子切换 alias，再由 `QdrantRunbookIndex` 执行 hybrid dense+sparse 查询。Qdrant 或模型不可用时命令失败，不能改用内存索引后仍标记 `live_service_model`。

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

.\.demo-venv\Scripts\python.exe -m benchmarks.experimentops.cli `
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
.\.demo-venv\Scripts\python.exe -m compileall backend\app benchmarks\experimentops
docker compose config --quiet
git diff --check
```

报告必须同时给出 baseline、current、绝对变化、相对变化、95% CI、样本量、指标方向和执行模式。小样本 CI 很宽或不可计算时，应直接说明，不能包装为统计显著结论。
