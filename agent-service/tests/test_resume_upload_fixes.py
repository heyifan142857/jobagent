import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.resume_profile_infer import (
    infer_target_role_from_resume_text,
    infer_upload_target_role,
    normalize_target_role,
)
from app.domain_tools.resume import _split_tech_tokens, clean_skill_list, parse_resume_text
from types import SimpleNamespace


def test_frontend_resume_infers_frontend_role_not_backend():
    resume = """
    求职意向：前端开发工程师
    技能：React 18、TypeScript、Vue3、Webpack、CSS
    项目：校园活动平台 — 使用 React + Ant Design 完成组件化开发
    """
    structured = parse_resume_text(resume, {"name": "同学", "targetRole": "", "skills": [], "projects": []}, fast=True)
    role = infer_target_role_from_resume_text(resume, structured)
    assert "前端" in role
    assert "后端" not in role


def test_upload_prefers_resume_over_stale_context_backend():
    resume = """
    前端工程师
    熟悉 React 18、TypeScript、Next.js
    """
    structured = parse_resume_text(resume, {"name": "同学", "targetRole": "", "skills": [], "projects": []}, fast=True)
    context = SimpleNamespace(candidate={"targetRole": "后端工程师"})
    role = infer_upload_target_role(resume, structured, None, context.candidate)
    assert "前端" in role


def test_react18_not_split_into_bare_18():
    tokens = _split_tech_tokens("React 18, TypeScript, Webpack")
    assert "18" not in tokens
    assert any("react" in t.lower() for t in tokens)


def test_node_express_parenthetical_not_skill_placeholder():
    tokens = _split_tech_tokens("Node.js（Express）")
    assert not any("__SKILL" in t for t in tokens)
    assert "Node.js" in tokens
    assert "Express" in tokens


def test_clean_skill_list_drops_numeric_noise():
    cleaned = clean_skill_list(["React 18", "18", "TypeScript", "Vue 3"])
    lowered = [s.lower() for s in cleaned]
    assert "18" not in cleaned
    assert "react" in lowered or any("react" in s.lower() for s in cleaned)


def test_normalize_target_role_frontend_stack_not_forced_backend():
    role = normalize_target_role("React TypeScript 前端项目经验", fallback="")
    assert role == "前端开发工程师" or "前端" in role


def test_long_resume_line_does_not_become_search_query():
    resume = "前端开发 React 18 Tailwind CSS TypeScript 3年经验"
    role = normalize_target_role(resume, fallback="")
    assert len(role) <= 32
    assert "Tailwind" not in role or role == "前端开发工程师"


def test_tailwind_css_stays_single_skill():
    assert _split_tech_tokens("Tailwind CSS") == ["Tailwind CSS"]
    assert _split_tech_tokens("React, TypeScript, Tailwind CSS") == ["React", "TypeScript", "Tailwind CSS"]
    assert _split_tech_tokens("React TypeScript Tailwind CSS") == ["React", "TypeScript", "Tailwind CSS"]
    cleaned = clean_skill_list(["React", "Tailwind CSS", "TypeScript"])
    assert any("tailwind css" in s.lower() for s in cleaned)
    assert "CSS" not in [s for s in cleaned if s != "Tailwind CSS"]
