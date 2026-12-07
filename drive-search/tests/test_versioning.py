import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_version_is_semantic_and_shared_by_both_packages():
    version = _version()
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version)
    for package in ("drive-search", "slack-bot"):
        pyproject = tomllib.loads(
            (ROOT / package / "pyproject.toml").read_text(encoding="utf-8")
        )
        assert pyproject["project"]["version"] == version


def test_changelog_has_a_section_for_the_current_version():
    assert f"## [{_version()}] - " in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_sidecar_reports_the_release_version():
    init = (ROOT / "drive-search" / "src" / "mhab_drive_search" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert f'__version__ = "{_version()}"' in init


def test_bot_reports_the_release_version():
    init = (ROOT / "slack-bot" / "src" / "mhab_slack_bot" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert f'__version__ = "{_version()}"' in init


def test_compose_runs_only_the_bot_and_the_sidecar():
    compose = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    assert "open-webui" not in compose
    assert "configure" not in compose
    assert "  slack-bot:" in compose
    assert "  drive-search:" in compose
