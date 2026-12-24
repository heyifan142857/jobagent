from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from .common import PreparedSource, extract_archive, suffix_from_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GitHubRepoSource:
    repo: str
    default_ref: str


def prepare_github_repo_source(source: GitHubRepoSource):
    def _prepare(args: argparse.Namespace, tmp_dir: Path, settings: Settings) -> PreparedSource:
        if args.input:
            path = Path(str(args.input)).expanduser().resolve()
            if not path.exists():
                raise SystemExit(f"Input path not found: {path}")
            if path.is_dir():
                return PreparedSource(path, source_version=str(args.source_version or ""))
            return PreparedSource(extract_archive(path, tmp_dir / "archive"), source_version=str(args.source_version or ""))

        ref = str(args.ref or source.default_ref).strip() or source.default_ref
        url = str(args.archive_url or "").strip()
        if not url:
            archive_path = download_github_archive(source.repo, ref, tmp_dir, settings=settings)
        else:
            archive_path = download_url(url, tmp_dir / "github-archive")
        return PreparedSource(extract_archive(archive_path, tmp_dir / "archive"), source_version=ref, document_version=ref)

    return _prepare


def download_github_archive(
    repo: str,
    ref: str,
    tmp_dir: Path,
    *,
    settings: Settings,
    client_factory: Any = httpx.Client,
) -> Path:
    token = (settings.github_token or settings.gh_token or "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    api_url = f"https://api.github.com/repos/{repo}/zipball/{ref}"
    fallback_url = f"https://github.com/{repo}/archive/{ref}.zip"
    target = tmp_dir / "github-archive.zip"

    try:
        logger.info("rag_ingest.github.download api=%s repo=%s ref=%s token=%s", api_url, repo, ref, bool(token))
        with client_factory(timeout=60.0, follow_redirects=True) as client:
            response = client.get(api_url, headers=headers)
            response.raise_for_status()
            target.write_bytes(response.content)
            return target
    except Exception as exc:
        logger.warning("rag_ingest.github.api_download_failed repo=%s ref=%s error=%s", repo, ref, exc)
        return download_url(fallback_url, target)


def download_url(url: str, target: Path) -> Path:
    logger.info("rag_ingest.download url=%s", url)
    target = target.with_suffix(suffix_from_url(url))
    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as response:
        response.raise_for_status()
        with target.open("wb") as fh:
            for chunk in response.iter_bytes():
                fh.write(chunk)
    return target
