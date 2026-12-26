# JobAgent 混合检索与离线验收

## 复现

从仓库根目录进入后端，使用 Python 3.10 虚拟环境。专项集运行时创建临时 Chroma 目录，不连接业务库。前两个实验不访问模型服务。

```bash
cd agent-service
python -m pip install -r requirements.txt
python -m jobagent_eval.rag_benchmark
python -m jobagent_eval.rag_benchmark --fit --output logs/fit.json
```

配置 SiliconFlow 后可运行以下命令。第一条调用 Embedding，第二条同时发送查询和候选短文给远程精排服务，均产生 API 用量。

```bash
python -m jobagent_eval.rag_benchmark --real --output logs/rag-guard.json
python -m jobagent_eval.rag_benchmark --real --remote --output logs/rag-real.json
```

原有 220 条 Agent 用例使用独立的 `jobagent_eval` PostgreSQL 数据库和 `requirements-eval.lock` 环境。原来的 30 条检索题显式保留字符向量基线，运行 `python -m jobagent_eval run --mode offline --workers 4` 可复现原套件。

## 从问题到引用

用户询问 “C++ 中 RAII 有什么用” 时，应用先检查当前账号的知识库开关，将逻辑库名映射到允许访问的物理库。检索器再次核对账号前缀。分词保留 C++，避免和 C 混在一起。中文按 jieba 搜索模式处理，Spring Cloud 同时保留短语与子词。

向量请求与 BM25S 检索重叠执行。向量按余弦相似度、稀疏结果按 BM25 得分排序，各取最多 24 个候选。各路按 `1/(60+rank)` 累加，同一物理库和片段 ID 合并为一个候选。不同集合的 BM25 词频统计独立，跨集合直接合并分数存在偏差。多库检索只请求一次查询向量。

默认启用混合检索。当稀疏召回正常执行但没有命中时，仅保留相似度至少 0.5 的向量候选。关键词索引故障时仍可使用向量结果。无可用证据时返回空列表，调用方应避免引用。返回值保留文档 ID、片段 ID、来源 URL、章节、元数据及逻辑库名。检索诊断记录召回数、耗时、实际精排模式和异常类型。不同阶段的 score 尺度不同，RRF 得分不能当成概率。

| 设置 | 含义 |
| --- | --- |
| RAG_STRATEGY | dense、sparse 或 hybrid，默认 hybrid |
| RAG_RRF_K / RAG_CANDIDATES | 融合常数和每路候选深度，默认 60 和 24 |
| RAG_DENSE_ONLY_MIN | 混合模式缺少词项证据时的向量下限，设为 0 可复现原始 RRF |
| RAG_RERANKER | off、local、remote，默认 off |
| RAG_RERANK_MIN | 查询级下限，默认 0。旧配置请移除 0.15，只有最高分低于下限时才整组拒答 |
| RAG_REMOTE_RANK_WEIGHT | 远程模型名次权重，默认 0.4，设为 1 时仅按模型排序 |
| RAG_RERANK_TIMEOUT | 远程 HTTP 超时秒数，默认 5 |
| RAG_RERANK_MODEL | 远程模型，默认 BAAI/bge-reranker-v2-m3 |

本地精排使用开发集拟合的小型逻辑回归，特征包括词项覆盖、技术词覆盖、最长连续匹配占比、标题覆盖和候选名次。训练只读取开发集的相关性标签。训练文档没有标题，因此当前标题权重为零。固定权重见 rank_weights.py。重训会输出新权重，近似近邻和并列排序可能使结果略有差异。精排失败时沿用召回结果并记录降级。本地精排不向远程服务发送候选，默认向量生成仍使用 SiliconFlow。

## 索引与回滚

Chroma 持久化片段及向量。BM25S 从同一集合构建，按集合 UUID 与分词版本缓存，最多 24 个集合。修改词典时同步更新 tokenization.VERSION。增量 upsert 使该集合缓存失效，下次查询惰性构建。删除时清理缓存。已有集合无需重新调用 Embedding 即可生成稀疏索引。

导入重建先写入临时集合，验证非空并预构建稀疏索引，再在进程锁内切换名称。新集合改名失败时恢复旧名称，导入失败时清理临时数据。临时集合对目录和检索不可见。该机制适用于本地单进程，无法保证跨进程或断电时原子切换。批量导入 CLI 应在服务启动前运行。回退查询策略只需改为 dense，并关闭精排。

## 实验与限制

[语料](../eval/rag/corpus.json)有 200 篇合成技术短文。另建 10 对同名私有集合，每个集合各有一篇合成档案。[专项题](../eval/rag/cases.jsonl)按问题族分为开发 60、校准 20、测试 20。90 条有答案题按文档去重计算 Recall@5、MRR 和 nDCG@5，10 条无答案题单独计算空结果比例。任何跨账号命中都会中止实验。该集没有经过独立人工复核，也没有模拟长文分块的全部复杂性。

下表为修改前的历史数据，最新结果见[精排复盘](reranker-audit.md)。下表来自 [实测汇总](../eval/rag/results.json)。真实向量为 BAAI/bge-m3，查询向量预先批量计算并复用。P95 包含本地查询、融合及启用的重排，不含 Embedding 网络耗时。两轮实验缓存状态不同，耗时只反映单次运行。

| 方案 | Recall@5 | MRR | nDCG@5 | 无答案返回空 | P95 毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 纯向量 | 0.8889 | 0.8370 | 0.7973 | 0/10 | 10.58 |
| BM25S | 0.8611 | 0.8143 | 0.7752 | 9/10 | 2.96 |
| 原始 RRF | 0.9556 | 0.8680 | 0.8338 | 0/10 | 13.57 |
| RRF + 本地精排 | 0.7333 | 0.8222 | 0.7264 | 10/10 | 17.50 |
| RRF + 远程精排 | 0.6389 | 0.6948 | 0.6158 | 10/10 | 464.74 |
| RRF + 向量单路下限，第二轮 | 0.9556 | 0.8680 | 0.8338 | 9/10 | 8.10 |

远程精排 99 次正常，1 次 HTTP 错误后降级。正常组 Recall@5 为 0.6348，降级样例 rag-025 的 Recall@5 为 1。第一轮精排同时引入阈值过滤，不能把召回损失全部归因于排序模型。两种精排默认关闭。

完整集合的召回率提高 6.67 个百分点。单看 20 条测试题，纯向量与混合检索在 18 条有答案题上的 Recall@5 均为 0.8889，MRR 从 0.8009 提升到 0.8380。第二轮拒答规则是在查看第一轮错误后追加的探索性验证，尚需全新盲测集确认。剩余误召回是“光合作用”命中了包含“副作用”的 Vue 文档。

## 后端模块边界

简历入口仍为 workflows.resume.run_resume 与 iter_resume_events。draft 和 finalize 负责阶段编排，state 按账号和审查会话缓存草稿。解析、岗位分析、追问、改写、审查、事实检测和评分均有独立模块。服务重启后内存草稿会丢失。

API 路由按业务引用 services，旧 backend_api 仅保留兼容导出。BackendStore 统一管理身份校验和事务，按领域组合 repositories，跨领域操作继续共享同一事务。面试会话按提问、状态、评分与报告分离。面试 Agent 按开场、决策、工具、回答与事件拆分，工具注册仍使用原目录。执行 `python -m pytest tests` 和 `python -m pytest eval_tests` 分别验证业务及评测框架。
