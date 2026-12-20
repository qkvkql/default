from __future__ import annotations

import json
import math
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests
from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Overall Configuration"))
from my_stations_metadata import get_my_stations_metadata_path, set_my_stations_metadata_path


ROOT = Path(__file__).resolve().parent
SETTINGS_FILE = ROOT / "settings.json"
REQUIRED_COLUMNS = ("id", "cn_name", "min", "max", "avg", "data_note")
TSV_COLUMNS = ("id", "cn_name", "date", "min", "max", "avg", "data_note")
app = Flask(__name__)
app.secret_key = "local-temperature-records-console"


class ImportProblem(Exception):
    pass


def load_settings() -> dict[str, str]:
    defaults = {
        "apps_script_url": "",
        "apps_script_key": "",
    }
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            defaults.update({key: str(saved.get(key, defaults[key])) for key in defaults})
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    defaults["excel_path"] = str(get_my_stations_metadata_path())
    return defaults


def save_settings(settings: dict[str, str]) -> None:
    local_settings = {key: value for key, value in settings.items() if key != "excel_path"}
    SETTINGS_FILE.write_text(json.dumps(local_settings, ensure_ascii=False, indent=2), encoding="utf-8")


def save_form_settings(form) -> None:
    settings = load_settings()
    original_path = form.get("original_excel_path", settings["excel_path"])
    requested_path = form.get("excel_path", original_path).strip()
    if requested_path != original_path:
        if original_path != settings["excel_path"]:
            raise ValueError("The shared workbook path changed. Reload the page before changing it.")
        set_my_stations_metadata_path(requested_path)
    for key in ("apps_script_url", "apps_script_key"):
        if key in form:
            settings[key] = form.get(key, "").strip()
    save_settings(settings)


def clean_id(value: Any) -> int | float | str:
    if value is None or str(value).strip() == "":
        raise ValueError("id is blank")
    if isinstance(value, bool):
        raise ValueError("id cannot be a boolean")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float, str)):
        return value if not isinstance(value, str) else value.strip()
    raise ValueError("id must be text or a number")


def clean_temperature(value: Any, column: str) -> int | float | str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        raise ValueError(f"{column} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{column} must be numeric") from None
    if not math.isfinite(number):
        raise ValueError(f"{column} must be a finite number")
    return int(number) if number.is_integer() else number


def clean_note(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_iso_date(raw_value: Any, message: str) -> str:
    value = str(raw_value or "").strip()
    try:
        parsed_date = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ImportProblem(message) from None
    if parsed_date.isoformat() != value:
        raise ImportProblem(message)
    return value


def metadata_text(value: Any) -> str:
    """Render workbook values consistently for keyword matching."""
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_station_metadata(criteria: list[dict[str, str]] | None = None) -> tuple[list[str], set[str]]:
    """Read the station sheet's columns and, when requested, matching station IDs."""
    path = Path(load_settings()["excel_path"]).expanduser()
    if not path.is_file():
        raise ImportProblem(f"Station workbook not found: {path}")
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise ImportProblem(f"Could not open the station workbook: {exc}") from exc

    try:
        sheet = None
        headers = ()
        for candidate in workbook.worksheets:
            row = next(candidate.iter_rows(min_row=1, max_row=1, values_only=True), ())
            names = {metadata_text(value).casefold() for value in row}
            if {"id", "cn_name"}.issubset(names):
                if sheet is None or candidate.title == "站点信息和记录":
                    sheet, headers = candidate, row
                if candidate.title == "站点信息和记录":
                    break
        if sheet is None:
            raise ImportProblem("Could not find a station worksheet with id and cn_name headers in row 1.")

        positions: dict[str, int] = {}
        columns: list[str] = []
        for index, value in enumerate(headers):
            name = metadata_text(value)
            if not name:
                continue
            key = name.casefold()
            if key in positions:
                raise ImportProblem(f"Duplicate station metadata column: {name}")
            positions[key] = index
            columns.append(name)

        if not criteria:
            return columns, set()

        checks = []
        for criterion in criteria:
            column = criterion["column"].casefold()
            if column not in positions:
                raise ImportProblem(f"Unknown station metadata column: {criterion['column']}. Reload the page to refresh the columns.")
            checks.append((positions[column], criterion["keyword"].casefold()))

        id_index = positions["id"]
        max_index = max(id_index, *(index for index, _ in checks))
        station_ids: set[str] = set()
        for row in sheet.iter_rows(min_row=2, max_col=max_index + 1, values_only=True):
            if all(keyword in metadata_text(row[index]).casefold() for index, keyword in checks):
                station_id = metadata_text(row[id_index])
                if station_id:
                    station_ids.add(station_id)
        return columns, station_ids
    finally:
        workbook.close()


def read_temperature_records(selected_date: str) -> dict[str, Any]:
    selected_date = parse_iso_date(selected_date, "Enter the date in YYYY-MM-DD format.")

    excel_path = Path(load_settings()["excel_path"]).expanduser()
    if not excel_path.is_file():
        raise ImportProblem(f"Excel file not found: {excel_path}")

    try:
        workbook = load_workbook(excel_path, read_only=True, data_only=True)
    except Exception as exc:
        raise ImportProblem(f"Could not open the Excel file: {exc}") from exc

    try:
        wanted = {name: None for name in REQUIRED_COLUMNS}
        sheet = None
        for candidate in workbook.worksheets:
            headers = next(candidate.iter_rows(min_row=1, max_row=1, values_only=True), ())
            positions = {
                str(value).strip().lower(): index
                for index, value in enumerate(headers)
                if value is not None
            }
            if all(name in positions for name in REQUIRED_COLUMNS):
                sheet = candidate
                wanted = positions
                if candidate.title == "站点信息和记录":
                    break
        if sheet is None:
            raise ImportProblem(
                "Could not find a worksheet with the columns id, cn_name, min, max, avg, and data_note in row 1."
            )

        selected_indexes = [wanted[name] for name in REQUIRED_COLUMNS]
        max_column = max(selected_indexes) + 1
        records: list[dict[str, Any]] = []
        partial: list[dict[str, Any]] = []
        errors: list[str] = []
        seen_ids: set[str] = set()

        for excel_row, cells in enumerate(
            sheet.iter_rows(min_row=2, max_col=max_column, values_only=True), start=2
        ):
            values = {
                name: (cells[wanted[name]] if wanted[name] < len(cells) else None)
                for name in REQUIRED_COLUMNS
            }
            temperature_values = {name: values[name] for name in ("min", "max", "avg")}
            present = [name for name, value in temperature_values.items() if value not in (None, "")]
            if not present:
                continue
            if values["id"] in (None, "") and values["cn_name"] in (None, ""):
                # The workbook has a trailing END marker in the min column.
                # Rows without either station identifier are not station records.
                continue
            missing = [name for name in ("min", "max", "avg") if name not in present]
            try:
                record_id = clean_id(values["id"])
                cn_name = str(values["cn_name"]).strip() if values["cn_name"] is not None else ""
                if not cn_name:
                    raise ValueError("cn_name is blank")
                id_key = str(record_id)
                if id_key in seen_ids:
                    raise ValueError(f"duplicate id {id_key} in the source sheet")
                seen_ids.add(id_key)
                records.append(
                    {
                        "id": record_id,
                        "cn_name": cn_name,
                        "date": selected_date,
                        "min": clean_temperature(values["min"], "min"),
                        "max": clean_temperature(values["max"], "max"),
                        "avg": clean_temperature(values["avg"], "avg"),
                        "data_note": clean_note(values["data_note"]),
                    }
                )
                if missing:
                    partial.append(
                        {
                            "excel_row": excel_row,
                            "id": str(record_id),
                            "cn_name": cn_name,
                            "missing": ", ".join(missing),
                        }
                    )
            except ValueError as exc:
                errors.append(f"Excel row {excel_row}: {exc}")

        if errors:
            raise ImportProblem("Some temperature rows need correction before import: " + "; ".join(errors[:8]))
        if not records:
            raise ImportProblem("No rows have complete min, max, and avg values to import.")

        return {
            "date": selected_date,
            "sheet_name": sheet.title,
            "records": records,
            "partial": partial,
            "total_rows": len(records),
        }
    finally:
        workbook.close()


def call_apps_script(payload: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    endpoint = settings["apps_script_url"].strip()
    key = settings["apps_script_key"].strip()
    if not endpoint:
        raise ImportProblem("Save the Apps Script web app URL in Local settings first.")
    if not endpoint.startswith("https://script.google.com/macros/s/") or not endpoint.endswith("/exec"):
        raise ImportProblem("The Apps Script URL should be the deployed web app URL ending in /exec.")
    if not key:
        raise ImportProblem("Save the matching Shared access key in Local settings first.")
    request_body = {**payload, "accessKey": key}
    try:
        response = requests.post(endpoint, json=request_body, timeout=120)
        response.raise_for_status()
        result = response.json()
    except requests.RequestException as exc:
        raise ImportProblem(f"Could not reach Apps Script: {exc}") from exc
    except ValueError as exc:
        raise ImportProblem(f"Apps Script returned an unreadable response: {exc}") from exc
    if not isinstance(result, dict) or not result.get("ok"):
        error = result.get("error", "Apps Script did not accept the request.") if isinstance(result, dict) else "Apps Script returned an unexpected response."
        raise ImportProblem(str(error))
    return result


@app.get("/")
def index():
    today_date = date.today().isoformat()
    selected_date = request.args.get("date", today_date)
    return render_template(
        "index.html",
        settings=load_settings(),
        selected_date=selected_date,
        today_date=today_date,
        preview=None,
    )


@app.post("/settings")
def update_settings():
    try:
        save_form_settings(request.form)
    except (OSError, ValueError) as exc:
        flash(f"Could not save settings: {exc}", "error")
        return redirect(url_for("index"))
    flash("Settings saved on this computer.", "success")
    return redirect(url_for("index"))


@app.post("/connect")
def connect():
    if request.form:
        try:
            save_form_settings(request.form)
        except (OSError, ValueError) as exc:
            flash(f"Could not save settings: {exc}", "error")
            return redirect(url_for("index"))
    try:
        result = call_apps_script({"action": "ping"})
        spreadsheet_name = result.get("spreadsheetName", "Google Spreadsheet")
        supported = result.get("supportedActions")
        required_actions = ("scanNameConflicts", "unifyNames", "upsertSort", "sortSpreadsheet", "queryByStationIds")
        if isinstance(supported, list) and all(action in supported for action in required_actions):
            flash(f"Connected successfully to {spreadsheet_name} (latest Apps Script actions active).", "success")
        else:
            flash(
                f"Connected to {spreadsheet_name}, but this /exec URL is still running an older Apps Script version "
                f"missing some latest features (name unification, auto-sorting, or station metadata search). Save Code.gs, choose Deploy > "
                f"Manage deployments > Edit > Version: New version > Deploy (or update the /exec URL here if you created a new deployment).",
                "error",
            )
    except ImportProblem as exc:
        flash(str(exc), "error")
    return redirect(url_for("index"))


@app.post("/preview")
def preview():
    selected_date = request.form.get("record_date", "").strip()
    try:
        preview_data = read_temperature_records(selected_date)
    except ImportProblem as exc:
        preview_data = {"error": str(exc)}
    return render_template(
        "index.html",
        settings=load_settings(),
        selected_date=selected_date,
        today_date=date.today().isoformat(),
        preview=preview_data,
    )


@app.post("/update")
def update_spreadsheet():
    selected_date = request.form.get("record_date", "").strip()
    try:
        preview_data = read_temperature_records(selected_date)
        result = call_apps_script({"action": "upsert", "records": preview_data["records"]})
        flash(
            f"Update succeeded for {selected_date}: {result.get('inserted', 0)} new rows added, "
            f"{result.get('updated', 0)} existing rows updated. "
            f"{len(preview_data['partial'])} rows with some blank temperature values were included.",
            "success",
        )
    except ImportProblem as exc:
        flash(str(exc), "error")
    return redirect(url_for("index", date=selected_date))


@app.get("/metadata-columns")
def metadata_columns():
    try:
        columns, _ = read_station_metadata()
        return jsonify({"ok": True, "columns": columns})
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/query")
def query_spreadsheet():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form

    filter_by = str(payload.get("filter_by", "")).strip()
    keyword = str(payload.get("keyword", "")).strip()
    raw_start = str(payload.get("start_date", "")).strip()
    raw_end = str(payload.get("end_date", "")).strip()

    try:
        raw_criteria = payload.get("metadata_criteria", [])
        if not isinstance(raw_criteria, list):
            raise ImportProblem("Station metadata criteria must be a list.")
        criteria = []
        for item in raw_criteria:
            if not isinstance(item, dict):
                raise ImportProblem("Each station metadata criterion needs a column and keyword.")
            column = str(item.get("column") or "").strip()
            value = str(item.get("keyword") or "").strip()
            if not column or not value:
                raise ImportProblem("Select a column and enter a keyword for each station metadata criterion.")
            criteria.append({"column": column, "keyword": value})
        if filter_by not in ("id", "cn_name"):
            raise ImportProblem("Choose either id or cn_name as the filter field.")
        start_date = parse_iso_date(raw_start, "Start date must be in YYYY-MM-DD format.") if raw_start else ""
        end_date = parse_iso_date(raw_end, "End date must be in YYYY-MM-DD format.") if raw_end else ""
        if start_date and end_date and start_date > end_date:
            raise ImportProblem("Start date cannot be after end date.")
        if not keyword and not start_date and not end_date and not criteria:
            raise ImportProblem("Enter a keyword or select at least one date.")

        query = {
            "action": "query",
            "filterBy": filter_by,
            "keyword": keyword,
            "startDate": start_date,
            "endDate": end_date,
        }
        if criteria:
            _, station_ids = read_station_metadata(criteria)
            if not station_ids:
                return jsonify({"ok": True, "records": [], "total": 0, "spreadsheetName": ""})
            query["action"] = "queryByStationIds"
            query["stationIds"] = sorted(station_ids)
            result = call_apps_script_with_upgrade_hint(query)
        else:
            result = call_apps_script(query)
        if "rows" in result:
            columns = result.get("columns") or ["id", "cn_name", "date", "min", "max", "avg", "data_note"]
            records = [
                {col: (row[idx] if idx < len(row) else "") for idx, col in enumerate(columns)}
                for row in result.get("rows", [])
            ]
        else:
            records = result.get("records", [])
        return jsonify(
            {
                "ok": True,
                "records": records,
                "total": result.get("total", len(records)),
                "spreadsheetName": result.get("spreadsheetName", ""),
            }
        )
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


def call_apps_script_with_upgrade_hint(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return call_apps_script(payload)
    except ImportProblem as exc:
        if "Unsupported action" in str(exc):
            raise ImportProblem(
                "The configured /exec URL is still serving an older Apps Script version (returned \"Unsupported action.\"). "
                "In Apps Script, save Code.gs, then either update the existing deployment via "
                "Deploy > Manage deployments > Edit > Version: New version > Deploy, or paste the new /exec URL "
                "into Local settings if you created a new deployment."
            ) from None
        raise


@app.post("/unify-names/scan")
def scan_name_conflicts():
    try:
        result = call_apps_script_with_upgrade_hint({"action": "scanNameConflicts"})
        return jsonify(
            {
                "ok": True,
                "conflicts": result.get("conflicts", []),
                "scannedRows": result.get("scannedRows", 0),
                "spreadsheetName": result.get("spreadsheetName", ""),
            }
        )
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/unify-names/apply")
def apply_name_unification():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Invalid JSON request body."}), 400

    raw_mappings = payload.get("mappings")
    try:
        if not isinstance(raw_mappings, list) or not raw_mappings:
            raise ImportProblem("Select at least one station ID and target cn_name to unify.")

        cleaned_mappings: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for item in raw_mappings:
            if not isinstance(item, dict):
                raise ImportProblem("Each unification entry must be an object with id and cn_name.")
            try:
                station_id = str(clean_id(item.get("id")))
            except ValueError as exc:
                raise ImportProblem(f"Invalid station id in unification request: {exc}") from None
            target_name = str(item.get("cn_name") or "").strip()
            if not target_name:
                raise ImportProblem(f"Select a non-empty cn_name for station id {station_id}.")
            if station_id in seen_ids:
                raise ImportProblem(f"Duplicate station id in unification request: {station_id}")
            seen_ids.add(station_id)
            cleaned_mappings.append({"id": station_id, "cn_name": target_name})

        result = call_apps_script_with_upgrade_hint({"action": "unifyNames", "mappings": cleaned_mappings})
        return jsonify(
            {
                "ok": True,
                "stationsRequested": result.get("stationsRequested", len(cleaned_mappings)),
                "stationsUpdated": result.get("stationsUpdated", 0),
                "rowsUpdated": result.get("rowsUpdated", 0),
                "details": result.get("details", []),
                "spreadsheetName": result.get("spreadsheetName", ""),
            }
        )
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


def parse_tsv_id(raw_value: str) -> int | str:
    text = str(clean_id(raw_value))
    if text == "0" or re.fullmatch(r"[1-9]\d*", text):
        return int(text)
    return text


def parse_tsv_temperature(raw_value: str, column: str) -> int | float | str:
    text = raw_value.strip()
    if "_" in text:
        raise ValueError(f"{column} must be numeric")
    return clean_temperature(text, column)


def parse_tsv_records(tsv_text: Any) -> dict[str, Any]:
    if not isinstance(tsv_text, str) or not tsv_text.replace("\t", "").strip():
        raise ImportProblem("Paste at least one TSV row before submitting.")

    lines = re.split(r"\r\n|\n|\r", tsv_text)
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_keys: dict[tuple[str, str], int] = {}
    dates: set[str] = set()

    for line_num, raw_line in enumerate(lines, start=1):
        if raw_line.replace("\t", "").strip() == "":
            continue

        cells = raw_line.split("\t")
        if len(cells) != len(TSV_COLUMNS):
            if len(cells) < len(TSV_COLUMNS):
                missing_cols = ", ".join(TSV_COLUMNS[len(cells) :])
                errors.append(
                    f"Line {line_num}: expected {len(TSV_COLUMNS)} columns, got {len(cells)} (missing {missing_cols})."
                )
            else:
                errors.append(
                    f"Line {line_num}: expected {len(TSV_COLUMNS)} columns, got {len(cells)} (too many columns)."
                )
            continue

        if (
            cells[0].strip().lower() == "id"
            and cells[1].strip().lower() == "cn_name"
            and cells[2].strip().lower() == "date"
        ):
            errors.append(f"Line {line_num}: looks like a header row; paste data rows without headers.")
            continue

        try:
            record_id = parse_tsv_id(cells[0])
            cn_name = cells[1].strip()
            if not cn_name:
                raise ValueError("cn_name is blank")
            record_date = parse_iso_date(cells[2], "date must be in YYYY-MM-DD format")
            min_val = parse_tsv_temperature(cells[3], "min")
            max_val = parse_tsv_temperature(cells[4], "max")
            avg_val = parse_tsv_temperature(cells[5], "avg")
            if min_val == "" and max_val == "" and avg_val == "":
                raise ValueError("at least one of min, max, or avg must be present")
            data_note = clean_note(cells[6])
        except (ValueError, ImportProblem) as exc:
            errors.append(f"Line {line_num}: {exc}")
            continue

        key = (str(record_id), record_date)
        if key in seen_keys:
            errors.append(
                f"Line {line_num}: duplicate (id, date) pair ({key[0]}, {key[1]}), already on line {seen_keys[key]}."
            )
            continue
        seen_keys[key] = line_num
        dates.add(record_date)

        records.append(
            {
                "id": record_id,
                "cn_name": cn_name,
                "date": record_date,
                "min": min_val,
                "max": max_val,
                "avg": avg_val,
                "data_note": data_note,
            }
        )

    if errors:
        summary = "; ".join(errors[:8])
        if len(errors) > 8:
            summary += f" (+{len(errors) - 8} more)"
        raise ImportProblem(f"TSV check failed: {summary}")

    if not records:
        raise ImportProblem("No data rows found in the pasted TSV.")

    return {
        "records": records,
        "dates": sorted(dates),
        "total": len(records),
    }


@app.post("/freely-add")
def freely_add_records():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Invalid JSON request body."}), 400

    try:
        parsed = parse_tsv_records(payload.get("tsv"))
        result = call_apps_script(
            {"action": "upsert", "records": parsed["records"], "sortAfterUpsert": True}
        )
        return jsonify(
            {
                "ok": True,
                "inserted": result.get("inserted", 0),
                "updated": result.get("updated", 0),
                "total": result.get("total", parsed["total"]),
                "dates": parsed["dates"],
                "sorted": bool(result.get("sorted")),
                "spreadsheetName": result.get("spreadsheetName", ""),
            }
        )
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/sort-spreadsheet")
def sort_spreadsheet():
    try:
        result = call_apps_script_with_upgrade_hint({"action": "sortSpreadsheet"})
        return jsonify(
            {
                "ok": True,
                "rowsSorted": result.get("rowsSorted", 0),
                "spreadsheetName": result.get("spreadsheetName", ""),
            }
        )
    except ImportProblem as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
