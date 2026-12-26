"""Identical token stream for indexing and querying, preserving technology names."""

import logging
import re
import unicodedata
from functools import lru_cache

import jieba

VERSION = "tech-v1"
TECH = (
    "spring cloud",
    "spring boot",
    "node.js",
    "c++",
    "c#",
    ".net",
    "langgraph",
    "javascript",
    "java",
    "jvm",
    "redis",
    "kafka",
    "postgresql",
    "mysql",
    "go",
)
CHINESE = ("缓存穿透", "缓存雪崩", "消息积压", "垃圾回收", "联合索引", "虚拟机", "线程池", "分布式锁")
STOP = set("的 了 和 在 是 有 怎么 如何 什么 为什么 可以 请 解释 一个 与 哪些".split())
_PHRASES = "|".join(re.escape(term).replace(r"\ ", r"\s+") for term in TECH if " " in term)
PART = re.compile(
    r"(?:" + _PHRASES + r")(?![a-z0-9_])|\.net|[a-z0-9]+(?:[._-][a-z0-9]+)*(?:\+\+|#)?|[\u3400-\u9fff]+"
)


@lru_cache(maxsize=1)
def segmenter():
    jieba.setLogLevel(logging.WARNING)
    tokenizer = jieba.Tokenizer()
    for word in CHINESE:
        tokenizer.add_word(word)
    return tokenizer


def tokens(text: str) -> list[str]:
    out = []
    for term in PART.findall(unicodedata.normalize("NFKC", text).casefold()):
        if term[0].isascii():
            parts = term.split()
            out.extend(parts)
            if len(parts) > 1:
                out.append(" ".join(parts))
        else:
            out.extend(t for t in segmenter().cut_for_search(term, HMM=False) if t not in STOP)
    return out
