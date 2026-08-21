# Hybrid RAG 机制、评测集与修正后结果

评测日期：2026-08-20

## 1. 最终结论

本轮修正了上一版 Hybrid RAG 评测中的四个实质问题：

1. BM25 tokenizer 不再使用 `dict.fromkeys` 删除重复词，恢复文档真实 Term Frequency；
2. Baseline 与 Current 分别构建独立 sparse 索引，Baseline 不再共用 Current 的新 tokenizer 和文档向量；
3. 单相关文档场景下的 `Recall@K` 更名为 `Hit@K`；
4. 主结果改为 15 个故障类别的 macro average，置信区间也按相同的类别宏平均做 paired cluster bootstrap，不再混用 query micro 点估计和 category macro CI。

同时增加：

- BM25-only 和 Dense-only 参考基线；
- 查询级命中数；
- 预热、交替执行顺序、每条查询重复三次的延迟协议；
- 标识符 tokenizer、标准 BM25 查询权重、模型名称一致性校验和真实 reranker 接口。

修正后的主结果为：

| Metric（类别宏平均） | Baseline | Current | Delta | 95% CI of Delta | Clusters |
|---|---:|---:|---:|---:|---:|
| Hit@1 | 66.00% | 66.00% | +0.00 pp | [-9.33, +9.33] pp | 15 |
| Hit@3 | 82.00% | 80.67% | -1.33 pp | [-4.00, 0.00] pp | 15 |
| Hit@5 | 85.33% | 85.33% | +0.00 pp | [0.00, 0.00] pp | 15 |
| MRR@10 | 74.61% | 73.83% | -0.78 pp | [-7.00, +4.00] pp | 15 |
| nDCG@10 | 77.36% | 76.74% | -0.62 pp | [-5.25, +3.18] pp | 15 |
| Boundary Context Completeness@1 | 100.00% | 100.00% | +0.00 pp | [0.00, 0.00] pp | 3 |
| Average Retrieval Latency | 13.61 ms | 45.97 ms | +32.36 ms | [+31.91, +32.81] ms | 15 |

查询级原始命中数为：

| Metric | Baseline | Current |
|---|---:|---:|
| Hit@1 | 66/100 | 66/100 |
| Hit@3 | 79/100 | 78/100 |
| Hit@5 | 82/100 | 82/100 |

正确结论是：

> 新 BM25 编码和保守 Top-3 rerank 已完成机制修复，但在当前确定性协议轨上没有产生稳定相关性收益。Hit@1、Hit@5 和边界完整率持平，Hit@3 回退 1.33 个类别宏平均百分点，MRR/nDCG 的置信区间跨 0，延迟明显增加。因此不能宣称 Current 已经优于强 Hybrid Baseline。

## 2. 为什么不再出现“所有指标都是 .00”

上一版每条查询只有一个目标文档，因此所谓 Recall 实际是二元命中：目标文档进入 Top-K 记为1，否则为0。100条查询直接做 micro average 时，指标只能以1%为步长变化，所以会出现66.00%、78.00%、81.00%。这不是造假，但两位小数没有额外统计意义。

修正后同时报告：

1. **类别宏平均**：先在15个故障类别内计算指标，再等权平均，作为主结果；
2. **查询原始计数**：例如 `66/100`，让结果可以直接核验。

由于不同类别分别包含5条或10条查询，类别宏平均不再总是整数百分比，例如 Current Hit@3 为80.67%、Hit@5为85.33%。MRR和nDCG根据具体名次折损，也会自然产生小数。

## 3. 优化后的完整 Hybrid RAG 机制

### 3.1 Runbook 加载与结构化切分

Runbook 位于 `backend/runbooks/v1/`，catalog记录文档ID、标题、类型、版本、来源、业务标签和Markdown路径。构建要求文档ID唯一、版本非空、正文非空。

切分器解析一级到六级标题并维护 `section_path`：

1. 标题限定的章节作为语义单元；
2. 章节不超过600字符时保持完整；
3. 超长章节优先在句号、问号、感叹号、分号或换行处切分；
4. 被迫拆开的同章节相邻块最多保留90字符 overlap；
5. 独立章节之间不机械重叠；
6. payload 保存章节路径、字符起止位置和实际 overlap；
7. embedding text 为“文档标题＋章节路径＋Chunk正文”。

### 3.2 BGE-M3 稠密向量

生产索引生成：

- `dense`：标题、章节路径和正文的联合向量；
- `title_dense`：独立标题向量。

正文向量负责症状改写、跨语言和自然语言泛化，标题向量负责类别化和明确 Runbook 名称查询。

运行时校验 embedding dimension、model name、manifest schema、sparse encoder manifest，以及manifest文档数和Chunk数字段合法性。同维度但模型名称不同的encoder不再允许静默读取旧索引。

### 3.3 修正后的 BM25 sparse 编码

旧代码的问题有两层：

1. 文档和查询使用同一套 BM25 TF/IDF/长度归一化，Qdrant点积后不是严格的标准BM25查询口径；
2. 新增标识符 tokenizer 时曾使用 `dict.fromkeys` 去重所有Token，导致文档Term Frequency永远不超过1。

修正后：

- 中文自然语言使用Jieba搜索分词；
- 保留Jieba产生的重复Token；
- 使用 `[a-zA-Z0-9_./:-]+` 补充错误码、版本号、接口路径和型号；
- 标识符只补足Jieba漏掉的出现次数，不重复计算已经识别的Token；
- 文档侧计算BM25 TF饱和、IDF和长度归一化；
- 查询侧使用binary term weight，不再次应用文档长度归一化；
- tokenizer名称和查询/文档权重公式写入manifest。

Baseline使用独立的 `jieba_v1` 索引和旧symmetric query weight；Current使用独立的 `jieba_identifiers_v2` 索引和binary query weight。因此当前对照不再共享新sparse文档向量。

### 3.4 Hybrid召回与文档融合

每条查询执行：

1. BM25 sparse；
2. body dense；
3. title dense。

Qdrant使用RRF融合三路Point排名，避免直接相加不同量纲的BM25和cosine分数。随后按 `document_id` 折叠重复Chunk，在文档内选择与原始查询最相关的中心Chunk；启用多查询时，再在文档层做加权RRF。

### 3.5 Query normalization

代码支持telemetry、duplicate、inventory、allocation、channel、payment、feature flag等确定性术语扩展。原始查询权重为1，扩展查询只能低权重辅助，不能覆盖原始意图。

由于上一轮消融中query expansion增加延迟并使边界专项集回退，当前生产默认关闭。它保留为实验能力，不能未经认证自动启用。

### 3.6 Cross-encoder rerank

生产路径使用懒加载BGE reranker，passage包含标题、`section_path`和中心Chunk正文。

为避免精排破坏宽召回，采用保守门控：

1. 只精排Hybrid Top-3；
2. reranker仍选择原Top-1时保持原序；
3. 新Top-1相对原Top-1的score margin小于0.15时保持原序；
4. 只有达到门槛才调整Top-3；
5. Top-3之外保持Hybrid原顺序。

0.15是待校准阈值。当前benchmark使用确定性reranker协议替身，不能证明真实BGE reranker的最优门槛。

### 3.7 邻块扩展

中心Chunk确定后，默认补取同一文档、同一 `section_path` 的前后各一个Chunk。扩展内容按原位置排序，拼接时去除overlap重复文本，citation标明完整Chunk范围。

### 3.8 影子索引发布

发布过程：

1. 加载并校验Runbook；
2. 计算文档、模型、切分配置和sparse tokenizer的content hash；
3. 相同hash幂等退出；
4. 创建影子Collection并写入向量、payload和manifest；
5. 校验schema、模型、维度和manifest；
6. 原子切换Alias；
7. 运行时先固定物理Collection，再读取对应manifest和sparse词表。

仍需补充并发构建锁、批量upsert、旧Collection回收、权重文件哈希和持续查询压力测试。

## 4. 评测集组成

### 4.1 文档

| 项目 | 数量 | 说明 |
|---|---:|---|
| 正式文档 | 16 | 15篇Runbook、1篇指标定义 |
| 合成干扰Runbook | 44 | 通用实验运维、安全和治理内容 |
| 总文档 | 60 | `kind=runbook` 过滤后为59篇 |
| Current Chunk | 171 | 生产结构化切分器 |
| 平均Chunk长度 | 246.50字符 | 全语料 |
| 最大Chunk长度 | 600字符 | 与生产配置一致 |
| overlap Chunk | 3 | 仅超长同章节内容产生 |

正式Runbook之间包含埋点丢失/重复/指标漂移、渠道结构/归因、库存耗尽/锁冲突、Android/iOS/网关支付、普通SRM/机器人SRM等hard negative。

### 4.2 查询

评测使用100条显式查询，不再把75条语义种子套20个模板后当作1,500个独立样本。

| 类别 | 查询数 |
|---|---:|
| Android支付、库存耗尽、SRM、埋点丢失、渠道结构变化 | 各10 |
| iOS支付、支付网关、优惠券、库存锁、机器人SRM | 各5 |
| 埋点重复、渠道归因、指标漂移、护栏、Feature Flag | 各5 |
| 合计 | 100 |

每条查询目前只有一个主要目标文档，所以使用Hit@K，而不是把它包装成多相关文档Recall@K。

### 4.3 边界集

当前只有3个独立边界语义：

| Runbook | 必须同时包含 |
|---|---|
| iOS支付 | `Universal Link`＋`脱敏测试账号` |
| 埋点重复 | `业务幂等键`＋`误删率` |
| Feature Flag/曝光 | `最终行为`＋`离线重放` |

结果按3条报告，不再套模板后写成60条。

## 5. Baseline设计与消融

### 5.1 强Hybrid Baseline

主Baseline是本轮改造前的结构化Hybrid RAG，包含相同结构化切分、dense、title dense、BM25 sparse、Point级RRF、文档去重和邻块扩展。它只保留旧 `jieba_v1` tokenizer、旧symmetric BM25 query weight，并且没有cross-encoder rerank。

这个Baseline对“本轮增量改造有没有收益”是合理的。故意换成随机检索或纯关键词弱基线，只会制造漂亮但无意义的Delta。

### 5.2 单路参考基线

为回答“Hybrid本身有没有价值”，增加BM25-only和Dense-only：

| System（类别宏平均） | Hit@1 | Hit@3 | Hit@5 | MRR@10 | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| BM25-only | 41.33% | 46.00% | 46.00% | 43.67% | 44.28% |
| Dense-only | 66.00% | 70.00% | 70.00% | 68.00% | 68.52% |
| Strong Hybrid Baseline | 66.00% | 82.00% | 85.33% | 74.61% | 77.36% |
| Current＋rerank | 66.00% | 80.67% | 85.33% | 73.83% | 76.74% |

结果说明：

- 当前fake encoder下Dense-only明显强于BM25-only；
- Hybrid相比Dense-only主要改善Top-3/Top-5覆盖和整体排序；
- Current新增rerank没有继续改善强Hybrid Baseline。

因此不能说“Baseline选得太好导致评测失败”；更准确的说法是：主Baseline对增量评测合理，现在也补齐了单路基线用于展示Hybrid整体价值。

## 6. 修正后的评测方法

### 6.1 指标与统计

- Hit@1/3/5：至少一个标注目标文档是否进入Top-K；
- MRR@10：第一个目标文档排名倒数；
- nDCG@10：当前为单目标二元相关性折损；
- Boundary Context Completeness@1：Top-1命中且包含全部边界必要词。

主表使用category macro：先在每个故障类别内计算指标，再对15个类别等权平均。paired cluster bootstrap也重采样类别，点估计与置信区间使用相同macro statistic。同时报告query micro原始命中数。

### 6.2 延迟协议

1. 使用3条查询分别预热Baseline和Current；
2. 每条正式查询运行3次；
3. Baseline/Current执行顺序交替；
4. 每条查询取3次耗时中位数；
5. 再按故障类别做宏平均。

它仍然只是内存Qdrant单进程协议轨，不是生产P95。

## 7. 修正后的评测结果

`Delta = Current - Baseline`。相关性越高越好，延迟越低越好。

| Metric | Baseline | Current | Delta | 95% CI | Direction | Clusters |
|---|---:|---:|---:|---:|---|---:|
| Hit@1 | 66.00% | 66.00% | +0.00 pp | [-9.33, +9.33] pp | Higher | 15 |
| Hit@3 | 82.00% | 80.67% | -1.33 pp | [-4.00, 0.00] pp | Higher | 15 |
| Hit@5 | 85.33% | 85.33% | +0.00 pp | [0.00, 0.00] pp | Higher | 15 |
| MRR@10 | 74.61% | 73.83% | -0.78 pp | [-7.00, +4.00] pp | Higher | 15 |
| nDCG@10 | 77.36% | 76.74% | -0.62 pp | [-5.25, +3.18] pp | Higher | 15 |
| Boundary Context Completeness@1 | 100.00% | 100.00% | +0.00 pp | [0.00, 0.00] pp | Higher | 3 |
| Average Retrieval Latency | 13.61 ms | 45.97 ms | +32.36 ms | [+31.91, +32.81] ms | Lower | 15 |

原始命中数：

| Metric | Baseline | Current | Difference |
|---|---:|---:|---:|
| Hit@1 | 66/100 | 66/100 | 0 |
| Hit@3 | 79/100 | 78/100 | -1 |
| Hit@5 | 82/100 | 82/100 | 0 |

结论边界：

1. Hit@1和Hit@5持平；
2. Current少命中1条Top-3查询，对应类别宏平均回退1.33个百分点；
3. MRR/nDCG小幅下降但CI跨0，不能证明稳定退化，也没有提升证据；
4. 边界完整率保持3/3；
5. Current平均增加约32ms，收益不足以覆盖成本；
6. 当前不能宣称“rerank提升了Recall/MRR/nDCG”。

## 8. 为什么与旧 `docs/rag-result.md` 不同

旧文档比较的是“段落硬切、无overlap、允许重复文档”和“结构化切分、标题向量、文档去重、邻块扩展”。新文档比较的是“已经很强的结构化Hybrid RAG”和“修正BM25＋扩大候选＋保守rerank”。这不是同一个实验。

旧评测还把75条语义种子套20个模板扩成1,500条，所以67.07%之类的小数看起来更细，但有效独立语义远少于1,500。

绝对Current指标仅作诊断对照：

| Metric | 旧Current | 新Current（类别宏平均） |
|---|---:|---:|
| Hit/Recall@1 | 67.07% | 66.00% |
| Hit/Recall@3 | 79.67% | 80.67% |
| Hit/Recall@5 | 83.27% | 85.33% |
| MRR@10 | 74.24% | 73.83% |
| nDCG@10 | 76.82% | 76.74% |

修复Term Frequency并统一macro口径后，不能再得出“新指标全面下降很多”的结论：Hit@1低1.07个百分点，Hit@3高1.00个百分点，Hit@5高2.06个百分点，MRR低0.41个百分点，nDCG低0.08个百分点。这些差异很小，而且查询集和统计口径不同，不能解释成确定的系统提升或退化。

真正明显变化的是Delta：旧文档使用很弱的早期切分Baseline，因此提升很大；新文档使用现有强Hybrid Baseline，因此增量接近0。这是评测问题不同，不是通过修复缺陷把系统指标人为压低。

## 9. 当前仍存在的缺陷

1. 主轨仍使用确定性fake encoder，不是真实BGE-M3；
2. reranker是协议替身，不代表真实cross-encoder质量；
3. 100条查询由仓库作者编写，不是线上日志；
4. 每条查询只有一个目标文档，没有graded relevance；
5. 缺少无答案查询和误召回率；
6. 44篇干扰文档偏模板化；
7. 边界集只有3条；
8. 延迟不是生产P50/P95/P99；
9. 没有最终答案正确率、引用忠实度和处置风险评测；
10. 没有真实负载下的Alias切换压力测试。

## 10. 下一步上线门槛

建立至少300～500条独立人工标注查询，覆盖真实历史问题、错误码、型号、接口路径、口语化和跨语言问法、hard negative、多相关文档分级标注、无答案查询，以及至少30条跨Chunk/章节问题。

正式认证必须使用真实Qdrant、BGE-M3和BGE reranker，并报告BM25-only、Dense-only、Hybrid、Hybrid＋rerank完整消融，以及Hit、Recall、MAP、graded nDCG、误召回率和P95延迟。

建议硬门槛：

- Hit@1/3/5与graded nDCG的Delta CI下界不低于0；
- 边界完整率不回退；
- 无答案误召回率不升高；
- 任一关键类别不得显著负迁移；
- P95延迟满足预算。

按该门槛，本轮Current仍未通过rerank收益验收。

## 11. 验证

```powershell
$env:PYTHONPATH='backend;.'
.\.demo-venv\Scripts\python.exe -m compileall -q backend/app benchmarks/forensics
.\.demo-venv\Scripts\python.exe -m pytest -q `
  backend/tests/test_runbook_index.py `
  backend/tests/test_runbook_qdrant_integration.py `
  backend/tests/test_benchmark_runbook_rag.py `
  backend/tests/test_benchmark_scoring.py `
  backend/tests/test_experiment_tools.py `
  backend/tests/test_investigation_agent.py `
  backend/tests/test_knowledge_retrieval.py `
  backend/tests/test_readiness.py
```

两个需要 `QDRANT_TEST_URL` 的真实Qdrant集成测试会在未配置服务时跳过。

## 12. 对外准确表述

建议写成：

> 完成Runbook Hybrid RAG的结构化切分、BM25/BGE-M3/标题向量融合、同章节邻块扩展、cross-encoder精排接口和影子索引原子发布；修复BM25词频与查询权重，并将评测改为100条显式查询、15类宏平均和聚类bootstrap。当前协议轨显示Hybrid相对Dense-only显著改善Top-3/5覆盖，但新增rerank相对强Hybrid Baseline尚无稳定收益，因此以真实BGE-M3认证作为上线门槛。

不建议继续声称：

> “BGE-M3使Recall@1/MRR@10/nDCG@10分别提升16.47%/8.42%/6.25%。”

旧Delta来自切分、标题向量、去重和邻块扩展的整体变化，且主轨没有使用真实BGE-M3，无法把收益单独归因给BGE-M3。
