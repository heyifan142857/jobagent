"""Tests for vague content detection, enrichment, and recalibrated risk assessment."""

import pytest

from app.models import StructuredResume
from app.workflows.resume import (
    _detect_vague_heuristic,
    _enrich_vague_heuristic,
    _claim_contradicts_corpus,
    _fact_check_risk_level,
)


@pytest.fixture
def structured() -> StructuredResume:
    return StructuredResume(
        headline="",
        summary="",
        skills=["Python", "Java", "Docker", "MySQL"],
        education=[],
        projects=[],
        experience=[],
        internships=[],
    )


# ── Heuristic vague detection ──


def test_detect_weak_verb(structured: StructuredResume):
    """Should detect weak verbs like '参与'/'协助'."""
    results = _detect_vague_heuristic(
        "- 配合测试人员完成功能验证\n- 设计并实现了用户认证系统，将响应时间降低40%",
        structured,
    )
    weak_verb_items = [r for r in results if r["vaguenessType"] == "weak_verb"]
    assert len(weak_verb_items) >= 1
    # The second bullet has a strong verb + metric, should NOT be flagged
    strong_flagged = [r for r in results if "设计并实现了" in r.get("sentence", "")]
    assert len(strong_flagged) == 0


def test_detect_cliche_self_assessment(structured: StructuredResume):
    """Should detect cliché self-assessments."""
    results = _detect_vague_heuristic(
        "工作认真负责，学习能力强，团队合作精神",
        structured,
    )
    cliche_items = [r for r in results if r["vaguenessType"] == "cliche_self_assessment"]
    assert len(cliche_items) >= 1


def test_detect_generic_project(structured: StructuredResume):
    """Should detect generic project descriptions like '完成了CRUD功能'."""
    results = _detect_vague_heuristic(
        "- 完成了CRUD功能开发\n- 参与了需求分析",
        structured,
    )
    generic_items = [r for r in results if r["vaguenessType"] == "generic_project"]
    assert len(generic_items) >= 1


def test_detect_missing_specifics(structured: StructuredResume):
    """Should detect missing specifics like '获得过奖学金'."""
    results = _detect_vague_heuristic(
        "成绩良好，获得过奖学金，参加过一些比赛",
        structured,
    )
    missing_items = [r for r in results if r["vaguenessType"] == "missing_specifics"]
    assert len(missing_items) >= 1


def test_not_flag_strong_content(structured: StructuredResume):
    """Strong, metric-backed content should NOT be flagged as vague."""
    results = _detect_vague_heuristic(
        "- 设计并实现缓存策略，将响应时间从200ms降低至45ms",
        structured,
    )
    # None of the results should flag this as weak_verb
    weak_flags = [r for r in results if r["vaguenessType"] == "weak_verb"]
    assert len(weak_flags) == 0


def test_detect_qualitative_only_improvement(structured: StructuredResume):
    """Should detect no_metric type for qualitative-only improvement statements."""
    results = _detect_vague_heuristic(
        "- 优化了数据库查询，提高了系统稳定性，增强了安全性",
        structured,
    )
    no_metric = [r for r in results if r["vaguenessType"] == "no_metric"]
    assert len(no_metric) >= 1


def test_max_eight_results(structured: StructuredResume):
    """Heuristic detection should cap at 8 results."""
    # Generate a lot of vague content
    markdown = "\n".join([
        "- 参与了项目开发工作",
        "- 协助完成测试任务",
        "- 负责日常维护",
        "- 完成了前端页面",
        "- 编写了接口",
        "- 参与了需求分析",
        "- 工作认真负责，学习能力强",
        "- 获得过奖学金",
        "- 参加了社团活动",
        "- 了解 Spring Boot 框架",
    ])
    results = _detect_vague_heuristic(markdown, structured)
    assert len(results) <= 8


# ── Heuristic enrichment fallback ──


def test_enrich_weak_verb_heuristic(structured: StructuredResume):
    """Heuristic enrichment should replace weak verbs."""
    result = _enrich_vague_heuristic(
        {"sentence": "参与了项目开发工作", "vaguenessType": "weak_verb", "suggestionHint": ""},
        structured,
        None,  # jd not needed for heuristic
    )
    assert "参与" not in result.get("enriched", "")
    assert len(result.get("fabricatedDetails", [])) == 0  # No fabrication in heuristic


def test_enrich_non_weak_verb_heuristic(structured: StructuredResume):
    """Heuristic enrichment for non-weak_verb types returns placeholder."""
    result = _enrich_vague_heuristic(
        {"sentence": "获得了奖学金", "vaguenessType": "missing_specifics", "suggestionHint": ""},
        structured,
        None,
    )
    # Should keep the original sentence (can't fabricate without LLM)
    assert "获得了奖学金" in result.get("enriched", "")


# ── Recalibrated risk assessment ──


def test_risk_high_on_tech_contradiction():
    """HIGH risk when optimized says Python but original says Java."""
    claim = {"type": "technology", "value": "Python"}
    corpus = "使用 Java 开发后端服务"
    assert _claim_contradicts_corpus(claim, corpus) is True


def test_risk_medium_for_new_tech_without_contradiction():
    """MEDIUM risk when adding tech not in original (no contradiction)."""
    claim = {"type": "technology", "value": "Spring Boot"}
    corpus = "开发后端服务，处理用户请求"
    assert _claim_contradicts_corpus(claim, corpus) is False


def test_risk_medium_for_fabricated_metric():
    """MEDIUM risk for fabricated metric without contradictory numbers."""
    unverified = [{"type": "metric", "value": "50%"}]
    corpus = "优化了数据库查询性能"
    risk = _fact_check_risk_level(unverified, [], corpus)
    assert risk == "medium"


def test_risk_high_for_contradictory_metric():
    """HIGH risk when metric is order-of-magnitude different from original."""
    claim = {"type": "metric", "value": "10000 QPS"}
    corpus = "系统QPS约为100"
    assert _claim_contradicts_corpus(claim, corpus) is True


def test_risk_high_on_qualitative_contradiction():
    """HIGH risk when optimized uses opposite qualitative terms."""
    claim = {"type": "qualitative", "value": "主导架构设计"}
    corpus = "参与协助架构设计工作"
    assert _claim_contradicts_corpus(claim, corpus) is True


def test_risk_medium_for_empty_unverified():
    """LOW risk when there are no unverified claims."""
    risk = _fact_check_risk_level([], [], "")
    assert risk == "low"


def test_risk_medium_for_mixed_unverified():
    """Multiple unverified claims without contradiction → MEDIUM."""
    unverified = [
        {"type": "technology", "value": "Redis"},
        {"type": "technology", "value": "Docker"},
    ]
    corpus = "开发后端服务"
    risk = _fact_check_risk_level(unverified, [], corpus)
    assert risk == "medium"
