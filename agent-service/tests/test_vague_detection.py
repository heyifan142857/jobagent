"""Tests for vague content detection, enrichment, and recalibrated risk assessment."""

import pytest

from app.models import JobDescriptionAnalysis, ResumeVagueCheck, StructuredResume
from app.workflows.resume import (
    _detect_vague_heuristic,
    _enrich_vague_content,
    _claim_contradicts_corpus,
    _fact_check_risk_level,
)


class _FakeEngine:
    """Minimal NarrativeEngine stand-in: returns fixed text or executes fallback()."""

    def __init__(self, output: str | None = None):
        self._output = output

    def render(self, system_message, human_message, fallback):
        return self._output if self._output is not None else fallback()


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


# ── Enrichment safety contract ──


def _jd() -> JobDescriptionAnalysis:
    return JobDescriptionAnalysis(keywords=["Java", "Redis"])


def _vague(sentence: str, kind: str = "weak_verb", line_index: int = 0) -> ResumeVagueCheck:
    return ResumeVagueCheck(
        sentence=sentence,
        section="project",
        vaguenessType=kind,
        confidence=0.8,
        suggestionHint="补充具体动作和量化结果",
        lineIndex=line_index,
    )


def test_enrich_empty_checks_returns_empty(structured: StructuredResume):
    assert _enrich_vague_content(_FakeEngine(), [], structured, _jd(), "") == []


def test_enrich_leaves_original_intact_when_model_unavailable(structured: StructuredResume):
    checks = [_vague("参与了项目开发工作"), _vague("获得了奖学金", kind="missing_specifics", line_index=2)]
    result = _enrich_vague_content(_FakeEngine(), checks, structured, _jd(), "- 参与了项目开发工作")
    assert result == []


def test_enrich_filters_fabricated_unchanged_and_invalid_entries(structured: StructuredResume):
    checks = [
        _vague("参与了订单系统开发", line_index=1),
        _vague("协助测试接口", line_index=2),
        _vague("完成了后台页面", line_index=3),
    ]
    payload = (
        '{"items":['
        '{"index":0,"enriched":"设计并实现订单扣减接口，支撑峰值 QPS 8000","fabricatedDetails":[],"reason":"补充职责与指标"},'
        '{"index":1,"enriched":"独立设计自动化测试框架，覆盖率提升 40%","fabricatedDetails":["覆盖率提升 40%"],"reason":"含虚构数据"},'
        '{"index":2,"enriched":"完成了后台页面","fabricatedDetails":[],"reason":"未修改"},'
        '{"index":99,"enriched":"越界改写内容","fabricatedDetails":[],"reason":"无效索引"}'
        ']}'
    )
    result = _enrich_vague_content(_FakeEngine(payload), checks, structured, _jd(), "")

    assert len(result) == 1
    item = result[0]
    assert item.original == "参与了订单系统开发"
    assert item.enriched == "设计并实现订单扣减接口，支撑峰值 QPS 8000"
    assert item.fabricated_details == []
    assert item.line_index == 1
    assert item.enrichment_id.startswith("enrich_")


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
