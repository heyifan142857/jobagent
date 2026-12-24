from __future__ import annotations


def normalize_skill(skill: str) -> str:
    try:
        from .scoring.normalize import normalize_skill as _normalize

        return _normalize(skill)
    except ImportError:
        return skill.strip().lower()
