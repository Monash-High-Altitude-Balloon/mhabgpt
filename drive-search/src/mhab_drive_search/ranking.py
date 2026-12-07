from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone


STOPWORDS = {
    "a", "about", "all", "an", "and", "are", "as", "at", "be", "by", "can",
    "do", "does", "find", "for", "from", "get", "give", "how", "i", "in", "is",
    "it", "locate", "look", "lookup", "me", "need", "of", "on", "or", "our",
    "please", "search", "show", "tell", "the", "this", "to", "want", "what",
    "when", "where", "which", "who", "why", "with", "you",
}
LOW_SIGNAL_TERMS = {
    "address", "contact", "current", "details", "document", "email", "file",
    "info", "information", "latest", "mobile", "newest", "number", "phone",
    "recent", "updated",
}
FIELD_TERMS = {"address", "contact", "email", "mobile", "number", "phone"}
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]+", re.IGNORECASE)
VERSION_RE = re.compile(
    r"(?:\b(?:v|version)\s*\d+(?:\.\d+)*\b|\b(?:draft|final|old|archive|archived|superseded|copy)\b|\b20\d{2}[-_. ]\d{1,2}(?:[-_. ]\d{1,2})?\b)",
    re.IGNORECASE,
)


def tokenize(value: str) -> list[str]:
    return [
        token.lower()
        for token in TOKEN_RE.findall(value)
        if len(token) >= 2 and token.lower() not in STOPWORDS
    ]


def search_terms(query: str, limit: int = 8) -> list[str]:
    unique: list[str] = []
    for token in tokenize(query):
        if token not in unique:
            unique.append(token)
    focused = [token for token in unique if token not in LOW_SIGNAL_TERMS]
    return (focused or unique)[:limit]


def field_terms(query: str, limit: int = 4) -> list[str]:
    """Return requested record fields for a high-precision first-pass query."""
    return [token for token in tokenize(query) if token in FIELD_TERMS][:limit]


def normalized_version_name(name: str) -> str:
    stem = re.sub(r"\.[a-z0-9]{1,5}$", "", name.lower())
    stem = VERSION_RE.sub(" ", stem)
    return " ".join(tokenize(stem)) or name.lower()


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def chunk_text(text: str, target_tokens: int = 700, overlap_tokens: int = 80) -> list[str]:
    compact = re.sub(r"[ \t]+", " ", text.replace("\x00", " "))
    compact = re.sub(r"\n{3,}", "\n\n", compact).strip()
    if not compact:
        return []
    target = target_tokens * 4
    overlap = overlap_tokens * 4
    chunks: list[str] = []
    start = 0
    while start < len(compact):
        end = min(len(compact), start + target)
        if end < len(compact):
            boundary = max(compact.rfind("\n", start + target // 2, end), compact.rfind(". ", start + target // 2, end))
            if boundary > start:
                end = boundary + 1
        chunk = compact[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(compact):
            break
        start = max(start + 1, end - overlap)
    return chunks


def rank_chunks(query: str, chunks: list[str]) -> list[tuple[float, str]]:
    terms = search_terms(query)
    if not chunks:
        return []
    tokenized = [tokenize(chunk) for chunk in chunks]
    document_frequency = Counter(term for term in terms for tokens in tokenized if term in set(tokens))
    ranked: list[tuple[float, str]] = []
    for chunk, tokens in zip(chunks, tokenized):
        counts = Counter(tokens)
        length_normalizer = 1 + math.log1p(len(tokens))
        score = 0.0
        for term in terms:
            if not counts[term]:
                continue
            inverse_frequency = math.log((len(chunks) + 1) / (document_frequency[term] + 0.5)) + 1
            score += counts[term] * inverse_frequency / length_normalizer
        ranked.append((round(score, 6), chunk))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked


def recency_score(modified_time: datetime) -> float:
    now = datetime.now(timezone.utc)
    moment = modified_time if modified_time.tzinfo else modified_time.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - moment).total_seconds() / 86400)
    return 1 / (1 + age_days / 365)
