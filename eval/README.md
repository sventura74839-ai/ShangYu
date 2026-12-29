# 尚舆分析平台评测

历史实验的指标和限制见 [项目评测](../README.md)。可下载 [检索逐题分数](../docs/recall.csv) 和 [研判配对分数](../docs/paired-scores.csv) 复算汇总值。

## 源码包中的离线示例

请在项目根目录完成 README 的依赖安装。分享包只提供合成样例，不携带真实事件库、历史回答和评分记录。

```powershell
uv run --no-sync python -m eval --dataset fixture --check-data
uv run --no-sync python -m eval --dataset fixture
uv run --no-sync python -m unittest eval.multi_agent.test_evaluation -v
```

检索回放包含 48 条虚构材料和 5 道题，候选顺序与精排分数均为模拟值。结果写入 `eval/runs/retrieval/`，仅用于验证流程。多智能体的单元测试使用临时目录和模拟数据。

## 多智能体评测

`eval/multi_agent/datasets/` 包含 10 道合成题和评分依据。运行 `uv run --no-sync python -m eval.multi_agent --new --pause` 会调用模型并在盲评环节暂停，可能产生费用。详见 [评测模块说明](multi_agent/评测模块说明.md)。[端到端评测](end_to_end/README.md) 目前为设计说明。

## 可选的真实事件检索实验

下文记录本地实验方案。相关命令需要另行提供有权使用的 `events/cases.jsonl` 和 `events/corpus.jsonl`。未准备这两份文件时，请使用上面的合成数据回放。

以下命令均在项目根目录执行。默认读取 `eval/retrieval/datasets/events/`，运行前无需连接 MySQL。

```powershell
# 检查数据集（不需要模型和数据库）
python -m eval --check-data
# 自测（不需要模型和数据库）
python -m unittest discover -s eval/tests -v
# 真实事件先测 5 条（标签未复核，只用于诊断）
python -m eval --dataset events --milvus --allow-unreviewed --limit 5
# 全部真实事件，复核前仅可初测
python -m eval --dataset events --milvus --allow-unreviewed
# 复核后正式运行
python -m eval --dataset events --milvus
```

`--check-data` 检查基本格式和答案引用。自测还会核对分桶配额、评论与原帖的关联、易混淆文档标注。题目按 A 到 D 排列，`--limit 5` 只测 A 桶的前五题。

## 检索实验

对相同 query、固定语料、相关 ID，复用一次真实召回及纯语义精排输出，分别计算：

| 实验 | 指标 |
|---|---|
| BM25 | Recall@10 |
| BGE-M3 Dense | Recall@10 |
| 双路 + RRF | Recall@10 |
| 双路 + RRF + BGE-Reranker | Recall@10 |

单题 Recall@10 = 前十命中的唯一相关 ID 数 / 全部相关 ID 数；对有相关文档的查询取宏平均。空语料检查不计入平均；查询正常但没有召回是 0；执行异常不计分并显式报告。四组用同一批成功查询，若有执行异常，则标记本批不完整、不报告提升值。

汇报纯 Reranker 方案相对较强单路基线的变化（百分点）及 Reranker 相对 RRF 的变化。按已有 A/B/C/D 桶额外汇总同一 Recall@10，不新增指标。结果允许下降，不预设提升。若某题有超过10条相关文档，Recall@10 的上限为 10/相关文档数，不能将 Hit@10 当作 Recall@10。

生产召回节点按现有配置执行：默认每路召回50，RRF 常数60，初筛40。评测直接复用 `evidence_reranking_node.rrf_candidates` 和 `score_pairs`，按纯模型相关性分数降序排序，同分保留 RRF 顺序。到此结束，不执行热度融合，不调用整个重排节点，不修改生产代码。语料原有互动与热度字段保留以兼容生产文档契约。评测禁用日期过滤，不调用 LLM 或章节路由。若本地生产模块已重构，需要确认上述两个函数仍然存在。旧五阶段报告和新四阶段报告的最终指标含义不同，不能直接混用。

## 数据与真实运行前提

`mysql_800_v1` 从 MySQL 八张表的 5,542 条记录中选出 286 篇原帖和 514 条评论。按采集关键词、平台和帖子类型分层，评论兼顾不同热度和讨论串。B 站 257 条，微博 215 条，小红书 212 条，抖音 116 条。五个采集主题为 DeepSeek、九寨沟打人、影之刃零、清华女生怀孕和刘延东。帖子与评论保留原文观点，文中说法未经事实核验。

| 桶 | 检索问题数 | 重点 |
|---|---:|---|
| A 常规舆情查询 | 40 | 基础检索 |
| B 精确事件查询 | 20 | BM25 匹配主体、日期、型号等 |
| C 同义与口语查询 | 20 | BGE-M3 匹配别称、口语和同义表达 |
| D 相似事件区分 | 20 | RRF 与重排序区分相近事件、观点和进展 |

两份文件通过完整的 `平台:表名:主键` 关联。复核时逐题按以下步骤操作。

1. 阅读 `cases.jsonl` 的 `query` 和 `relevance_criteria`，按 `relevant_ids` 到 `corpus.jsonl` 核对正文。评论可用 `parent_id` 找原帖。检索时只索引正文，采集词 `source_keyword` 和标注不拼入正文。
2. 检查同主题和跨主题的遗漏。D 桶的 `hard_negative_ids` 列出易混淆的反例，供人工复核。没有被标注的文档也可能相关。当前每题有 2 至 10 篇候选答案，允许不同题目共用文档。
3. 修正错标、漏标后逐题把 `reviewed` 改成 `true`，再运行检查和自测。正式对比时固定这两份文件及模型配置。

真实检索需本机 Milvus（localhost/127.0.0.1/::1）、项目业务依赖、`INSIGHT_EMBEDDING_MODEL` 指向已下载的 BGE-M3 目录，以及已下载的 `INSIGHT_RERANKER_MODEL`（或项目默认的 reranker）。评测复用 `VectorSearchRepository`，使用唯一临时集合；不会写入或删除业务集合。子进程离线模式禁用模型下载，限制运行时间。如果异常留下 `pending_collection.txt`，请核对该批次唯一临时集合再清理，不能删除业务集合。

每次运行结果位于 `eval/runs/retrieval/<时间>/`，主要查看 `summary.md`（四组对比）、`metrics.json`（汇总）、`results.jsonl`（逐题前十与遗漏）；另保存配置、固定语料和原始检索记录，以便复核。历史批次比较不再提供自动命令，需保持同一数据和配置，另行比较。
