import os
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path.home() / ".config" / "relaylm"
CONFIG_PATH = CONFIG_DIR / "config.yml"


def get_config_path() -> Path:
    return CONFIG_PATH


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH) as f:
        result = yaml.safe_load(f)
        return result if isinstance(result, dict) else {}


def save_config(config: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # Write then rename, so a crash never leaves a half-written config.
    tmp = CONFIG_PATH.with_suffix(".yml.tmp")
    with open(tmp, "w") as f:
        yaml.dump(config, f, default_flow_style=False)
    os.replace(tmp, CONFIG_PATH)
