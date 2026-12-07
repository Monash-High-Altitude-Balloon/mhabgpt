import importlib.util
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "configure_drive_grounding", ROOT / "customizations" / "configure_drive_grounding.py"
)
CONFIGURE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(CONFIGURE)


def _version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_version_is_semantic_and_shared_by_the_package():
    version = _version()
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version)
    pyproject = tomllib.loads((ROOT / "drive-search" / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == version


def test_changelog_has_a_section_for_the_current_version():
    assert f"## [{_version()}] - " in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_preset_name_carries_the_version():
    assert CONFIGURE.project_version() == _version()
    assert CONFIGURE.preset_name(_version()) == f"MHAB-GPT v{_version()}"


def test_open_webui_image_ships_the_version_file():
    dockerfile = (ROOT / "deploy" / "open-webui.Dockerfile").read_text(encoding="utf-8")
    assert "COPY VERSION /opt/mhab/VERSION" in dockerfile


def test_portal_is_mhab_search_and_model_is_mhab_gpt():
    compose = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    launcher = (ROOT / "start-open-webui.bat").read_text(encoding="utf-8")
    assert "WEBUI_NAME: MHAB-SEARCH" in compose
    assert 'set "WEBUI_NAME=MHAB-SEARCH"' in launcher
    assert CONFIGURE.preset_name("1.2.3") == "MHAB-GPT v1.2.3"
