from __future__ import annotations

import csv
import io
import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import httplib2
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import Resource, build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload

from .extract import (
    EXPORT_MIME_TYPES,
    GOOGLE_SHEET,
    GOOGLE_SLIDE,
    SUPPORTED_MIME_TYPES,
    extract_text,
)
from .ranking import field_terms, normalized_version_name, recency_score, search_terms, tokenize


FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
FILE_FIELDS = "id,name,mimeType,modifiedTime,createdTime,parents,webViewLink,size,description,driveId"
ProgressReporter = Callable[[dict[str, Any]], None]
DRIVE_HTTP_TIMEOUT_SECONDS = 30
CONTENT_SEARCH_PAGE_SIZE = 100
CONTENT_SEARCH_MAX_QUERIES = 4
SHEETS_RANGES_PER_REQUEST = 20
OVERSIZED_EXPORT_CACHE_MAX = 256
# Google refuses to export Docs-editor files above its export size limit
# (reason exportSizeLimitExceeded); these files need another official route.
EXPORT_TOO_LARGE = "exportSizeLimitExceeded"


def _http_reasons(exc: HttpError) -> set[str]:
    try:
        error = json.loads(exc.content or b"{}").get("error", {})
    except (ValueError, AttributeError):
        return set()
    reasons = {str(item.get("reason")) for item in error.get("errors", []) if item.get("reason")}
    for detail in error.get("details", []) or []:
        if detail.get("reason"):
            reasons.add(str(detail["reason"]))
    return reasons


def _sheet_range(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


class _ExportTooLarge(Exception):
    pass


class DriveAccessError(RuntimeError):
    pass


@dataclass(slots=True)
class DriveFile:
    id: str
    name: str
    mime_type: str
    modified_time: datetime
    parents: list[str]
    web_view_link: str
    size: int | None = None
    description: str = ""
    relevance: float = 0.0
    freshness_note: str = "Newest matching version found"

    @classmethod
    def from_api(cls, value: dict[str, Any]) -> "DriveFile":
        modified = value.get("modifiedTime") or value.get("createdTime")
        if not modified:
            raise DriveAccessError(f"Drive item {value.get('id', '<unknown>')} has no timestamp")
        return cls(
            id=value["id"],
            name=value.get("name", "Untitled"),
            mime_type=value.get("mimeType", "application/octet-stream"),
            modified_time=datetime.fromisoformat(modified.replace("Z", "+00:00")),
            parents=value.get("parents", []),
            web_view_link=value.get("webViewLink") or f"https://drive.google.com/open?id={value['id']}",
            size=int(value["size"]) if value.get("size") else None,
            description=value.get("description", ""),
        )


def _escape_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _folder_batches(folder_ids: list[str], batch_size: int = 40) -> list[list[str]]:
    return [folder_ids[index : index + batch_size] for index in range(0, len(folder_ids), batch_size)]


def _search_expressions(query: str) -> list[tuple[str, int]]:
    """Build precision-first Drive queries with a broad recall fallback."""
    terms = search_terms(query)
    if not terms:
        return []

    required = " and ".join(
        f"fullText contains '{_escape_query(term)}'" for term in terms[:6]
    )
    expressions: list[tuple[str, int]] = []
    requested_fields = field_terms(query)
    if requested_fields and not set(requested_fields).issubset(terms):
        fields = " or ".join(
            f"fullText contains '{_escape_query(term)}'" for term in requested_fields
        )
        expressions.append((f"({required}) and ({fields})", 2))

    expressions.append((required, 1))
    if len(terms) > 1:
        broad = " or ".join(
            f"fullText contains '{_escape_query(term)}'" for term in terms[:6]
        )
        expressions.append((f"({broad})", 0))
    return expressions


class DriveRepository:
    """Read-only facade over the small subset of Drive API methods we permit."""

    def __init__(self, credentials: Any, root_folder_id: str, folder_cache_ttl_seconds: int):
        self._credentials = credentials
        self._thread_local = threading.local()
        self.root_folder_id = root_folder_id
        self.folder_cache_ttl_seconds = folder_cache_ttl_seconds
        self.root_name: str | None = None
        self.root_drive_id: str | None = None
        self._folder_ids: list[str] = []
        self._folder_cache_time = 0.0

    def _build_api(self, service: str = "drive", version: str = "v3") -> Resource:
        authorized_http = AuthorizedHttp(
            self._credentials,
            http=httplib2.Http(timeout=DRIVE_HTTP_TIMEOUT_SECONDS),
        )
        return build(service, version, http=authorized_http, cache_discovery=False)

    @property
    def sheets_api(self) -> Resource:
        """Per-thread Google Sheets API client (read-only use with drive.readonly)."""
        fixed = getattr(self, "_fixed_sheets_api", None)
        if fixed is not None:
            return fixed
        local = getattr(self, "_thread_local", None)
        if local is None:
            local = self._thread_local = threading.local()
        api = getattr(local, "sheets_api", None)
        if api is None:
            api = self._build_api("sheets", "v4")
            local.sheets_api = api
        return api

    @sheets_api.setter
    def sheets_api(self, value: Resource) -> None:
        self._fixed_sheets_api = value

    @property
    def api(self) -> Resource:
        """Return a Drive client owned by the calling thread.

        httplib2 connections are not thread-safe. Concurrent requests,
        parallel downloads and content searches therefore each use a client
        built once for their own thread; the credentials object is shared.
        """
        fixed = getattr(self, "_fixed_api", None)
        if fixed is not None:
            return fixed
        local = getattr(self, "_thread_local", None)
        if local is None:
            local = self._thread_local = threading.local()
        api = getattr(local, "api", None)
        if api is None:
            api = self._build_api()
            local.api = api
        return api

    @api.setter
    def api(self, value: Resource) -> None:
        """Use one fixed client for every thread (tests and single-threaded tools)."""
        self._fixed_api = value

    def content_search(self, queries: list[str]) -> dict[str, tuple[int, int]]:
        """Search Google Drive's own full-text index for document content.

        Drive indexes the text of Docs, Sheets, Slides, PDFs and Office files
        server-side, so matches inside a file are found without storing any
        content locally. Each query becomes one precise (all terms) search and,
        for multi-term queries, one broad (any term) search across the
        account; callers must keep only IDs inside the configured root.
        Returns file ID -> (priority, rank): priority 2 for all-term matches,
        1 for any-term matches; rank is Drive's result position.
        """
        expressions: list[tuple[str, int]] = []
        seen_terms: set[tuple[str, ...]] = set()
        for query in queries[:CONTENT_SEARCH_MAX_QUERIES]:
            terms = search_terms(query, limit=6)
            if not terms or tuple(terms) in seen_terms:
                continue
            seen_terms.add(tuple(terms))
            quoted = [f"fullText contains '{_escape_query(term)}'" for term in terms]
            expressions.append((" and ".join(quoted), 2))
            if len(terms) > 1:
                expressions.append((" or ".join(quoted), 1))
        if not expressions:
            return {}
        corpora = "allDrives" if self.root_drive_id else "user"

        def run(expression: str) -> list[dict[str, Any]]:
            response = (
                self.api
                .files()
                .list(
                    q=f"({expression}) and trashed = false",
                    fields="files(id,name,mimeType)",
                    pageSize=CONTENT_SEARCH_PAGE_SIZE,
                    corpora=corpora,
                    includeItemsFromAllDrives=True,
                    supportsAllDrives=True,
                )
                .execute(num_retries=2)
            )
            return response.get("files", [])

        results: dict[str, tuple[int, int]] = {}
        with ThreadPoolExecutor(max_workers=min(4, len(expressions))) as pool:
            futures = [(priority, pool.submit(run, expr)) for expr, priority in expressions]
            for priority, future in futures:
                try:
                    files = future.result()
                except (HttpError, OSError):
                    # Content search adds recall; metadata search still runs without it.
                    continue
                for rank, item in enumerate(files):
                    if str(item.get("name", "")).startswith("~$"):
                        continue
                    best = results.get(item["id"])
                    if best is None or (priority, -rank) > (best[0], -best[1]):
                        results[item["id"]] = (priority, rank)
        return results

    def verify_root(self) -> None:
        try:
            root = (
                self.api.files()
                .get(
                    fileId=self.root_folder_id,
                    fields="id,name,mimeType,trashed,driveId",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as exc:
            raise DriveAccessError("the configured Google Drive root is not accessible") from exc
        if root.get("trashed"):
            raise DriveAccessError("the configured Google Drive root is in the trash")
        if root.get("mimeType") != FOLDER_MIME_TYPE:
            raise DriveAccessError("the configured Google Drive root is not a folder")
        self.root_name = root.get("name", "Google Drive folder")
        self.root_drive_id = root.get("driveId")

    def folder_ids(
        self,
        force: bool = False,
        progress: ProgressReporter | None = None,
    ) -> list[str]:
        if (
            not force
            and self._folder_ids
            and time.monotonic() - self._folder_cache_time < self.folder_cache_ttl_seconds
        ):
            if progress:
                progress(
                    {
                        "phase": "discovering_folders",
                        "folders_found": len(self._folder_ids),
                        "scope_cached": True,
                    }
                )
            return list(self._folder_ids)

        discovered = [self.root_folder_id]
        pending: list[tuple[str, str | None]] = [(self.root_folder_id, None)]
        seen = {self.root_folder_id}
        if progress:
            progress(
                {
                    "phase": "discovering_folders",
                    "folders_found": 1,
                    "scope_cached": False,
                }
            )
        try:
            if hasattr(self.api, "new_batch_http_request"):
                while pending:
                    current, pending = pending[:100], pending[100:]
                    pages: dict[str, tuple[dict[str, Any] | None, Exception | None]] = {}
                    batch = self.api.new_batch_http_request()

                    def capture(
                        request_id: str,
                        response: dict[str, Any] | None,
                        exception: Exception | None,
                    ) -> None:
                        pages[request_id] = (response, exception)

                    for index, (parent, page_token) in enumerate(current):
                        batch.add(
                            self.api.files().list(
                                q=(
                                    f"'{_escape_query(parent)}' in parents and "
                                    f"mimeType = '{FOLDER_MIME_TYPE}' and trashed = false"
                                ),
                                fields="nextPageToken,files(id)",
                                pageSize=1000,
                                pageToken=page_token,
                                spaces="drive",
                                supportsAllDrives=True,
                                includeItemsFromAllDrives=True,
                            ),
                            request_id=str(index),
                            callback=capture,
                        )
                    batch.execute()

                    for index, (parent, _) in enumerate(current):
                        response, exception = pages.get(str(index), (None, None))
                        if exception is not None:
                            raise exception
                        if response is None:
                            raise DriveAccessError("Google Drive returned an incomplete folder batch")
                        for child in response.get("files", []):
                            child_id = child["id"]
                            if child_id not in seen:
                                seen.add(child_id)
                                discovered.append(child_id)
                                pending.append((child_id, None))
                        next_page = response.get("nextPageToken")
                        if next_page:
                            pending.append((parent, next_page))
                    if progress:
                        progress(
                            {
                                "phase": "discovering_folders",
                                "folders_found": len(discovered),
                                "scope_cached": False,
                            }
                        )
            else:
                # Lightweight fakes and older clients can still use the same strictly scoped walk.
                while pending:
                    parent, page_token = pending.pop()
                    response = (
                        self.api.files()
                        .list(
                            q=(
                                f"'{_escape_query(parent)}' in parents and "
                                f"mimeType = '{FOLDER_MIME_TYPE}' and trashed = false"
                            ),
                            fields="nextPageToken,files(id)",
                            pageSize=1000,
                            pageToken=page_token,
                            spaces="drive",
                            supportsAllDrives=True,
                            includeItemsFromAllDrives=True,
                        )
                        .execute()
                    )
                    for child in response.get("files", []):
                        child_id = child["id"]
                        if child_id not in seen:
                            seen.add(child_id)
                            discovered.append(child_id)
                            pending.append((child_id, None))
                    next_page = response.get("nextPageToken")
                    if next_page:
                        pending.append((parent, next_page))
                    if progress:
                        progress(
                            {
                                "phase": "discovering_folders",
                                "folders_found": len(discovered),
                                "scope_cached": False,
                            }
                        )
        except HttpError as exc:
            raise DriveAccessError("could not enumerate folders beneath the configured root") from exc

        self._folder_ids = discovered
        self._folder_cache_time = time.monotonic()
        return list(discovered)

    def search(
        self,
        query: str,
        candidate_limit: int = 30,
        progress: ProgressReporter | None = None,
    ) -> list[DriveFile]:
        expressions = _search_expressions(query)
        if not expressions:
            return []
        terms = search_terms(query)
        folders = self.folder_ids(progress=progress)

        found: dict[str, DriveFile] = {}
        matched_priority: dict[str, int] = {}
        try:
            searches = [
                {
                    "parents": " or ".join(
                        f"'{_escape_query(folder_id)}' in parents" for folder_id in folder_batch
                    ),
                    "expression": expression,
                    "priority": priority,
                    "page_token": None,
                    "accepted": 0,
                }
                for folder_batch in _folder_batches(folders)
                for expression, priority in expressions
            ]
            completed_searches = 0
            total_searches = len(searches)
            if progress:
                progress(
                    {
                        "phase": "searching_index",
                        "completed_searches": 0,
                        "total_searches": total_searches,
                        "candidate_files": 0,
                    }
                )

            if hasattr(self.api, "new_batch_http_request"):
                while searches:
                    current, searches = searches[:100], searches[100:]
                    pages: dict[str, tuple[dict[str, Any] | None, Exception | None]] = {}
                    batch = self.api.new_batch_http_request()

                    def capture(
                        request_id: str,
                        response: dict[str, Any] | None,
                        exception: Exception | None,
                    ) -> None:
                        pages[request_id] = (response, exception)

                    for index, search in enumerate(current):
                        batch.add(
                            self.api.files().list(
                                q=(
                                    f"({search['parents']}) and trashed = false and "
                                    f"{search['expression']}"
                                ),
                                fields=f"nextPageToken,files({FILE_FIELDS})",
                                pageSize=min(100, candidate_limit),
                                pageToken=search["page_token"],
                                orderBy="modifiedTime desc",
                                spaces="drive",
                                supportsAllDrives=True,
                                includeItemsFromAllDrives=True,
                            ),
                            request_id=str(index),
                            callback=capture,
                        )
                    batch.execute()

                    for index, search in enumerate(current):
                        response, exception = pages.get(str(index), (None, None))
                        if exception is not None:
                            raise exception
                        if response is None:
                            raise DriveAccessError("Google Drive returned an incomplete search batch")
                        for raw_file in response.get("files", []):
                            if raw_file.get("mimeType") in SUPPORTED_MIME_TYPES:
                                found[raw_file["id"]] = DriveFile.from_api(raw_file)
                                matched_priority[raw_file["id"]] = max(
                                    matched_priority.get(raw_file["id"], 0),
                                    int(search["priority"]),
                                )
                                search["accepted"] = int(search["accepted"]) + 1
                        next_page = response.get("nextPageToken")
                        if next_page and int(search["accepted"]) < candidate_limit:
                            search["page_token"] = next_page
                            searches.append(search)
                            total_searches += 1
                    completed_searches += len(current)
                    if progress:
                        progress(
                            {
                                "phase": "searching_index",
                                "completed_searches": completed_searches,
                                "total_searches": total_searches,
                                "candidate_files": len(found),
                            }
                        )
            else:
                for search in searches:
                    while int(search["accepted"]) < candidate_limit:
                        response = (
                            self.api.files()
                            .list(
                                q=(
                                    f"({search['parents']}) and trashed = false and "
                                    f"{search['expression']}"
                                ),
                                fields=f"nextPageToken,files({FILE_FIELDS})",
                                pageSize=min(100, candidate_limit),
                                pageToken=search["page_token"],
                                orderBy="modifiedTime desc",
                                spaces="drive",
                                supportsAllDrives=True,
                                includeItemsFromAllDrives=True,
                            )
                            .execute()
                        )
                        for raw_file in response.get("files", []):
                            if raw_file.get("mimeType") in SUPPORTED_MIME_TYPES:
                                found[raw_file["id"]] = DriveFile.from_api(raw_file)
                                matched_priority[raw_file["id"]] = max(
                                    matched_priority.get(raw_file["id"], 0),
                                    int(search["priority"]),
                                )
                                search["accepted"] = int(search["accepted"]) + 1
                        search["page_token"] = response.get("nextPageToken")
                        completed_searches += 1
                        if search["page_token"]:
                            total_searches += 1
                        if progress:
                            progress(
                                {
                                    "phase": "searching_index",
                                    "completed_searches": completed_searches,
                                    "total_searches": total_searches,
                                    "candidate_files": len(found),
                                }
                            )
                        if not search["page_token"]:
                            break
        except HttpError as exc:
            raise DriveAccessError("Google Drive search failed") from exc

        query_tokens = set(terms)
        for item in found.values():
            title_overlap = len(query_tokens.intersection(tokenize(item.name)))
            description_overlap = len(query_tokens.intersection(tokenize(item.description)))
            archive_penalty = 2.0 if any(
                marker in item.name.lower()
                for marker in ("archive", "archived", "superseded", "obsolete", "old")
            ) else 0.0
            item.relevance = (
                matched_priority.get(item.id, 0) * 100.0
                +
                title_overlap * 4.0
                + description_overlap
                + recency_score(item.modified_time) * 0.25
                - archive_penalty
            )
        return sorted(found.values(), key=lambda item: (item.relevance, item.modified_time), reverse=True)

    @staticmethod
    def select_latest_versions(candidates: list[DriveFile]) -> tuple[list[DriveFile], list[str]]:
        groups: dict[str, list[DriveFile]] = {}
        for item in candidates:
            groups.setdefault(normalized_version_name(item.name), []).append(item)

        selected: list[DriveFile] = []
        notices: list[str] = []
        for versions in groups.values():
            versions.sort(key=lambda item: item.modified_time, reverse=True)
            newest = versions[0]
            if len(versions) > 1:
                newest.freshness_note = f"Newest of {len(versions)} apparent versions by Drive modified time"
                notices.append(
                    f"Selected '{newest.name}' as the newest of {len(versions)} apparent versions."
                )
            selected.append(newest)
        selected.sort(key=lambda item: (item.relevance, item.modified_time), reverse=True)
        return selected, notices

    def download(self, item: DriveFile, max_bytes: int) -> bytes:
        # Drive's stored size of a Docs-editor file includes embedded images and
        # says nothing about the size of its export, so only native files are
        # pre-checked; every transfer is still capped while streaming.
        if (
            item.mime_type not in EXPORT_MIME_TYPES
            and item.size is not None
            and item.size > max_bytes
        ):
            raise DriveAccessError(f"'{item.name}' exceeds the configured download limit")
        try:
            return self._transfer(item, EXPORT_MIME_TYPES.get(item.mime_type), max_bytes)
        except _ExportTooLarge as exc:
            raise DriveAccessError(f"'{item.name}' is too large for Google to export") from exc

    def _oversized_export_state(self) -> tuple[OrderedDict[tuple[str, str], None], threading.Lock]:
        cache = getattr(self, "_oversized_exports", None)
        lock = getattr(self, "_oversized_exports_lock", None)
        if cache is None or lock is None:
            cache = OrderedDict()
            lock = threading.Lock()
            self._oversized_exports = cache
            self._oversized_exports_lock = lock
        return cache, lock

    def _is_known_oversized_export(self, item: DriveFile) -> bool:
        key = (item.id, item.modified_time.isoformat())
        cache, lock = self._oversized_export_state()
        with lock:
            if key in cache:
                cache.move_to_end(key)
                return True
            return False

    def _mark_oversized_export(self, item: DriveFile) -> None:
        key = (item.id, item.modified_time.isoformat())
        cache, lock = self._oversized_export_state()
        with lock:
            cache[key] = None
            cache.move_to_end(key)
            while len(cache) > OVERSIZED_EXPORT_CACHE_MAX:
                cache.popitem(last=False)

    def fetch_text(self, item: DriveFile, max_bytes: int) -> tuple[str, str | None]:
        """Return the file's text and an optional notice about partial coverage.

        Docs-editor files above Google's export limit use official fallbacks:
        a Spreadsheet is read tab by tab through the Sheets API (or, if that
        API is unavailable, its first tab as CSV); a presentation is exported
        as plain text.
        """
        skip_export = item.mime_type in {GOOGLE_SHEET, GOOGLE_SLIDE} and self._is_known_oversized_export(item)
        if not skip_export:
            try:
                return extract_text(self.download(item, max_bytes), item.mime_type), None
            except DriveAccessError as exc:
                if not isinstance(exc.__cause__, _ExportTooLarge):
                    raise
                self._mark_oversized_export(item)
        if item.mime_type == GOOGLE_SHEET:
            return self._sheet_text(item, max_bytes)
        if item.mime_type == GOOGLE_SLIDE:
            data = self._transfer(item, "text/plain", max_bytes)
            return data.decode("utf-8", errors="replace"), None
        raise DriveAccessError(f"'{item.name}' is too large for Google to export")

    def _sheet_text(self, item: DriveFile, max_bytes: int) -> tuple[str, str | None]:
        try:
            meta = (
                self.sheets_api.spreadsheets()
                .get(spreadsheetId=item.id, fields="sheets(properties(title,sheetType))")
                .execute(num_retries=2)
            )
            titles = [
                sheet["properties"]["title"]
                for sheet in meta.get("sheets", [])
                if sheet.get("properties", {}).get("sheetType", "GRID") == "GRID"
            ]
            parts: list[str] = []
            size = 0
            for start in range(0, len(titles), SHEETS_RANGES_PER_REQUEST):
                batch = titles[start : start + SHEETS_RANGES_PER_REQUEST]
                response = (
                    self.sheets_api.spreadsheets()
                    .values()
                    .batchGet(
                        spreadsheetId=item.id,
                        ranges=[_sheet_range(title) for title in batch],
                        valueRenderOption="FORMATTED_VALUE",
                        majorDimension="ROWS",
                    )
                    .execute(num_retries=2)
                )
                for title, value_range in zip(batch, response.get("valueRanges", [])):
                    lines = [f"Sheet: {title}"]
                    for row in value_range.get("values", []):
                        values = [str(value) for value in row]
                        if any(value.strip() for value in values):
                            lines.append(" | ".join(values))
                    block = "\n".join(lines)
                    size += len(block.encode("utf-8"))
                    if size > max_bytes:
                        raise DriveAccessError(
                            f"'{item.name}' exceeds the configured download limit"
                        )
                    parts.append(block)
            return "\n".join(parts), None
        except HttpError:
            # Sheets API disabled or refused: the first tab is still exportable.
            data = self._transfer(item, "text/csv", max_bytes)
            rows = csv.reader(io.StringIO(data.decode("utf-8", errors="replace")))
            text = "\n".join(" | ".join(row) for row in rows if any(cell.strip() for cell in row))
            return text, (
                f"Only the first tab of '{item.name}' could be read: it is too large "
                "for Google to export and the Sheets API was unavailable."
            )

    def _transfer(self, item: DriveFile, export_mime: str | None, max_bytes: int) -> bytes:
        try:
            api = self.api
            if export_mime:
                request = api.files().export_media(fileId=item.id, mimeType=export_mime)
            else:
                request = api.files().get_media(fileId=item.id, supportsAllDrives=True)
            destination = io.BytesIO()
            # Fetch up to max_bytes in a single request instead of serial 1 MiB
            # range requests, while still enforcing the byte ceiling per chunk.
            chunk_size = max(max_bytes, 1024 * 1024)
            downloader = MediaIoBaseDownload(destination, request, chunksize=chunk_size)
            done = False
            while not done:
                _, done = downloader.next_chunk()
                if destination.tell() > max_bytes:
                    raise DriveAccessError(f"'{item.name}' exceeds the configured download limit")
            return destination.getvalue()
        except HttpError as exc:
            if EXPORT_TOO_LARGE in _http_reasons(exc):
                raise _ExportTooLarge(item.id) from exc
            raise DriveAccessError(f"could not download '{item.name}'") from exc
