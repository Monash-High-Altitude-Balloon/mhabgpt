import time

from mhab_drive_search.drive import DriveRepository


class FakeRequest:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class FakeFiles:
    def __init__(self):
        self.search_queries: list[str] = []

    def get(self, **kwargs):
        assert kwargs["fileId"] == "fixed-root"
        assert kwargs["supportsAllDrives"] is True
        return FakeRequest(
            {
                "id": "fixed-root",
                "name": "MHAB",
                "mimeType": "application/vnd.google-apps.folder",
                "trashed": False,
            }
        )

    def list(self, **kwargs):
        query = kwargs["q"]
        assert kwargs["supportsAllDrives"] is True
        assert kwargs["includeItemsFromAllDrives"] is True
        if "mimeType = 'application/vnd.google-apps.folder'" in query:
            if "'fixed-root' in parents" in query:
                return FakeRequest({"files": [{"id": "nested-folder"}]})
            return FakeRequest({"files": []})

        self.search_queries.append(query)
        return FakeRequest(
            {
                "files": [
                    {
                        "id": "current-policy",
                        "name": "Emergency Policy.txt",
                        "mimeType": "text/plain",
                        "modifiedTime": "2026-09-30T00:00:00Z",
                        "parents": ["nested-folder"],
                        "webViewLink": "https://drive.google.com/current-policy",
                    }
                ]
            }
        )


class FakeApi:
    def __init__(self):
        self.files_resource = FakeFiles()

    def files(self):
        return self.files_resource


def test_search_queries_are_restricted_to_fixed_root_and_descendants():
    repository = DriveRepository.__new__(DriveRepository)
    repository.api = FakeApi()
    repository.root_folder_id = "fixed-root"
    repository.folder_cache_ttl_seconds = 900
    repository.root_name = None
    repository._folder_ids = []
    repository._folder_cache_time = time.monotonic()

    repository.verify_root()
    folders = repository.folder_ids(force=True)
    results = repository.search("emergency policy", candidate_limit=5)

    assert folders == ["fixed-root", "nested-folder"]
    assert [result.id for result in results] == ["current-policy"]
    assert repository.api.files_resource.search_queries
    for query in repository.api.files_resource.search_queries:
        assert "'fixed-root' in parents" in query
        assert "'nested-folder' in parents" in query
        assert "trashed = false" in query

