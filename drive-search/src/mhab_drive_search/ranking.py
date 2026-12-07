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


SHEET_SECTION_RE = re.compile(r"(?m)^Sheet: ")


def _stem_token(token: str) -> str:
    """Lightweight deterministic English suffix normalizer for passage scoring."""
    if len(token) >= 5 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) >= 5 and token.endswith(("ches", "shes", "xes", "zes", "ses")):
        return token[:-2]
    if len(token) >= 4 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    if len(token) >= 6 and token.endswith("ing"):
        return token[:-3]
    if len(token) >= 5 and token.endswith("ed"):
        return token[:-2]
    return token


def _chunk_window(compact: str, target: int, overlap: int) -> list[str]:
    chunks: list[str] = []
    start = 0
    while start < len(compact):
        end = min(len(compact), start + target)
        if end < len(compact):
            boundary = max(
                compact.rfind("\n", start + target // 2, end),
                compact.rfind(". ", start + target // 2, end),
            )
            if boundary > start:
                end = boundary + 1
        chunk = compact[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(compact):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _chunk_sheet_sections(compact: str, target: int, overlap: int) -> list[str]:
    matches = list(SHEET_SECTION_RE.finditer(compact))
    if not matches:
        return _chunk_window(compact, target, overlap)
    chunks: list[str] = []
    if matches[0].start() > 0:
        preamble = compact[: matches[0].start()].strip()
        if preamble:
            chunks.extend(_chunk_window(preamble, target, overlap))
    for index, match in enumerate(matches):
        section_end = matches[index + 1].start() if index + 1 < len(matches) else len(compact)
        section = compact[match.start() : section_end].strip()
        if not section:
            continue
        if len(section) <= target:
            chunks.append(section)
            continue
        lines = section.splitlines()
        sheet_title = lines[0]
        body_start = 1
        header_lines = [sheet_title]
        if len(lines) > 1 and " | " in lines[1] and len(lines[1]) <= 300:
            header_lines.append(lines[1])
            body_start = 2
        prefix = "\n".join(header_lines) + "\n"
        body = "\n".join(lines[body_start:]).strip()
        if not body:
            chunks.append(section[:target].strip())
            continue
        body_target = max(200, target - len(prefix))
        body_overlap = min(overlap, body_target // 4)
        for piece in _chunk_window(body, body_target, body_overlap):
            chunks.append(f"{prefix}{piece}")
    return chunks


def chunk_text(text: str, target_tokens: int = 700, overlap_tokens: int = 80) -> list[str]:
    compact = re.sub(r"[ \t]+", " ", text.replace("\x00", " "))
    compact = re.sub(r"\n{3,}", "\n\n", compact).strip()
    if not compact:
        return []
    target = target_tokens * 4
    overlap = overlap_tokens * 4
    return _chunk_sheet_sections(compact, target, overlap)


def rank_chunks(query: str, chunks: list[str]) -> list[tuple[float, str]]:
    terms = search_terms(query)
    if not chunks:
        return []
    tokenized = [tokenize(chunk) for chunk in chunks]
    stemmed_chunks = [Counter(_stem_token(tok) for tok in tokens) for tokens in tokenized]
    stemmed_terms = [_stem_token(term) for term in terms]
    document_frequency = Counter(
        term
        for term, stem in zip(terms, stemmed_terms)
        for tokens, stems in zip(tokenized, stemmed_chunks)
        if term in set(tokens) or stem in stems
    )
    bigrams = [f"{terms[i]} {terms[i + 1]}" for i in range(len(terms) - 1)]
    ranked: list[tuple[float, str]] = []
    for chunk, tokens, stems in zip(chunks, tokenized, stemmed_chunks):
        counts = Counter(tokens)
        unique_tokens = set(tokens)
        length_normalizer = 1 + math.log1p(len(tokens))
        score = 0.0
        for term, stem in zip(terms, stemmed_terms):
            inverse_frequency = math.log((len(chunks) + 1) / (document_frequency[term] + 0.5)) + 1
            if counts[term]:
                score += counts[term] * inverse_frequency / length_normalizer
            elif stems[stem]:
                score += 0.75 * stems[stem] * inverse_frequency / length_normalizer
            elif len(term) >= 4 and any(
                tok.startswith(term) or (len(tok) >= 4 and term.startswith(tok))
                for tok in unique_tokens
            ):
                score += 0.6 * inverse_frequency / length_normalizer
        if bigrams:
            lowered = " ".join(chunk.lower().split())
            for phrase in bigrams:
                if phrase in lowered:
                    score += 1.5
        ranked.append((round(score, 6), chunk))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked


def recency_score(modified_time: datetime) -> float:
    now = datetime.now(timezone.utc)
    moment = modified_time if modified_time.tzinfo else modified_time.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - moment).total_seconds() / 86400)
    return 1 / (1 + age_days / 365)
