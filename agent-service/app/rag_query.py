"""Direct ChromaDB query REPL — bypasses backend API.

Usage:
    python -m app.rag_query                # interactive mode
    python -m app.rag_query "malloc 是什么"  # one-shot query
"""

from __future__ import annotations

import sys
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

from app.rag.store import ChromaKnowledgeStore
from app.config import get_settings


def _fmt_score(score: float) -> str:
    if score >= 0.8:
        return f"\033[32m{score:.3f}\033[0m"   # green
    if score >= 0.6:
        return f"\033[33m{score:.3f}\033[0m"   # yellow
    return f"\033[31m{score:.3f}\033[0m"        # red


def _format_snippet(text: str, display_lines: int | None = 3) -> str:
    clean = text.replace('\u200e', '').replace('\u200f', '')
    if display_lines is None:
        return clean.replace('\n', ' ')
    lines = clean.split('\n')
    if len(lines) <= 1:
        return clean[:300]
    joined = ' │ '.join(line.strip() for line in lines[:display_lines])
    return joined


def _display_label(lines: int | None) -> str:
    if lines is None:
        return "full"
    return f"{lines} lines"


def show_collections(store: ChromaKnowledgeStore) -> None:
    cols = store.list_collections()
    print(f"\n  {'COLLECTION':<38} {'DOCS':>6}")
    print("  " + "-" * 46)
    for c in cols:
        print(f"  {c['name']:<38} {c['documentCount']:>6}")
    print()


def do_query(
    store: ChromaKnowledgeStore,
    settings: Any,
    text: str,
    *,
    collection: str | None = None,
    top_k: int = 5,
    min_score: float = 0.0,
    display_lines: int | None = 3,
) -> None:
    from app.rag.embeddings import SiliconFlowEmbeddingProvider

    provider = SiliconFlowEmbeddingProvider(settings)
    embedding = provider.embed_query(text)
    query_collections: list[str]
    if collection:
        query_collections = [collection]
    else:
        query_collections = [c["name"] for c in store.list_collections()]

    print(f"\n  Query : {text}")
    print(f"  Top-K : {top_k}  |  Min Score : {min_score}  |  Display : {_display_label(display_lines)}")
    print(f"  Cols  : {', '.join(query_collections) or '(none)'}")
    print()

    all_hits: list[Any] = []
    for col_name in query_collections:
        hits = store.query(col_name, embedding, top_k=top_k, min_score=min_score)
        all_hits.extend(hits)

    all_hits.sort(key=lambda h: h.score, reverse=True)
    shown = all_hits[:top_k]

    if not shown:
        print("  (no results)\n")
        return

    for i, hit in enumerate(shown, 1):
        print(f"  \033[1m#{i}\033[0m  {_fmt_score(hit.score)}  [{hit.collection}]  {hit.title}")
        if hit.section:
            print(f"      section : {hit.section}")
        if hit.url:
            print(f"      url     : {hit.url}")
        snippet = _format_snippet(hit.text, display_lines)
        print(f"      text    : {snippet}")
        print()


def interactive_loop() -> None:
    settings = get_settings()
    store = ChromaKnowledgeStore(settings)

    print("\n  ╔══════════════════════════════════════════╗")
    print("  ║       RAG 知识库查询工具  (ChromaDB)      ║")
    print("  ╚══════════════════════════════════════════╝")

    show_collections(store)

    top_k = 5
    min_score = 0.0
    collection: str | None = None
    display_lines: int | None = 3

    print("  输入查询文本直接检索。特殊命令：")
    print("    :ls, :collections          列出所有 collection")
    print("    :c <name>, :collection <n> 指定搜索的 collection")
    print("    :ca, :all                  搜索所有 collection（默认）")
    print("    :topk <n>                  设置 top-k（默认 5）")
    print("    :minscore <n>              设置最小分数过滤（0-1）")
    print("    :full                      显示完整文本（不截断）")
    print("    :brief                     恢复简短预览（3 行，默认）")
    print("    :lines <n>                 显示前 N 行")
    print("    :q, :quit                  退出")
    print("    :h, :help                  显示此帮助")
    print()

    while True:
        try:
            raw = input("  > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not raw:
            continue

        if raw.startswith(":"):
            parts = raw.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1] if len(parts) > 1 else ""

            if cmd in (":q", ":quit", ":exit"):
                print("  再见。\n")
                break
            if cmd in (":h", ":help"):
                print()
                print("  命令：")
                print("    :ls              列出所有 collection")
                print("    :c <name>        指定搜索的 collection")
                print("    :ca              搜索所有 collection")
                print("    :topk <n>        设置 top-k")
                print("    :minscore <n>    设置最小分数")
                print("    :full            显示完整文本")
                print("    :brief           恢复简短预览（3 行）")
                print("    :lines <n>       显示前 N 行")
                print("    :q               退出")
                print()
                continue
            if cmd in (":ls", ":collections"):
                show_collections(store)
                continue
            if cmd in (":c", ":collection") and arg:
                collection = arg.strip()
                print(f"  collection → {collection}")
                continue
            if cmd in (":ca", ":all"):
                collection = None
                print("  collection → all")
                continue
            if cmd == ":topk" and arg:
                try:
                    top_k = max(1, min(20, int(arg)))
                    print(f"  top-k → {top_k}")
                except ValueError:
                    print(f"  无效的 top-k 值: {arg}")
                continue
            if cmd == ":minscore" and arg:
                try:
                    min_score = max(0.0, min(1.0, float(arg)))
                    print(f"  min score → {min_score}")
                except ValueError:
                    print(f"  无效的分数值: {arg}")
                continue
            if cmd == ":full":
                display_lines = None
                print("  display → full text")
                continue
            if cmd == ":brief":
                display_lines = 3
                print("  display → 3 lines (brief)")
                continue
            if cmd == ":lines" and arg:
                try:
                    n = int(arg)
                    if n <= 0:
                        print(f"  行数必须为正整数: {arg}")
                    else:
                        display_lines = n
                        print(f"  display → {n} lines")
                except ValueError:
                    print(f"  无效的行数: {arg}")
                continue
            print(f"  未知命令: {raw}（输入 :h 查看帮助）")
            continue

        do_query(store, settings, raw, collection=collection, top_k=top_k, min_score=min_score, display_lines=display_lines)


if __name__ == "__main__":
    args = sys.argv[1:]

    if args:
        query = " ".join(args)
        settings = get_settings()
        store = ChromaKnowledgeStore(settings)
        do_query(store, settings, query, top_k=5, min_score=0.0, display_lines=3)
    else:
        interactive_loop()
