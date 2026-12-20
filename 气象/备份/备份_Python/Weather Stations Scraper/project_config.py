"""Load scraper settings with the shared station workbook path."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Overall Configuration"))
from my_stations_metadata import get_my_stations_metadata_path, get_mongolia_records_path


def load_project_config():
    config_path = Path(__file__).resolve().with_name("config.json")
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    config["station_list_path"] = str(get_my_stations_metadata_path())
    config["mongolia_records"]["path"] = str(get_mongolia_records_path())
    return config
