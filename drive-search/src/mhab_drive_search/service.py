from __future__ import annotations

from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable

from .auth import OAuthManager
from .drive import DriveAccessError, DriveFile, DriveRepository
from .extract import ExtractionError, extract_text
from .metadata import MetadataIndex
from .ranking import chunk_text, estimate_tokens, rank_chunks
from .schemas import Candidate, CandidateResponse, Passage, RetrieveResponse, Source
from .settings import METADATA_INDEX_PATH, Settings


# Content-search boosts relative to metadata scores (name overlap is 12 per term).
CONTENT_ALL_TERMS_BOOST = 30.0
CONTENT_ANY_TERM_BOOST = 12.0
CONTENT_RANK_DECAY = 0.25
# In-memory parsed-text cache. Keys include modifiedTime, so an edited file is
# always fetched again; nothing is written to disk.
TEXT_CACHE_MAX_FILES = 64
TEXT_CACHE_MAX_CHARS = 16_000_000
PARALLEL_DOWNLOADS = 4
DOWNLOAD_ROUND_TIMEOUT_SECONDS = 45.0


class InvalidSelectionError(ValueError):
    """A selected ID was not validated as a supported file beneath the fixed root."""


class RetrievalService:
    def __init__(
        self,
        settings: Settings,
        oauth: OAuthManager | None,
        metadata_index: MetadataIndex | None = None,
        download_round_timeout_seconds: float = DOWNLOAD_ROUND_TIMEOUT_SECONDS,
    ):
        self.settings = settings
        self.oauth = oauth
        self.repository: DriveRepository | None = None
        self.root_verified = False
        self._initialization_lock = Lock()
        self.metadata_index = metadata_index
        self.download_round_timeout_seconds = download_round_timeout_seconds
        self._text_cache: OrderedDict[tuple[str, str], tuple[str, str | None]] = OrderedDict()
        self._text_cache_chars = 0
        self._text_cache_lock = Lock()

    def _metadata(self) -> MetadataIndex:
        if self.metadata_index is None:
            self.metadata_index = MetadataIndex(
                METADATA_INDEX_PATH, self.settings.root_folder_id
            )
        return self.metadata_index

    def initialize(self) -> DriveRepository:
        if self.repository is not None and self.root_verified:
            return self.repository
        with self._initialization_lock:
            if self.repository is not None and self.root_verified:
                return self.repository
            credentials = self.oauth.load_credentials()
            repository = DriveRepository(
                credentials,
                self.settings.root_folder_id,
                self.settings.folder_cache_ttl_seconds,
            )
            repository.verify_root()
            self.repository = repository
            self.root_verified = True
            return repository

    def retrieve(
        self,
        query: str,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> RetrieveResponse:
        """Compatibility path using Drive full-text search without LLM planning."""
        repository = self.initialize()
        if progress:
            progress({"phase": "starting"})
        candidates = repository.search(
            query,
            candidate_limit=self.settings.max_documents * 8,
            progress=progress,
        )
        latest, notices = repository.select_latest_versions(candidates)
        documents = latest[: self.settings.max_documents]
        return self._retrieve_documents(query, documents, notices, progress)

    def get_candidates(
        self,
        queries: list[str],
        limit: int | None = None,
        exclude_file_ids: list[str] | None = None,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> CandidateResponse:
        """Refresh the metadata index and return a bounded lexical/fuzzy shortlist."""
        repository = self.initialize()
        cleaned_queries = [value.strip() for value in queries if value.strip()]
        if not cleaned_queries:
            raise ValueError("at least one non-empty search query is required")
        metadata_index = self._metadata()
        metadata_index.ensure_current(repository, progress)
        effective_limit = min(limit or self.settings.metadata_candidate_limit, 100)
        excluded = set(exclude_file_ids or [])
        matches = metadata_index.search(
            cleaned_queries,
            effective_limit,
            excluded,
        )
        matches = self._merge_content_matches(
            repository, metadata_index, cleaned_queries, matches, excluded, effective_limit, progress
        )
        stats = metadata_index.stats()
        if progress:
            progress(
                {
                    "phase": "candidate_search",
                    "candidate_files": len(matches),
                    "indexed_files": stats["files"],
                    "indexed_folders": stats["folders"],
                }
            )
        return CandidateResponse(
            root_folder_id=self.settings.root_folder_id,
            refreshed_at=datetime.now(timezone.utc),
            indexed_files=stats["files"],
            indexed_folders=stats["folders"],
            candidates=[
                Candidate(
                    file_id=item.file_id,
                    title=item.title,
                    path=item.path,
                    mime_type=item.mime_type,
                    modified_time=item.modified_time,
                    size=item.size,
                    url=item.url,
                    score=item.score,
                )
                for item in matches
            ],
        )

    @staticmethod
    def _merge_content_matches(
        repository: DriveRepository,
        metadata_index: MetadataIndex,
        queries: list[str],
        matches: list,
        excluded: set[str],
        limit: int,
        progress: Callable[[dict[str, Any]], None] | None,
    ) -> list:
        """Add Drive full-text hits inside the root to the name-based shortlist."""
        content_search = getattr(repository, "content_search", None)
        lookup = getattr(metadata_index, "candidates_for_ids", None)
        if content_search is None or lookup is None:
            return matches
        if progress:
            progress({"phase": "content_search", "content_matches": 0})
        hits = content_search(queries)
        in_root = lookup([file_id for file_id in hits if file_id not in excluded])
        merged = {item.file_id: item for item in matches}
        for file_id, (priority, rank) in hits.items():
            base = CONTENT_ALL_TERMS_BOOST if priority >= 2 else CONTENT_ANY_TERM_BOOST
            boost = max(0.0, base - min(rank, 40) * CONTENT_RANK_DECAY)
            if file_id in merged:
                current = merged[file_id]
                merged[file_id] = replace(current, score=round(current.score + boost, 6))
            elif file_id in in_root:
                candidate = in_root[file_id]
                merged[file_id] = replace(candidate, score=round(candidate.score + boost, 6))
        if progress:
            progress({"phase": "content_search", "content_matches": len(in_root)})
        ranked = sorted(merged.values(), key=lambda item: item.score, reverse=True)
        return ranked[:limit]

    def _cached_text(self, item: DriveFile) -> tuple[str, str | None] | None:
        key = (item.id, item.modified_time.isoformat())
        with self._text_cache_lock:
            entry = self._text_cache.get(key)
            if entry is not None:
                self._text_cache.move_to_end(key)
            return entry

    def _cache_text(self, item: DriveFile, entry: tuple[str, str | None]) -> None:
        text = entry[0]
        if len(text) > TEXT_CACHE_MAX_CHARS // 4:
            return
        key = (item.id, item.modified_time.isoformat())
        with self._text_cache_lock:
            for stale in [k for k in self._text_cache if k[0] == item.id and k != key]:
                self._text_cache_chars -= len(self._text_cache.pop(stale)[0])
            if key in self._text_cache:
                return
            self._text_cache[key] = entry
            self._text_cache_chars += len(text)
            while (
                len(self._text_cache) > TEXT_CACHE_MAX_FILES
                or self._text_cache_chars > TEXT_CACHE_MAX_CHARS
            ):
                _, evicted = self._text_cache.popitem(last=False)
                self._text_cache_chars -= len(evicted[0])

    def _document_text(self, repository: DriveRepository, item: DriveFile) -> tuple[str, str | None]:
        entry = self._cached_text(item)
        if entry is None:
            fetch_text = getattr(repository, "fetch_text", None)
            if fetch_text is not None:
                entry = fetch_text(item, self.settings.max_file_bytes)
            else:
                data = repository.download(item, self.settings.max_file_bytes)
                entry = (extract_text(data, item.mime_type), None)
            self._cache_text(item, entry)
        return entry

    def retrieve_selected(
        self,
        query: str,
        file_ids: list[str],
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> RetrieveResponse:
        """Validate and parse only LLM-selected files from the fixed root."""
        repository = self.initialize()
        metadata_index = self._metadata()
        metadata_index.ensure_current(repository, progress)
        unique_ids = list(dict.fromkeys(file_ids))
        if len(unique_ids) > self.settings.max_documents:
            raise InvalidSelectionError(
                f"at most {self.settings.max_documents} files may be selected per retrieval round"
            )
        documents = metadata_index.get_files(unique_ids)
        validated_ids = {item.id for item in documents}
        if any(file_id not in validated_ids for file_id in unique_ids):
            raise InvalidSelectionError(
                "one or more selected files are not supported members of the configured Drive root"
            )
        for relevance, document in enumerate(reversed(documents), start=1):
            document.relevance = float(relevance)
        latest, notices = metadata_index.newest_apparent_versions(documents)
        return self._retrieve_documents(query, latest, notices, progress)

    def _retrieve_documents(
        self,
        query: str,
        documents: list[DriveFile],
        notices: list[str],
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> RetrieveResponse:
        repository = self.initialize()
        if progress:
            progress(
                {
                    "phase": "parsing",
                    "parsed_files": 0,
                    "total_files": len(documents),
                    "current_file": None,
                }
            )

        def fetch(item: DriveFile) -> tuple[str | None, str | None]:
            try:
                text, notice = self._document_text(repository, item)
                if notice:
                    with progress_lock:
                        notices.append(notice)
                return text, None
            except (DriveAccessError, ExtractionError) as exc:
                return None, str(exc)

        progress_lock = Lock()
        parsed_count = 0

        def fetch_with_progress(item: DriveFile) -> tuple[str | None, str | None]:
            nonlocal parsed_count
            result = fetch(item)
            with progress_lock:
                parsed_count += 1
                if progress:
                    progress(
                        {
                            "phase": "parsing",
                            "parsed_files": parsed_count,
                            "total_files": len(documents),
                            "current_file": item.name,
                        }
                    )
            return result

        # Downloads and extraction run concurrently with a per-round deadline so
        # one stalled file cannot block already-parsed files; results are used in
        # the original selection order so ranking stays deterministic.
        if len(documents) > 1:
            pool = ThreadPoolExecutor(max_workers=min(PARALLEL_DOWNLOADS, len(documents)))
            futures = {
                pool.submit(fetch_with_progress, item): (index, item)
                for index, item in enumerate(documents)
            }
            done, pending = wait(futures, timeout=self.download_round_timeout_seconds)
            fetched: list[tuple[str | None, str | None]] = [(None, None)] * len(documents)
            for future in done:
                index, item = futures[future]
                try:
                    fetched[index] = future.result()
                except Exception as exc:
                    fetched[index] = (None, f"could not read '{item.name}': {exc}")
            for future in pending:
                index, item = futures[future]
                future.cancel()
                fetched[index] = (
                    None,
                    f"Timed out reading '{item.name}' after {int(self.download_round_timeout_seconds)}s.",
                )
            pool.shutdown(wait=not pending, cancel_futures=bool(pending))
        else:
            fetched = [fetch_with_progress(item) for item in documents]

        ranked_passages: list[tuple[float, DriveFile, str]] = []
        for item, (text, error) in zip(documents, fetched):
            if error is not None:
                notices.append(error)
                continue
            chunks = chunk_text(text or "")
            if not chunks:
                notices.append(f"No extractable text was found in '{item.name}'.")
                continue
            for score, passage in rank_chunks(query, chunks)[:3]:
                ranked_passages.append((score + item.relevance / 10, item, passage))

        ranked_passages.sort(key=lambda value: value[0], reverse=True)
        used_tokens = 0
        grouped: dict[str, list[Passage]] = defaultdict(list)
        files: dict[str, DriveFile] = {}
        for score, item, text in ranked_passages:
            if sum(len(passages) for passages in grouped.values()) >= self.settings.max_passages:
                break
            passage_tokens = estimate_tokens(text)
            source_overhead = 80 if item.id not in grouped else 0
            if used_tokens + passage_tokens + source_overhead > self.settings.evidence_token_budget:
                continue
            grouped[item.id].append(
                Passage(text=text, score=round(score, 6), estimated_tokens=passage_tokens)
            )
            files[item.id] = item
            used_tokens += passage_tokens + source_overhead

        sources = [
            Source(
                file_id=file_id,
                title=files[file_id].name,
                modified_time=files[file_id].modified_time,
                mime_type=files[file_id].mime_type,
                url=files[file_id].web_view_link,
                freshness_note=files[file_id].freshness_note,
                passages=passages,
            )
            for file_id, passages in grouped.items()
        ]
        if not sources:
            notices.append("No relevant, extractable content was found in the configured Drive folder.")

        response = RetrieveResponse(
            query=query,
            searched_at=datetime.now(timezone.utc),
            root_folder_id=self.settings.root_folder_id,
            sources=sources,
            estimated_evidence_tokens=used_tokens,
            notices=notices,
        )
        if progress:
            progress(
                {
                    "phase": "complete",
                    "parsed_files": len(documents),
                    "total_files": len(documents),
                    "current_file": None,
                }
            )
        return response
