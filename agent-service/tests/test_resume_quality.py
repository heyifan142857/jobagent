import json
from types import SimpleNamespace

import pytest

from app.models import ResumeClarification, ResumeRequest, StructuredResume
from app.workflows import resume
from app.workflows.resume_quality import audit_draft, review_source


def engine_for(*responses):
    responses = iter(responses)
    return SimpleNamespace(mode="test", render=lambda **kw: json.dumps(next(responses), ensure_ascii=False))


def test_language_edits_require_anchor_token_preservation_and_independent_approval():
    source = StructuredResume(headline="张三", summary="维护财务报标。", projects=["协助完成对账", "耗时约 28 ms"])
    report = {"issues": [
        dict(key=key, original=before, replacement=after, kind="language", reason="校对")
        for key, before, after in [
            ("summary:0", source.summary, "维护财务报表。"),
            ("headline:0", "不是原文", "李四"),
            ("projects:0", source.projects[0], "主导完成对账"),
            ("projects:1", source.projects[1], "耗时约 12 ms"),
        ]
    ]}
    engine = engine_for(report, {"equivalent": ["summary:0", "headline:0", "projects:1"]})
    review = review_source(engine, source, source.summary, [], True)
    assert review.resume.summary == "维护财务报表。"
    assert source.summary == "维护财务报标。"
    assert review.resume.projects == source.projects
    assert review.resume.headline == source.headline
    assert len(review.changes) == 1


def test_malformed_report_and_offline_fail_without_modification():
    source = StructuredResume(headline="李四", summary="维护财务报标。")
    for engine in [engine_for({"issues": "错误"}), SimpleNamespace(mode="heuristic")]:
        result = review_source(engine, source, "", [], True)
        assert result.resume == source and not result.questions and result.warnings


def test_project_specific_confirmation_rejects_stale_answers():
    text = "估计处理了上千条数据"
    source = StructuredResume(headline="李四", summary="", projects=[text, text])
    engine = engine_for({"issues": [dict(key="projects:1", original=text, kind="uncertain",
                                         reason="缺乏测量依据", question="实际处理量是多少？")]})
    question = review_source(engine, source, text, [], True).questions[0]
    answer = ResumeClarification(questionId=question.id, field="fact", projectKey=question.project_key,
                                 originalText=text, answer="导入记录共 857 条")
    offline = SimpleNamespace(mode="heuristic")
    assert review_source(offline, source, text, [answer], False).resume.projects == [text, answer.answer]
    with pytest.raises(ValueError):
        review_source(offline, source, text, [answer.model_copy(update={"project_key": "projects:0"})], False)


def test_semantic_audit_checks_line_and_quote_before_blocking():
    markdown = "## 经历\n- 主导数据迁移\n- 协助测试"
    report = {"violations": [
        dict(line=1, quote="主导", reason="职责升级", evidence="协助数据迁移"),
        dict(line=2, quote="主导", reason="错误定位"),
        dict(line=33, quote="伪造", reason="越界"),
    ]}
    findings = audit_draft(engine_for(report), markdown, "协助数据迁移", [])
    assert len(findings) == 1
    assert findings[0].bullet_index == 1 and not findings[0].passed


@pytest.mark.parametrize("mode", ["chat", "preview"])
def test_semantic_questions_share_workflow_and_confirmed_answers(monkeypatch, mode):
    original = "独立开发整个支付平台"
    corrected = "协助开发支付页面"
    audited = []

    class TestEngine:
        mode = "test"

        def warnings(self):
            return []

        def render(self, system_message, human_message, fallback):
            if "简历语义校对员" in system_message:
                return json.dumps({"issues": [dict(key="summary:0", kind="conflict", original=original,
                    question="支付平台中你具体做了什么？", guide="说明负责的页面", reason="职责描述冲突")]})
            if "简历事实审计员" in system_message:
                data = json.loads(human_message)
                audited.append(data)
                return json.dumps({"violations": []})
            return fallback()

    monkeypatch.setattr(resume.draft, "NarrativeEngine", TestEngine)
    request = ResumeRequest(candidate={"name": "李四", "targetRole": "前端开发工程师"},
                            targetJobId="job-002", structuredResumeEdited=True, resumeText=original,
                            structuredResume=dict(headline="李四", summary=original, projects=["支付平台"]),
                            planMode=mode, autoReview=True)
    preview = resume.run_resume(request)
    question = preview.needs_user_input[0]
    assert question.fields == ["fact"] and question.answer_options == [original]
    assert question.follow_up_prompts == ["说明负责的页面"]
    answer = ResumeClarification(questionId=question.id, field="fact", answer=corrected,
                                 projectKey=question.project_key, originalText=question.anchor_text)
    result = resume.run_resume(request.model_copy(update={"plan_mode": "continue", "clarifications": [answer]}))
    assert result.structured_resume.summary == corrected
    assert result.status == "completed"
    assert audited[0]["source"] == original
    assert audited[0]["confirmations"][0]["answer"] == corrected


def test_scoped_edit_does_not_change_identical_bullet_in_another_project():
    draft = "### 甲\n- 调试接口\n### 乙\n- 调试接口"
    assert resume._edit_line(draft, 3, "调试接口", "协助联调") == "### 甲\n- 调试接口\n### 乙\n- 协助联调"
    assert resume._edit_line(draft, 99, "调试接口", "协助联调") == draft


def test_offline_does_not_infer_experience_from_technology_names(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm.get_settings(), 'llm_api_key', '')
    request = ResumeRequest(
        candidate={"name": "李四", "targetRole": "后端工程师"},
        structuredResumeEdited=True, targetJobId="job-002", planMode="continue", autoReview=True,
        structuredResume=dict(headline="李四", summary="后端开发", skills=["Redis"],
                              projects=["阅读工具", "工作内容", "协助记录 Redis 查询 QPS。"]),
    )
    result = resume.run_resume(request)
    assert "秒杀" not in result.optimized_resume.markdown
    assert "相关实践经验" not in result.optimized_resume.markdown
    assert any("仅执行规则校验" in warning for warning in result.warnings)


def test_semantic_audit_blocks_cross_project_transfer_in_delivered_resume(monkeypatch):
    source = "甲系统：协助验收。乙系统：主导发布。"
    wrong = "主导甲系统发布。"

    class AuditEngine:
        mode = "test"

        def warnings(self):
            return []

        def render(self, system_message, human_message, fallback):
            if "简历语义校对员" in system_message:
                return '{"issues":[]}'
            if "简历个人简介写作" in system_message:
                return wrong
            if "简历事实审计员" in system_message:
                draft = json.loads(human_message)["draft"]
                index = next(int(i) for i, line in draft.items() if wrong in line)
                return json.dumps({"violations": [dict(line=index, quote=wrong,
                    reason="甲乙系统的角色归属不一致", evidence="甲系统：协助验收。")]})
            return fallback()

    monkeypatch.setattr(resume.draft, "NarrativeEngine", AuditEngine)
    monkeypatch.setattr(resume.rendering, "NarrativeEngine", AuditEngine)
    result = resume.run_resume(ResumeRequest(
        candidate={"name": "李四", "targetRole": "后端工程师"},
        structuredResumeEdited=True, targetJobId="job-002", planMode="continue", autoReview=True,
        resumeText=source, structuredResume=dict(headline="李四", summary=source, projects=["甲系统", "乙系统"]),
    ))
    assert wrong not in result.optimized_resume.markdown
    assert any(check.optimized_sentence == wrong and not check.passed for check in result.fact_checks)
