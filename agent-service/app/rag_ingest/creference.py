from __future__ import annotations

import argparse
from pathlib import Path

from ..config import Settings, get_settings
from ..rag.loaders import load_creference_documents
from .common import IngestSpec, PreparedSource, prepare_archive_input, run_ingest

DEFAULT_RELEASE_API = "https://api.github.com/repos/PeterFeicht/cppreference-doc/releases/latest"


def main() -> None:
    run_ingest(CREFERENCE)


def _prepare_creference_source(args: argparse.Namespace, tmp_dir: Path, _settings: Settings) -> PreparedSource:
    return prepare_archive_input(
        input_path=args.input,
        archive_url=args.archive_url,
        tmp_dir=tmp_dir,
        default_archive_url=_latest_html_book_archive_url,
        archive_prefix="creference-archive",
    )


def _load_creference(root: Path, source_version: str) -> list:
    return load_creference_documents(root, source_version=source_version)


def _latest_html_book_archive_url() -> str:
    import httpx

    settings = get_settings()
    token = (settings.github_token or settings.gh_token or "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        response = client.get(DEFAULT_RELEASE_API, headers=headers)
        if response.status_code == 403 and "rate limit" in response.text.lower() and not token:
            raise SystemExit(
                "GitHub API rate limit exceeded. Set GITHUB_TOKEN or GH_TOKEN in agent-service/.env, "
                "or pass --archive-url with a direct html-book archive URL."
            )
        response.raise_for_status()
        release = response.json()
    assets = release.get("assets") or []
    for suffix in (".zip", ".tar.xz"):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if name.startswith("html-book-") and name.endswith(suffix) and url:
                return url
    raise SystemExit("Could not find html-book archive in latest cppreference-doc release.")


CREFERENCE = IngestSpec(
    collection="creference",
    description="cppreference C reference pages.",
    topics=("C", "stdlib", "reference"),
    source="cppreference",
    source_type="github_release",
    source_url="https://github.com/PeterFeicht/cppreference-doc",
    default_ref="latest",
    prepare_source=_prepare_creference_source,
    load_documents=_load_creference,
)


if __name__ == "__main__":
    main()

