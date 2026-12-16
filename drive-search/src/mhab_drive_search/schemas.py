from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=2, max_length=4000)


class CandidateRequest(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=6)
    limit: int = Field(default=50, ge=10, le=100)
    exclude_file_ids: list[str] = Field(default_factory=list, max_length=50)


class Candidate(BaseModel):
    file_id: str
    title: str
    path: str
    mime_type: str
    modified_time: datetime
    size: int | None
    url: str
    score: float


class CandidateResponse(BaseModel):
    root_folder_id: str
    refreshed_at: datetime
    indexed_files: int
    indexed_folders: int
    candidates: list[Candidate]


class SelectedRetrieveRequest(BaseModel):
    query: str = Field(min_length=2, max_length=4000)
    file_ids: list[str] = Field(min_length=1, max_length=10)


class Passage(BaseModel):
    text: str
    score: float
    estimated_tokens: int


class Source(BaseModel):
    file_id: str
    title: str
    modified_time: datetime
    mime_type: str
    url: str
    freshness_note: str
    passages: list[Passage]


class RetrieveResponse(BaseModel):
    query: str
    searched_at: datetime
    root_folder_id: str
    sources: list[Source]
    estimated_evidence_tokens: int
    notices: list[str]


class HealthResponse(BaseModel):
    status: str
    authorized: bool
    root_verified: bool
    detail: str | None = None
    version: str | None = None
    answer_configured: bool | None = None


# Answer contract (ADR-0009). POST /answer/stream returns Server-Sent Events,
# each `data:` line one JSON object with a "type":
#   {"type": "progress", "phase": str, "elapsed_seconds": int, ...counts}
#       at least every 10 s; consumers ignore unknown phases and fields.
#   {"type": "answer", ...AnswerResult}   exactly once on success, then end.
#   {"type": "error", "code": AnswerErrorCode, "detail": str}  once, then end.
# A stream that ends without "answer" must be treated as a failure.

AnswerErrorCode = Literal[
    "not_configured",
    "bad_request",
    "retrieval_unavailable",
    "model_busy",
    "model_error",
    "internal_error",
]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20000)


class SlackContextMessage(BaseModel):
    """One recent Slack message from the asking channel, sent as background.

    The Slack bot is the only Slack client (ADR-0009), so it reads channel
    history with its own bot token and hands it over here. It is background
    for resolving references, never Drive evidence, and it never contains a
    message written by the bot itself (ADR-0010).
    """

    author: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=4000)


class SlackSearchMessage(BaseModel):
    """One older Slack message found by searching with the question (ADR-0013).

    The Slack bot runs the Real-time Search API with its own bot token and
    hands the hits over here, so a discussion from last month in another
    channel can inform the answer. Like the recent context it is untrusted
    background, never Drive evidence, and never a message written by the bot
    itself.
    """

    author: str = Field(min_length=1, max_length=80)
    channel: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=4000)


class AnswerRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    # Oldest first. Empty when the adapter has no channel history to offer;
    # an adapter that does not send it at all gets the pre-ADR-0010 behaviour.
    context: list[SlackContextMessage] = Field(default_factory=list, max_length=50)
    # Most relevant first (as the Real-time Search API returns them). Empty
    # when the adapter has no message search to offer; an adapter that does
    # not send it at all gets the pre-ADR-0013 behaviour (ADR-0013).
    search: list[SlackSearchMessage] = Field(default_factory=list, max_length=20)


class AnswerSource(BaseModel):
    title: str
    url: str
    modified_time: datetime


class AnswerResult(BaseModel):
    markdown: str
    searched_at: datetime | None
    sources: list[AnswerSource]
    notices: list[str]
