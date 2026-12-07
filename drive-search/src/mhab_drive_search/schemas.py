from __future__ import annotations

from datetime import datetime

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
