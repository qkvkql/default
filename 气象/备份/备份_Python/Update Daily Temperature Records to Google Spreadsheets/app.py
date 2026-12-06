from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests
from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parent
SETTINGS_FILE = ROOT / "settings.json"
REQUIRED_COLUMNS = ("id", "cn_name", "min", "max", "avg", "data_note")
app = Flask(__name__)
app.secret_key = "local-temperature-records-console"


class ImportProblem(Exception):
    pass


def load_settings() -> dict[str, str]:
    defaults = {
        "excel_path": r"D:\文档\GIT SYNC\default\气象\For_Python_站点信息和记录.xlsx",
        "apps_script_url": "",
        "apps_script_key": "",
    }
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            defaults.update({key: str(saved.get(key, defaults[key])) for key in defaults})
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return defaults


def save_settings(settings: dict[str, str]) -> None:
    SETTINGS_FILE.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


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
    settings = load_settings()
    settings["excel_path"] = request.form.get("excel_path", "").strip()
    settings["apps_script_url"] = request.form.get("apps_script_url", "").strip()
    settings["apps_script_key"] = request.form.get("apps_script_key", "").strip()
    save_settings(settings)
    flash("Settings saved on this computer.", "success")
    return redirect(url_for("index"))


@app.post("/connect")
def connect():
    if request.form:
        settings = load_settings()
        for key in ("excel_path", "apps_script_url", "apps_script_key"):
            if key in request.form:
                settings[key] = request.form.get(key, "").strip()
        save_settings(settings)
    try:
        result = call_apps_script({"action": "ping"})
        flash(f"Connected successfully to {result.get('spreadsheetName', 'Google Spreadsheet')}.", "success")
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
        if filter_by not in ("id", "cn_name"):
            raise ImportProblem("Choose either id or cn_name as the filter field.")
        start_date = parse_iso_date(raw_start, "Start date must be in YYYY-MM-DD format.") if raw_start else ""
        end_date = parse_iso_date(raw_end, "End date must be in YYYY-MM-DD format.") if raw_end else ""
        if start_date and end_date and start_date > end_date:
            raise ImportProblem("Start date cannot be after end date.")
        if not keyword and not start_date and not end_date:
            raise ImportProblem("Enter a keyword or select at least one date.")

        result = call_apps_script(
            {
                "action": "query",
                "filterBy": filter_by,
                "keyword": keyword,
                "startDate": start_date,
                "endDate": end_date,
            }
        )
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


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
