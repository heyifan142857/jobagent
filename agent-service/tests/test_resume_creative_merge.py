from __future__ import annotations

import json

from app.models import ResumeClarification, ResumeRequest
from app.tools import ResumeOutline
from app.workflows import resume
from app.workflows.resume.clarification import (
    _apply_clarifications,
    is_creative_clarification,
    merge_bullet_with_answer,
)
from app.domain_tools.resume import ProjectEntry
from app.models import StructuredResume


def test_merge_bullet_with_answer_keeps_original_and_user_detail():
    merged = merge_bullet_with_answer(
        "负责订单系统的接口开发工作，参与需求评审与联调。",
        "独立设计并上线 18 个核心接口",
    )
    assert "负责订单系统的接口开发工作" in merged
    assert "参与需求评审与联调" in merged
    assert "独立设计并上线 18 个核心接口" in merged
    assert merged.startswith("负责订单系统的接口开发工作")


def test_apply_clarifications_merges_into_anchor_bullet_not_raw_append():
    structured = StructuredResume(
        headline="张三",
        summary="",
        skills=["Java"],
        education=[],
        projects=["订单系统"],
        experience=[],
        internships=[],
    )
    outline = ResumeOutline(
        title="张三",
        gender=None,
        birth_date=None,
        homepage=None,
        education=[],
        skills=[],
        internships=[],
        projects=[
            ProjectEntry(
                name="订单系统",
                bullets=["负责订单系统的接口开发，使用 MySQL 存储数据。", "参与联调。"],
            )
        ],
    )
    updated, updated_outline, _evidence, mods = _apply_clarifications(
        structured,
        outline,
        [
            ResumeClarification(
                questionId="q1",
                field="results",
                answer="接口平均耗时从 120ms 降至 40ms",
                projectKey="outline:0",
                projectIndex=0,
                projectName="订单系统",
                originalText="负责订单系统的接口开发，使用 MySQL 存储数据。",
            )
        ],
    )
    bullets = updated_outline.projects[0].bullets
    assert len(bullets) == 2
    assert "负责订单系统的接口开发" in bullets[0]
    assert "120ms 降至 40ms" in bullets[0]
    assert all(b != "接口平均耗时从 120ms 降至 40ms" for b in bullets)
    assert any("120ms" in line for line in updated.projects)


def test_creative_intent_from_natural_language_and_flag():
    c1 = ResumeClarification(questionId="q1", field="results", answer="你帮我编一个合理的性能指标")
    assert is_creative_clarification(c1)
    c2 = ResumeClarification(questionId="q1", field="results", answer="往缓存命中率方向写", creative=True)
    assert is_creative_clarification(c2)


class RewriteEngine:
    mode = "llm"

    def __init__(self, rewrite_text: str) -> None:
        self.rewrite_text = rewrite_text

    def warnings(self):
        return []

    def render(self, system_message, human_message, fallback):
        if "简历改写 Agent" in system_message:
            lines = [
                line for line in human_message.splitlines()
                if line[:1].isdigit() and ". " in line
            ]
            payload_items = []
            for line in lines:
                idx_str, text = line.split(". ", 1)
                idx = int(idx_str)
                payload_items.append(
                    {"index": idx, "text": self.rewrite_text if "负责商品详情接口开发" in text else text}
                )
            return json.dumps({"items": payload_items}, ensure_ascii=False)
        if "简历声明核验员" in system_message:
            return '{"items":[]}'
        if "润色 Agent" in system_message:
            return human_message.split("待润色 Markdown：\n", 1)[-1]
        return fallback()


def _run_with_rewrite(monkeypatch, rewrite_text, clarifications):
    monkeypatch.setattr(
        resume.draft,
        "NarrativeEngine",
        lambda *a, **kw: RewriteEngine(rewrite_text),
    )
    monkeypatch.setattr(
        resume.rendering,
        "NarrativeEngine",
        lambda *a, **kw: RewriteEngine(rewrite_text),
    )
    req = ResumeRequest(
        candidate={"name": "李四", "targetRole": "后端开发工程师"},
        targetJobId="job-002",
        structuredResumeEdited=True,
        resumeText="## 项目经历\n### 订单系统\n- 负责商品详情接口开发，使用 Redis 缓存商品信息。",
        structuredResume={
            "headline": "李四",
            "summary": "",
            "skills": ["Java"],
            "education": [],
            "projects": ["订单系统", "负责商品详情接口开发，使用 Redis 缓存商品信息。"],
            "experience": [],
            "internships": [],
        },
        planMode="continue",
        autoReview=True,
        clarifications=clarifications,
    )
    return resume.run_resume(req)


def test_default_mode_still_filters_unrequested_invented_metric(monkeypatch):
    result = _run_with_rewrite(
        monkeypatch,
        "负责商品详情接口开发，缓存命中率提升至 99%，耗时从 120ms 降至 40ms。",
        [
            ResumeClarification(
                questionId="q1",
                field="results",
                answer="耗时从 120ms 降至 40ms",
                projectIndex=0,
                projectName="订单系统",
                originalText="负责商品详情接口开发，使用 Redis 缓存商品信息。",
            )
        ],
    )
    assert result.optimized_resume is not None
    assert "99%" not in result.optimized_resume.markdown
    assert "40ms" in result.optimized_resume.markdown


def test_creative_mode_keeps_ai_authored_details_and_skips_fact_guard_deletion(monkeypatch):
    result = _run_with_rewrite(
        monkeypatch,
        "负责商品详情接口开发，使用 Redis 缓存，缓存命中率提升至 95%，平均耗时降至 12ms。",
        [
            ResumeClarification(
                questionId="q1",
                field="results",
                answer="你帮我编一个合理的缓存指标",
                projectIndex=0,
                projectName="订单系统",
                originalText="负责商品详情接口开发，使用 Redis 缓存商品信息。",
                creative=True,
            )
        ],
    )
    assert result.status == "completed"
    assert result.optimized_resume is not None
    md = result.optimized_resume.markdown
    assert "95%" in md
    assert "12ms" in md
    assert "你帮我编" not in md
    assert any("创作补写" in check for check in result.quality_checks)
