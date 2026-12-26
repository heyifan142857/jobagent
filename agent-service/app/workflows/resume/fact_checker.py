import difflib
import re
import unicodedata
from typing import Any

from ...llm import NarrativeEngine
from ...models import ResumeFactCheck
from ..resume_quality import audit_draft
from .corrections import _METRIC_PATTERN
from .parser import _unique
from .reviewer import QUALITATIVE_CLAIM_GROUPS


def _extract_claims(bullet: str) -> list[dict[str, Any]]:
    """Extract claims (numbers, tech stacks, project-like names) from a bullet."""
    claims: list[dict[str, Any]] = []
    # Numbers / metrics
    for match in _METRIC_PATTERN.finditer(bullet):
        claims.append(
            {
                "type": "metric",
                "value": match.group().strip(),
                "position": match.start(),
            }
        )
    # Tech stack mentions
    tech_patterns = re.findall(
        r"(?<![a-zA-Z0-9])(?:Python|Java|Go|Rust|C\+\+|SpringBoot|Spring|Redis|Docker|Kubernetes|MySQL|PostgreSQL|MongoDB|React|Vue|Angular|TensorFlow|PyTorch|Kafka|RabbitMQ|Nginx|AWS|GCP|Azure)(?![a-zA-Z0-9])",
        bullet,
        re.IGNORECASE,
    )
    for t in _unique(tech_patterns):
        claims.append(
            {
                "type": "technology",
                "value": t,
                "position": bullet.lower().index(t.lower()),
            }
        )
    # Numbered projects/results
    for match in re.finditer(r"(?:从\d|提升|降低|提高|减少|缩短|达到)\s*\d+", bullet):
        claims.append(
            {
                "type": "improvement",
                "value": match.group().strip(),
                "position": match.start(),
            }
        )
    seen_qualitative: set[str] = set()
    for category, keywords in QUALITATIVE_CLAIM_GROUPS.items():
        for keyword in keywords:
            if keyword in bullet and keyword not in seen_qualitative:
                seen_qualitative.add(keyword)
                claims.append(
                    {
                        "type": "qualitative",
                        "category": category,
                        "value": keyword,
                        "position": bullet.index(keyword),
                    }
                )
    return claims


def _verify_claim(claim: dict[str, Any], corpus: str) -> bool:
    """Check if a claim is supported by original text corpus."""
    value = claim.get("value", "")
    if claim.get("type") == "metric":
        # Compare whole quantities, including units, without matching substrings.
        def norm_metric(text: str) -> str:
            compact = re.sub(r"\s+", "", text.lower()).replace("％", "%").replace("毫秒", "ms")
            return re.sub(r"(\d)秒", r"\1s", compact)

        quantity = norm_metric(value)
        return any(norm_metric(match.group()) == quantity for match in _METRIC_PATTERN.finditer(corpus))
    if claim.get("type") == "technology":
        name = re.escape(value)
        if value.lower() == "springboot":
            name = r"spring[\s-]*boot"
        return bool(re.search(rf"(?<![a-z0-9]){name}(?![a-z0-9])", corpus, re.I))
    if claim.get("type") == "improvement":
        return value in corpus
    if claim.get("type") == "qualitative":
        return (
            value in corpus
            or _partial_qualitative_match(value, corpus)
            or _has_related_claim_context(claim.get("category", ""), corpus)
        )
    return False


def _partial_qualitative_match(value: str, corpus: str) -> bool:
    """Fallback partial matching for qualitative claims.

    Extracts meaningful tokens (Chinese words and English terms) from the
    claim value and checks whether most of them appear in the corpus.
    This handles cases where the LLM rephrases a qualitative keyword
    while preserving the same semantic tokens.
    """
    tokens = re.findall(r"[一-鿿]+|[a-zA-Z]\w*", value)
    if not tokens:
        return False
    matched = sum(1 for t in tokens if t.lower() in corpus.lower())
    # Require at least half of the tokens to match
    return matched >= max(1, len(tokens) // 2)


def _has_related_claim_context(category: str, corpus: str) -> bool:
    keywords = QUALITATIVE_CLAIM_GROUPS.get(category, ())
    return any(keyword.lower() in corpus.lower() for keyword in keywords)


_CONTRADICT_TECH_ALTERNATIVES: dict[str, list[str]] = {
    # If the optimized text claims tech X, but the original corpus mentions
    # a sibling tech from the same category, that's a contradiction.
    "Python": ["Java", "Go", "Rust", "C++", "C#"],
    "Java": ["Python", "Go", "C#", "Kotlin"],
    "Go": ["Java", "Python", "Rust", "C++"],
    "Rust": ["C++", "C", "Go", "Java"],
    "C++": ["Rust", "Java", "Python", "Go"],
    "MySQL": ["PostgreSQL", "MongoDB", "SQLite", "SQL Server", "Oracle"],
    "PostgreSQL": ["MySQL", "MongoDB", "SQLite"],
    "MongoDB": ["MySQL", "PostgreSQL", "Redis"],
    "Redis": ["Memcached", "MongoDB"],
    "React": ["Vue", "Angular", "Svelte"],
    "Vue": ["React", "Angular", "Svelte"],
    "Angular": ["React", "Vue"],
    "Docker": ["Podman", "containerd", "LXC"],
    "Kubernetes": ["Docker Swarm", "Nomad", "Mesos"],
    "Kafka": ["RabbitMQ", "Pulsar", "NATS"],
    "RabbitMQ": ["Kafka", "Pulsar", "ActiveMQ"],
    "Nginx": ["Apache", "Caddy", "HAProxy"],
    "AWS": ["GCP", "Azure", "阿里云"],
    "GCP": ["AWS", "Azure", "阿里云"],
    "Azure": ["AWS", "GCP"],
}


def _claim_contradicts_corpus(claim: dict[str, Any], corpus: str) -> bool:
    """Check if a claim genuinely contradicts the original corpus.

    This is stricter than mere unverifiability — the claim must directly
    conflict with information in the original (e.g., original says "Java"
    but optimized says "Python"). Simple embellishment without conflict
    is NOT a contradiction.
    """
    claim_type = claim.get("type", "")
    claim_value = str(claim.get("value", "")).strip()
    corpus_lower = corpus.lower()

    if claim_type == "technology":
        # Check if corpus mentions an alternative tech from the same category
        alternatives = _CONTRADICT_TECH_ALTERNATIVES.get(claim_value, [])
        for alt in alternatives:
            if alt.lower() in corpus_lower:
                return True
        return False

    if claim_type in ("metric", "improvement"):
        # Extract numbers and check for order-of-magnitude conflict
        claim_numbers = re.findall(r"\d+(?:\.\d+)?", claim_value)
        corpus_numbers = re.findall(r"\d+(?:\.\d+)?", corpus)
        for cn in claim_numbers:
            cn_val = float(cn)
            for cor_num in corpus_numbers:
                cor_val = float(cor_num)
                if cor_val > 0 and abs(cn_val - cor_val) > 0.01:
                    ratio = cn_val / cor_val
                    # Order-of-magnitude discrepancy (5x+) suggests contradiction
                    if ratio > 5.0 or ratio < 0.2:
                        return True
        return False

    if claim_type == "qualitative":
        # Check semantic opposites
        claim_lower = claim_value.lower()
        opposites = {
            "高并发": ["低并发", "低流量", "小流量", "单机"],
            "大规模": ["小规模", "小型", "微型"],
            "核心": ["边缘", "辅助", "次要"],
            "独立": ["协助", "参与", "辅助"],
            "主导": ["参与", "协助", "配合"],
            "设计": ["照搬", "抄", "复制"],
        }
        for keyword, antonyms in opposites.items():
            if keyword in claim_lower:
                for antonym in antonyms:
                    if antonym in corpus_lower:
                        return True
        return False

    return False


def _fact_check_risk_level(
    unverified_claims: list[dict[str, Any]],
    evidence_snippets: list[str],
    corpus: str,
) -> str:
    """Determine risk level for unverified claims (recalibrated).

    Recalibrated semantics:
      - HIGH:   only when an unverified claim CONTRADICTS the original text
                (e.g., rewrite says "Python" but original says "Java").
                This represents a genuine factual error.
      - MEDIUM: unverifiable embellishments that do NOT contradict the original.
                This covers AI enrichments, creative rephrasing, fabricated
                metrics and added technologies — all expect user review.
      - LOW:    everything verifiable in the original (caller should only
                invoke this function when there ARE unverified claims).
    """
    if not unverified_claims:
        return "low"

    for claim in unverified_claims:
        if _claim_contradicts_corpus(claim, corpus):
            return "high"

    return "medium"


def _normalize_text_for_match(text: str) -> str:
    """Normalize text for fuzzy comparison between optimized and polished text.

    Handles common changes introduced by the LLM polish step:
    - Unicode normalization (NFC)
    - Whitespace trimming
    - Common punctuation variants (—— → -, &/+ → 和, etc.)
    """
    text = unicodedata.normalize("NFC", text).strip()
    # Normalize common punctuation and connector variants
    text = text.replace("——", "--").replace("—", "-")
    text = text.replace("&", "和").replace("+", "和").replace("＋", "和")
    # Normalize whitespace runs
    text = re.sub(r"\s+", " ", text)
    return text


def _lookup_original_text(
    bullet: str,
    opt_to_orig: dict[str, str] | None,
) -> str:
    """Find the original text for a given optimized bullet.

    Tries (in order):
    1. Exact match and simple substring (original heuristic)
    2. Normalized comparison (handles polish-step changes)
    3. difflib.SequenceMatcher fuzzy match (handles larger rephrasing)
    """
    if not opt_to_orig or not bullet:
        return ""

    # Pass 1: exact and substring match (current heuristic)
    for opt_txt, orig_txt in opt_to_orig.items():
        if opt_txt == bullet or (opt_txt and bullet and (opt_txt in bullet or bullet in opt_txt)):
            return orig_txt

    # Pass 2: normalized comparison
    norm_bullet = _normalize_text_for_match(bullet)
    if norm_bullet == bullet:
        norm_bullet = ""  # skip pass 2 if normalization is a no-op
    if norm_bullet:
        for opt_txt, orig_txt in opt_to_orig.items():
            norm_opt = _normalize_text_for_match(opt_txt or "")
            if norm_opt == norm_bullet or (
                norm_opt and norm_bullet and (norm_opt in norm_bullet or norm_bullet in norm_opt)
            ):
                return orig_txt

    # Pass 3: fuzzy match with SequenceMatcher
    best_ratio = 0.0
    best_orig = ""
    for opt_txt, orig_txt in opt_to_orig.items():
        if not opt_txt or not bullet:
            continue
        ratio = difflib.SequenceMatcher(None, bullet, opt_txt).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_orig = orig_txt
    if best_ratio >= 0.85 and best_orig:
        return best_orig

    return ""


def _fact_check_optimized(
    markdown: str,
    original_corpus: str,
    opt_to_orig: dict[str, str] | None = None,
    structured_msg: str = "",
    user_evidence_corpus: str = "",
    keep_unverified_indices: set[int] | None = None,
) -> tuple[list[ResumeFactCheck], list[str]]:
    fact_checks: list[ResumeFactCheck] = []
    lines = markdown.splitlines()
    bullet_pattern = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = bullet_pattern.match(line)
        bullet = (match.group(1) if match else stripped).strip()
        if len(bullet) < 4 or re.fullmatch(r"\*\*[^*]+\*\*[：:]?", bullet):
            continue
        claims = _extract_claims(bullet)
        if not claims:
            continue
        original_text = _lookup_original_text(bullet, opt_to_orig)
        source = (
            original_text if len(original_text) >= 6 and original_text in original_corpus else original_corpus
        )
        local_corpus = "\n".join(filter(None, [source, user_evidence_corpus]))
        unverified = [c for c in claims if not _verify_claim(c, local_corpus)]
        evidence_snippets = [c["value"] for c in claims if c not in unverified]
        if unverified:
            risk_level = _fact_check_risk_level(unverified, evidence_snippets, local_corpus)
            unverified_snippets = [c["value"] for c in unverified]
            fact_checks.append(
                ResumeFactCheck(
                    bulletIndex=idx,
                    originalSentence=bullet,
                    optimizedSentence=bullet,
                    passed=False,
                    riskLevel=risk_level,
                    evidenceFound=bool(evidence_snippets),
                    evidenceSnippets=evidence_snippets,
                    message=f"以下内容缺少对应经历的证据：{', '.join(unverified_snippets)}",
                    originalText=original_text,
                    unverifiedSnippets=unverified_snippets,
                )
            )
    unverified_indices = {fc.bullet_index for fc in fact_checks if not fc.passed} - set(keep_unverified_indices or set())
    filtered_lines = [line for idx, line in enumerate(lines) if idx not in unverified_indices]
    return fact_checks, filtered_lines


def _audit_facts(
    engine: NarrativeEngine,
    markdown: str,
    source: str,
    confirmations: list[dict],
    checks: list[ResumeFactCheck],
    warnings: list[str],
) -> None:
    semantic = audit_draft(engine, markdown, source, confirmations, warnings)
    if semantic is None:
        warnings.append("未能完成语义事实复核，仅执行规则校验。请核对职责、成果及技术熟练度。")
        return
    by_line = {check.bullet_index: check for check in checks}
    for issue in semantic:
        existing = by_line.get(issue.bullet_index)
        if existing:
            existing.message += "；" + issue.message
            existing.risk_level = "high"
            existing.unverified_snippets = _unique(
                [*existing.unverified_snippets, *issue.unverified_snippets]
            )
            # A lexical match is insufficient to restore a semantically disputed claim.
            existing.original_text = ""
        else:
            by_line[issue.bullet_index] = issue
            checks.append(issue)
