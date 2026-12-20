"""Shared location of the station metadata workbook on this computer."""

import json
import os
import tempfile
from pathlib import Path


CONFIG_PATH = Path(__file__).resolve().with_name("myStationsMetadata.config.json")
CONFIG_KEY = "myStationsMetadata"
MONGOLIA_RECORDS_KEY = "mongoliaRecords"


def _read_config() -> dict:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError(f"Expected a JSON object in {CONFIG_PATH}")
    return config


def _workbook_path(value: object, key: str = CONFIG_KEY) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Set {key} to the workbook path in {CONFIG_PATH}")
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{key} must be an absolute path in {CONFIG_PATH}")
    return path


def get_my_stations_metadata_path() -> Path:
    return _workbook_path(_read_config().get(CONFIG_KEY))


def get_mongolia_records_path() -> Path:
    return _workbook_path(_read_config().get(MONGOLIA_RECORDS_KEY), MONGOLIA_RECORDS_KEY)


def set_my_stations_metadata_path(value: str | Path) -> Path:
    """Update the shared setting while preserving any other configuration keys."""
    path = _workbook_path(str(value))
    config = _read_config()
    config[CONFIG_KEY] = str(path)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=CONFIG_PATH.parent, delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(config, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_path, CONFIG_PATH)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return path
