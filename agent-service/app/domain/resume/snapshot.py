"""Active resume asset helpers applied to AgentContext."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...domain_tools.resume import clean_skill_list


@dataclass(frozen=True)
class ActiveResumeSnapshot:
    asset_id: int | None
    file_name: str | None
    rendered_markdown: str
    structured: dict[str, Any]

    @classmethod
    def from_asset_row(cls, row: dict[str, Any] | None) -> ActiveResumeSnapshot | None:
        if not row or not row.get("renderedMarkdown"):
            return None
        structured = row.get("structuredContent")
        return cls(
            asset_id=row.get("id"),
            file_name=row.get("fileName"),
            rendered_markdown=str(row["renderedMarkdown"]),
            structured=structured if isinstance(structured, dict) else {},
        )

    @property
    def skills(self) -> list[str]:
        return clean_skill_list(self.structured.get("skills") or [])


def apply_active_resume_to_context(context: Any, snapshot: ActiveResumeSnapshot) -> None:
    context.active_resume_asset_id = snapshot.asset_id
    context.resume_text = context.resume_text or snapshot.rendered_markdown
    if context.get_active_artifact("resume"):
        return
    context.add_artifact(
        kind="resume",
        title=snapshot.file_name or "Imported resume",
        file_name=snapshot.file_name,
        content=snapshot.rendered_markdown,
        structured=snapshot.structured,
        metadata={"source": "persisted_asset", "assetId": snapshot.asset_id},
        artifact_id=f"resume_{snapshot.asset_id}",
        active=True,
    )


def apply_resume_skills_to_candidate(context: Any, snapshot: ActiveResumeSnapshot | None) -> None:
    if not context.candidate or snapshot is None:
        return
    skills = snapshot.skills
    if not skills:
        return
    context.candidate = dict(context.candidate)
    context.candidate["skills"] = skills
