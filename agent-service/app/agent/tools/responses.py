from __future__ import annotations

import re
from typing import Any


def _response_match_jobs(result: Any, label: str) -> str:
    if isinstance(result, dict) and "matches" in result:
        matches = result["matches"]
        if matches:
            max_score = max(int(m.get("score") or 0) for m in matches)
            lines = [f"为你找到 {len(matches)} 个岗位："]
            if max_score < 50:
                lines.append("匹配分整体偏低，但仍列出最相关结果供参考：")
            for match in matches[:12]:
                lines.append(f"- {match.get('summary', '推荐岗位')}（匹配分 {match.get('score', 0)}）")
            if len(matches) > 12:
                lines.append(f"- … 共 {len(matches)} 个岗位，其余见对话卡片或匹配页")
            return "\n".join(lines)
        return "本次未检索到岗位，可换关键词重试或说出更具体的岗位名称。"
    return f"{label}已有结果。如需别的帮助请直接说。"


def _final_card_bullets(markdown: str, limit: int = 3) -> list[str]:
    selected: list[str] = []

    def _push(text: str) -> bool:
        body = re.sub(r"^[-*+]\s+", "", text.strip()).strip()
        if not body or body.startswith("###"):
            return False
        if re.fullmatch(r"\*\*[^*]+\*\*[：:]?", body):
            return False
        if body and body not in selected:
            selected.append(body)
        return len(selected) >= limit

    in_project = False
    fallback_plain: list[str] = []
    for line in (markdown or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("## "):
            if in_project and selected:
                return selected[:limit]
            in_project = "项目" in s or "经历" in s
            continue
        if s.startswith("#"):
            continue
        if in_project:
            m = re.match(r"^[-*+]\s+(\S.*)$", s)
            if m:
                content = re.sub(r"\*\*[^*]*\*\*[：:]?", "", m.group(1)).strip()
                if len(content) >= 2:
                    if _push(s):
                        return selected[:limit]
            else:
                if _push(s):
                    return selected[:limit]
        elif not selected and not re.match(r"^[-*+]\s+\*\*[^*]+\*\*[：:]?\s*$", s):
            if _push(s):
                return selected[:limit]
    return selected[:limit]


def _verified_modification_pairs(result: dict[str, Any], final_md: str) -> list[tuple[str, str]]:
    norm_md = re.sub(r"[\s\-*+>#]+", "", final_md)
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in result.get("modifications") or []:
        if not isinstance(m, dict):
            continue
        orig = str(m.get("original") or "").strip()
        opt = str(m.get("optimized") or "").strip()
        if (
            not orig
            or not opt
            or orig.strip("：: ") in ("工作内容", "项目内容", "项目描述", "职责描述", "技术栈")
        ):
            continue
        norm_o = re.sub(r"[\s\-*+>#]+", "", orig)
        norm_p = re.sub(r"[\s\-*+>#]+", "", opt)
        if not norm_o or norm_o == norm_p or norm_p not in norm_md or opt in seen:
            continue
        seen.add(opt)
        pairs.append((orig[:90], opt[:90]))
    return pairs


def _response_generate_resume(result: Any, label: str) -> str:
    if not isinstance(result, dict):
        return "简历优化已处理。"
    if result.get("status") == "needs_input":
        lines = ["我已先核对原文事实并整理了这版简历的优化方向，不会把未确认的信息写成既定事实。"]
        suggestions = result.get("suggestions") or result.get("optimizationPlan") or []
        for item in [str(s).strip() for s in suggestions if str(s).strip()][:3]:
            lines.append(f"- {item}")
        questions = [
            str(q.get("question") or q.get("message") or "").strip()
            for q in (result.get("needsUserInput") or [])
            if isinstance(q, dict) and (q.get("question") or q.get("message"))
        ]
        if questions:
            lines.append("以下细节想请你确认（可在下方卡片选择或补充，也可跳过）：")
            for idx, question in enumerate(questions[:3], 1):
                lines.append(f"{idx}. {question}")
        return "\n".join(lines)

    optimized_obj = result.get("optimizedResume") if isinstance(result.get("optimizedResume"), dict) else {}
    optimized_md = str(optimized_obj.get("markdown") or "").strip()
    if not optimized_md:
        preview = (
            result.get("reviewPreviewResume") if isinstance(result.get("reviewPreviewResume"), dict) else {}
        )
        optimized_md = str(preview.get("markdown") or "").strip()

    lines = ["以下为当前优化说明与简历版本内容，与下方简历卡保持一致："]
    pairs = _verified_modification_pairs(result, optimized_md)
    if pairs:
        lines.append(f"本次实际写入的修改（共 {len(pairs)} 处，展示前 {min(3, len(pairs))} 项）：")
        for orig, opt in pairs[:3]:
            lines.append(f"- 原表述：「{orig}」 → 优化后：「{opt}」")
    bullets = _final_card_bullets(optimized_md, 3)
    if bullets:
        lines.append("简历卡中当前的表述：")
        for b in bullets:
            lines.append(f"- {b}")

    # Analyze gaps in the text itself (explicitly marked as suggestions not yet written).
    project_text = "\n".join(bullets)
    headings = [
        m.group(1).strip()
        for m in (re.match(r"^#{3,6}\s+(.+)$", ln.strip()) for ln in optimized_md.splitlines())
        if m and not m.group(1).strip().startswith(("工作", "职责", "技术", "成果"))
    ]
    proj_label = headings[0] if headings else "当前重点经历"
    gaps: list[str] = []
    first_bullet = bullets[0][:24] if bullets else proj_label
    if len(project_text) < 90:
        gaps.append(
            f"细分职责与产出：当前对「{proj_label}」仅写到「{first_bullet}」，未展开具体承担了哪些子模块或交付环节。"
        )
    if not re.search(r"\d", project_text):
        gaps.append(f"「{proj_label}」的可核验结果：原文没有数字、规模或验收指标，如有真实数据可补。")
    gaps.append(
        f"「{proj_label}」的过程与佐证方式：原文未说明实际使用的流程、工具或成果载体（如验收记录、演示、仓库），仅可在真实用过时补充。"
    )
    lines.append(
        f"基于以上缺口对「{proj_label}」的具体分析（以下为补充建议，未写入简历卡，需你确认属实后再加）："
    )
    for g in gaps[:3]:
        lines.append(f"- {g}")
    lines.append("可直接在卡片或对话中补充上述真实细节，或指定想精简、突出的部分。")
    return "\n".join(lines)


def _response_start_interview(result: Any, label: str) -> str:
    return (
        "模拟面试第一问已生成。请在下框直接作答第一题；听题后也可先回复「准备好了」再开始。"
        "在**本对话里继续输入**即可追问（与面试专页同一套逻辑）；或打开「模拟面试」专页作答。"
        "需要离开时在本对话发送「退出面试」。"
    )
