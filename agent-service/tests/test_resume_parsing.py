from pathlib import Path

from app.domain_tools.resume import (
    _build_heuristic_resume_outline,
    _filter_outline_traits,
)
from app.llm import NarrativeEngine
from app.models import CandidateProfile, ResumeReviewDecision
from app.workflows.resume import _apply_review_decisions


def _candidate() -> CandidateProfile:
    return CandidateProfile(name="同学", targetRole="后端工程师")


def test_sloppy_resume_markdown_keeps_sections_separate() -> None:
    text = (Path(__file__).resolve().parents[2] / "example/resume-flawed-3-sloppy.md").read_text(encoding="utf-8")

    outline = _filter_outline_traits(_build_heuristic_resume_outline(text, _candidate()))

    assert [project.name for project in outline.projects] == [
        "一个仿小红书的后端(课程作业)",
        "垃圾回收APP(大作业)",
        "秒杀系统(跟着B站教程做的)",
    ]
    assert outline.internships
    assert outline.internships[0].title == "智云科技有限公司 — Java(实习)"

    skill_names = {skill.name for skill in outline.skills}
    assert {"Java", "Spring", "MySQL", "Redis", "Linux", "Git", "Docker", "MQ"}.issubset(skill_names)
    assert "工作" not in skill_names
    assert "实习经历" not in skill_names
    assert "add" not in skill_names
    assert "commit" not in skill_names
    assert "救命,有没有人要啊" not in {project.name for project in outline.projects}


def test_project_bullets_are_not_promoted_to_project_titles() -> None:
    text = """# 张三 - 后端工程师

## 项目

### 订单系统

- 使用 Spring Boot 开发订单接口
- MySQL 存储订单数据

## 校招投递记录

- A 公司：简历挂
"""

    outline = _build_heuristic_resume_outline(text, _candidate())

    assert len(outline.projects) == 1
    assert outline.projects[0].name == "订单系统"
    assert outline.projects[0].bullets == [
        "使用 Spring Boot 开发订单接口",
        "MySQL 存储订单数据",
    ]


def test_finalize_accepts_enrichment_by_replacing_original_sentence() -> None:
    draft_state = {
        "structured": {
            "headline": "同学 - 后端工程师",
            "summary": "",
            "skills": ["Java"],
            "education": [],
            "projects": ["参与项目开发"],
            "experience": [],
            "internships": [],
        },
        "jd": {
            "requiredSkills": [],
            "bonusSkills": [],
            "keywords": [],
            "responsibilities": [],
        },
        "title": "同学 - 后端工程师",
        "raw_sections": ["# 同学 - 后端工程师", "", "## 项目", "- 参与项目开发"],
        "modifications": [],
        "review_items": [
            {
                "id": "enrich_1",
                "section": "project",
                "originalSentence": "参与项目开发",
                "suggestedSentence": "基于 Java 完成项目核心接口开发。",
                "reason": "丰富化",
                "status": "pending_review",
                "evidence": [],
                "riskLevel": "medium",
                "reviewType": "enrichment",
                "index": 3,
            }
        ],
    }

    optimized, _, _, _ = _apply_review_decisions(
        NarrativeEngine(),
        draft_state,
        [ResumeReviewDecision(itemId="enrich_1", decision="accept")],
        [],
    )

    assert "基于 Java 完成项目核心接口开发。" in optimized.markdown
    assert "参与项目开发" not in optimized.markdown
