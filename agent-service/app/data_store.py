import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_settings
from .models import JobPosting


class LocalDataStore:
    def __init__(self) -> None:
        settings = get_settings()
        self.data_dir: Path = settings.data_path

    def load_jobs(self) -> list[JobPosting]:
        with (self.data_dir / "jobs.json").open("r", encoding="utf-8") as handle:
            return [JobPosting.model_validate(item) for item in json.load(handle)]

    def load_external_mock_jobs_raw(self) -> list[dict[str, Any]]:
        """Mock external JD listings (member B). Same shape as jobs.json rows + provider + optional url."""
        path = self.data_dir / "external_jobs_mock.json"
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []

    def load_interview_templates(self) -> dict[str, list[str]]:
        with (self.data_dir / "interview_templates.json").open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def load_interview_experiences_mock(self) -> list[dict[str, Any]]:
        path = self.data_dir / "interview_experiences_mock.json"
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []

    def load_interview_questions_mock(self) -> list[dict[str, Any]]:
        path = self.data_dir / "interview_questions_mock.json"
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []


@lru_cache(maxsize=1)
def get_data_store() -> LocalDataStore:
    return LocalDataStore()
