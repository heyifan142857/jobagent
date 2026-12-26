# RAG 知识库

JobAgent 使用 RAG（检索增强生成）让 Agent 能够检索外部知识库，在回复中引用技术文档和面试题出处。

[混合检索复现与消融结果](hybrid-retrieval.md) 包含专项集、排序配置和限制。

## 架构总览

RAG 分为两个包：

```
app/rag/                # 核心运行时 — Agent 查询时使用
├── chunking.py         # 文本分块（按字符数切割，带 overlap）
├── embeddings.py       # SiliconFlow/BGE-M3 嵌入提供者
├── store.py            # Chroma 持久化存储（CRUD 集合）
├── retriever.py        # 查询时向量检索
├── management.py       # 集合列表 / 启停 / 元数据编辑（供前端管理页）
├── loaders.py          # 文档加载器（creference HTML 解析）
├── imports.py          # 运行时导入流程（文件上传或 URL 导入）
└── types.py            # SourceDocument, Chunk 等数据类

app/rag_ingest/         # 离线批量导入脚本 — 用于构建预置知识库
├── common.py           # 统一 CLI 管道：下载 → 解压 → 分块 → 嵌入 → 写入
├── github_sources.py   # GitHub API zipball 下载 + 公开 archive 降级
├── huggingface_sources.py # Hugging Face 数据集 CSV 加载器
├── markdown_loader.py  # 通用 Markdown 仓库 → SourceDocument 转换器
├── creference.py       # cppreference C 语言手册
├── sources.py          # 其余 5 个预置知识库的 IngestSpec 定义
├── javaguide.py        #   仅 __main__ 入口
├── interview_questions.py
├── interview_internal_reference.py
├── coding_interview_university.py
└── cs_notes.py
```

**核心运行时**负责 Agent 在对话中实时检索，**离线导入脚本**在启动 Agent 之前批量构建 Chroma 集合。每条导入脚本写入独立的 Chroma collection，导入成功后可在前端工具管理页中单独启停。

## 环境变量

```env
RAG_ENABLED=true
RAG_CHROMA_DIR=./rag/chroma
RAG_DEFAULT_COLLECTION=creference
RAG_TOP_K=5
RAG_CHUNK_CHARS=900
RAG_CHUNK_OVERLAP=150
SILICONFLOW_API_KEY=
SILICONFLOW_BASE_URL=https://api.siliconflow.cn/v1
SILICONFLOW_EMBEDDING_MODEL=BAAI/bge-m3
SILICONFLOW_EMBEDDING_DIMENSIONS=0
GITHUB_TOKEN=
```

- `SILICONFLOW_API_KEY` **必须** 配置，否则知识库检索会返回友好错误，不影响普通对话和其他工具。
- `SILICONFLOW_EMBEDDING_DIMENSIONS=0` 表示不发送 `dimensions` 参数；SiliconFlow 文档中该参数仅支持 `Qwen/Qwen3-Embedding-*` 系列，`BAAI/bge-m3` 应保持 0。
- `GITHUB_TOKEN` / `GH_TOKEN` 可选，用于导入脚本调用 GitHub API，配置后可避免匿名 rate limit；有 token 时优先走 API，失败时退回公开 archive 下载。

## 预置知识库

JobAgent 内置了 6 个预置知识库，覆盖 CS 面试和 C 语言手册。每个来源写入独立的 Chroma collection，可根据需要单独导入和启停。

### 一览

| collection | 知识库 | 来源 | 许可 | 内容 |
|---|---|---|---|---|
| `creference` | C 语言参考手册 | [cppreference.com](https://cppreference.com) HTML book release | CC-BY-SA 3.0 | 完整的 C 标准库参考（`/w/c/` 下页面），约 1300+ 文档 |
| `javaguide` | Java 面试指南 | [Snailclimb/JavaGuide](https://github.com/Snailclimb/JavaGuide) | Apache-2.0 | Java 基础/并发/JVM、数据库、分布式、系统设计、AI 编码等技术文档 |
| `interview_questions` | 面试题库 | [juasdexter/interview_questions](https://huggingface.co/datasets/juasdexter/interview_questions) Hugging Face | Apache-2.0 | 结构化面试题对（question/answer），含 Java/Python/CS 多语言多难度级别 |
| `interview_internal_reference` | 大厂面试内部参考 | [0voice/interview_internal_reference](https://github.com/0voice/interview_internal_reference) | — | 中文技术面试题集，覆盖算法、数据库、Redis、MongoDB、系统设计等领域 |
| `coding_interview_university` | 编码面试学习路线 | [jwasham/coding-interview-university](https://github.com/jwasham/coding-interview-university) | CC-BY-SA 4.0 | 计算机科学系统学习计划，含数据结构、算法、中文翻译 |
| `cs_notes` | CS 技术面试笔记 | [CyC2018/CS-Notes](https://github.com/CyC2018/CS-Notes) | — | CS 基础笔记：算法、Java、网络、数据库、操作系统 |

### 各库详情

#### creference

C 语言的标准参考手册，源于 cppreference.com 的离线 HTML book 发布包。只收录 `/w/c/` 路径下的 C reference 页面（不含 C++ 部分），适合作为 Agent 回答 C 语法、标准库函数、头文件等问题的权威来源。

- 每个 HTML 页面提取标题和正文，去除导航栏、广告、JavaScript
- 文本按 `RAG_CHUNK_CHARS` 分块，含 section 标题语义标记
- 不依赖 GitHub token（但 token 可避免 API 限流）

#### javaguide

[JavaGuide](https://github.com/Snailclimb/JavaGuide) 是中文 Java 技术栈最全面的面试指南。收录以下目录：

- `docs/java/` — Java 基础、集合、JVM、并发
- `docs/database/` — MySQL、Redis、MongoDB
- `docs/system-design/` — 系统设计基础、场景题
- `docs/distributed-system/` — 分布式理论、ZooKeeper、RPC
- `docs/cs-basics/` — 网络、操作系统、数据结构
- `docs/tools/` — Docker、Git、Maven

使用 Markdown loader，自动生成 GitHub blob URL 便于来源追溯。

#### interview_questions

来自 Hugging Face 数据集 [juasdexter/interview_questions](https://huggingface.co/datasets/juasdexter/interview_questions) 的结构化面试题对。每行包含 `qid`、`language`、`level`（Easy/Medium/Hard）、`question`、`answer` 字段。

- 空 question 或 answer 的行自动跳过
- 文档标题形如 `[Java][Easy] What is Java?`
- 适合按语言和难度过滤检索

#### interview_internal_reference

[0voice/interview_internal_reference](https://github.com/0voice/interview_internal_reference) 是中文互联网上流传较广的一套面试题汇总，库本身未指定许可证，请合理使用。

- 收录全部 Markdown 文件（未限定路径）
- 覆盖算法、数据库、Redis、MongoDB、系统设计、场景题等

#### coding_interview_university

[jwasham/coding-interview-university](https://github.com/jwasham/coding-interview-university) 是一份知名的计算机科学学习路线图。收录以下文档：

- `README.md` — 主路线图
- `programming-language-resources.md` — 语言资源推荐
- `translations/README-cn.md`、`translations/README-tw.md` — 中英文翻译
- 排除其他语言的重复翻译

#### cs_notes

[CyC2018/CS-Notes](https://github.com/CyC2018/CS-Notes) 是中文 CS 技术面试笔记。收录 `notes/**/*.md`、`README.md`、`docs/README.md`，排除 `assets/`、站点样式和 docsify 内部文件。

## 管理接口

前端从工具管理入口进入知识库面板。以下路径均以 `/api/rag` 开头，注册在 [runtime.py](../agent-service/app/api/routes/runtime.py)。

| 操作 | 方法与路径 |
| --- | --- |
| 查看集合 | `GET /collections` |
| 更新、删除集合 | `PATCH /collections/{collection_name}`、`DELETE /collections/{collection_name}` |
| 提交导入 | `POST /imports`，接受任务时返回 HTTP 202 |
| 查询任务 | `GET /imports`、`GET /imports/{task_id}` |

知识库集合与用户画像分开管理。清空长期记忆不会删除 Chroma 集合。

## 导入使用

配置好 `SILICONFLOW_API_KEY` 后，在项目根目录执行以下命令导入知识库。

```bash
# 导入全部预置数据库
cd agent-service
source .venv/bin/activate

python -m app.rag_ingest.creference --collection creference --rebuild
python -m app.rag_ingest.javaguide --collection javaguide --rebuild
python -m app.rag_ingest.interview_questions --collection interview_questions --rebuild
python -m app.rag_ingest.interview_internal_reference --collection interview_internal_reference --rebuild
python -m app.rag_ingest.coding_interview_university --collection coding_interview_university --rebuild
python -m app.rag_ingest.cs_notes --collection cs_notes --rebuild
```

### 通用参数

```bash
cd agent-service
source .venv/bin/activate

# 干运行 — 只解析和分块，不调嵌入 API
python -m app.rag_ingest.javaguide --dry-run

# 自定义输入路径或分支
python -m app.rag_ingest.javaguide --input /path/to/repo-or-archive --collection javaguide

# 限制文档数量
python -m app.rag_ingest.javaguide --ref main --max-docs 20 --dry-run
```

| 参数 | 说明 |
|---|---|
| `--collection` | Chroma 集合名称，默认与来源名称一致 |
| `--rebuild` | 重建集合（删除已有数据后重新写入） |
| `--dry-run` | 干运行：仅解析和分块，不调用嵌入 API，不写入 Chroma |
| `--input` | 本地文件或目录路径，跳过网络下载 |
| `--archive-url` | 手动指定远程 archive URL，跳过自动解析 |
| `--ref` | Git 分支或标签，默认取决于来源 |
| `--source-version` | 覆盖元数据中的版本标识（默认与 `--ref` 相同） |
| `--max-docs` | 限制处理的文档数量 |
| `--batch-size` | 嵌入批处理大小（默认 128） |

### 注意事项

- `agent-service/rag/` 目录是 Chroma 运行数据目录，不应提交到仓库
- 每个脚本默认写入独立 collection，可通过 `--collection` 修改
- 导入成功后，collection 会出现在工具管理页的 **RAG Databases** 列表中，可单独启停

## Agent 行为

- 稳定的 C 语言 reference 问题会优先调用 `search_knowledge`。
- 外部可变事实、最新信息、价格、模型版本等仍走 `web_search`。
- RAG 命中会通过 `ChatResponse.sources` 返回，并在回复中使用数字脚注引用。
