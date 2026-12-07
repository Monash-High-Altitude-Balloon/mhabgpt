"""Apply the small-scale deployment name without changing bundled frontend paths."""

import sys
from pathlib import Path


def resolve_env_file(target: Path) -> Path:
    if target.is_file():
        return target

    candidates = [
        target / "Lib" / "site-packages" / "open_webui" / "env.py",
        target / "open_webui" / "env.py",
    ]
    candidates.extend(target.glob("lib/python*/site-packages/open_webui/env.py"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Could not find Open WebUI env.py beneath {target}")


env_file = resolve_env_file(Path(sys.argv[1]))
source = env_file.read_text(encoding="utf-8")
suffix_logic = (
    "if WEBUI_NAME != 'Open WebUI':\n"
    "    WEBUI_NAME += ' (Open WebUI)'\n"
)

if suffix_logic in source:
    env_file.write_text(source.replace(suffix_logic, "", 1), encoding="utf-8")
elif "WEBUI_NAME += ' (Open WebUI)'" in source:
    raise RuntimeError("Open WebUI's branding implementation changed; review the patch.")
