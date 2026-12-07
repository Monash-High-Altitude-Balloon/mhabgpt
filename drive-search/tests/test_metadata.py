from mhab_drive_search.metadata import MetadataIndex


def _item(file_id: str, name: str, path: str, modified: str):
    return {
        "id": file_id,
        "name": name,
        "mime_type": "text/plain",
        "modified_time": modified,
        "parent_id": "root",
        "path": path,
        "size": 123,
        "web_view_link": f"https://drive.google.com/{file_id}",
        "is_folder": 0,
    }


def test_metadata_index_shortlists_without_storing_document_content(tmp_path):
    index = MetadataIndex(tmp_path / "metadata.sqlite3", "root")
    with index._connect() as connection:
        index._upsert(
            connection,
            _item(
                "contacts",
                "Team contact directory",
                "MHAB/Administration/Team contact directory",
                "2026-09-30T00:00:00Z",
            ),
        )
        index._upsert(
            connection,
            _item(
                "thermal",
                "Thermal strap calculations",
                "MHAB/Engineering/Thermal strap calculations",
                "2026-09-29T00:00:00Z",
            ),
        )

    results = index.search(["team phone contacts"], limit=10)
    assert results[0].file_id == "contacts"
    assert index.get_files(["contacts", "outside-root"])[0].id == "contacts"

    with index._connect() as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(items)").fetchall()
        }
    assert "content" not in columns
    assert "text" not in columns


class _Request:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return self.response


class _Changes:
    def __init__(self, response):
        self.response = response
        self.list_kwargs = None

    def list(self, **kwargs):
        self.list_kwargs = kwargs
        return _Request(self.response)


class _Api:
    def __init__(self, response):
        self._changes = _Changes(response)

    def changes(self):
        return self._changes


class _Repository:
    def __init__(self, response):
        self.api = _Api(response)


def test_changes_feed_updates_metadata_and_advances_token(tmp_path):
    index = MetadataIndex(tmp_path / "metadata.sqlite3", "root")
    root = {
        "id": "root",
        "name": "MHAB",
        "mime_type": "application/vnd.google-apps.folder",
        "modified_time": "2026-09-01T00:00:00Z",
        "parent_id": None,
        "path": "MHAB",
        "size": None,
        "web_view_link": "https://drive.google.com/root",
        "is_folder": 1,
    }
    with index._connect() as connection:
        index._upsert(connection, root)
        index._upsert(
            connection,
            _item("procedure", "Procedure v1", "MHAB/Procedure v1", "2026-09-01T00:00:00Z"),
        )
        index._set_state(connection, "root_folder_id", "root")
        index._set_state(connection, "changes_page_token", "token-1")

    repository = _Repository(
        {
            "newStartPageToken": "token-2",
            "changes": [
                {
                    "fileId": "procedure",
                    "file": {
                        "id": "procedure",
                        "name": "Procedure v2",
                        "mimeType": "text/plain",
                        "modifiedTime": "2026-10-01T00:00:00Z",
                        "parents": ["root"],
                        "webViewLink": "https://drive.google.com/procedure",
                        "size": "456",
                    },
                }
            ],
        }
    )
    progress = []
    index.apply_changes(repository, progress.append)

    assert index.search(["Procedure v2"], 10)[0].title == "Procedure v2"
    with index._connect() as connection:
        assert index._state(connection, "changes_page_token") == "token-2"
    assert progress[-1] == {"phase": "metadata_changes", "changed_files": 1}
    assert repository.api._changes.list_kwargs["includeRemoved"] is True


def test_selected_older_id_resolves_to_newest_same_folder_version(tmp_path):
    index = MetadataIndex(tmp_path / "metadata.sqlite3", "root")
    with index._connect() as connection:
        index._upsert(
            connection,
            _item("old", "Emergency Plan v1.txt", "MHAB/Emergency Plan v1.txt", "2025-01-01T00:00:00Z"),
        )
        index._upsert(
            connection,
            _item("new", "Emergency Plan v2.txt", "MHAB/Emergency Plan v2.txt", "2026-01-01T00:00:00Z"),
        )

    selected = index.get_files(["old"])
    newest, notices = index.newest_apparent_versions(selected)

    assert newest[0].id == "new"
    assert "Newest of 2 apparent same-folder versions" in newest[0].freshness_note
    assert notices
