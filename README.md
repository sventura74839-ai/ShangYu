# 尚舆分析平台

## 项目简介

**尚舆是一款基于大语言模型和多智能体协作的舆情分析平台。** 用户输入一个研究主题，平台会并行检索本地保存的社交平台帖子、评论和网络上的公开报道，帮助研究者梳理事件经过、追踪讨论热度、了解公众观点，并找出不同来源之间相互矛盾或仍待核实的说法。

研究过程中，用户可以在网页上实时查看两路分析进度，以及主持人智能体对每个章节的研判。材料齐全后，用户可生成综合舆情报告，并下载 Markdown 或 HTML 文件。需要补充本地样本时，可按需启动项目内置的采集工具 `crawler`。

平台采用 Vue 3 构建研究工作台，使用 FastAPI 提供后端接口，通过 LangGraph 编排智能体工作流。本地检索默认使用 MySQL，支持接入 Milvus，结合 BM25 关键词检索、BGE-M3 向量检索和语义精排筛选相关材料。

**快速体验**　解压后可直接打开 [README.html](README.html) 离线阅读。第 4 节介绍无需 API 密钥的检索回放，第 5 节介绍如何运行完整研究。

## 1. 项目定位

尚舆面向舆情研究与技术教学，帮助使用者在分析同一事件时，区分公众的切身感受、媒体转述和已有证据能够确认的事实。

以演示主题 **图书馆延时开放** 为例。本地样本里既有读者支持延长开放时间，也有人担心末班车太早。前者说明部分读者认为延时有帮助，后者提示需要关注交通配套。要判断试点覆盖哪些场馆、是否长期执行，还得查看相应的公告。模拟材料和真实搜索结果可能来自不同地区或不同事件，阅读报告时请核对主体和日期。

| 角色 | 读取的材料 | 负责的工作 |
| --- | --- | --- |
| Insight | 已入库的帖子、视频描述和评论 | 检索本地样本，按相关性和互动热度排序，提炼观点与分歧 |
| Media | Tavily 或 Anspire 返回的公开网页 | 规划搜索词，逐章整理时间线、公开说法与来源 |
| Host | 同一任务、同一章节的两份分析 | 对照一致点和冲突，标注现有证据能支持的判断 |
| Report | 两份角色报告和五章研判 | 生成综合报告，提供 Markdown 与 HTML 两种格式 |

这里的“私域”指项目本地数据库中的材料，“公域”指本次任务通过网络检索获得的资料。样本热度不能代表全体公众的态度，模型结论需要人工核验。

## 2. 项目整体架构图

![系统架构：Vue 研究工作台与 FastAPI 通过 HTTP 和 SSE 通信，四个角色访问本地样本、公开搜索与报告文件。](docs/architecture.svg)

- **主应用**由 `front/`、`app/` 和 `engines/` 组成。前端通过 HTTP 提交任务、读取分析结果，通过 SSE 接收实时进度。后端用进程内事件总线传递章节与状态，开发时使用单进程启动。
- **数据层**默认从 MySQL 检索抖音、微博、小红书、B 站的内容与评论，共 8 张表。需要语义检索时，可把数据同步到 Milvus。模型服务由四个角色各自配置。
- **内置采集工具 `crawler/`** 用于在研究前补充本地样本。它随项目提供，有自己的控制台、后端和 Python 环境，通过 MySQL 与主应用共享数据。提交研究任务不会自动启动爬虫。
- **评测模块**位于 `eval/`，可单独检查检索排序和多智能体协作。历史实验、真实帖子、密钥、登录状态、模型权重和运行日志均不随包分发。

## 3. 项目流程图

![研究流程：提交主题，双路并行研究，主持人按章节配对研判，用户选择材料齐全的任务并生成报告。](docs/workflow.svg)

1. 在「研究」页提交主题。后端为任务分配 `task_id`，并行启动 Insight 和 Media。
2. Insight 合并检索结果，用倒数排名融合（RRF）去重筛选，再结合语义相关性和互动热度排序。Media 按照搜索计划整理公开资料。
3. 两个角色每完成一个章节就发布 `SECTION_READY` 事件。Host 根据任务编号和章节标识配对，两侧内容到齐即可研判该章，无需等待两份全文写完。
4. 在「主持人」页查看 **事件背景与概览、舆情热度与传播、公众情感与观点、平台与群体差异、深层原因与影响** 五个维度。
5. 在「报告」页选择材料齐全的任务，点击「生成报告」。生成结束后可预览并下载。

## 4. 运行环境与离线体验

以下命令以 Windows PowerShell 为例。请先完整解压，在含 `main.py` 和 `pyproject.toml` 的目录打开终端。每个新终端均从该目录开始。

| 环境 | 用途 | 何时需要 |
| --- | --- | --- |
| Python 3.11、uv | 两套后端分别用各自的 `uv.lock` 安装 | 运行 Python 代码。主项目限定 3.11.x |
| Node.js 22 或 24、npm | 安装和启动 Vue 前端 | 使用网页时 |
| MySQL 8.0，utf8mb4 | 存放 8 张数据源表 | 默认的本地检索 |
| 兼容 OpenAI 的模型服务 | 分析、结构化研判与报告生成 | 在线研究，建议选支持工具调用的模型 |
| Tavily 或 Anspire | 公开网页搜索 | 在线研究，二选一 |
| BGE-Reranker-v2-m3 | 候选精排，模板使用 CPU | 本地召回有候选时，即使关闭 Milvus 也需要 |
| Docker Compose、Milvus、BGE-M3 | 向量召回与 BM25 检索 | 可选，见第 6 节 |
| Playwright 和 Chromium | 内置采集工具的浏览器环境 | 可选，见第 7 节 |

### 安装主项目

```powershell
uv sync --locked --python 3.11 --all-extras
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

首次安装需要联网下载依赖，包括机器学习相关包。主项目使用 `.venv`，命令中的 `--no-sync` 表示复用已经安装的环境。

### 不调用外部 API 的检索回放

```powershell
uv run --no-sync python -m eval --dataset fixture --check-data
uv run --no-sync python -m eval --dataset fixture
```

应看到 5 个用例、48 条虚构文档，其中 1 个用例检查空集合。打开 `eval/runs/retrieval/<批次>/summary.md` 查看结果。回放使用预设候选顺序和模拟精排分数，验证排序、指标计算和输出文件。这里的分数不能用于评价真实模型效果。此步骤不需要 MySQL、Docker、搜索密钥或模型权重。

## 5. 运行完整研究

### 5.1 创建演示数据库

先启动 MySQL。在项目根目录登录 MySQL 客户端，按提示输入本机密码。

```powershell
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p
```

在 `mysql>` 提示符下执行以下命令。如果已有同名库，请换一个新库名并同步修改 `.env` 的 `DB_NAME`。两个 `SOURCE` 命令各占一行。

```sql
CREATE DATABASE shangyu_demo CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE shangyu_demo;
SOURCE sql/schema.sql
SOURCE sql/demo_data.sql
SHOW TABLES;
SELECT title FROM douyin_aweme;
EXIT;
```

应看到 8 张表和一条带「模拟」标记的标题。演示数据每表一条，仅导入一次。已有业务库时请先核对 [查询字段](engines/insight_agent/tools/sql.py)，不要导入演示数据。

### 5.2 填写根目录的 .env

打开刚复制的 `.env`，参照 [配置模板](.env.example) 填写。建议为应用单独配置有目标库读取权限的数据库用户。

| 配置项 | 填写方式 |
| --- | --- |
| `DB_HOST`、`DB_PORT`、`DB_USER`、`DB_PASSWORD`、`DB_NAME` | 与上一步使用的 MySQL 实例、账号和数据库对应 |
| `INSIGHT_ENGINE_*`、`MEDIA_ENGINE_*`、`HOST_*`、`REPORT_ENGINE_*` | 四组都填写 `API_KEY`、`BASE_URL`、`MODEL_NAME`，兼容接口的 `MODEL_PROVIDER` 保留 `openai`。可复用同一套服务 |
| `SEARCH_SWITCH` | 默认 `TavilyAPI`，填写 `TAVILY_API_KEY`。改为 `AnspireAPI` 时填写 `ANSPIRE_API_KEY` |
| `INSIGHT_RERANKER_MODEL` | 默认 `BAAI/bge-reranker-v2-m3`。首次加载需联网获取权重，已有模型可填写本地完整目录 |
| `INSIGHT_VECTOR_ENABLED`、`MILVUS_INSIGHT_BM25_COLLECTION` | 第一次保留 `false` 和空值，直接使用 MySQL 关键词检索 |

例如，Host 的配置格式如下。将尖括号及其内容替换为服务商给出的实际值。接口根地址按服务商填写，不要拼上具体的聊天请求路径。

```dotenv
HOST_MODEL_PROVIDER=openai
HOST_API_KEY=<自己的密钥>
HOST_BASE_URL=<接口根地址>
HOST_MODEL_NAME=<支持工具调用的模型名称>
```

**数据与费用提醒**　在线研究会多次调用模型和搜索接口，可能产生费用。主题、证据片段和分析内容可能发送至所配置的服务商，请只使用获准处理的数据。配置接口仅供可信本机使用，请勿将开发服务直接暴露到公网。

### 5.3 启动后端和前端

终端 A 保持运行。

```powershell
uv run --no-sync python main.py
```

打开 [后端接口文档](http://127.0.0.1:5000/docs)，或访问 [历史报告任务列表](http://127.0.0.1:5000/api/report/tasks)。新环境没有历史任务是正常情况。

终端 B 启动主界面。

```powershell
Set-Location front
npm ci --include=dev
npm run dev
```

打开 [研究工作台](http://localhost:3000)，端口被占用时以 Vite 输出为准。进入「研究」，输入 **图书馆延时开放**，点击「开始分析」。保持两个终端开启，按第 3 节的流程查看研判并生成报告。结束时在各终端按 `Ctrl+C`。

### 5.4 核对输出

默认输出在 `var/<任务编号>/`，每个任务单独保存。

```text
task.json                 任务主题和编号
insight/report.md         本地样本分析
media/report.md           公开资料分析
host/judgements.json      五章结构化研判
report/<生成编号>.md       综合报告
report/<生成编号>.html     浏览器版报告
```

## 6. 可选的 Milvus 混合检索

已有 MySQL 数据后再启用。所附 Compose 仅管理 etcd、MinIO、Milvus 及 Attu。已有可用实例时跳过容器启动，核对地址和集合名即可。新环境请在可信本机运行，示例 Compose 使用开发凭据。

```powershell
docker compose -f docker_compose_v1.yaml up -d
docker compose -f docker_compose_v1.yaml ps
```

等 Milvus 显示健康后，先停止主后端。在根目录 `.env` 中修改以下配置。选用一个全新的集合名，避免与已有集合结构冲突。

```dotenv
MILVUS_URI=http://127.0.0.1:19530
MILVUS_INSIGHT_BM25_COLLECTION=shangyu_demo_bm25
INSIGHT_VECTOR_ENABLED=true
INSIGHT_EMBEDDING_MODEL=BAAI/bge-m3
INSIGHT_EMBEDDING_DEVICE=cpu
INSIGHT_DENSE_DIM=1024
```

运行同步脚本。它从 MySQL 读取八张表的全部非空文档，编码后写入所选集合。首次加载 BGE-M3 需要模型文件或网络访问。

```powershell
uv run --no-sync python -m engines.insight_agent.repositories.sync.synchronizer
```

确认写入数量后再启动主后端。此时使用 Milvus BM25 和稠密向量两路召回。采集新数据后需要再次同步。要恢复默认模式，请同时清空 `MILVUS_INSIGHT_BM25_COLLECTION`、设置 `INSIGHT_VECTOR_ENABLED=false`，然后重启。

## 7. 内置数据采集工具 crawler（可选）

已有数据时可直接跳过本节。需要补充样本时，可手动指定关键词，或先从热点新闻提取话题，再按关键词采集。建议将采集数据与虚构演示数据分库保存。

先在 MySQL 中创建独立业务库，例如 `media_crawler`。在新终端执行下列命令，编辑 `crawler/.env`，填好数据库连接参数，使用话题提取时还要填写 `CRAWLER_LLM_*`。

```powershell
Set-Location crawler
if (!(Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked --python 3.11
uv run --no-sync playwright install chromium
uv run --no-sync python main.py
```

另开终端启动采集界面。

```powershell
Set-Location crawler/frontend
npm ci --include=dev
npm run dev
```

打开 [采集控制台](http://localhost:5173)，在设置页执行「验证、保存并初始化」。可通过 [采集工具健康检查](http://127.0.0.1:8083/api/health) 查看连接情况。按平台提示手动完成登录。若主应用要读取新数据，请同步调整根目录 `.env` 的数据库连接并重启主后端。详见 [内置采集工具说明](crawler/README.md)。

## 8. 项目评测

评测分三层，分别检查能否找回相关证据、两路材料如何影响章节研判，以及最终报告能否覆盖需求。下面两组数字来自已有实验记录，随包提供去掉文本的逐题分数，可用表格软件复算。第 4 节的合成回放仅用于检查程序运行。

### 8.1 检索能否找回相关材料

2026 年 12 月 15 日，使用 800 条固定帖子与评论、100 个查询，对比四种排序方式。每题的 Recall@10 等于前十名中命中的不同相关文档数除以该题标注的相关文档总数，再对所有题取平均。

| 检索方案 | 平均 Recall@10 |
| --- | ---: |
| Milvus BM25 | 47.94% |
| BGE-M3 稠密向量 | 58.58% |
| 两路召回 + RRF | 59.59% |
| 两路召回 + RRF + BGE-Reranker | **65.00%** |

每路最多召回 50 条，RRF 筛选 40 条进入精排。精排后比表现较好的单路高 **6.41 个百分点**，差值按未四舍五入的原值计算。[逐题分数](docs/recall.csv) 中每个方案列的平均数即为表中指标。

**结果边界**　100 道题的相关性标签尚未完成人工复核。该批实验关闭了时间过滤，排序截至语义精排，未加入线上热度权重。结果仅供本批语料上的初步比较。原始帖子与查询未随包提供，无法仅凭压缩包重跑这批真实语料实验。

### 8.2 分工是否有助于章节研判

2026 年 12 月 16 日，使用 10 道合成题进行配对比较。两组使用相同的模型配置和同一套本地、公开材料。A 组由单个智能体直接读取两侧原文。B 组由 Insight 和 Media 各自概括一侧材料，Host 只读两份摘要再判断。每题检查 4 个关键信息点和 1 个冲突判断。

| 评分方式 | A 组信息覆盖 | B 组信息覆盖 | A 组冲突识别 | B 组冲突识别 |
| --- | ---: | ---: | ---: | ---: |
| 仅自动评分 | 40/40 | 40/40 | 10/10 | 10/10 |
| 合并已有人工评分 | 36/40 | 40/40 | 9/10 | 10/10 |

**如何解读**　分差全部来自 C01。该题单智能体的输出含有重复文本，人工复核将五项均改为 0 分，但未留下充分的改分理由。其余 9 道题逐项得分相同。当前样本不足以证明多智能体稳定优于单智能体，也无法单独估计 Host 的贡献。建议先复核 C01 的评分口径，再扩大题量。

[逐题配对分数](docs/paired-scores.csv) 中，`auto` 和 `final` 分别代表自动评分和合并人工分后的结果。按 `group` 分组，将 `points` 列加总后除以 40，将 `conflict` 列加总后除以 10，即得两项指标。可对照 [合成题](eval/multi_agent/datasets/cases.jsonl) 和 [评分依据](eval/multi_agent/datasets/gold.jsonl)。

在项目根目录执行以下命令，可离线检查评分逻辑。需要新建实验时，参阅 [评测说明](eval/README.md) 中的盲评步骤。重新生成回答和评分会调用模型，结果可能变化。

```powershell
uv run --no-sync python -m unittest eval.multi_agent.test_evaluation -v
```

### 8.3 最终报告质量

端到端评测目前处于设计阶段，计划检查报告的需求覆盖、事实准确性和证据支持情况。检索和章节研判的分数不能直接当作报告质量分数。

## 9. 常见问题与代码入口

| 现象 | 建议检查 |
| --- | --- |
| 网页提示后端断开 | 检查 5000 端口和后端终端。修改端口后同步调整 `front/vite.config.js` 的代理 |
| 本地检索报表不存在 | 核对当前库和表名。即使只查询一个平台，联合查询也需要八张表 |
| 首次分析停留在精排 | 查看模型下载日志，确认模型目录完整、设备设置与本机匹配 |
| 主持人页面缺章 | 检查两侧同章是否完成，再检查 Host 模型的工具调用支持和额度 |
| 报告页没有可选任务 | 检查任务元数据、两份非空报告、五章研判和后端日志。只完成两个研究角色还不够 |
| 只想看演示，不配置付费服务 | 直接阅读离线 HTML 或执行第 4 节的检索回放 |

从 [任务编排](engines/orchestration/agent_orchestrator.py) 可以跟到 [本地检索](engines/insight_agent/tools/retrieval_service.py)、[联网分析](engines/media_agent/graph.py)、[章节监听](engines/host_agent/section_ready_listener.py) 和 [最终报告](engines/report_engine/engine.py)。另见 [评测说明](eval/README.md)。

## 10. 分享与第三方说明

重新打包时，在根目录执行 `uv run --no-sync python scripts/package_source.py`。脚本按清单生成 `shangyu-source.zip` 和 SHA-256 校验文件。修改文档后可先执行 `uv run --no-sync python scripts/render_readme.py` 同步更新 HTML，并在分发前复查新增的源码内容。

本项目集成 MediaCrawler，保留 [原项目许可证](crawler/MediaCrawler/LICENSE) 与 [第三方说明](THIRD_PARTY_NOTICES.md)。该组件仅限非商业学习研究，请遵守原许可与目标平台规则。
