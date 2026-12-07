"""Idempotently install the mandatory Drive filter and MHAB-GPT model preset."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIRECTORY = Path(
    os.environ.get("DATA_DIR", PROJECT_ROOT / "backend" / "shared" / "data")
)
SECRET_KEY_PATH = Path(
    os.environ.get("WEBUI_SECRET_KEY_FILE", DATA_DIRECTORY / ".webui_secret_key")
)
CONFIG_PATH = Path(
    os.environ.get(
        "MHAB_DRIVE_CONFIG_PATH",
        PROJECT_ROOT / "backend" / "shared" / "secrets" / "drive-search" / "config.env",
    )
)
FILTER_PATH = Path(
    os.environ.get(
        "MHAB_DRIVE_FILTER_PATH",
        PROJECT_ROOT / "customizations" / "drive_grounding_filter.py",
    )
)

FUNCTION_ID = "mhab_google_drive_grounding"
MODEL_ID = "mhab-gpt"
SERVICE_URL = os.environ.get("MHAB_DRIVE_SERVICE_URL", "http://127.0.0.1:8091")
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def project_version() -> str:
    """Return the release version from VERSION (image copy first, then the checkout)."""
    for candidate in (Path(__file__).with_name("VERSION"), PROJECT_ROOT / "VERSION"):
        if candidate.is_file():
            version = candidate.read_text(encoding="utf-8").strip()
            if not SEMVER.match(version):
                raise SystemExit(f"VERSION is not a semantic version: {version!r}")
            return version
    raise SystemExit("VERSION file not found next to the configurator or in the project root.")


def preset_name(version: str) -> str:
    return f"MHAB-GPT v{version}"


def load_private_config() -> dict[str, str]:
    values: dict[str, str] = {}
    if CONFIG_PATH.is_file():
        for raw_line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    for key, value in os.environ.items():
        if key.startswith("MHAB_DRIVE_"):
            values[key] = value
    return values


async def configure() -> None:
    secret_key = os.environ.get("WEBUI_SECRET_KEY", "").strip()
    if not secret_key and SECRET_KEY_PATH.is_file():
        secret_key = SECRET_KEY_PATH.read_text(encoding="utf-8").strip()
    if not secret_key:
        raise SystemExit(
            "OpenWebUI secret key is missing; set WEBUI_SECRET_KEY or WEBUI_SECRET_KEY_FILE"
        )
    if not FILTER_PATH.is_file():
        raise SystemExit(f"Drive filter source is missing: {FILTER_PATH}")

    os.environ["DATA_DIR"] = str(DATA_DIRECTORY)
    os.environ["WEBUI_SECRET_KEY"] = secret_key
    os.environ["ENABLE_VALVE_ENCRYPTION"] = "true"

    # Import only after the OpenWebUI environment is set.
    from open_webui.models.functions import FunctionForm, FunctionMeta, Functions
    from open_webui.models.config import Config
    from open_webui.models.models import ModelForm, Models
    from open_webui.models.users import Users
    from open_webui.utils.plugin import load_function_module_by_id, replace_imports

    users_result = await Users.get_users(limit=1000)
    administrators = [user for user in users_result["users"] if user.role == "admin"]
    if not administrators:
        raise SystemExit("No OpenWebUI administrator account exists.")
    owner = administrators[0]

    private_config = load_private_config()
    existing_model = await Models.get_model_by_id(MODEL_ID)
    # The base model is deployment configuration (environment or the private
    # Drive config). Without it, an existing preset keeps its current base.
    base_model_id = (
        os.environ.get("MHAB_BASE_MODEL_ID", "").strip()
        or private_config.get("MHAB_BASE_MODEL_ID", "").strip()
        or (existing_model.base_model_id if existing_model else "")
    )
    if not base_model_id:
        raise SystemExit(
            "Set MHAB_BASE_MODEL_ID (environment or private config) to the Open WebUI "
            "model that the MHAB-GPT preset should wrap."
        )
    service_token = private_config.get("MHAB_DRIVE_SERVICE_TOKEN", "")
    if len(service_token) < 32:
        raise SystemExit("The Drive sidecar service token is missing or invalid.")

    source = replace_imports(FILTER_PATH.read_text(encoding="utf-8"))
    function_module, function_type, manifest = await load_function_module_by_id(
        FUNCTION_ID, content=source
    )
    if function_type != "filter":
        raise SystemExit("The Drive grounding function did not load as an OpenWebUI filter.")

    function_meta = FunctionMeta(
        description="Mandatory live, read-only retrieval from the configured MHAB Google Drive folder.",
        manifest=manifest,
    )
    existing_function = await Functions.get_function_by_id(FUNCTION_ID)
    if existing_function is None:
        created = await Functions.insert_new_function(
            owner.id,
            "filter",
            FunctionForm(
                id=FUNCTION_ID,
                name="MHAB Google Drive Grounding",
                content=source,
                meta=function_meta,
            ),
        )
        if created is None:
            raise SystemExit("OpenWebUI could not create the Drive grounding filter.")
    else:
        updated = await Functions.update_function_by_id(
            FUNCTION_ID,
            {
                "user_id": owner.id,
                "name": "MHAB Google Drive Grounding",
                "type": "filter",
                "content": source,
                "meta": function_meta.model_dump(),
            },
        )
        if updated is None:
            raise SystemExit("OpenWebUI could not update the Drive grounding filter.")

    valves = function_module.valves.model_dump()
    valves.update(
        {
            "service_url": SERVICE_URL,
            "service_token": service_token,
            "timeout_seconds": 180.0,
            "max_history_tokens": 6000,
            "candidate_limit": 50,
            "max_selected_files": 5,
            "fail_closed": True,
        }
    )
    if await Functions.update_function_valves_by_id(FUNCTION_ID, valves) is None:
        raise SystemExit("OpenWebUI could not save the Drive filter valves.")
    if await Functions.update_function_by_id(
        FUNCTION_ID, {"is_active": True, "is_global": False}
    ) is None:
        raise SystemExit("OpenWebUI could not activate the Drive grounding filter.")

    public_read = [
        {
            "principal_type": "user",
            "principal_id": "*",
            "permission": "read",
        }
    ]
    version = project_version()
    model_form = ModelForm(
        id=MODEL_ID,
        base_model_id=base_model_id,
        name=preset_name(version),
        params={},
        meta={
            "description": "Search engine for MHAB Database",
            "capabilities": {},
            "filterIds": [FUNCTION_ID],
            # An empty list (not null) hides Open WebUI's generic example prompts.
            "suggestion_prompts": [],
        },
        access_grants=public_read,
        is_active=True,
    )
    if existing_model is None:
        model = await Models.insert_new_model(model_form, owner.id)
    else:
        model = await Models.update_model_by_id(MODEL_ID, model_form)
    if model is None:
        raise SystemExit("OpenWebUI could not create or update the MHAB-GPT model preset.")

    await Config.upsert(
        {
            "ui.default_models": MODEL_ID,
            "ui.default_pinned_models": MODEL_ID,
            "ui.prompt_suggestions": [],
        }
    )

    print(
        f"Configured default OpenWebUI model '{preset_name(version)}' with mandatory, "
        "non-global MHAB Google Drive Grounding."
    )


if __name__ == "__main__":
    asyncio.run(configure())
