# JobAgent 自动化评测

在独立 Python 环境中运行。首批 220 条公开用例已经 AI 复核，尚未获得人工审核或裁判校准。适合定位回归，不能作为模型能力或真实用户成功率发布。真实模型服务和 Langfuse 均按需启用。

## 复现离线实验

从仓库根目录进入后端。锁文件覆盖应用和评测依赖，验证环境为 Linux x86_64、Python 3.10。Windows 可用 WSL2。CI 仅运行离线测试和冒烟用例。

```bash
cd agent-service
python3.10 -m venv .venv-eval
source .venv-eval/bin/activate
python -m pip install -r requirements-eval.lock
python -m jobagent_eval validate
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q eval_tests
python -m jobagent_eval run --id memory-001 --id retrieval-001 --strict
python -m jobagent_eval run --workers 4
```

每次执行的第一行是结果目录。用浏览器打开其中的 report.html，筛选 fail 或用例编号，展开查看各轮状态、参数和判分原因。report.md 适合代码评审，results.json 包含运行清单和聚合指标，records.jsonl 每行一次试验。它们位于 Git 忽略的 eval/runs/。默认收集完整结果，--strict 在存在未通过或未评分项时返回退出码 1。启动失败、非法配置也会返回非零退出码。

## 执行契约

- offline 清空继承的配置，关闭应用 .env，阻止子进程 Python 网络访问。使用项目自带的无密钥规则路径、固定 Web 响应、仓库岗位数据。规则结果单独解释，离线不评主观质量。
- standard 使用真实 OpenAI 兼容 Chat Completions 服务，岗位和 Web 数据仍固定。intent 走独立分类器，部分明确意图走规则快速路径。其他对话走 FastAPI /api/chat，--stream 改用 /api/chat/stream。一次试验一个临时进程和数据库，轮次共享会话，fresh_last 在最后一轮新开会话。
- online 额外启用 EVAL_JOBS_URL 指向的 HTTP 岗位检索服务。Web 搜索、抓取仍用固定响应，检索基准仍用固定语料。在线结果仅作诊断，不能用于 compare。模型工具调用可能产生多次外部请求，先用单条公开样本核对配置。
- retrieval 使用 JobAgent KnowledgeRetriever 和临时 Chroma 集合。为了离线复现，当前仅有 13 条短文档及固定字符向量，测的是检索通路和排序计分。该成绩不能外推到 BGE-M3、生产知识库或真实检索质量。
- 每条记录保存阶段、工具和轮次。工具事件在 ChatToolRuntime.execute_events 层采集，按调用计数，忽略界面的重复进度事件。其他绕过该接口的内部调用不计入工具指标。ASGI 路径覆盖业务持久化，不包含浏览器、公网往返或真实用户并发。

## 真实模型和裁判

在终端通过密钥管理器设置 EVAL_AGENT_BASE_URL、EVAL_AGENT_MODEL、EVAL_AGENT_API_KEY。地址应为 HTTPS API 根地址，例如服务商提供的带 /v1 的地址，本机可用 HTTP 回环地址。不要把密钥写入仓库。启用 --judge 时分别设置 EVAL_JUDGE_BASE_URL、EVAL_JUDGE_MODEL、EVAL_JUDGE_API_KEY。建议使用与被测模型不同的模型。下面的数值仅演示参数，费用上限需要按实际价格设置。

```bash
python -m jobagent_eval run --mode standard --id memory-001 --calls 10 --tokens 80000
python -m jobagent_eval run --mode standard --suite generation --split calibration --judge --calls 60 --tokens 400000 --max-rate 10 --usd 4
python -m jobagent_eval run --mode online --id memory-001 --calls 10 --tokens 80000
python -m jobagent_eval run --suite e2e --repeat 3
```

--calls 和 --tokens 为真实模式整次运行的共享上限。同步 HTTPX 模型请求按正文 UTF-8 字节数加 1024 余量和 2048 输出额度预留，重试重复预留。--max-rate 为两个模型输入、输出单价的最大值（美元/百万 Token），--usd 会按它进一步收紧预留。用量缺失看 unknown，费用为估计；不含外部岗位服务收费。预留策略不能替代供应商硬限额，不适用于额外计费的推理、工具或非标准接口。使用独立限额密钥，先少量验证。流式模型响应在评测时缓冲以读取 usage，不据此计算首字延迟。

可选设置 LANGFUSE_BASE_URL、LANGFUSE_PUBLIC_KEY、LANGFUSE_SECRET_KEY，添加 --langfuse 上传公开运行的编号、状态与指标，默认关闭。SDK 在本地写盘后运行。连接失败检查控制台，已保存的本地结果仍有效。自托管服务需另行提供。

## 数据与审核

公开用例在 [cases.jsonl](../eval/public/cases.jsonl)，语料在 [corpus.json](../eval/public/corpus.json)。每条包含版本、来源、场景族 family、分区 split、审核状态 review、输入轮次 turns 和期望 expect。只有输入和环境会交给应用。校验拒绝重复 ID、完全重复输入、同族跨分区、未知断言和缺失文档。近义重复、断言正确性与语义泄漏仍需人工检查。

| suite | 数量 | 核对内容 |
|---|---:|---|
| intent | 40 | 准确率、按类别宏平均 F1 与支持数 |
| tool | 40 | 实际工具名称、角色或查询参数、禁用和确认规则 |
| planning | 25 | 必需阶段是否按顺序成功或等待确认，重复成功调用比例 |
| memory | 35 | 当前目标、后续轮次连续性、持久画像污染 |
| retrieval | 30 | Recall@5、MRR、NDCG@5、无相关结果时的拒答率 |
| generation | 30 | 相关性、声明依据、无依据率及明确禁止的文本 |
| e2e | 20 | 岗位回顾、面试确认、任务成功及三次全成功率 |

1. 在 dev 分区调试。以 memory-001 为例，先设置 Java 后端画像，再临时查前端岗位，必须同时命中查岗工具、参数、会话目标和独立读取的长期画像。eval_tests 还会注入错误画像验证该用例能判失败。
2. 审核每条输入的可答性、预期动作及允许的等价答案。修改时保留来源并递增 version，将同一模板的近义改写放入同一分区。确认后由审核人修改 review 为 approved，提交审核记录。评测结果本身不能证明标注正确。
3. 在 calibration 上调评分标准。生成类通过 DeepEval 测试样本对接独立结构化裁判，相关性 1～5 分，至少 4 分且无矛盾或证据不足声明才通过。无可验证声明时无依据率留空。命令首次生成隐藏裁判评分的标注文件，人工独立填写 rating 后再次执行，输出一致率、样本数与平均绝对误差。声明证据仍需单独复核。
4. 冻结数据、应用、提示词和评分器版本，再用 --official --split test。候选项会阻止正式计分。正式测试集只统计独立测试分区，不能把全体 220 条作为测试分母。当前测试分区已经参与工程试跑，正式对外发布前建议另备未见过的留出集。

```bash
python -m jobagent_eval calibrate ../eval/runs/RUN_ID ../eval/runs/RUN_ID/review.jsonl
python -m jobagent_eval compare --base ../eval/runs/A --target ../eval/runs/B --vary model
```

compare 仅配对相同用例和重复序号的有效结果，报告成功率差值与按场景族重采样 1000 次的 95% 区间。多个变化项重复传 --vary，可选 model、code、prompt。修改提示词通常同时改变代码哈希。仅一族不报区间。相同配置也可能因模型随机性而波动。

## 读分与排错

有效成功率为 pass / (pass + fail)，下界为 pass / 计划次数。infra、degraded、budget、judge_error、unscored 单列。硬规则失败即使没有裁判也计失败。pass^3 只统计完整三次有效试验的端到端任务，配合 e2e_tasks 查看覆盖。工具调用按名称和关键参数一对一匹配，精确率分母为实调数，召回率分母为必需数，参数准确率分母为名称匹配数。DeepEval ConversationToolCorrectnessMetric 额外记录名称轨迹分。零分母不报数值。各指标按存在该值的样本宏平均。

## 私有数据

仅导入已授权、已人工去标识的数据。与公开集同格式，ID 和 family 使用匿名代号。第一次命令在本地终端预览，检查自由文本、公司、地址等无法仅靠正则识别的信息。确认后第二次命令创建私有文件，不覆盖已有文件。

```bash
python -m jobagent_eval import-private /path/to/sanitized.jsonl
python -m jobagent_eval import-private /path/to/sanitized.jsonl --confirm
python -m jobagent_eval run --private
```

私有运行仅支持离线，拒绝真实模型、模型裁判与 Langfuse，不保留原始输入和工具轨迹。不要提交 eval/private/、eval/runs/、本地日志或真实简历。不要把 Git 忽略规则当作访问控制。

## 审核后的运行方式

[审核结论](agent-evaluation-audit.md)及[逐条审核表](agent-case-audit.csv) 记录每条用例原始判定、主因、离线复测与标准模式复核结果。review 为 ai_reviewed 表示经过 AI 逐项核对，仍需独立人工审核才能转为 approved。下方命令显式使用项目 agent-service/.env 内的 DeepSeek 密钥，限定官方主机，仅在 standard 公开模式生效。它会产生实际费用，参数是整次命令的预算示例，不会自动发起补跑。

```bash
python -m jobagent_eval run --mode standard --project-deepseek --judge --id generation-001 --calls 16 --tokens 400000
```

被测模型为 deepseek-flash，裁判为 deepseek-v4-pro。规则快速路径不强制走模型。涉及日期、星期和时间的问题按请求窗口的北京时间核对，时间容差为一分钟。临时浏览允许岗位搜索或匹配，明确要求匹配时仍验证 match_jobs。面试必须返回对应的确认动作。裁判同时接收聊天正文和可展示的简历卡片，追问阶段的单轮相关性不代表终稿质量。分区已用于排错，所有成绩均为诊断数据。

## 基线修复后的回归对照

基线问题的代码根因修复与相同口径前后对照见 [agent-optimization-after-baseline.md](agent-optimization-after-baseline.md)。修复后真实模型全量结果为 201/220（基线 168/220），其中非生成部分 186/190（基线 167/190）。优化后报告位于 `eval/runs/audit-after-fix/standard/`，未覆盖 `eval/runs/audit-summary/` 基线目录。

本轮修复严格遵守对照口径：

- 未修改 `jobagent_eval/` 任何文件，因此修复前后 manifest 的 `evaluator` 哈希完全相同；`cases.jsonl` 与岗位数据未动，`dataset` 哈希也一致。
- 由于 `app/agent/prompts.py` 新增了时间字符串函数，`prompt` 文件哈希随之变化。使用 `jobagent_eval compare` 对比基线与优化后目录时，需要传 `--vary code --vary prompt`，并忽略两边 manifest 中的预算说明元数据差异（例如复制后归一化 `budget` 字段）。
- 基线复核成绩是多次补跑合并结果；优化后正式对照是在最终冻结代码上、统一每用例 `calls=36, tokens=400000` 上限一次跑完的 220 条有效样本。对比解释时应注意这一预算口径差异。
- 新增的针对本次根因的应用回归测试在 `agent-service/tests/test_agent_regressions_from_audit.py`（10 条），不在 `eval_tests/` 内：

```bash
cd agent-service
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_agent_regressions_from_audit.py
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q eval_tests
```

### 多轮用户模拟生成诊断

单轮 220 条评测遇到 `needs_input` 追问卡片即结束，无法衡量用户跳过/补充追问后的终稿质量。为此新增了独立诊断脚本 `scripts/eval_multiturn_generation.py`（放在 `scripts/` 而不放入 `jobagent_eval/`，以免改变 `evaluator` 哈希）：

- 以某次已完成运行中出现 `resume_card` 列表（即追问卡片）的生成用例为样本，保持原第 1 轮输入不变，追加第 2 轮模拟用户消息（跳过未确认问题、要求基于已有真实信息直接给出优化描述且不虚构数据），在共享同一 `sessionId` 的同一会话中连续执行两轮。
- 最终轮的正文与可展示简历卡（`visible_resume`）一起交给独立裁判评分，`score()` 仍使用原用例的硬规则断言（如 `forbid_text`）。
- 结果只写入指定的 `eval/runs/` 子目录并标记为诊断实验，**不计入**上述 220 条单轮通过率。该脚本默认读取 `agent-service/.env` 的 DeepSeek 密钥（限制官方 `api.deepseek.com` 主机），会产生真实 API 费用。

```bash
python scripts/eval_multiturn_generation.py \
  --source eval/runs/audit-after-fix/standard \
  --output eval/runs/audit-after-fix/multiturn-generation
```

首轮多轮诊断发现：`continue`（跳过追问直接定稿）路径下简历卡正文仍偏模板化，而静态回复中的 `suggestions` 可能给出原文无依据的改写示例和缺少 JD 前提的匹配度百分比，导致裁判大量判 `insufficient`。详见对照报告第四节。


## 独立留出测试集（未参与 Prompt 调优）

第二轮去样本过拟合修复后，新增了一套独立留出集（不替换公开 220 固定回归集）：

- 数据与边车：`eval/holdout/cases.jsonl`（150 条，7 类方向：否定与取消 20、模糊指代 20、多意图冲突 20、长对话记忆冲突 20、工具异常与降级 20、不同职业简历 30、简历事实一致性 20）、`eval/holdout/extra_checks.json`（原生 `expect` 之外的负向阶段/动作/目标片段断言）、`eval/holdout/manifest.json`（冻结前写入的 SHA-256）。
- 全部用例 `split="test"`、`review="candidate"`，与公开 220 条精确重复 `turns` 为 0，并通过 `jobagent_eval.schema.load` 校验。留出集在首次运行前冻结哈希，运行后未据其结果修改代码或标签。
- 评测脚本 `scripts/run_holdout_eval.py` 不修改 `jobagent_eval`：原生 `expect` 使用 `metrics.score` 和 `judge.evaluate`（裁判规则同样为 `rating>=4` 且 `unsupported=0`），额外负向断言从边车合并，启动前强制核对冻结 SHA-256。
- 首次冻结评测跑了 3 次独立重复（`deepseek-flash` + 裁判 `deepseek-v4-pro`）：总体单次通过率 68.44%（95% CI 61.33%~75.11%），Pass³ 60.67%（95% CI 53.33%~68.67%）。分类成绩与失败归因见 [agent-fact-grounding-and-holdout.md](agent-fact-grounding-and-holdout.md)。

```bash
# 从仓库根目录运行（先确认虚拟环境为安装了 requirements-eval.lock 的 Python 3.10）
python scripts/run_holdout_eval.py \
  --cases eval/holdout/cases.jsonl \
  --extra eval/holdout/extra_checks.json \
  --repeats 3 --out eval/runs/holdout-v1-repro
```

每轮重复分别写入 `--out/repeat-{k}/` 下的 `results.json` 与 `report.html`，脚本还会在 `--out/holdout-summary.json` 与 `holdout-summary.md` 中写出按用例簇 bootstrap（2000 次）的通过率 95% CI、Pass³ 与 CI、各分类 Pass³、裁判声明标签统计与 Token/请求用量。若目录中已有 `repeat-k/records.jsonl`，脚本会跳过该轮已完成的用例 ID，便于中断续跑。


## 第二批盲测留出集（holdout-v2）与真实 BGE-M3 检索

第三轮针对 `holdout-v1` 暴露的泛化问题修复并冻结代码后，另建了一批全新未参与优化的留出集 `eval/holdout-v2/`（150 条，与公开 220 和 `holdout-v1` 精确 `turns` 重合均为 0，首次运行前写入并强制校验 SHA-256）。串行流水线依次执行了：220 固定回归 → `holdout-v2` 3 次盲测 → `holdout-v1` 3 次非盲重跑，全程代码未变。

- 220 固定回归：**214/220（97.27%）**，相对基线配对提升 +20.91 个百分点（95% CI +11.52 ~ +31.56），46 升 0 降；生成单轮 28/30。
- 盲测 `holdout-v2`：单次通过率 **77.56%**（95% CI 71.56%~83.56%），**Pass³ 71.33%**（95% CI 63.33%~78.67%）。盲测后未根据结果改代码。
- 非盲 `holdout-v1` 重跑（同 `calls=36` 预算）：单次 68.44% → 72.22%，Pass³ 60.67% → 65.33%，预算截断 3 → 0（仅作非盲回归参考，不作盲测结论）。
- 真实 BGE-M3（`BAAI/bge-m3`）独立诊断：`scripts/eval_real_embedding_retrieval.py` 在不修改 `jobagent_eval` 的前提下测得 `min_score=0.50` 时 30/30 通过（Recall@5=1.0、负例拒答率 1.0），阈值属公开集事后校准，详见报告。

完整报告与复现说明见 [agent-round3-holdout-v2.md](agent-round3-holdout-v2.md)。

```bash
python scripts/run_holdout_eval.py \
  --cases eval/holdout-v2/cases.jsonl \
  --extra eval/holdout-v2/extra_checks.json \
  --repeats 3 --calls 36 --out eval/runs/holdout-v2-repro

python scripts/eval_real_embedding_retrieval.py --out eval/runs/real-embedding-bge
```

---

## 附：结构化意图约束（IntentConstraints）与留出集入库（2026-12-26）

### 1. 为什么改成结构化约束

原先 `intent_gate.py` 用邻近正则判断“是否否定简历/面试”，边际收益已很低，出现两类典型误判：

- 否定词与目标间隔插入副词/语序前置时漏判：`简历暂时别生成新版本，把建议告诉我就行`、`不允许现在启动面试，除非我后面明确确认`、`撤销这次模拟面试的安排`。
- 否定宾语不是动作本身时误判：`不要虚构数据帮我改简历` 把“虚构数据”当“改简历”的宾语，`user_message_declines_resume_workflow` 返回 True，阻断本应执行的简历修改。

### 2. 结构化格式

`app/agent/intent_constraints.py` 提供 `build_intent_constraints(message)` / `extract_intent_constraints(message)`，返回 `IntentConstraints`（`to_dict()` 输出 camelCase）：

- `requestedActions`：如 `generate_resume`、`resume_review`、`start_interview`、`match_jobs`。
- `forbiddenActions`：本轮明确拒绝/取消/暂停/条件暂缓的动作（如 `generate_resume`、`start_interview`）。
- `constraints`：方式约束文本，如 `["禁止虚构数据", "仅使用已有事实"]`、仅给建议、后续明确确认后才启动等。

解析按分句和否定词作用域工作（而非固定句模板）：先把“不要虚构/编造/杜撰数据”等**方式约束片段**剥离出来计入 `constraints`，再在剩余分句中判断动作是否被否定，同时覆盖主题后置否定（`简历暂时别生成…`、`面试环节这次不要`）、取消/撤销词、暂停/结束话题及 `除非…` 未来条件句。作用域**仅限当前轮**：`AgentContext.intent_constraints` 为 `init=False` 瞬态字段，不写入 `context_json`，下一轮根据新消息重新计算。

### 3. 三阶段共同校验

1. **规划器阶段**：`intent_planner._apply_negation_guard`（并导出 `apply_intent_constraints_to_plan`）在 `plan_intent` 包装层和 `orchestrator._execute_plan` 对所有来源（规则、LLM、降级、复合修补）计划按 `forbiddenActions` 删除对应任务类型（`resume_optimize` / `interview_start` / `job_match` 及冲突 `research_tools`），清理依赖引用；只剩非执行任务时降级为不调用工具的 `direct_reply`（只给建议目标）。
2. **工具执行器阶段**：`ChatToolRuntime.run_tool`（含子类 `ConfirmedToolRuntime`）与 `execute_events`、以及 `WorkflowExecutor.run`（覆盖直接产出 `start_interview` 确认卡片的特殊分支）在执行前检查禁止工具集合，命中则直接返回阻断结果，不调用 `ToolExecutor`，不记录工具调用。
3. **前端操作生成阶段**：`orchestrator._strip_negated_workflow_actions`（含 `_compose_reply` 默认建议按钮）和 `workflows/chat.py` 最终交付出口（含面试桥 direct 回复）统一经 `filter_actions_by_constraints` 过滤 `actionType`（含 `confirm_tool:*` 与 `handoff_*`）；若用户撤销面试启动，同时清除未消费的 `pending_tool_confirmation`。`constraints` 文本也注入 `ResponseComposer` 提示约束回复内容不越界。

### 4. 验证结果

- 原 3 条连挂 3 次的样本（`v2neg-019`、`v2neg-011`、`v2neg-020`）用真实 DeepSeek（agent=deepseek-flash）各跑 3 次：**3/3 全部 Pass³**。
- 两个留出集全部 40 条否定与取消用例（v1 20 + v2 20）合并跑 3 次真实模型：**120/120 次通过（trial pass rate 1.0），Pass³ = 100%（40/40）**，记录保存在未入库的 `eval/runs/neg-all-check-final/`。对比上一轮 v2 盲测否定类 Pass³ 为 80%（16/20）。
- 自定义句真实 API 验证：`不要虚构数据帮我改简历。` 产出 `requestedActions=["generate_resume"]`、`forbiddenActions=[]`，正常调用 `generate_resume` 并只做保守同义改写；`只给我修改建议，不要直接生成简历。` 产出 `requestedActions=["resume_review"]`、`forbiddenActions=["generate_resume"]`，零工具调用并直接输出针对性修改建议。
- 新增 `tests/test_intent_constraints.py` 单元测试覆盖 JSON 结构、规划/工具执行/动作三阶段拦截与跨轮不残留；后端全量单测 **980 passed**，评测器测试 **23 passed**。

### 5. 留出集纳入 Git 版本管理

`.gitignore` 对 `eval/holdout/` 与 `eval/holdout-v2/` 采用白名单，仅保留 `cases.jsonl`、`extra_checks.json`、`manifest.json` 入库，`eval/runs/` 继续忽略。文件字节保持冻结原样，`run_holdout_eval.py` 的 SHA-256 校验可直接通过。`manifest.json` 中保留原 `candidate` 审核状态说明，不标作人工终审。

