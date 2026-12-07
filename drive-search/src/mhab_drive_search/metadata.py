from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from googleapiclient.errors import HttpError

from .drive import DriveAccessError, DriveFile, FOLDER_MIME_TYPE
from .extract import SUPPORTED_MIME_TYPES
from .ranking import normalized_version_name, recency_score, tokenize


ProgressReporter = Callable[[dict[str, Any]], None]
INDEX_FIELDS = (
    "id,name,mimeType,modifiedTime,createdTime,parents,webViewLink,size,trashed"
)
DEFAULT_MIN_SYNC_INTERVAL_SECONDS = 10.0


@dataclass(slots=True)
class MetadataCandidate:
    file_id: str
    title: str
    path: str
    mime_type: str
    modified_time: str
    size: int | None
    url: str
    score: float


class MetadataIndex:
    """Small metadata-only SQLite index kept current with Drive Changes API."""

    def __init__(
        self,
        path: Path,
        root_folder_id: str,
        min_sync_interval_seconds: float = DEFAULT_MIN_SYNC_INTERVAL_SECONDS,
    ):
        self.path = path
        self.root_folder_id = root_folder_id
        self.min_sync_interval_seconds = max(0.0, min_sync_interval_seconds)
        self._last_sync_monotonic: float | None = None
        self._lock = Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize_schema(self) -> None:
        with self._connect() as connection:
            existing_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(items)").fetchall()
            }
            if "description" in existing_columns:
                connection.execute("DROP TABLE IF EXISTS items_fts")
                connection.execute("DROP TABLE IF EXISTS items")
                connection.execute("DELETE FROM state")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    modified_time TEXT NOT NULL,
                    parent_id TEXT,
                    path TEXT NOT NULL,
                    size INTEGER,
                    web_view_link TEXT NOT NULL,
                    is_folder INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_items_parent ON items(parent_id);
                CREATE INDEX IF NOT EXISTS idx_items_folder ON items(is_folder);
                CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
                    id UNINDEXED,
                    name,
                    path,
                    tokenize='unicode61 remove_diacritics 2'
                );
                """
            )

    @staticmethod
    def _item_from_api(raw: dict[str, Any], parent_id: str | None, path: str) -> dict[str, Any]:
        modified = raw.get("modifiedTime") or raw.get("createdTime") or datetime.now(
            timezone.utc
        ).isoformat()
        return {
            "id": raw["id"],
            "name": raw.get("name", "Untitled"),
            "mime_type": raw.get("mimeType", "application/octet-stream"),
            "modified_time": modified,
            "parent_id": parent_id,
            "path": path,
            "size": int(raw["size"]) if raw.get("size") else None,
            "web_view_link": raw.get("webViewLink")
            or f"https://drive.google.com/open?id={raw['id']}",
            "is_folder": int(raw.get("mimeType") == FOLDER_MIME_TYPE),
        }

    @staticmethod
    def _upsert(connection: sqlite3.Connection, item: dict[str, Any]) -> None:
        connection.execute("DELETE FROM items_fts WHERE id = ?", (item["id"],))
        connection.execute(
            """
            INSERT INTO items (
                id,name,mime_type,modified_time,parent_id,path,size,web_view_link,is_folder
            ) VALUES (
                :id,:name,:mime_type,:modified_time,:parent_id,:path,:size,:web_view_link,:is_folder
            )
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                mime_type=excluded.mime_type,
                modified_time=excluded.modified_time,
                parent_id=excluded.parent_id,
                path=excluded.path,
                size=excluded.size,
                web_view_link=excluded.web_view_link,
                is_folder=excluded.is_folder
            """,
            item,
        )
        connection.execute(
            "INSERT INTO items_fts(id,name,path) VALUES (?,?,?)",
            (item["id"], item["name"], item["path"]),
        )

    @staticmethod
    def _delete_subtree(connection: sqlite3.Connection, item_id: str) -> None:
        ids = [
            row[0]
            for row in connection.execute(
                """
                WITH RECURSIVE subtree(id) AS (
                    SELECT id FROM items WHERE id = ?
                    UNION ALL
                    SELECT items.id FROM items JOIN subtree ON items.parent_id = subtree.id
                ) SELECT id FROM subtree
                """,
                (item_id,),
            )
        ]
        if not ids:
            return
        connection.executemany("DELETE FROM items_fts WHERE id = ?", ((value,) for value in ids))
        connection.executemany("DELETE FROM items WHERE id = ?", ((value,) for value in reversed(ids)))

    def _state(self, connection: sqlite3.Connection, key: str) -> str | None:
        row = connection.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _set_state(connection: sqlite3.Connection, key: str, value: str) -> None:
        connection.execute(
            "INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def ensure_current(
        self,
        repository: Any,
        progress: ProgressReporter | None = None,
        force: bool = False,
    ) -> None:
        with self._lock:
            with self._connect() as connection:
                token = self._state(connection, "changes_page_token")
                indexed_root = self._state(connection, "root_folder_id")
                count = connection.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            if indexed_root != self.root_folder_id or not token or not count:
                self.rebuild(repository, progress)
                return
            if (
                not force
                and self.min_sync_interval_seconds > 0
                and self._last_sync_monotonic is not None
                and (time.monotonic() - self._last_sync_monotonic) < self.min_sync_interval_seconds
            ):
                if progress:
                    progress({"phase": "metadata_changes", "changed_files": 0, "cached": True})
                return
            self.apply_changes(repository, progress)

    def rebuild(self, repository: Any, progress: ProgressReporter | None = None) -> None:
        if progress:
            progress({"phase": "metadata_index", "indexed_files": 0, "indexed_folders": 0})
        try:
            start_token = (
                repository.api.changes()
                .getStartPageToken(supportsAllDrives=True)
                .execute()["startPageToken"]
            )
            root = (
                repository.api.files()
                .get(
                    fileId=self.root_folder_id,
                    fields=INDEX_FIELDS,
                    supportsAllDrives=True,
                )
                .execute()
            )
        except (HttpError, OSError) as exc:
            raise DriveAccessError("could not initialize the Drive metadata index") from exc

        root_name = root.get("name", "MHAB Team Folder")
        root_item = self._item_from_api(root, None, root_name)
        items: dict[str, dict[str, Any]] = {self.root_folder_id: root_item}
        pending: list[tuple[str, str, str | None]] = [(self.root_folder_id, root_name, None)]
        indexed_files = 0
        indexed_folders = 1

        try:
            while pending:
                current, pending = pending[:100], pending[100:]
                pages: dict[str, tuple[dict[str, Any] | None, Exception | None]] = {}
                batch = repository.api.new_batch_http_request()

                def capture(request_id: str, response: dict | None, exception: Exception | None) -> None:
                    pages[request_id] = (response, exception)

                for index, (parent_id, _, page_token) in enumerate(current):
                    batch.add(
                        repository.api.files().list(
                            q=f"'{parent_id}' in parents and trashed = false",
                            fields=f"nextPageToken,files({INDEX_FIELDS})",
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

                for index, (parent_id, parent_path, _) in enumerate(current):
                    response, exception = pages.get(str(index), (None, None))
                    if exception is not None:
                        raise exception
                    if response is None:
                        raise DriveAccessError("Drive returned an incomplete metadata batch")
                    for raw in response.get("files", []):
                        item_path = f"{parent_path}/{raw.get('name', 'Untitled')}"
                        item = self._item_from_api(raw, parent_id, item_path)
                        if item["id"] not in items:
                            items[item["id"]] = item
                            if item["is_folder"]:
                                indexed_folders += 1
                                pending.append((item["id"], item_path, None))
                            else:
                                indexed_files += 1
                    if response.get("nextPageToken"):
                        pending.append((parent_id, parent_path, response["nextPageToken"]))
                if progress:
                    progress(
                        {
                            "phase": "metadata_index",
                            "indexed_files": indexed_files,
                            "indexed_folders": indexed_folders,
                        }
                    )
        except (HttpError, OSError) as exc:
            raise DriveAccessError("could not enumerate Drive metadata") from exc

        with self._connect() as connection:
            connection.execute("DELETE FROM items_fts")
            connection.execute("DELETE FROM items")
            for item in items.values():
                self._upsert(connection, item)
            self._set_state(connection, "changes_page_token", start_token)
            self._set_state(connection, "root_folder_id", self.root_folder_id)
        self.apply_changes(repository, progress)

    def apply_changes(self, repository: Any, progress: ProgressReporter | None = None) -> None:
        with self._connect() as connection:
            page_token = self._state(connection, "changes_page_token")
        if not page_token:
            self.rebuild(repository, progress)
            return

        changed_files = 0
        folder_changed = False
        try:
            while page_token:
                response = (
                    repository.api.changes()
                    .list(
                        pageToken=page_token,
                        pageSize=1000,
                        includeRemoved=True,
                        includeItemsFromAllDrives=True,
                        supportsAllDrives=True,
                        fields=f"nextPageToken,newStartPageToken,changes(fileId,removed,file({INDEX_FIELDS}))",
                    )
                    .execute()
                )
                with self._connect() as connection:
                    folders = {
                        row[0]: row[1]
                        for row in connection.execute(
                            "SELECT id,path FROM items WHERE is_folder = 1"
                        )
                    }
                    for change in response.get("changes", []):
                        file_id = change["fileId"]
                        raw = change.get("file") or {}
                        existing = connection.execute(
                            "SELECT is_folder FROM items WHERE id = ?", (file_id,)
                        ).fetchone()
                        if change.get("removed") or raw.get("trashed"):
                            if existing:
                                folder_changed = folder_changed or bool(existing[0])
                                self._delete_subtree(connection, file_id)
                            continue
                        if raw.get("mimeType") == FOLDER_MIME_TYPE:
                            if existing or any(parent in folders for parent in raw.get("parents", [])):
                                folder_changed = True
                            continue
                        parent_id = next(
                            (parent for parent in raw.get("parents", []) if parent in folders), None
                        )
                        if parent_id:
                            item = self._item_from_api(
                                raw,
                                parent_id,
                                f"{folders[parent_id]}/{raw.get('name', 'Untitled')}",
                            )
                            self._upsert(connection, item)
                            changed_files += 1
                        elif existing:
                            self._delete_subtree(connection, file_id)
                            changed_files += 1
                    next_page = response.get("nextPageToken")
                    new_start = response.get("newStartPageToken")
                    if new_start:
                        self._set_state(connection, "changes_page_token", new_start)
                if progress:
                    progress({"phase": "metadata_changes", "changed_files": changed_files})
                page_token = next_page
        except (HttpError, OSError) as exc:
            if getattr(getattr(exc, "resp", None), "status", None) == 410:
                self.rebuild(repository, progress)
                return
            raise DriveAccessError("could not refresh Drive metadata changes") from exc

        if folder_changed:
            self.rebuild(repository, progress)
            return
        self._last_sync_monotonic = time.monotonic()

    def search(
        self,
        queries: list[str],
        limit: int = 50,
        exclude_ids: set[str] | None = None,
    ) -> list[MetadataCandidate]:
        exclude_ids = exclude_ids or set()
        terms: list[str] = []
        for query in queries:
            for token in tokenize(query):
                if token not in terms:
                    terms.append(token)

        with self._connect() as connection:
            rows: dict[str, sqlite3.Row] = {}
            if terms:
                fts_query = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms[:24])
                try:
                    for row in connection.execute(
                        """
                        SELECT items.*, bm25(items_fts, 0.0, 6.0, 2.0) AS fts_rank
                        FROM items_fts JOIN items ON items.id = items_fts.id
                        WHERE items_fts MATCH ? AND items.is_folder = 0
                        ORDER BY fts_rank LIMIT 300
                        """,
                        (fts_query,),
                    ):
                        rows[row["id"]] = row
                except sqlite3.OperationalError:
                    rows = {}
            if len(rows) < limit:
                for row in connection.execute(
                    "SELECT *, 1000.0 AS fts_rank FROM items WHERE is_folder = 0"
                ):
                    rows.setdefault(row["id"], row)

        query_text = " ".join(queries).lower()
        query_tokens = set(terms)
        candidates: list[MetadataCandidate] = []
        for row in rows.values():
            if row["id"] in exclude_ids or row["mime_type"] not in SUPPORTED_MIME_TYPES:
                continue
            searchable = f"{row['name']} {row['path']}".lower()
            searchable_tokens = set(tokenize(searchable))
            overlap = len(query_tokens.intersection(searchable_tokens))
            fuzzy = SequenceMatcher(None, query_text[:500], searchable[:1000]).ratio()
            try:
                modified = datetime.fromisoformat(row["modified_time"].replace("Z", "+00:00"))
                recency = recency_score(modified)
            except ValueError:
                recency = 0.0
            fts_component = max(0.0, 20.0 - min(abs(float(row["fts_rank"])), 20.0))
            score = overlap * 12.0 + fuzzy * 8.0 + recency + fts_component
            candidates.append(
                MetadataCandidate(
                    file_id=row["id"],
                    title=row["name"],
                    path=row["path"],
                    mime_type=row["mime_type"],
                    modified_time=row["modified_time"],
                    size=row["size"],
                    url=row["web_view_link"],
                    score=round(score, 6),
                )
            )
        candidates.sort(key=lambda item: item.score, reverse=True)
        return candidates[:limit]

    def candidates_for_ids(self, file_ids: list[str]) -> dict[str, MetadataCandidate]:
        """Return supported, in-root files for content-search hits, scored by recency."""
        if not file_ids:
            return {}
        found: dict[str, MetadataCandidate] = {}
        with self._connect() as connection:
            for start in range(0, len(file_ids), 500):
                batch = file_ids[start : start + 500]
                placeholders = ",".join("?" for _ in batch)
                for row in connection.execute(
                    f"SELECT * FROM items WHERE id IN ({placeholders}) AND is_folder = 0",
                    batch,
                ):
                    if row["mime_type"] not in SUPPORTED_MIME_TYPES:
                        continue
                    try:
                        modified = datetime.fromisoformat(row["modified_time"].replace("Z", "+00:00"))
                        recency = recency_score(modified)
                    except ValueError:
                        recency = 0.0
                    found[row["id"]] = MetadataCandidate(
                        file_id=row["id"],
                        title=row["name"],
                        path=row["path"],
                        mime_type=row["mime_type"],
                        modified_time=row["modified_time"],
                        size=row["size"],
                        url=row["web_view_link"],
                        score=round(recency, 6),
                    )
        return found

    def get_files(self, file_ids: list[str]) -> list[DriveFile]:
        if not file_ids:
            return []
        placeholders = ",".join("?" for _ in file_ids)
        with self._connect() as connection:
            rows = {
                row["id"]: row
                for row in connection.execute(
                    f"SELECT * FROM items WHERE id IN ({placeholders}) AND is_folder = 0",
                    file_ids,
                )
            }
        files: list[DriveFile] = []
        for file_id in file_ids:
            row = rows.get(file_id)
            if not row or row["mime_type"] not in SUPPORTED_MIME_TYPES:
                continue
            files.append(self._row_to_file(row))
        return files

    @staticmethod
    def _row_to_file(row: sqlite3.Row) -> DriveFile:
        return DriveFile(
            id=row["id"],
            name=row["name"],
            mime_type=row["mime_type"],
            modified_time=datetime.fromisoformat(
                row["modified_time"].replace("Z", "+00:00")
            ),
            parents=[row["parent_id"]] if row["parent_id"] else [],
            web_view_link=row["web_view_link"],
            size=row["size"],
        )

    def newest_apparent_versions(
        self, selected: list[DriveFile]
    ) -> tuple[list[DriveFile], list[str]]:
        """Replace selected IDs with newer same-folder filename versions, if present."""
        if not selected:
            return [], []
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM items WHERE is_folder = 0").fetchall()
        groups: dict[tuple[str | None, str], list[sqlite3.Row]] = {}
        for row in rows:
            if row["mime_type"] not in SUPPORTED_MIME_TYPES:
                continue
            key = (row["parent_id"], normalized_version_name(row["name"]))
            groups.setdefault(key, []).append(row)

        resolved: list[DriveFile] = []
        notices: list[str] = []
        seen: set[str] = set()
        for item in selected:
            parent_id = item.parents[0] if item.parents else None
            versions = groups.get((parent_id, normalized_version_name(item.name)), [])
            if versions:
                newest_row = max(
                    versions,
                    key=lambda row: datetime.fromisoformat(
                        row["modified_time"].replace("Z", "+00:00")
                    ),
                )
                newest = self._row_to_file(newest_row)
                if len(versions) > 1:
                    newest.freshness_note = (
                        f"Newest of {len(versions)} apparent same-folder versions by Drive modified time"
                    )
                    notices.append(
                        f"Selected '{newest.name}' as the newest of {len(versions)} apparent same-folder versions."
                    )
            else:
                newest = item
            newest.relevance = item.relevance
            if newest.id not in seen:
                seen.add(newest.id)
                resolved.append(newest)
        return resolved, notices

    def stats(self) -> dict[str, int]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT SUM(CASE WHEN is_folder=1 THEN 1 ELSE 0 END), SUM(CASE WHEN is_folder=0 THEN 1 ELSE 0 END) FROM items"
            ).fetchone()
        return {"folders": int(row[0] or 0), "files": int(row[1] or 0)}
