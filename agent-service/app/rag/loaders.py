from __future__ import annotations

import hashlib
import re
from pathlib import Path

from bs4 import BeautifulSoup

from .types import SourceDocument

_STRIP_TAGS = {
    "script",
    "style",
    "nav",
    "footer",
    "header",
    "noscript",
    "iframe",
    "svg",
    "form",
}


def load_creference_documents(root: Path, *, source_version: str = "") -> list[SourceDocument]:
    root = Path(root).resolve()
    if root.is_file():
        candidates = [root]
        base = root.parent
    else:
        candidates = sorted([*root.rglob("*.html"), *root.rglob("*.htm")])
        base = root

    documents: list[SourceDocument] = []
    for path in candidates:
        if not _is_c_reference_path(path, base):
            continue
        document = load_html_document(path, base=base, source_version=source_version)
        if document.text:
            documents.append(document)
    return documents


def load_html_document(path: Path, *, base: Path, source_version: str = "") -> SourceDocument:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    soup = BeautifulSoup(raw, "lxml")

    title = _extract_title(soup, path)
    for tag in _STRIP_TAGS:
        for el in soup.find_all(tag):
            el.decompose()
    for el in soup.find_all(class_=lambda value: _skip_class(value) if value else False):
        el.decompose()

    content = (
        soup.find("main")
        or soup.find("article")
        or soup.find("div", id="content")
        or soup.find("div", class_="mw-parser-output")
        or soup.find("body")
        or soup
    )
    text = content.get_text(separator="\n", strip=True)
    lines = [line.strip() for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)

    rel_path = path.resolve().relative_to(base.resolve()).as_posix()
    url = _cppreference_url_from_path(rel_path)
    doc_id = _stable_doc_id(rel_path, url)
    metadata = {
        "collection": "creference",
        "source": "cppreference",
        "source_version": source_version,
    }
    return SourceDocument(
        id=doc_id,
        title=title,
        text=text,
        url=url,
        path=rel_path,
        metadata={k: v for k, v in metadata.items() if v},
    )


def _extract_title(soup: BeautifulSoup, path: Path) -> str:
    heading = soup.find("h1")
    if heading:
        text = heading.get_text(" ", strip=True)
        if text:
            return text
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    return path.stem.replace("_", " ")


def _is_c_reference_path(path: Path, base: Path) -> bool:
    rel = path.resolve().relative_to(base.resolve()).as_posix().lower()
    rel = rel.replace("en.cppreference.com/", "")
    rel_with_slash = f"/{rel}"
    return (
        "/w/c/" in rel_with_slash
        or rel.startswith("w/c/")
        or rel == "reference/en/c.html"
        or rel.startswith("reference/en/c/")
    )


def _cppreference_url_from_path(rel_path: str) -> str:
    rel = rel_path.replace("\\", "/")
    if "en.cppreference.com/" in rel:
        rel = rel.split("en.cppreference.com/", 1)[1]
    if rel == "reference/en/c.html":
        return "https://en.cppreference.com/w/c"
    if rel.startswith("reference/en/c/"):
        rel = "w/c/" + rel.removeprefix("reference/en/c/")
    elif rel.startswith("reference/en/"):
        rel = "w/" + rel.removeprefix("reference/en/")
    if rel.endswith(".html") or rel.endswith(".htm"):
        rel = re.sub(r"\.html?$", "", rel)
    if not rel.startswith("w/"):
        marker = "/w/"
        if marker in rel:
            rel = rel.split(marker, 1)[1]
            rel = "w/" + rel
    return "https://en.cppreference.com/" + rel.lstrip("/")


def _skip_class(value: str | list[str]) -> bool:
    classes = value if isinstance(value, list) else str(value).split()
    skip = {"t-navbar", "toc", "sidebar", "navbox", "printfooter", "mw-editsection"}
    return any(cls in skip or cls.startswith("mw-") and cls != "mw-parser-output" for cls in classes)


def _stable_doc_id(path: str, url: str) -> str:
    digest = hashlib.sha256((url or path).encode("utf-8")).hexdigest()[:16]
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", path).strip("_")[:80]
    return f"cppref:{slug}:{digest}"
