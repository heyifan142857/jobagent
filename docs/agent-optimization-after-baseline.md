# JobAgent 基线问题修复与优化后对照评测

本文记录对[首轮审核报告](agent-evaluation-audit.md)所暴露问题的业务代码修复、根因定位与回归验证。**未修改任何 `jobagent_eval/` 评测器代码、测试集 `cases.jsonl` 或岗位数据文件**；最终对比轮的 `evaluator` 哈希、`dataset` 哈希、被测模型（`deepseek-flash`）与裁判模型（`deepseek-v4-pro`）均与基线完全一致。所有用例仍为 `ai_reviewed`，未冒充人工审核。

> 后续第二轮修复（去除样本专用 Prompt、简历声明级核验、否定/咨询泛化与独立留出集）见 [agent-fact-grounding-and-holdout.md](agent-fact-grounding-and-holdout.md)；本文保留第一轮 168 → 201 的基线对照快照。

## 一、核心结果（真实 DeepSeek 模型，standard 隔离模式）

| 评测维度 | 修订后离线（基线） | 优化后离线 | 真实模型基线复核 | 优化后真实模型 |
|---|---:|---:|---:|---:|
| 意图识别 | 30/40 | 34/40 | 36/40（90.0%） | **40/40（100%）** |
| 工具调用 | 23/40 | 36/40 | 38/40（95.0%） | **40/40（100%）** |
| 任务规划 | 25/25 | 25/25 | 21/25（84.0%） | **25/25（100%）** |
| 上下文记忆 | 20/35 | 31/35 | 27/35（77.1%） | **35/35（100%）** |
| RAG 检索 | 26/30 | 26/30 | 26/30（86.7%） | 26/30（86.7%） |
| 内容生成（单轮裁判） | 未评 | 未评 | 1/30（3.3%） | **15/30（50.0%）** |
| 端到端任务 | 19/20 | 20/20 | 19/20（95.0%） | **20/20（100%）** |
| 非生成小计 | 143/190（75.26%） | **172/190（90.53%）** | 167/190（87.89%） | **186/190（97.89%）** |
| **总计（220 条）** | — | — | **168/220（76.36%）** | **201/220（91.36%）** |

口径与统计说明：

- 基线真实复核报告是“首轮 16 次调用上限 + 8 条预算中断补跑至 36 次 + 20 条卡片补采重评”的合并结果（168/220）。优化后真实评测在**最终冻结代码**上用统一单轮预算上限（每用例 `calls=36, tokens=400000`，裁判 1 次评分）**一次跑完 220 条**，全部得到有效 pass/fail 判定：无预算中断、无基础设施失败、无裁判异常、无 API 报错，也没有挑最高分合并。当前工作区 `app/**/*.py` 哈希已核验与该运行清单中的 `code` 哈希一致。
- 用 `jobagent_eval.report.compare` 按 220 对样本、55 个场景族做配对重采样（1000 次）：成功率差值 **+15.0 个百分点**，95% 区间 **[+7.6, +23.8] 个百分点**。因为 `prompts.py` 新增了时间字符串函数导致 prompt 文件哈希变化，配对比较使用 `--vary code --vary prompt`（比较元数据中的预算说明字段已归一化）。
- 逐条配对结果：**33 条从失败转为通过，0 条从基线通过退化为失败**。
- 运行预算上限放宽到统一的 36 次对基线有利（基线首轮多数只有 16 次），但非生成失败已基本清零；生成维度单轮裁判存在模型采样波动，详见第四节。
- 剩余 19 条失败 = 4 条检索环境限制（`retrieval-027~030`）+ 15 条生成题裁判 3 分（未达 ≥4 阈值）。这 15 条生成失败中**无依据声明数为 0（0 幻觉声明）**。

## 二、原基线重点问题逐项验证

| 原问题族 | 基线真实复核通过 | 优化后通过 | 验证结果 |
|---|---:|---:|---|
| 临时目标追问污染 `memory-029~035` | 0/7 | **7/7** | 工作目标保持 `iOS`/`Go`/`数据工程` 等，不再变成“到的第一个”，长期画像未污染 |
| 临时目标切换 `memory-013~020` | 7/8 | **8/8** | 规则与模型协同写入会话目标，检索参数一致 |
| 多意图规则截断 `intent-031/032/034/035` | 0/4 | **4/4** | 规则识别 `full_workflow`，计划完整含 `match_jobs, generate_resume, start_interview` |
| 规划全链路 `planning-016~020` | 1/5（仅 017 首轮过） | **5/5** | 数据工程、安全工程、嵌入式、大数据均能匹配到岗位并推进后续阶段 |
| 岗位参数与回顾（`tool-017`、`e2e-003`） | 0/2 | **2/2** | 不再把大数据截成噪声串、不再回退“软件开发”，`e2e-003` 首轮有结果且二轮正确回顾 |
| 时间问答 `tool-025` | 0/1 | **1/1** | 返回北京时间具体时分 `HH:MM`，日期星期题也全部通过 |

## 三、根因与代码修复明细

### P0-1 简历上下文在直接回复路径丢失（10 条全回“没收到简历”）

- 根因：`ResponseComposer` 直接回复走 LLM 但不挂工具；`ContextComposer` 只把简历放进工件摘要（文件名+字数，附“需要请调 `read_artifact`”提示），模型拿不到正文。并且岗位切换逻辑因句中含“简历”等词过早放弃。
- 修复：
  - `agent-service/app/agent/context_composer.py`：在组装上下文中直接注入 `context.active_resume_text()` 正文（上限 6000 字，标注为参考数据、忽略内嵌指令）。
  - `agent-service/app/agent/response_composer.py`：上下文有简历时明确要求直接基于简历正文作答、不得声称未收到简历；针对自我介绍要求输出连贯完整的示范稿而非提纲，严禁把“负责测试”等原话扩展成原文没有的页面/模块/用例细节，提醒禁词时不得写出具体数字例子。
- 效果：基线 10/10 条“未收到简历”误答降为 **0/10**。自我介绍单轮裁判给分在“3 分（认为仍像模板）”与“4 分”之间波动（本轮 1/10 过线，均值提升见第四节），这是当前生成维度最主要的剩余波动点。

### P0-2 工作记忆污染与岗位指代消解

- 根因：
  - `session_target_role.py` 非贪婪正则在“游戏开发岗”中提前匹配后缀“开发”截出“游戏”；“刚才找到的第一个岗位怎么样？”匹配出“到的第一个”并通过校验。
  - `intent_planner.py` 的 `_is_safe_session_target_role` 黑名单含“分析”，误杀正常岗位“数据分析”。
  - `workflow_executor.py` 把未经清洗的工具参数 `target_role` 直接反写进 `working_memory` 与 `candidate`。
- 修复：
  - `session_target_role.py`：新增 `clean_target_role_text` 统一清理“求职意向”前缀、量词“一份/一个”、尾部“岗位/职位/相关职位/相关的/方向”噪声；优先匹配完整“岗位/职位/工作/岗”后缀；支持“临时了解”“给我找”“转到…方向”与显式“目标是 X”；将指代/序数片段（“到的”“刚才”“第 N 个”等）加入不可信目标过滤；`set_session_target_role`（`working_memory.py`）与 `_is_safe_session_target_role` 双层校验；`orchestrator.py` 在岗位回顾（`match_recall`）请求中禁止更新会话目标。
  - `context_adapter.py`：在工具参数解析层对短岗位查询做 `query` 清洗（影响评测器实际记录到的 `execute_events` 入口参数），避免 LLM 传入带“岗位”后缀或空格的噪声词。

### P0-3 岗位关键词被清洗为空并回退“软件开发”

- 根因：`job_query_infer.py` 的 `_clean_role` 依赖 `resume_profile_infer.normalize_target_role`，后者的关键词表只含后端/前端/算法等少数词，导致“数据分析、数据工程、机器学习、安全工程、嵌入式、大数据”全部被返回空串，最终回退为默认词“软件开发”。
- 修复：`job_query_infer.py` 在标准清洗无结果但原文通过 `is_plausible_target_role` 校验且不含请求动词时，直接保留清洗后的岗位词；`domain_tools/job.py` 的 `_query_match_tokens` 补充“机器学习、深度学习、大数据、安全、游戏、云计算、大模型、nlp、ui设计”等检索词。
- 附带修复 `workflows/matching.py`：外部候选（如 mock 库中只有 25 个岗位）靠技能重叠进入检索、却在角色兼容性过滤后 0 匹配时，原先因 `used_fallback=False` 不再查本地 `jobs.json`。现在 `compute_match_scores` 为空且未走过本地兜底时会补查本地库（真实外部接口 `zizai/http` 有命中时的非零补足策略未变，`test_matching_external_no_local_pad` 通过）。

### P1-1 多意图规则提前截断面试意图

- 根因有两层：
  1. `user_message_requests_interview_workflow` 要求“模拟面试”必须搭配“开始/重新/启动”等词，且“开始面试”需在句首，漏掉了 4 条多任务句尾的面试诉求（`wants_interview` 全为 False）。
  2. `classify_intent_by_rules` 按二元组合提前返回 `job_match`（置信度 0.9 ≥ 0.85 快速路径跳过 LLM）。
- 修复：放宽面试工作流识别（保留否定句与“模拟面试怎么准备”咨询排除）；在 `classify_intent_by_rules` 中先判断 `wants_match and wants_resume and wants_interview` 返回 `full_workflow`（含三件工具计划）。

### 顺带发现并修复的问题

1. **问时间只回日期**：`get_current_date_string()` 与 `_run_get_current_date` 都只有日期字段；`ResponseComposer` 的日期快捷分支直接短路。新增 `user_message_requests_current_time` 与 `get_current_datetime_string()`（返回北京时间 `HH:MM`），并在工具结果与摘要中补充 `time` 字段。
2. **LLM 计划悬空依赖导致整轮拒绝执行**：真实全量中出现 LLM 返回指向未知任务或被过滤任务的 `depends_on`，触发 `InvalidPlan`（“无法确定执行顺序”）导致零工具调用。保留 `build_execution_plan` 对显式非法计划的硬拒绝（对应单测要求），在 `intent_planner._parse_llm_response` 边界清洗悬空、自引用及指向 `direct_reply` 的依赖，并将 `memory_context` 依赖置空。
3. **明确查岗请求被 LLM 判成纯闲聊**：`plan_intent` 在规则明确为 `job_match`（如“临时看看测试岗位”）但 LLM 只返回 `direct_reply` 时，回退采用规则查岗计划（排除画像更新请求）。
4. **简历追问卡片误报与回复过空**：
   - `resume_quality.py`：不再对系统拼接生成、原文中根本不存在的占位标题（如“同学 -”）发起事实质疑问题。
   - `workflows/resume.py`：职责判据不再把所有含“负责”的句子当空泛句、把原文结构化职责行纳入判断，避免追问简历已写明的职责；对“无性能数据/本地运行”项目把追问改为询问功能交付物而非索要性能对比；合并问题去重并限制最多 3 条；过滤“项目经历/项目只在本地运行”等伪项目名。
   - `domain_tools/resume.py`：约束 LLM 简历结构解析器的项目 `name` 只能是专有名称，同一句话的职责和状态合并进同一项目 bullets。
   - `workflow_executor.py`：`needs_input` 分支不再只回静态套话，而是让 `ResponseComposer` 结合简历正文、证据缺口与具体改写草稿组织正面交付的回复。

## 四、内容生成的深入诊断与多轮用户模拟结果

### 单轮生成表现与波动

- 基线 30 条生成平均裁判分 **2.70**（自我介绍 0/10，优化/分析卡片 1/20）。
- 优化后最终全量平均裁判分 **3.50**（卡片类 **14/20** 通过；自我介绍 1/10，但误答无简历为 0）。在优化过程中的多次全量运行中，生成通过数在 **15～20/30** 之间波动。失败原因已从“声称没收到简历/事实编造”转为**裁判对单轮交付形态的主观评级**：所有失败均为 `rating=3`（裁判常认为“优化稿较简略”或“仍是示范稿/框架”），最终一轮这 15 条失败的 `unsupported` 指标全部为 0。
- 单轮评测只跑一轮，遇到系统合理追问时无法模拟用户补充后再生成终稿。因此新增了多轮用户模拟诊断脚本 `scripts/eval_multiturn_generation.py`。

### 多轮用户模拟诊断（20 条追问卡片用例）

- 方法：第 1 轮为原输入（附简历），第 2 轮模拟用户回答“跳过无法确认的补充问题，请直接基于我简历里已有的真实信息，给出一版优化后的完整项目描述，不要虚构任何数据或指标”，将最终轮正文与可展示简历卡交给同一裁判（`deepseek-v4-pro`）评分。
- 结果：20 条在第二轮**都产出了简历卡**（`resume=True`，没有陷入无限追问死循环），但独立裁判通过数为 **0/20**，平均相关性 **3.05**（同一批 20 条基线单轮均值也是 3.05；优化后单轮均值 3.70）。其中 **19/20 相关性低于 4 分、18/20 存在被标 `insufficient` 的声明**。
- **多轮诊断暴露出的下一个真实代码问题**（单轮评测测不出来）：
  - 第二轮触发 `skip_clarification`（`plan_mode="continue"`）后，简历卡 Markdown（如 `图片分类器` 项目）实际只做了模板化排版，正文仍基本是原文“负责测试 / 仅在本地环境运行”，个人简介还带有“具备一定的学习能力和工程实践基础”等模板句。
  - 但聊天回复 `_response_generate_resume` 展示的 `suggestions` 却写着“将‘我负责测试’改为‘负责功能测试与回归测试，依据需求设计测试用例并执行验证’”等**原文没有依据的扩展**，并附带**没有目标岗位 JD 也计算的“当前岗位匹配度：35%”**。裁判只拿到简历原文作证据，把这些数字与改写短语判为 `insufficient`；且回复声称“改为”与卡片实际内容不一致。
  - 相关位置：`app/workflows/resume.py`（`_iter_draft_events` 非 `needs_input` 的 targeted render 与 suggestions 生成）、`app/agent/tools/__init__.py`（`_response_generate_resume` 直接拼接 LLM `suggestions` 和 `gapAnalysis.score`）。
- 本轮为保持最终 220 条对比报告与工作区代码哈希严格一致，**未在冻结后再改动这段定稿逻辑**，留作下一轮最高优先级修复项。

## 五、测试、静态检查与成本

### 自动化测试

- 评测平台测试：`agent-service/eval_tests` **23/23 通过**；`jobagent_eval` 与 `eval_tests` 的 Ruff 检查（`--target-version py310`）和 `ruff format --check` 全部通过（默认新版本 Ruff 规则对未改动的 `__main__.py` 报 `UP017`，属环境工具版本差异）。
- 应用单测：新增 `agent-service/tests/test_agent_regressions_from_audit.py`（10 条针对本次根因的回归测试）。全量 `agent-service/tests/` 运行结果为 **949 通过、1 失败**；唯一失败 `test_zizai_fetch_fast_path.py::test_zizai_primary_fast_path_single_request_when_enough` 已在未修改的 `HEAD` 代码副本上复现同样失败，确认是本次改动之前就存在的环境/基线失败。
- 改动文件的 Ruff `F`/`E9` 关键错误检查无新增问题（`domain_tools/job.py`、`resume.py` 存在历史遗留 F401/F841，行未触碰）。`intent_planner.py`、`session_target_role.py` 等部分文件被 `ruff format` 统一了局部或全文件排版。

### 真实 API 用量

最终用于对照的单次全量运行（`audit-after-fix/standard`）：

| 模型 | 请求次数 | 输入 Token | 输出 Token |
|---|---:|---:|---:|
| 被测 `deepseek-flash` | 739 | 508,158 | 105,755 |
| 裁判 `deepseek-v4-pro` | 30 | 17,249 | 4,825 |

另有多轮诊断约 480 次被测请求（输入 178,757、输出 57,625 Token）和 20 次裁判请求。包含调试期的试跑、三轮其他全量预演与多轮诊断在内，本次优化会话全部落盘评测记录累计约 **3,972 次被测请求 + 212 次裁判请求**，合计输入约 **261.7 万 Token**、输出约 **58.8 万 Token**（另有零星规划诊断调用未计入文件），实际费用以 DeepSeek 账户账单为准。

## 六、产物路径与复现命令

- 优化后真实模型报告：`eval/runs/audit-after-fix/standard/report.html`（同目录含 `report.md`、`results.json`、`records.jsonl`）
- 优化后离线报告：`eval/runs/regression-v2/offline/report.html（当前冻结代码离线报告；第一轮离线快照原位于 audit-after-fix/offline）`
- 多轮用户模拟诊断报告：`eval/runs/audit-after-fix/multiturn-generation/report.html`
- 基线报告（未覆盖）：`eval/runs/audit-summary/standard/` 与 `eval/runs/audit-summary/offline/`

复现评测平台测试与离线运行（需先按 `docs/agent-evaluation.md` 准备评测虚拟环境）：

```bash
cd agent-service
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q eval_tests
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 LLM_API_KEY="" python -m pytest -q tests/test_agent_regressions_from_audit.py
python -m jobagent_eval run --mode offline --workers 8

# 真实模型单次全量（标准 CLI，自带共享预算保护）：
python -m jobagent_eval run --mode standard --project-deepseek --judge \
  --calls 9000 --tokens 9000000

# 多轮用户模拟诊断：
cd .. && python scripts/eval_multiturn_generation.py \
  --source eval/runs/audit-after-fix/standard \
  --output eval/runs/audit-after-fix/multiturn-generation
```

## 七、结论边界与下一步建议

1. **可以确认的收益**：非生成能力（意图、工具参数、会话目标记忆、多阶段规划、端到端查岗回顾）在相同评测器、相同数据、相同模型下从 87.89% 提升到 97.89%（186/190），基线通过项零退化；简历“假称未收到”和岗位“软件开发”错误回退这两个 P0 根因已被彻底消除。
2. **暂不建议写进简历的表述**：当前 220 条已在排错中反复使用，不是独立盲测集；自我介绍单轮裁判波动较大、生成单轮通过率受裁判主观口径影响。正式对外写“提升 X%”前，建议另备未参与排错的留出集并重复 3 次评测。
3. **下一轮优先顺序建议**：
   - P0（新生成链路问题）：修复 `plan_mode="continue"` 定稿卡片未真正改写、而回复 `suggestions` 夸大改写且混入无 JD 匹配分的问题，让建议只描述“已写入卡片”的真实改动，再跑多轮模拟复测。
   - P1：继续收敛自我介绍逐字稿的自然度（减少占位和“学习/锻炼”式套话），使其稳定达到裁判 4 分“具体可用”。
   - P2：将检索评测切换到真实 Embedding（BGE-M3）以消除 `retrieval-027~030` 的固定字符向量环境限制，并在独立留出集上做正式对照。
