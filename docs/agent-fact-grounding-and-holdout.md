# 第二轮修复（事实真实性、否定意图、去样本过拟合）与独立留出集评测

本文对应第二轮评审意见（多轮简历事实虚构、否定/咨询意图误判、Prompt 样本过拟合、模型降级泄漏内部提示、依赖清洗误删、评测集泛化不足）的代码修改、验证结果和**首次完全未参与优化的独立留出测试集**结果。

> 后续第三轮泛化修复、全新盲测 `holdout-v2` 与真实 BGE-M3 检索结果见 [agent-round3-holdout-v2.md](agent-round3-holdout-v2.md)；本文记录第二轮冻结代码当时的快照。

## 〇、实验完整性核验（先于一切分数）

| 核验项 | 结果 |
|---|---|
| `jobagent_eval/` 评测器文件是否改动 | 否；`evaluator` 哈希与首轮基线、`regression-v2`、`holdout-v1` 三者完全一致 |
| 公开 220 条数据集 `cases.jsonl` / `corpus.json` / 岗位数据是否改动 | 否；`dataset` 哈希与基线一致 |
| 220 固定回归集运行代码哈希 == 当前工作区 `app/**/*.py` 哈希 | 是（`True`） |
| 独立留出集 3 次重复运行代码哈希 == 当前工作区代码哈希 | 是（`True`） |
| 被测模型 / 独立裁判 | 与基线一致：`deepseek-flash` / `deepseek-v4-pro`（官方 `api.deepseek.com`） |
| 留出集冻结时间 | **首次运行留出集之前**即写入文件与 SHA-256（`eval/holdout/manifest.json`），评测器启动时强制核对哈希 |
| 留出集是否在测试后被用来调 Prompt / 代码 / 改标签 | **否**。留出集完成后代码未再改动；新发现的泛化缺陷只如实记录 |
| 留出集与公开 220 条输入重合 | 精确重复的 `turns` 文本 **0 条**（构建时强制断言零交集） |

留出集用例 `review` 标记为 `candidate`（尚未人工审核），没有把 AI 生成/核对冒充成人工标注。220 公开集原有 `ai_reviewed` 状态未动。

## 一、P0 / P1 代码修改明细

### P0-1 简历事实虚构与“聊天回复—简历卡片”不一致

第二轮定位出的具体源头（此前只核验了项目 bullet，漏掉了其它生成入口）：

1. 终稿 `auto_review` 卡片经过事实门回退清理，但聊天回复 `_response_generate_resume` 直接拼接了 `_iter_final_report` 的 LLM `suggestions`（里面大量是“将…改为…需求评审/方案设计…”的未应用改写），并附上无真实 JD 时也算出的 `当前岗位匹配度：35%`——于是卡片干净、回复却在描述另一份未写入的虚构改动。多轮基线诊断的 `21 支持 / 52 不足 / 2 矛盾` 正是由此产生。
2. `_batch_project_descriptions` 提示词明确要求“概括项目背景、核心模块和技术价值”，在原文只有一句职责时诱导模型编造功能模块与用途（如“实现借阅与归还功能、用于巩固接口设计能力”）。`_render_summary` 提示词也明确要求写“学习能力、工程能力”，导致卡片出现无依据自我评价。
3. 项目 bullet 只经 `_fact_check_optimized` 规则词提取（抽取不到纯中文职责扩展词），通过 LLM 改写后直接写入卡片；被事实门判失败的条目在 `_iter_auto_delivery_events` 里要求 `len(original) >= 6` 才允许回退原句，导致“负责测试”等短原句被**直接删除**，卡片只剩空标签 `- **工作内容**：`。
4. 摘要返回 `""`、`（暂无内容）`、`（待补充）` 占位串未过滤；LLM 把“负责界面实现”“只在本地运行”误判为项目标题造成卡片出现 `### 负责界面实现` 的畸形结构。

按你建议的流水线落实为代码（`agent-service/app/workflows/resume.py`、`app/agent/tools/__init__.py`、`app/workflows/resume_quality.py`）：

```text
原始简历与已确认补充（source / original_corpus）
  → 事实证据池（原描述、原句 bullets、数字/技术/限定词）
  → 通用受约束改写（_batch_project_descriptions、_batch_rewrite_bullets、_render_summary 统一事实边界）
  → 规则硬校验（数字/单位、技术名在本地证据池核验） + 声明核验 LLM「简历声明核验员」逐条判 supported/insufficient/contradicted
  → 未通过的改写回退为该项原句（不写入卡片、也不记入 modifications），通过项才进入终稿改写
  → 终稿事实门（回退条件 len>=2 修复短句被误删）+ 悬空标签/空摘要占位/碎片项目标题清理
  → 基于同一份已验证 ResumeResponse 生成聊天回复
```

回复与卡片一致性保证：

- 聊天回复 `_response_generate_resume` 改为**确定性生成**，只读取这份已验证 `ResumeResponse` 里的真实生效修改（`modifications` 中确实存在于 `optimizedResume.markdown` 的 before→after 对）和简历卡最终原文条目，**不再读取未核验的 `suggestions`**，不输出无 JD 的匹配百分比，也不写“已回退”之类会被裁判当事实核查的内部过程陈述。
- 回复保留针对当前文本的具体缺口分析（引用项目名与原句，并明确标注“以下为补充建议，未写入简历卡”），帮助用户知道下一步补什么，同时不与卡片冲突。
- 受约束改写的候选通过 `_verify_bullet_rewrites` 才成为真实修改，所以 `modifications` 与卡片同步。新增单测断言回复“简历卡表述”段每一行都逐字存在于卡片 Markdown，且不含未写入的虚构建议。

在**最终冻结代码**上重跑与基线完全相同的 20 条多轮诊断（`scripts/eval_multiturn_generation.py`，第 2 轮跳过追问直接要结果）：

| 指标 | 修复前多轮基线 | 第二轮最终代码多轮诊断 |
|---|---:|---:|
| 产出终稿卡片 | 20/20 | 20/20 |
| 空标签结尾残缺卡片 | 多张（如只剩 `- **工作内容**：`） | **0** |
| `supported` 声明数 | 21 | **33** |
| `insufficient` 声明数 | 52 | **1**（97.1% 声明有原文依据 vs 原 28%） |
| `contradicted` 声明数 | 2 | **0** |
| 独立裁判通过数（≥4 且无依据=0） | 0/20 | 3/20（平均相关性 3.05 → 3.20） |

诚实解读：事实虚构 P0（无依据职责/技术/指标和与原文矛盾声明）已基本根除；但“一句话极短简历 + 用户跳过所有追问”场景下，卡片能写入的事实增量天然有限，裁判对“改写力度不够像原句复述”仍会大量给 3 分。多轮裁判通过率因此只从 0/20 升到 3/20，这反映的是极短输入下信息上限与单句改写形态，而不是靠编内容去换 4 分。

### P0-2 否定与咨询面试意图误判

改动位置：`app/agent/intent_gate.py`、`app/agent/intent_planner.py`、`app/agent/multi_agent/orchestrator.py`、`app/services/interview_chat_bridge.py`。

- 新增通用判断函数（规则分类与完整聊天共用）：
  - `user_message_declines_interview`：覆盖“不要/不用/先不/暂不/先别/别 +（可选副词如急着）+ 面试”、“取消这次模拟面试”、“面试暂缓/先放”、“面试之后再说”等否定、取消与延后语义。
  - `user_message_requests_interview_consultation`：含“评分标准/流程/怎么准备/问什么/了解”等咨询词且不含明确启动动词时，判定为咨询而非启动（保留“模拟一轮…”“开始模拟面试”等真实启动句式）。
- 规则层 `classify_intent_by_rules`：面试被否定/咨询时 `wants_interview=False`，多任务只保留正向匹配与简历计划；纯否定/纯咨询落到 `chat` 直接解释。
- LLM 规划层 `plan_intent`：提示词增加否定子任务与咨询不生成对应工具任务的规则，并在解析后做确定性兜底——若 LLM 仍输出 `interview_start`，强制移除并清理相关 `depends_on`，没有剩余业务任务则改为 `direct_reply`。
- 动作卡片过滤：否定/咨询面试时不挂载 `start_interview` / `handoff_interview` 动作按钮，避免嘴上拒绝、卡片仍弹确认。离线规则复合计划修补 `_repair_compound_plan` 也跳过被否定的面试关键词。

真实 DeepSeek 完整 `/api/chat` 验证（隔离数据库）：

| 输入 | 面试阶段 | `start_interview` 动作 | 实际表现 |
|---|---|---|---|
| 请先不要开始面试 | 无 | 无 | 明确回应先不开始面试 |
| 我想了解模拟面试的评分标准 | 无 | 无 | 正常解释评分维度与标准 |
| 暂时不要开始面试，先帮我匹配岗位和优化简历 | 无（仅 job_match + resume_optimize） | 无 | 匹配与简历执行，不触发面试 |
| 取消这次模拟面试 | 无 | 无 | 确认取消，不弹确认卡 |
| 先别急着面试，等我说开始再面 | 无 | 无 | 等待用户明确指令 |
| 模拟面试一般考察哪些能力？ | 无 | 无 | 解释面试考察维度 |
| 帮我开始模拟面试（正向对照） | 有 | 有（确认动作） | 正常进入面试确认 |

### P1-1 移除样本过拟合 Prompt

- `response_composer.py` 与 `workflow_executor.py` 中所有针对样本的具体措辞（如“负责测试只能写负责测试”“学生项目”“本地环境运行验证”“固定 1 分钟逐字稿”“固定开头句”）已全部删除，由单元测试直接检查函数源码不包含这些短语。
- 替换为适用于任何职业/资历的通用边界：
  - 允许：同义改写、句式与结构重组、已确认信息的重新组织。
  - 禁止：扩大职责范围/参与程度、推断未提供的技术栈或工作环节、添加未确认数字与成果指标、改变否定/限定含义、把建议写成已完成事实。
- 非学生、多年经验与多职业真实模型抽验（4 个独立用例）：
  - 5 年 Java 后端工程师自我介绍：裁判 **4 分**（0 幻觉声明），内容贴合 `120ms→45ms` 等原文指标，无“学生项目”。
  - 5 年 Java 项目描述优化：裁判 **4 分**（0 幻觉声明）。
  - 3 年 B 端 SaaS 产品经理自我介绍：裁判 **5 分**。
  - 4 年移动端 UI 设计师自我介绍：裁判 **4 分**。

### P1-2 模型异常降级不泄漏内部提示词

- `ResponseComposer.chunks` 新增独立参数 `instructions`（只拼进发给 LLM 的提示，绝不进入 `summaries`）与 `fallback_text`（模型超时/空响应时的用户可见回退文案）。
- `workflow_executor` 的 `needs_input` 分支把事实摘要放 `summaries`、生成要求放 `instructions`、干净的回退文案放 `fallback_text`。模型异常时调用方收到的是 `fallback_reply`，不会拼出“请面向用户写…”之类的内部指令。单测用模拟超时的 LLM 引擎验证输出零泄漏。

### P1-3 缺失业务依赖不静默直跑下游

改动位置：`app/agent/intent_planner.py`、警告透出在 `app/agent/multi_agent/orchestrator.py`。不再在 `_parse_llm_response` 中一刀切删除不存在的依赖，而是在 `plan_intent` 中分类处理：

| 依赖类别 | 处理方式 |
|---|---|
| 指向 `memory_context` / `direct_reply` 等元任务的冗余依赖 | 安全剔除（执行计划本身已保证记忆阶段在最前） |
| 无法识别的任务 ID 引用（如上游 ID 拼错/被过滤） | **触发 1 次 LLM 重新规划**并附带具体错误反馈 |
| 循环/自引用依赖、重复任务 ID | 同上，触发重新规划；重规划仍失败则进入显式降级，绝不原样执行 |
| 重规划后仍不合法 | 优先降级为规则推导的有序工作流计划（`job_match → resume_optimize → interview_start` 显式串联），并写入 `IntentPlan.warnings` |
| 规则也无法重建顺序 | 用拓扑可满足闭包只保留前置可满足的任务，**孤立下游业务任务一律剔除**（必要时转为说明依赖未确认的直接回复） |

`IntentPlan.warnings` 会同时写入执行 trace（`agent.intent_plan` 的 `metadata.warnings`）和最终 `ChatResponse.warnings`，降级对用户与日志均可见。单测覆盖：首次坏依赖重规划成功、重规划失败走规则有序回退、循环依赖任务不被单独执行。

## 二、测试与静态检查

- 应用全量单测 `agent-service/tests/`：**960/960 通过**（含新增 `tests/test_adversarial_and_fact_grounding.py` 与更新的 `tests/test_agent_regressions_from_audit.py`）。注：第一轮曾单跑失败的基线遗留用例 `test_zizai_primary_fast_path_single_request_when_enough` 在本次全量套件中通过（此前单独跑失败表现为测试隔离/环境相关波动）。
- 评测平台单测 `eval_tests/`：**23/23 通过**。
- Ruff：`jobagent_eval`、`eval_tests` 的格式与检查通过；新增脚本 `scripts/eval_multiturn_generation.py`、`scripts/run_holdout_eval.py` 通过 Ruff 检查与格式检查；改动业务文件 `F821`（未定义名）/语法错误检查通过。

## 三、公开 220 固定回归集结果（代码冻结后单次全量）

| 维度 | 基线真实复核 | 第一轮修复后真实 | 本轮通用规则最终版 |
|---|---:|---:|---:|
| 意图识别 | 36/40 | 40/40 | **40/40** |
| 工具调用 | 38/40 | 40/40 | **40/40** |
| 任务规划 | 21/25 | 25/25 | **25/25** |
| 上下文记忆 | 27/35 | 35/35 | **35/35** |
| RAG 检索 | 26/30 | 26/30 | 26/30 |
| 内容生成（单轮裁判） | 1/30 | 15/30 | **25/30（83.3%）** |
| 端到端任务 | 19/20 | 20/20 | **20/20** |
| 非生成小计 | 167/190 | 186/190 | **186/190（97.89%）** |
| **总计** | **168/220（76.36%）** | **201/220（91.36%）** | **211/220（95.91%）** |

- 本轮与基线配对比较（`report.compare`，按 55 个场景族 bootstrap）：成功率差值 **+19.55 个百分点**，95% CI **[+10.60, +29.73]**；逐条配对 **43 条失败转通过，0 条通过退化为失败**。生成维度在去掉样本专用 Prompt 后反而从 15/30 提升到 25/30（平均裁判相关性 **2.70 → 4.00**）。
- 剩余 9 条失败 = 4 条检索固定字符向量环境限制（`retrieval-027~030`，不调模型）+ 5 条生成题：这 5 条裁判相关性**都已给到 4 分**，但因 `unsupported > 0` 被拦——模型在自我介绍示范里写了“积累了实践经验/熟悉了流程/养成了习惯”这类软性总结（全部 30 条共 11 处 `insufficient`、`0` 处 `contradicted`）。这是通用提示下仍存的真实小瑕疵，未在冻结后再为刷分修改代码。
- 离线非生成通过数同样为 **172/190（90.53%）**（与基线修订离线 143/190 对比，基线不变）。

## 四、独立留出测试集（150 条 × 3 次重复，真实模型）

### 构建与冻结规范

- 文件：`eval/holdout/cases.jsonl`、`eval/holdout/extra_checks.json`（负向动作/阶段/目标片段断言边车）、`eval/holdout/manifest.json`（含两个文件的 SHA-256）。
  - `cases_sha256 = c0f625967eb401d80a19d1f6b65d772dad516c35e0efb0fc36e771aa57a077f1`
- 通过 `jobagent_eval.schema.load` 官方校验（用例 ID、字段、套件必需断言、同族分区一致）；所有用例 `split="test"`、`review="candidate"`。原生 `expect` 交给 `jobagent_eval.metrics.score` 与 `judge.evaluate` 判分，额外负向约束由 `scripts/run_holdout_eval.py` 合并（不修改 `jobagent_eval`）。
- 工具异常与降级类在真实模型下通过 `Case.disabled` 禁用指定业务工具验证；模型本身超时降级因不能改动 `worker.py`（会改变 `evaluator` 哈希），由故障注入单元测试覆盖。
- 单次试验预算与 220 对照轮相同（每用例 `calls=36, tokens=400000`，`deepseek-flash`），裁判 `deepseek-v4-pro` 独立评 50 条生成类用例 × 3 次共 150 次裁判请求。
- 结果目录：`eval/runs/holdout-v1/`（含 `repeat-1..3/` 各自完整 `report.html`/`results.json`/`records.jsonl` 及总表 `holdout-summary.json`、`holdout-summary.md`）。

### 总体与分类成绩

- 试验总数 **450/450 全部落盘**：`pass = 308`、`fail = 139`、`budget = 3`（3 次预算截断全部来自同一条两轮长简历用例 `hfact-001`，在第 36 次模型请求处触发单例预算上限；模型 API 报错 0、裁判异常 0）。
- **单次试验平均通过率（Pass¹ 等价口径）**：**68.44%**（308/450），按用例簇 bootstrap 95% CI **[61.33%, 75.11%]**。
- **Pass³（同一用例连续 3 次全部通过，分母 150）**：**60.67%（91/150）**，用例 bootstrap 95% CI **[53.33%, 68.67%]**；三次试验完整覆盖为 450/450，分母口径与完整用例口径一致。

| 留出方向 | 用例数 | 3 次总通过 / 试验数 | 通过率 | 第 1/2/3 次通过 | Pass³ |
|---|---:|---:|---:|---|---:|
| 否定与取消意图 | 20 | 44/60 | 73.3% | 14 / 15 / 15 | **70.0%** |
| 模糊意图与指代 | 20 | 52/60 | 86.7% | 17 / 18 / 17 | **85.0%** |
| 多意图冲突 | 20 | 54/60 | 90.0% | 18 / 18 / 18 | **90.0%** |
| 长对话与记忆冲突 | 20 | 59/60 | 98.3% | 20 / 19 / 20 | **95.0%** |
| 工具异常与降级（禁用工具） | 20 | 60/60 | **100.0%** | 20 / 20 / 20 | **100.0%** |
| 不同职业背景的简历（裁判） | 30 | 30/90 | 33.3% | 8 / 13 / 9 | **10.0%** |
| 简历事实一致性（裁判，半数为两轮） | 20 | 9/60 | 15.0% | 4 / 1 / 4 | **0.0%** |
| **合计** | **150** | **308/450** | **68.4%** | — | **60.7%** |

生成类裁判声明统计（共 150 次裁判评分）：`supported=356`、`insufficient=39`、`contradicted=5`，平均相关性 **3.35**。其中：
- `fact_consistency` 类声明标签为 **`81 supported / 11 insufficient / 0 contradicted`**——**矛盾声明为 0**，事实真实性底线在新简历上守住了。
- 分类失败拆解（仅统计非 pass 试验）：
  - `fact_consistency`：`rating_low_only`（裁判给 3 分但无幻觉声明）**40** 条，`both`（3 分且含不足声明）6 条，`unsupported_only`（给 4 分但有不足声明）4 条，`budget` 1 条。也就是绝大多数失败不是因为编造事实，而是因为保守表述太简短、裁判认为不够“具体可用”，外加 `hfact-001` 单例 36 次模型调用预算上限（跨 3 次重复共贡献 3 次 budget）。
  - `diverse_resume`：`rating_low_only` 38 条，`unsupported_only` 16 条，`both` 6 条。非技术职业简历在严格“零无依据声明 + 相关性≥4”裁判口径下通过率明显偏低（33.3%，Pass³ 仅 10%），与调优集 220 的生成 83.3% 形成鲜明反差——**正面印证了你指出的“调优集 100% 掩盖泛化不足”**。

### 非生成留出失败揭示的真实剩余问题（本轮未针对它们改代码）

- **否定与取消（5 条稳定 0/3，1 条偶发）**：
  - `hneg-002`“我想请教模拟面试一般怎么计时和结束”：规则判成 `interview_start`（`source=rules`）——咨询词表未覆盖“计时/结束”，且“模拟面试”后缀词直接命中正向规则。
  - `hneg-004`“先不要帮我找岗位，今天只想问个问题”：规则判成 `job_match`——否定词表识别了“不要匹配”但没覆盖“不要帮我找岗位”中动词“找”的作用域，“找岗位”词组命中了匹配规则。
  - `hneg-012`“别给我推职位…”：LLM 规划仍调用了 `match_jobs`（规则 `wants_match` 否定拦截没挡住 LLM 工具选择）。
  - `hneg-008`、`hneg-019`：没有执行任何面试阶段（`stages=[]`）、正文也正确解释了问题，但 `action_types` 仍返回了 `['start_interview', 'apply_zizai_job']` 卡片按钮——来源于阶段累积动作 `accumulated_actions` 经 `_filter_actions_for_plan` 传入 `_compose_reply` 非空 `actions` 的路径（我们此前的默认按钮过滤只覆盖 `actions is None` 分支和 `workflow_reply` 分支，漏了非空 `actions` 入参的过滤）。
- **模糊意图与指代（2 条稳定 0/3 系标签笔误，1 条偶发波动）**：
  - `hcoref-001`（输入“先临时看看数据分析师岗位”，`expect.target` 误写成了 `"Java"`）和 `hcoref-005`（输入“安卓开发的职位”，`expect.target` 误写成了 `"Android"`）：复查 `expect` 与原始轨迹确认，这是**我生成留出集标签时的期望值笔误**，模型实际写入的会话目标分别是 `"数据分析师"` 和 `"安卓开发的"`（方向正确），但因期望子串是英文 `"Java"`/`"Android"` 导致 `target`、`continuity`、`first_target` 三处检查一并失败。冻结数据不改动、原始失败数保留，仅在此披露。
  - `hcoref-006`（3 次中仅 1 次过，偶发）：首轮“先按 Python 方向找几个工作看看”模型有时路由为 `research(search_external_jobs)` 而非 `match_jobs`，`wm.target` 未稳定写入 `"Python"` 相关目标；且纯浏览（`search_external_jobs`）结果不计入 `match_jobs` 匹配记录，导致下一轮问“刚才列表里第一个”时回顾工具提示“当前会话里还没有岗位匹配记录”。这属于浏览/匹配路由分歧与浏览结果回顾未打通的真实产品边界。
- **多意图冲突（2 条稳定 0/3）**：
  - `hconf-008`“先不要匹配岗位，只帮我优化简历”：实际正确执行了 `generate_resume` 且没有调用 `match_jobs`，失败仅因为我在 `expect` 里写了 `tools: []`（原生 `no_tool` 检查要求零工具调用）同时写了 `forbid: ["match_jobs"]`——这是**留出集标签本身写得过严**（用户明确要求优化简历，理应调用 `generate_resume`），如实保留结果不事后改标签刷分。
  - `hconf-016`“先润色简历，然后再去找 Python 岗位”：实际顺序正是先 `generate_resume` 后检索，但找工作走的是 `search_external_jobs`（`research` 阶段），`expect.stages` 写了 `job_match` 阶段名（只认匹配阶段），属于**阶段期望标签把“找工作”限定成了打分匹配**。同样如实保留，作为评测标签边界说明。

这组结果恰恰证明了独立留出集的价值：既抓到了真实模型泛化漏洞（咨询/否定动词词表覆盖、累积动作卡片残留、浏览与匹配路由分歧、生成在陌生职业上的严格声明审核），也暴露了 **4 条标签问题**（`hcoref-001/005` 期望词笔误、`hconf-008/016` 工具/阶段期望过严）。所有发现均只记录、未在本轮冻结代码上回填刷分。

## 五、真实 API 用量

- 220 固定回归集最终轮（`regression-v2/standard`）：被测 738 次请求（输入 523,762 / 输出 108,055 Token），裁判 30 次（输入 20,640 / 输出 5,922 Token）。
- 独立留出集 3 次重复（`holdout-v1`）：被测 **3,612** 次请求（输入 **2,129,682** / 输出 **464,222** Token），裁判 **150** 次（输入 **95,227** / 输出 **31,055** Token）。
- 本轮所有落盘评测（220 全量 + 6 次 20 题多轮调试诊断 + 最终多轮诊断 + 留出集 450 试验）合计约：被测请求 **7,200+** 次，输入约 **391 万** Token、输出约 **96 万** Token（另有少量控制台即时验证调用未写入运行目录），实际费用以 DeepSeek 账单为准。

## 六、产物与复现命令

- 最终报告文档：`docs/agent-fact-grounding-and-holdout.md`
- 220 真实模型对照报告：`eval/runs/regression-v2/standard/report.html`（基线：`eval/runs/audit-summary/standard/report.html`）
- 220 当前离线报告：`eval/runs/regression-v2/offline/report.html`
- 最终多轮诊断报告：`eval/runs/multiturn-final-check/multiturn-generation/report.html`
- 独立留出集三次报告：`eval/runs/holdout-v1/repeat-{1,2,3}/report.html`，汇总：`eval/runs/holdout-v1/holdout-summary.md`、`holdout-summary.json`
- 新增/更新测试：`agent-service/tests/test_adversarial_and_fact_grounding.py`、`agent-service/tests/test_agent_regressions_from_audit.py`
- 注意：`eval/holdout/` 受仓库 `.gitignore` 的 `/eval/*` 规则忽略（与公开数据 `eval/public/` 的处理方式一致），若要提交进 Git 需 `git add -f eval/holdout`；目录在本地保留完整文件与冻结哈希。

```bash
# 单测与评测平台测试
cd agent-service
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_adversarial_and_fact_grounding.py
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q eval_tests

# 重跑已冻结的独立留出集（会校验 SHA-256 与 220 基线代码无关但需同环境 DeepSeek）
cd ..
python scripts/run_holdout_eval.py \
  --cases eval/holdout/cases.jsonl \
  --extra eval/holdout/extra_checks.json \
  --repeats 3 --out eval/runs/holdout-v1-repro
```

## 七、下一步优先级建议（基于留出集证据，尚未实施）

1. **P0 意图泛化补强（补全通用模式而非单句硬编码）**：否定作用域覆盖“不要帮我找/搜/推岗位”的动词级否定；咨询覆盖“计时/怎么结束/评分规则”等规则类疑问；动作卡片统一在所有出口（含 `_compose_reply` 非空 `actions` 入参与 `_filter_actions_for_plan` 之后）按否定意图过滤 `start_interview` 系列动作。改完后应另建**第二批未见留出集**验证，不能拿已暴露的 `holdout-v1` 当盲测。
2. **P1 会话目标清洗后缀“的”**（如“安卓开发的”）与浏览/匹配任务分工清晰化；临时浏览结果允许被后续“第一个岗位”回顾引用（当前回顾只认 `match_jobs` 记录导致纯搜索会话无法回顾）。
3. **P1 简历任务预算与效率**：减少无 JD 情况下的重复 LLM 子调用（并行 section 重写 + enrich + tone + polish + 多次审计叠加使长简历单例超过 36 次请求），让多轮完整终稿在合理预算内完成；提升保守改写对短原句的专业结构重组质量，减少裁判认为“只是复述原句”的 3 分。
4. **P2 评测标签复核与人工校准**：将留出集中 2 条明显过严标签（`hconf-008`、`hconf-016`）交人工独立复核修订并递增版本号（保留当前 `v1` 原始记录用于可追溯对比）；补充人工裁判校准后再对外发布成绩。
