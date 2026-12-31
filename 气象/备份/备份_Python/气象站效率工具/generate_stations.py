# ******** ******** ******** 保证各种语言、特殊符号解码正常 ******** ******** ********
import sys
sys.stdout.reconfigure(encoding='utf-8')

import pandas as pd
import os
import inspect
import html
import json
from urllib.parse import quote

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Overall Configuration"))
from my_stations_metadata import get_my_stations_metadata_path

# ==========================================
# 1. & 2. Define the Class for URL Generation
# ==========================================
class StationUrlGenerators:
    """
    Define methods here. 
    Returns "#" if required data is missing (buttons become grey).
    """
    def __init__(self, row_data):
        self.usaf = str(row_data.get('USAF', '')).strip()
        self.rp5 = str(row_data.get('rp5', '')).strip()
        self.name = str(row_data.get('cn_name', '')).strip()
        self.lat = str(row_data.get('latitude', '')).strip()
        self.lon = str(row_data.get('longitude', '')).strip()
        self.elev = str(row_data.get('elev', '')).strip()

    # --- DEFINED METHODS (In Order) ---

    def url_ogimet_hour(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"https://ogimet.com/cgi-bin/gsynres?ind={self.usaf}&decoded=yes&ndays=7&ano={{y}}&mes={{m}}&day={{d}}&hora={{h}}"

    def url_rp5_hour(self):
        # Requires rp5
        if not self.rp5: return "#"
        return f"https://rp5.ru/Weather_archive_in_{self.rp5}"

    def url_pogodaiklimat_month_avg(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/history/{self.usaf}.htm"
    
    def url_pogodaiklimat_years_summary(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/ysummary/{self.usaf}.htm"

    def url_pogodaiklimat_hour(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/weather.php?id={self.usaf}"
    
    def url_pogodaiklimat_day(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/monitor.php?id={self.usaf}"

    def url_ogimet_day(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"https://ogimet.com/cgi-bin/gsynres?ind={self.usaf}&ord=REV&enviar=Ver&ndays=30&ano={{y}}&mes={{m}}&day={{d}}&hora={{h}}"
    
    def url_ogimet_month(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"https://ogimet.com/cgi-bin/gclimat?ind={self.usaf}&mode=0&ord=DIR&year={{y}}&mes={{m}}&months=6"

    def url_q_weather_day(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"https://q-weather.info/weather/{self.usaf}/today/"

    def url_google_maps(self):
        # Requires Latitude AND Longitude
        if not self.lat or not self.lon: return "#"
        return f"https://www.google.com/maps?q={self.lat},{self.lon}"
    
    def url_google_earth(self):
        # Requires Latitude AND Longitude
        if not self.lat or not self.lon: return "#"
        return f"https://earth.google.com/web/@{self.lat},{self.lon},2733.91273008a,1270795.35540774d,30.00000006y,0h,0t,0r/"

    def url_terrain_color_map(self):
        # Requires Latitude AND Longitude
        if not self.lat or not self.lon: return "#"
        return f"https://en-au.topographic-map.com/world/?center={self.lat}%2C{self.lon}&zoom=6&base=6"

    def url_pogodaiklimat_climate(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/climate.php?id={self.usaf}"
    def url_pogodaiklimat_climate4(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/climate4.php?id={self.usaf}"
    def url_pogodaiklimat_climat7(self):
        # Requires USAF
        if not self.usaf: return "#"
        return f"http://www.pogodaiklimat.ru/climate7.php?id={self.usaf}"

# ==========================================
# 3. Read Data and Apply Logic
# ==========================================
def clean_number_string(val, min_length=None):
    if pd.isna(val) or str(val).strip() == "":
        return ""
    try:
        cleaned = str(int(float(val)))
    except (ValueError, TypeError):
        cleaned = str(val).strip()
    if min_length and cleaned.isdigit():
        cleaned = cleaned.zfill(min_length)
    return cleaned

def load_and_process_data(file_path):
    print(f"Reading file: {file_path}")
    
    if not os.path.exists(file_path):
        print("Error: File not found.")
        return []

    try:
        df = pd.read_excel(file_path, sheet_name="站点信息和记录", engine='openpyxl')
    except Exception as e:
        print(f"Error reading Excel: {e}")
        return []

    processed_rows = []

    for index, row in df.iterrows():
        # Condition: ID not empty AND Name not empty
        id_val = row.get('id')
        name_val = row.get('cn_name')

        if pd.notna(id_val) and pd.notna(name_val) and str(name_val).strip() != "":
            
            # Clean Data
            usaf_clean = clean_number_string(row.get('USAF'), min_length=5)
            rp5_clean = clean_number_string(row.get('rp5'))
            domes_val = row.get('domes_id')
            if pd.isna(domes_val):
                domes_clean = ""
            elif isinstance(domes_val, str):
                domes_clean = domes_val.strip()
            else:
                domes_clean = clean_number_string(domes_val)
            
            row_dict = row.fillna('').to_dict()
            row_dict['USAF'] = usaf_clean
            row_dict['rp5'] = rp5_clean
            row_dict['domes_id'] = domes_clean
            row_dict['latitude'] = format_detail_value(row.get('latitude', ''))
            row_dict['longitude'] = format_detail_value(row.get('longitude', ''))

            processed_rows.append(row_dict)

    print(f"Total rows found: {len(df)}")
    print(f"Rows matching criteria: {len(processed_rows)}")
    return processed_rows

def format_detail_value(val):
    if val is None or val == "":
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val)
    return str(val).replace("_x000D_\r\n", "\n").replace("_x000D_\n", "\n").replace("_x000D_", "\n").strip()

def build_details_payload(stations):
    columns = []
    seen_columns = set()
    for row in stations:
        for col in row.keys():
            if col not in seen_columns:
                seen_columns.add(col)
                columns.append(col)

    records = []
    for row in stations:
        raw_id = row.get('id', '')
        try:
            id_val = str(int(float(raw_id)))
        except (ValueError, TypeError):
            id_val = format_detail_value(raw_id)

        level1 = format_detail_value(row.get('level1', ''))
        cn_name = format_detail_value(row.get('cn_name', ''))
        display_name = f"{level1} {cn_name}".strip() or f"Station {id_val}"

        records.append({
            "id": id_val,
            "title": display_name,
            "values": [format_detail_value(row.get(col, '')) for col in columns],
        })

    return {
        "columns": columns,
        "stations": records,
    }

# ==========================================
# Country Name -> WMO 306 / ISO Alpha-3 Code
# ==========================================
WIGOS_COUNTRIES = [
    ("Afghanistan", "AFG"),
    ("Albania", "ALB"),
    ("Algeria", "DZA"),
    ("Andorra", "AND"),
    ("Angola", "AGO"),
    ("Antarctica", "ATA"),
    ("Antigua and Barbuda", "ATG"),
    ("Argentina", "ARG"),
    ("Armenia", "ARM"),
    ("Australia", "AUS"),
    ("Austria", "AUT"),
    ("Azerbaijan", "AZE"),
    ("Bahamas", "BHS"),
    ("Bahrain", "BHR"),
    ("Bangladesh", "BGD"),
    ("Barbados", "BRB"),
    ("Belarus", "BLR"),
    ("Belgium", "BEL"),
    ("Belize", "BLZ"),
    ("Benin", "BEN"),
    ("Bermuda", "BMU"),
    ("Bhutan", "BTN"),
    ("Bolivia", "BOL"),
    ("Bosnia and Herzegovina", "BIH"),
    ("Botswana", "BWA"),
    ("Brazil", "BRA"),
    ("Brunei Darussalam", "BRN"),
    ("Bulgaria", "BGR"),
    ("Burkina Faso", "BFA"),
    ("Burundi", "BDI"),
    ("Cabo Verde", "CPV"),
    ("Cambodia", "KHM"),
    ("Cameroon", "CMR"),
    ("Canada", "CAN"),
    ("Central African Republic", "CAF"),
    ("Chad", "TCD"),
    ("Chile", "CHL"),
    ("China", "CHN"),
    ("Colombia", "COL"),
    ("Comoros", "COM"),
    ("Congo", "COG"),
    ("Congo, Democratic Republic of the", "COD"),
    ("Costa Rica", "CRI"),
    ("Cote d'Ivoire", "CIV"),
    ("Croatia", "HRV"),
    ("Cuba", "CUB"),
    ("Cyprus", "CYP"),
    ("Czechia", "CZE"),
    ("Denmark", "DNK"),
    ("Djibouti", "DJI"),
    ("Dominica", "DMA"),
    ("Dominican Republic", "DOM"),
    ("Ecuador", "ECU"),
    ("Egypt", "EGY"),
    ("El Salvador", "SLV"),
    ("Equatorial Guinea", "GNQ"),
    ("Eritrea", "ERI"),
    ("Estonia", "EST"),
    ("Eswatini", "SWZ"),
    ("Ethiopia", "ETH"),
    ("Fiji", "FJI"),
    ("Finland", "FIN"),
    ("France", "FRA"),
    ("French Guiana", "GUF"),
    ("French Polynesia", "PYF"),
    ("Gabon", "GAB"),
    ("Gambia", "GMB"),
    ("Georgia", "GEO"),
    ("Germany", "DEU"),
    ("Ghana", "GHA"),
    ("Greece", "GRC"),
    ("Greenland", "GRL"),
    ("Grenada", "GRD"),
    ("Guatemala", "GTM"),
    ("Guinea", "GIN"),
    ("Guinea-Bissau", "GNB"),
    ("Guyana", "GUY"),
    ("Haiti", "HTI"),
    ("Honduras", "HND"),
    ("Hong Kong, China", "HKG"),
    ("Hungary", "HUN"),
    ("Iceland", "ISL"),
    ("India", "IND"),
    ("Indonesia", "IDN"),
    ("Iran, Islamic Republic of", "IRN"),
    ("Iraq", "IRQ"),
    ("Ireland", "IRL"),
    ("Israel", "ISR"),
    ("Italy", "ITA"),
    ("Jamaica", "JAM"),
    ("Japan", "JPN"),
    ("Jordan", "JOR"),
    ("Kazakhstan", "KAZ"),
    ("Kenya", "KEN"),
    ("Kiribati", "KIR"),
    ("Korea, Democratic People's Republic of", "PRK"),
    ("Korea, Republic of", "KOR"),
    ("Kuwait", "KWT"),
    ("Kyrgyzstan", "KGZ"),
    ("Lao People's Democratic Republic", "LAO"),
    ("Latvia", "LVA"),
    ("Lebanon", "LBN"),
    ("Lesotho", "LSO"),
    ("Liberia", "LBR"),
    ("Libya", "LBY"),
    ("Liechtenstein", "LIE"),
    ("Lithuania", "LTU"),
    ("Luxembourg", "LUX"),
    ("Macao, China", "MAC"),
    ("Madagascar", "MDG"),
    ("Malawi", "MWI"),
    ("Malaysia", "MYS"),
    ("Maldives", "MDV"),
    ("Mali", "MLI"),
    ("Malta", "MLT"),
    ("Mauritania", "MRT"),
    ("Mauritius", "MUS"),
    ("Mexico", "MEX"),
    ("Micronesia", "FSM"),
    ("Moldova, Republic of", "MDA"),
    ("Monaco", "MCO"),
    ("Mongolia", "MNG"),
    ("Montenegro", "MNE"),
    ("Morocco", "MAR"),
    ("Mozambique", "MOZ"),
    ("Myanmar", "MMR"),
    ("Namibia", "NAM"),
    ("Nauru", "NRU"),
    ("Nepal", "NPL"),
    ("Netherlands", "NLD"),
    ("New Caledonia", "NCL"),
    ("New Zealand", "NZL"),
    ("Nicaragua", "NIC"),
    ("Niger", "NER"),
    ("Nigeria", "NGA"),
    ("North Macedonia", "MKD"),
    ("Norway", "NOR"),
    ("Oman", "OMN"),
    ("Pakistan", "PAK"),
    ("Palau", "PLW"),
    ("Palestine", "PSE"),
    ("Panama", "PAN"),
    ("Papua New Guinea", "PNG"),
    ("Paraguay", "PRY"),
    ("Peru", "PER"),
    ("Philippines", "PHL"),
    ("Poland", "POL"),
    ("Portugal", "PRT"),
    ("Puerto Rico", "PRI"),
    ("Qatar", "QAT"),
    ("Romania", "ROU"),
    ("Russian Federation", "RUS"),
    ("Rwanda", "RWA"),
    ("Samoa", "WSM"),
    ("San Marino", "SMR"),
    ("Saudi Arabia", "SAU"),
    ("Senegal", "SEN"),
    ("Serbia", "SRB"),
    ("Seychelles", "SYC"),
    ("Sierra Leone", "SLE"),
    ("Singapore", "SGP"),
    ("Slovakia", "SVK"),
    ("Slovenia", "SVN"),
    ("Solomon Islands", "SLB"),
    ("Somalia", "SOM"),
    ("South Africa", "ZAF"),
    ("South Sudan", "SSD"),
    ("Spain", "ESP"),
    ("Sri Lanka", "LKA"),
    ("Sudan", "SDN"),
    ("Suriname", "SUR"),
    ("Sweden", "SWE"),
    ("Switzerland", "CHE"),
    ("Syrian Arab Republic", "SYR"),
    ("Tajikistan", "TJK"),
    ("Tanzania", "TZA"),
    ("Thailand", "THA"),
    ("Timor-Leste", "TLS"),
    ("Togo", "TGO"),
    ("Tonga", "TON"),
    ("Trinidad and Tobago", "TTO"),
    ("Tunisia", "TUN"),
    ("Turkiye", "TUR"),
    ("Turkmenistan", "TKM"),
    ("Tuvalu", "TUV"),
    ("Uganda", "UGA"),
    ("Ukraine", "UKR"),
    ("United Arab Emirates", "ARE"),
    ("United Kingdom", "GBR"),
    ("United States", "USA"),
    ("Uruguay", "URY"),
    ("Uzbekistan", "UZB"),
    ("Vanuatu", "VUT"),
    ("Venezuela", "VEN"),
    ("Viet Nam", "VNM"),
    ("Yemen", "YEM"),
    ("Zambia", "ZMB"),
    ("Zimbabwe", "ZWE"),
]

# ==========================================
# 4. Build HTML Page
# ==========================================
def generate_html(stations, output_file="站点大全.html"):
    details_payload = build_details_payload(stations)
    details_json = (
        json.dumps(details_payload, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    wigos_countries_json = (
        json.dumps([{"name": name, "code": code} for name, code in WIGOS_COUNTRIES], ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    
    html_content = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>站点助手</title>
    <script>
        if (window.location.hash.startsWith('#station=') || new URLSearchParams(window.location.search).has('station')) {
            document.documentElement.classList.add('detail-mode');
        } else if (window.location.hash === '#advanced-sort' || new URLSearchParams(window.location.search).get('view') === 'advanced-sort') {
            document.documentElement.classList.add('advanced-sort-mode');
        } else if (window.location.hash === '#wigos-search' || new URLSearchParams(window.location.search).get('view') === 'wigos-search') {
            document.documentElement.classList.add('wigos-search-mode');
        }
    </script>
    <style>
        body { font-family: 'Segoe UI', sans-serif; background-color: #f4f6f8; padding: 20px; margin: 0; }
        html.detail-mode #listView,
        html.advanced-sort-mode #listView,
        html.wigos-search-mode #listView { display: none; }
        html:not(.detail-mode) #detailView { display: none; }
        html:not(.advanced-sort-mode) #advancedSortView { display: none; }
        html:not(.wigos-search-mode) #wigosSearchView { display: none; }
        
        /* Control Panel */
        .controls { 
            background: #fff; padding: 20px; border-radius: 8px; 
            box-shadow: 0 2px 10px rgba(0,0,0,0.1); margin-bottom: 20px;
            display: flex; flex-direction: column; align-items: center; gap: 15px;
        }
        
        .search-input { 
            padding: 10px; width: 350px; font-size: 16px; 
            border: 1px solid #ccc; border-radius: 5px; 
        }

        .search-sort-row {
            display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 10px;
        }
        .sort-select {
            padding: 10px; font-size: 16px; border: 1px solid #ccc; border-radius: 5px;
            background: #fff;
        }

        .checkbox-wrapper {
            display: flex; align-items: center; font-size: 18px; font-weight: bold; color: #333;
            background: #e9ecef; padding: 10px 20px; border-radius: 50px;
            cursor: pointer; user-select: none;
        }
        .checkbox-wrapper:hover { background: #dee2e6; }
        .checkbox-wrapper input { width: 25px; height: 25px; margin-right: 10px; cursor: pointer; }

        /* Grid Layout */
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 20px; }

        /* Station Card */
        .card {
            background: white; border-radius: 8px; padding: 20px;
            box-shadow: 0 2px 5px rgba(0,0,0,0.05);
            transition: transform 0.2s;
        }
        .card:hover { transform: translateY(-3px); box-shadow: 0 5px 15px rgba(0,0,0,0.1); }
        
        .card h3 { margin: 0 0 10px 0; color: #2c3e50; font-size: 1.1em; }
        
        /* Meta Data Styling */
        .meta { color: #555; font-size: 0.9em; margin-bottom: 15px; line-height: 1.6; }
        .meta-label { font-weight: bold; color: #777; }
        
        /* Copyable Fields Styling */
        .copyable {
            cursor: copy;
            color: #0056b3;
            border-bottom: 1px dashed #a0cfff;
            position: relative;
            padding: 0 2px;
            transition: background 0.2s;
        }
        .copyable:hover { background-color: #e6f2ff; }
        
        /* Tooltip 'Copied!' effect */
        .copyable::after {
            content: "Copied!";
            position: absolute;
            bottom: 100%;
            left: 50%;
            transform: translateX(-50%);
            background: #333;
            color: #fff;
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 12px;
            opacity: 0;
            pointer-events: none;
            transition: opacity 0.3s;
            white-space: nowrap;
            z-index: 10;
        }
        .copyable.show-tooltip::after { opacity: 1; }

        /* Buttons */
        .btn-container { display: flex; flex-wrap: wrap; gap: 8px; }
        .btn {
            text-decoration: none; color: white; background-color: #3498db;
            padding: 6px 10px; border-radius: 4px; font-size: 0.85em;
            transition: background 0.2s; border: none; cursor: pointer; display: inline-block;
        }
        .btn:hover { background-color: #2980b9; }
        .btn-details { background-color: #2c3e50; font-weight: 600; }
        .btn-details:hover { background-color: #1a252f; }
        .btn-advanced-sort {
            background-color: #2c3e50;
            padding: 10px 16px;
            font-size: 16px;
            font-weight: 600;
            border-radius: 5px;
        }
        .btn-advanced-sort:hover { background-color: #1a252f; }
        .btn-wigos-search {
            background-color: #0e7490;
            padding: 10px 16px;
            font-size: 16px;
            font-weight: 600;
            border-radius: 5px;
        }
        .btn-wigos-search:hover { background-color: #0b5d74; }
        .btn.disabled { 
            background-color: #e0e0e0; color: #a0a0a0; 
            pointer-events: none; cursor: not-allowed;
        }

        /* Detail Page Layout */
        .detail-container {
            max-width: 1040px;
            margin: 0 auto;
        }
        .detail-topbar {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 12px;
            margin-bottom: 16px;
        }
        .back-btn {
            background-color: #2c3e50;
            padding: 10px 16px;
            font-size: 0.95em;
            font-weight: 600;
            border-radius: 6px;
        }
        .back-btn:hover { background-color: #1a252f; }
        .detail-top-meta {
            color: #666;
            font-size: 0.9em;
        }
        .detail-hero, .detail-table-card {
            background: #fff;
            border-radius: 8px;
            padding: 24px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.08);
            margin-bottom: 20px;
        }
        .detail-hero h1 {
            margin: 0 0 12px 0;
            color: #2c3e50;
            font-size: 1.6em;
        }
        .detail-badges {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin-bottom: 16px;
        }
        .detail-badge {
            background: #eef2f7;
            color: #34495e;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 0.85em;
            font-weight: 600;
        }
        .detail-links-header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            margin: 16px 0 10px 0;
            padding-top: 14px;
            border-top: 1px solid #edf0f3;
        }
        .detail-links-title {
            font-weight: 700;
            color: #2c3e50;
            font-size: 0.95em;
        }
        .detail-time-controls {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 12px;
            font-size: 0.85em;
            color: #666;
        }
        .detail-force12-label {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            cursor: pointer;
            font-weight: 600;
            color: #333;
        }
        .detail-table-header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 12px;
            margin-bottom: 16px;
        }
        .detail-table-header h2 {
            margin: 0;
            color: #2c3e50;
            font-size: 1.2em;
        }
        .detail-table-tools {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 12px;
        }
        .detail-field-filter {
            padding: 7px 10px;
            border: 1px solid #ccc;
            border-radius: 5px;
            font-size: 0.9em;
            width: 210px;
        }
        .detail-hide-empty-label {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 0.9em;
            color: #444;
            cursor: pointer;
            user-select: none;
        }
        .detail-table {
            width: 100%;
            border-collapse: collapse;
        }
        .detail-table th, .detail-table td {
            border-bottom: 1px solid #edf0f3;
            padding: 10px 12px;
            text-align: left;
            vertical-align: top;
        }
        .detail-table th {
            background: #f8fafc;
            color: #555;
            font-size: 0.85em;
            text-transform: uppercase;
            letter-spacing: 0.03em;
        }
        .detail-table tr:hover td {
            background-color: #fafcff;
        }
        .detail-col-index {
            width: 44px;
            color: #999;
            font-size: 0.85em;
        }
        .detail-field-name {
            width: 220px;
            font-family: Consolas, 'Courier New', monospace;
            font-weight: 600;
            color: #2c3e50;
            word-break: break-word;
        }
        .detail-field-value {
            color: #222;
            white-space: pre-wrap;
            word-break: break-word;
            line-height: 1.5;
        }
        .detail-empty-val {
            color: #b0b8c1;
        }

        /* Advanced Sort Page Layout */
        .adv-container {
            max-width: 1040px;
            margin: 0 auto;
        }
        .adv-panel, .adv-table-card {
            background: #fff;
            border-radius: 8px;
            padding: 24px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.08);
            margin-bottom: 20px;
        }
        .adv-panel-header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: baseline;
            gap: 10px;
            margin-bottom: 16px;
        }
        .adv-panel-header h2 {
            margin: 0;
            color: #2c3e50;
            font-size: 1.35em;
        }
        .adv-panel-note {
            color: #666;
            font-size: 0.9em;
        }
        .adv-criteria-list {
            display: flex;
            flex-direction: column;
            gap: 10px;
            margin-bottom: 16px;
        }
        .adv-criterion-row {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 10px;
            padding: 10px 12px;
            background: #f8fafc;
            border: 1px solid #e5e9f0;
            border-radius: 6px;
        }
        .adv-priority-label {
            min-width: 82px;
            font-weight: 600;
            color: #34495e;
            font-size: 0.9em;
        }
        .adv-col-select, .adv-dir-select {
            padding: 8px 10px;
            font-size: 0.95em;
            border: 1px solid #ccc;
            border-radius: 5px;
            background: #fff;
        }
        .adv-col-select {
            min-width: 220px;
        }
        .adv-row-actions {
            display: flex;
            align-items: center;
            gap: 6px;
            margin-left: auto;
        }
        .btn-subtle {
            background-color: #e9ecef;
            color: #2c3e50;
            font-weight: 600;
            padding: 7px 11px;
        }
        .btn-subtle:hover { background-color: #dee2e6; }
        .btn-subtle:disabled {
            opacity: 0.45;
            cursor: not-allowed;
        }
        .btn-danger-subtle {
            background-color: #fbeaea;
            color: #b93838;
            font-weight: 600;
            padding: 7px 11px;
        }
        .btn-danger-subtle:hover { background-color: #f6d5d5; }
        .btn-danger-subtle:disabled {
            opacity: 0.45;
            cursor: not-allowed;
        }
        .adv-actions-row {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 10px;
        }
        .adv-add-btn {
            padding: 8px 14px;
            font-size: 0.92em;
            font-weight: 600;
        }
        .adv-summary {
            color: #555;
            font-size: 0.9em;
            margin-left: auto;
        }
        .adv-table {
            width: 100%;
            border-collapse: collapse;
        }
        .adv-table th, .adv-table td {
            border-bottom: 1px solid #edf0f3;
            padding: 10px 12px;
            text-align: left;
            vertical-align: middle;
        }
        .adv-table th {
            background: #f8fafc;
            color: #555;
            font-size: 0.85em;
            letter-spacing: 0.03em;
        }
        .adv-table tr:hover td {
            background-color: #fafcff;
        }
        .adv-table tr.adv-missing-primary td,
        .adv-table tr.adv-missing-primary td.adv-col-id {
            color: #b93838;
        }
        .adv-table tr.adv-missing-primary td:empty::before {
            color: #b93838;
            opacity: 0.65;
        }
        .adv-missing-note {
            color: #b93838;
            font-weight: 600;
        }
        .adv-col-id {
            width: 110px;
            font-variant-numeric: tabular-nums;
            font-weight: 600;
            color: #2c3e50;
        }
        .adv-table td:empty::before {
            content: "-";
            color: #b0b8c1;
        }

        /* WIGOS Search Page Layout */
        .wigos-container {
            max-width: 1180px;
            margin: 0 auto;
        }
        .wigos-panel, .wigos-results-card {
            background: #fff;
            border-radius: 8px;
            padding: 24px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.08);
            margin-bottom: 20px;
        }
        .wigos-panel-header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: baseline;
            gap: 10px;
            margin-bottom: 18px;
        }
        .wigos-panel-header h2 {
            margin: 0;
            color: #0e7490;
            font-size: 1.4em;
        }
        .wigos-source-note {
            font-size: 0.88em;
            color: #555;
        }
        .wigos-source-note a {
            color: #0e7490;
            text-decoration: none;
            font-weight: 600;
        }
        .wigos-source-note a:hover { text-decoration: underline; }
        .wigos-forms-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
            gap: 16px;
        }
        .wigos-form-box {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 8px;
            padding: 16px;
        }
        .wigos-form-box h3 {
            margin: 0 0 8px 0;
            color: #2c3e50;
            font-size: 1.02em;
        }
        .wigos-hint {
            margin: 0 0 12px 0;
            color: #64748b;
            font-size: 0.85em;
            line-height: 1.4;
        }
        .wigos-input-row {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            align-items: center;
        }
        .wigos-input, .wigos-select {
            padding: 9px 11px;
            font-size: 0.95em;
            border: 1px solid #cbd5e1;
            border-radius: 5px;
            background: #fff;
            box-sizing: border-box;
        }
        .wigos-input {
            flex: 1 1 190px;
            min-width: 0;
        }
        .wigos-select {
            flex: 1 1 180px;
            min-width: 0;
        }
        .wigos-pagesize {
            padding: 9px 8px;
            font-size: 0.9em;
            border: 1px solid #cbd5e1;
            border-radius: 5px;
            background: #fff;
        }
        .wigos-search-btn {
            background-color: #0e7490;
            padding: 9px 16px;
            font-size: 0.95em;
            font-weight: 600;
            border-radius: 5px;
        }
        .wigos-search-btn:hover { background-color: #0b5d74; }
        .wigos-search-btn:disabled {
            opacity: 0.55;
            cursor: not-allowed;
        }
        .wigos-status {
            margin-top: 14px;
            padding: 12px 14px;
            border-radius: 6px;
            font-size: 0.9em;
            line-height: 1.5;
            display: none;
        }
        .wigos-status.visible { display: block; }
        .wigos-status.info {
            background: #eff6ff;
            border: 1px solid #bfdbfe;
            color: #1e40af;
        }
        .wigos-status.success {
            background: #f0fdf4;
            border: 1px solid #bbf7d0;
            color: #166534;
        }
        .wigos-status.error {
            background: #fef2f2;
            border: 1px solid #fecaca;
            color: #991b1b;
        }
        .wigos-status a {
            color: inherit;
            font-weight: 600;
            word-break: break-all;
        }
        .wigos-status code {
            background: rgba(0, 0, 0, 0.06);
            padding: 1px 5px;
            border-radius: 4px;
            font-family: Consolas, 'Courier New', monospace;
        }
        .wigos-results-header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 12px;
            margin-bottom: 14px;
        }
        .wigos-results-header h3 {
            margin: 0;
            color: #2c3e50;
            font-size: 1.15em;
        }
        .wigos-results-tools {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 10px;
        }
        .wigos-filter-input {
            padding: 7px 10px;
            border: 1px solid #cbd5e1;
            border-radius: 5px;
            font-size: 0.9em;
            width: 220px;
        }
        .wigos-pagination {
            display: flex;
            align-items: center;
            gap: 8px;
            font-size: 0.9em;
            color: #475569;
        }
        .wigos-table-wrap {
            overflow-x: auto;
        }
        .wigos-table {
            width: 100%;
            border-collapse: collapse;
            min-width: 760px;
        }
        .wigos-table th, .wigos-table td {
            border-bottom: 1px solid #edf0f3;
            padding: 9px 10px;
            text-align: left;
            vertical-align: middle;
            font-size: 0.9em;
        }
        .wigos-table th {
            background: #f8fafc;
            color: #475569;
            font-size: 0.82em;
            text-transform: uppercase;
            letter-spacing: 0.03em;
            white-space: nowrap;
        }
        .wigos-table tr:hover td { background-color: #fafcff; }
        .wigos-table .wigos-id-cell {
            font-family: Consolas, 'Courier New', monospace;
            font-weight: 600;
            white-space: nowrap;
        }
        .wigos-map-link {
            color: #0e7490;
            text-decoration: none;
            font-weight: 600;
            white-space: nowrap;
        }
        .wigos-map-link:hover { text-decoration: underline; }
        .wigos-station-link {
            color: #1e293b;
            text-decoration: none;
            font-weight: 600;
        }
        .wigos-station-link:hover {
            color: #0e7490;
            text-decoration: underline;
        }
        .wigos-empty-msg {
            color: #64748b;
            font-size: 0.95em;
            padding: 20px 0;
            text-align: center;
        }
        .wigos-pk-result {
            margin-top: 14px;
            padding: 14px 16px;
            background: #f0f9ff;
            border: 1px solid #bae6fd;
            border-radius: 6px;
            display: none;
        }
        .wigos-pk-result.visible { display: block; }
        .wigos-pk-grid {
            display: flex;
            flex-wrap: wrap;
            gap: 10px 20px;
            align-items: center;
            font-size: 0.92em;
            color: #1e293b;
        }
        .wigos-pk-label {
            font-weight: 700;
            color: #0e7490;
            margin-right: 4px;
        }
        .btn-pk-mini {
            background-color: #e0f2fe;
            color: #0369a1;
            font-weight: 600;
            padding: 3px 8px;
            font-size: 0.8em;
            border-radius: 4px;
            margin-left: 6px;
        }
        .btn-pk-mini:hover { background-color: #bae6fd; }
        @media (max-width: 640px) {
            .search-input { width: 100%; box-sizing: border-box; }
            .detail-field-name { width: 130px; }
            .adv-col-select { min-width: 0; flex: 1 1 160px; }
            .adv-summary { margin-left: 0; width: 100%; }
            .wigos-filter-input { width: 100%; }
        }
    </style>
</head>
<body>

    <div id="listView">
        <div class="controls">
            <label class="checkbox-wrapper">
                <input type="checkbox" id="force12Btn" onchange="syncForce12(this.checked)">
                Force Hour to 12:00 UTC
            </label>
            
            <input type="text" class="search-input" id="searchInput" onkeyup="filterStations()" 
                   placeholder="Search by Name, USAF, RP5, ID, or Domes ID...">
            <div class="search-sort-row">
                <label for="sortField">Sort by:</label>
                <select class="sort-select" id="sortField" onchange="sortStations()">
                    <option value="">Default order</option>
                    <option value="elevation">Elevation</option>
                    <option value="latitude">Latitude</option>
                    <option value="longitude">Longitude</option>
                </select>
                <select class="sort-select" id="sortDirection" aria-label="Sort direction" onchange="sortStations()">
                    <option value="asc">Ascending</option>
                    <option value="desc">Descending</option>
                </select>
                <a href="#advanced-sort" class="btn btn-advanced-sort">Advanced Sort</a>
                <a href="#wigos-search" class="btn btn-wigos-search">WIGOS Search</a>
            </div>
                   
            <div id="timeDisplay" style="color: #666; font-size: 0.9em;"></div>
        </div>

        <div class="grid" id="stationGrid">
    """

    for station_order, data in enumerate(stations):
        gen_instance = StationUrlGenerators(data)
        
        # Prepare Data
        id_val = format_detail_value(data.get('id', ''))
        domes_id = str(data.get('domes_id', '')).strip()
        cn_name = str(data.get('cn_name', ''))
        level1 = str(data.get('level1', ''))
        usaf = str(data.get('USAF', ''))
        rp5 = str(data.get('rp5', ''))
        lat = str(data.get('latitude', ''))
        lon = str(data.get('longitude', ''))
        elev = format_detail_value(data.get('elev', ''))

        display_name = f"{level1} {cn_name}".strip()
        
        search_terms = " ".join(
            term for term in (id_val, domes_id, level1, cn_name, usaf, rp5) if term
        )

        # Logic for Coordinates string (Tab separated for copy)
        if lat and lon:
            coord_val = f"{lat}\t{lon}" 
        else:
            coord_val = ""

        escaped_id = html.escape(id_val, quote=True)
        station_href = f"#station={html.escape(quote(id_val, safe=''), quote=True)}"

        html_content += f"""
        <div class="card" data-station-id="{escaped_id}" data-search="{html.escape(search_terms, quote=True)}" data-elevation="{html.escape(elev, quote=True)}" data-latitude="{html.escape(lat, quote=True)}" data-longitude="{html.escape(lon, quote=True)}" data-order="{station_order}">
            <h3>{html.escape(display_name)}</h3>
            <div class="meta">
                <span class="meta-label">ID:</span> {html.escape(id_val)} 
                | <span class="meta-label">Domes ID:</span> 
                <span class="copyable" onclick="copyText(this)" data-value="{html.escape(domes_id, quote=True)}">{html.escape(domes_id) if domes_id else '-'}</span> 
                <br>
                
                <span class="meta-label">USAF:</span> 
                <span class="copyable" onclick="copyText(this)" data-value="{html.escape(usaf, quote=True)}">{html.escape(usaf) if usaf else '-'}</span> 
                
                | <span class="meta-label">RP5:</span> 
                <span class="copyable" onclick="copyText(this)" data-value="{html.escape(rp5, quote=True)}">{html.escape(rp5) if rp5 else '-'}</span> 
                
                <br>
                <span class="meta-label">Coords:</span> 
                <span class="copyable" onclick="copyText(this)" data-value="{html.escape(coord_val, quote=True)}" 
                      style="white-space: pre;">{html.escape(coord_val) if coord_val else '-'}</span>
                <br>
                <span class="meta-label">Elev:</span> 
                <span class="copyable" onclick="copyText(this)" data-value="{html.escape(elev, quote=True)}">{html.escape(elev) if elev else '-'}</span>
            </div>
            <div class="btn-container">
                <a href="{station_href}" class="btn btn-details">Details</a>
        """

        # Generate Buttons
        for method_name, func in StationUrlGenerators.__dict__.items():
            if method_name.startswith('url_') and callable(func):
                try:
                    url_template = func(gen_instance)
                except Exception:
                    url_template = "#"

                display_btn_name = method_name.replace('url_', '').replace('_', ' ').title()
                is_disabled = "disabled" if (not url_template or url_template == "#") else ""
                
                html_content += f"""
                <a href="#" class="btn dynamic-link {is_disabled}" 
                   data-template="{url_template}">{display_btn_name}</a>
                """

        html_content += """
            </div>
        </div>
        """

    html_content += f"""
        </div>
    </div>

    <div id="detailView" class="detail-container">
        <div class="detail-topbar">
            <button type="button" class="btn back-btn" onclick="goBackToList()">&larr; Back to Station List</button>
            <span id="detailTopMeta" class="detail-top-meta"></span>
        </div>
        <div id="detailContent"></div>
    </div>

    <div id="advancedSortView" class="adv-container">
        <div class="detail-topbar">
            <button type="button" class="btn back-btn" onclick="goBackToList()">&larr; Back to Station List</button>
            <span id="advancedSortTopMeta" class="detail-top-meta"></span>
        </div>
        <div class="adv-panel">
            <div class="adv-panel-header">
                <h2>Advanced Sort</h2>
                <span class="adv-panel-note">Read-only multi-column sort across all source Excel columns</span>
            </div>
            <div id="advCriteriaList" class="adv-criteria-list"></div>
            <div class="adv-actions-row">
                <button type="button" class="btn adv-add-btn" onclick="addAdvancedSortCriterion()">+ Add Criterion</button>
                <button type="button" class="btn btn-subtle" onclick="resetAdvancedSort()">Reset</button>
                <span id="advSortSummary" class="adv-summary"></span>
            </div>
        </div>
        <div class="adv-table-card">
            <table class="adv-table" id="advancedSortTable">
                <thead>
                    <tr>
                        <th>id</th>
                        <th>cn_name</th>
                        <th>level1</th>
                    </tr>
                </thead>
                <tbody id="advancedSortBody"></tbody>
            </table>
        </div>
    </div>

    <div id="wigosSearchView" class="wigos-container">
        <div class="detail-topbar">
            <button type="button" class="btn back-btn" onclick="goBackToList()">&larr; Back to Station List</button>
            <span id="wigosTopMeta" class="detail-top-meta">Data source: WMO OSCAR/Surface API</span>
        </div>

        <div class="wigos-panel">
            <div class="wigos-panel-header">
                <h2>WIGOS Search</h2>
                <span class="wigos-source-note">
                    Source:
                    <a href="https://oscar.wmo.int/surface/" target="_blank" rel="noopener">WMO OSCAR/Surface API</a>
                    (<code>oscar.wmo.int/surface/rest/api/search/station</code>)
                </span>
            </div>

            <div class="wigos-forms-grid">
                <div class="wigos-form-box">
                    <h3>1. Search by WIGOS Number</h3>
                    <p class="wigos-hint">Enter a full WIGOS ID (e.g. <code>0-20000-0-44203</code>) or a 5-digit WMO index (e.g. <code>44203</code>, auto-expanded to <code>0-20000-0-44203</code>).</p>
                    <div class="wigos-input-row">
                        <input type="text" id="wigosIdInput" class="wigos-input" placeholder="e.g. 0-20000-0-44203 or 44203">
                        <button type="button" id="wigosIdSearchBtn" class="btn wigos-search-btn" onclick="searchWigosById()">Search</button>
                    </div>
                </div>

                <div class="wigos-form-box">
                    <h3>2. Search by Country</h3>
                    <p class="wigos-hint">Select a country name to query WMO OSCAR/Surface using its WMO 306 / ISO alpha-3 territory code (e.g. Mongolia &rarr; <code>MNG</code>).</p>
                    <div class="wigos-input-row">
                        <select id="wigosCountrySelect" class="wigos-select" aria-label="Select country"></select>
                        <select id="wigosPageSize" class="wigos-pagesize" aria-label="Results per page">
                            <option value="50">50 / page</option>
                            <option value="100">100 / page</option>
                            <option value="200" selected>200 / page</option>
                            <option value="500">500 / page</option>
                            <option value="1000">1000 / page</option>
                        </select>
                        <button type="button" id="wigosCountrySearchBtn" class="btn wigos-search-btn" onclick="searchWigosByCountry(1)">Search</button>
                    </div>
                </div>

                <div class="wigos-form-box">
                    <h3>3. Precise Lookup (pogodaiklimat.ru)</h3>
                    <p class="wigos-hint">Single-station only (no bulk search). Enter one 5-digit WMO ID (e.g. <code>31478</code>) or <code>0-20000-0-31478</code> for arc-second coordinates.</p>
                    <div class="wigos-input-row">
                        <input type="text" id="pkIdInput" class="wigos-input" placeholder="e.g. 31478 or 0-20000-0-31478">
                        <button type="button" id="pkLookupBtn" class="btn wigos-search-btn" onclick="lookupPogodaiklimat()">Lookup</button>
                    </div>
                </div>
            </div>

            <div id="wigosStatus" class="wigos-status" role="status"></div>
            <div id="wigosPkResult" class="wigos-pk-result"></div>
        </div>

        <div class="wigos-results-card" id="wigosResultsCard" style="display: none;">
            <div class="wigos-results-header">
                <h3 id="wigosResultsTitle">Results</h3>
                <div class="wigos-results-tools">
                    <input type="text" id="wigosResultFilter" class="wigos-filter-input" placeholder="Filter loaded results..." oninput="filterWigosResults()">
                    <div class="wigos-pagination" id="wigosPagination" style="display: none;">
                        <button type="button" class="btn btn-subtle" id="wigosPrevBtn" onclick="changeWigosPage(-1)">&larr; Prev</button>
                        <span id="wigosPageInfo">Page 1 of 1</span>
                        <button type="button" class="btn btn-subtle" id="wigosNextBtn" onclick="changeWigosPage(1)">Next &rarr;</button>
                    </div>
                </div>
            </div>
            <div class="wigos-table-wrap">
                <table class="wigos-table">
                    <thead>
                        <tr>
                            <th>WIGOS ID</th>
                            <th>Station Name</th>
                            <th>Territory</th>
                            <th>Latitude</th>
                            <th>Longitude</th>
                            <th>Elevation (m)</th>
                            <th>Status</th>
                            <th>Type</th>
                            <th>Map</th>
                        </tr>
                    </thead>
                    <tbody id="wigosResultsBody"></tbody>
                </table>
            </div>
            <div id="wigosEmptyMsg" class="wigos-empty-msg" style="display: none;"></div>
        </div>
    </div>

    <script>
        const STATION_DETAIL_DATA = {details_json};
        const STATION_BY_ID = new Map(
            STATION_DETAIL_DATA.stations.map((station, index) => [station.id, {{ station, index }}])
        );

        let savedListScrollY = 0;
        let enteredFromList = false;

        // --- 1. Copy Functionality ---
        function copyText(element) {{
            const textToCopy = element.getAttribute('data-value');
            if (!textToCopy || textToCopy === "-") return;

            navigator.clipboard.writeText(textToCopy).then(() => {{
                element.classList.add('show-tooltip');
                setTimeout(() => {{
                    element.classList.remove('show-tooltip');
                }}, 1000);
            }}).catch(err => {{
                console.error('Failed to copy: ', err);
            }});
        }}

        // --- 2. Time & URL Logic ---
        function getUtcTimeComponents() {{
            const now = new Date();
            const y = now.getUTCFullYear();
            const m = String(now.getUTCMonth() + 1).padStart(2, '0');
            const d = String(now.getUTCDate()).padStart(2, '0');
            const temp_h = String(now.getUTCHours()).padStart(2, '0');
            return {{ y, m, d, temp_h }};
        }}

        function syncForce12(checked) {{
            const listCheckbox = document.getElementById('force12Btn');
            const detailCheckbox = document.getElementById('detailForce12Btn');
            if (listCheckbox) listCheckbox.checked = checked;
            if (detailCheckbox) detailCheckbox.checked = checked;
            updateAllLinks();
        }}

        function updateAllLinks() {{
            const timeObj = getUtcTimeComponents();
            const checkbox = document.getElementById('force12Btn');
            let h = checkbox && checkbox.checked ? "12" : timeObj.temp_h;
            const timeText = `Base Time (UTC): ${{timeObj.y}}-${{timeObj.m}}-${{timeObj.d}} ${{h}}:00`;

            const listTimeDisplay = document.getElementById('timeDisplay');
            if (listTimeDisplay) {{
                listTimeDisplay.innerText = timeText;
            }}
            const detailTimeDisplay = document.getElementById('detailTimeDisplay');
            if (detailTimeDisplay) {{
                detailTimeDisplay.innerText = timeText;
            }}

            const links = document.querySelectorAll('.dynamic-link');

            links.forEach(link => {{
                let template = link.getAttribute('data-template');
                if (template && template !== "#") {{
                    let finalUrl = template
                        .replace(/{{y}}/g, timeObj.y)
                        .replace(/{{m}}/g, timeObj.m)
                        .replace(/{{d}}/g, timeObj.d)
                        .replace(/{{h}}/g, h);
                    link.href = finalUrl;
                }}
            }});
        }}

        // --- 3. Filter & Sort Logic ---
        function filterStations() {{
            const input = document.getElementById('searchInput').value.toUpperCase();
            const cards = document.getElementsByClassName('card');
            for (let i = 0; i < cards.length; i++) {{
                // This data-search attribute includes ID, Domes ID, Name, USAF, and RP5
                const searchData = cards[i].getAttribute('data-search');
                if (searchData.toUpperCase().indexOf(input) > -1) {{
                    cards[i].style.display = "";
                }} else {{
                    cards[i].style.display = "none";
                }}
            }}
        }}

        function sortStations() {{
            const grid = document.getElementById('stationGrid');
            const field = document.getElementById('sortField').value;
            const direction = document.getElementById('sortDirection').value === 'desc' ? -1 : 1;
            const cards = Array.from(grid.getElementsByClassName('card'));

            cards.sort((a, b) => {{
                if (!field) return Number(a.dataset.order) - Number(b.dataset.order);

                const aValue = Number.parseFloat(a.dataset[field]);
                const bValue = Number.parseFloat(b.dataset[field]);
                const aMissing = !Number.isFinite(aValue);
                const bMissing = !Number.isFinite(bValue);
                if (aMissing !== bMissing) return aMissing ? 1 : -1;
                if (aMissing) return Number(a.dataset.order) - Number(b.dataset.order);
                return (aValue - bValue) * direction;
            }});

            cards.forEach(card => grid.appendChild(card));
        }}

        // --- 4. Detail Page Routing & Rendering ---
        function getActiveStationId() {{
            if (window.location.hash.startsWith('#station=')) {{
                return decodeURIComponent(window.location.hash.slice('#station='.length));
            }}
            const params = new URLSearchParams(window.location.search);
            return params.get('station');
        }}

        function getFieldMap(station) {{
            const map = {{}};
            STATION_DETAIL_DATA.columns.forEach((col, idx) => {{
                map[col] = station.values[idx] || '';
            }});
            return map;
        }}

        function filterDetailRows() {{
            const filterInput = document.getElementById('detailFieldFilter');
            const hideEmptyCheckbox = document.getElementById('detailHideEmpty');
            const query = filterInput ? filterInput.value.trim().toLowerCase() : '';
            const hideEmpty = hideEmptyCheckbox ? hideEmptyCheckbox.checked : false;
            const rows = document.querySelectorAll('#detailFieldsBody tr');

            rows.forEach(row => {{
                const colName = row.getAttribute('data-col-lower') || '';
                const valText = row.getAttribute('data-val-lower') || '';
                const isEmpty = row.getAttribute('data-empty') === '1';
                const matchesQuery = !query || colName.includes(query) || valText.includes(query);
                const matchesEmpty = !hideEmpty || !isEmpty;
                row.style.display = (matchesQuery && matchesEmpty) ? '' : 'none';
            }});
        }}

        function renderDetailPage(stationId) {{
            const content = document.getElementById('detailContent');
            const topMeta = document.getElementById('detailTopMeta');
            content.innerHTML = '';

            const entry = STATION_BY_ID.get(stationId);
            if (!entry) {{
                document.title = 'Station Not Found - 站点助手';
                topMeta.textContent = '';

                const notFoundCard = document.createElement('div');
                notFoundCard.className = 'detail-hero';
                const heading = document.createElement('h1');
                heading.textContent = `Station not found (ID: ${{stationId}})`;
                const msg = document.createElement('p');
                msg.textContent = 'The requested station could not be found in the generated dataset.';
                notFoundCard.appendChild(heading);
                notFoundCard.appendChild(msg);
                content.appendChild(notFoundCard);
                return;
            }}

            const {{ station, index }} = entry;
            const fields = getFieldMap(station);
            const columns = STATION_DETAIL_DATA.columns;

            document.title = `${{station.title}} - Station Details | 站点助手`;
            topMeta.textContent = `ID: ${{station.id}} · Station ${{index + 1}} of ${{STATION_DETAIL_DATA.stations.length}}`;

            // Hero Card
            const hero = document.createElement('div');
            hero.className = 'detail-hero';

            const titleParts = [fields.icon1, station.title, fields.icon2].filter(Boolean);
            const h1 = document.createElement('h1');
            h1.textContent = titleParts.join(' ');
            hero.appendChild(h1);

            const badges = document.createElement('div');
            badges.className = 'detail-badges';
            const badgeDefs = [
                ['ID', fields.id],
                ['Country', fields.country],
                ['Region', fields.region_id],
                ['Source', fields.source],
                ['USAF', fields.USAF],
                ['RP5', fields.rp5],
                ['Timezone', fields.timezone],
            ];
            badgeDefs.forEach(([label, val]) => {{
                if (!val) return;
                const badge = document.createElement('span');
                badge.className = 'detail-badge';
                badge.textContent = `${{label}}: ${{val}}`;
                badges.appendChild(badge);
            }});
            hero.appendChild(badges);

            // Quick Links from matching card
            const linksHeader = document.createElement('div');
            linksHeader.className = 'detail-links-header';
            const linksTitle = document.createElement('span');
            linksTitle.className = 'detail-links-title';
            linksTitle.textContent = 'Quick Links';

            const timeControls = document.createElement('div');
            timeControls.className = 'detail-time-controls';

            const force12Label = document.createElement('label');
            force12Label.className = 'detail-force12-label';
            const force12Cb = document.createElement('input');
            force12Cb.type = 'checkbox';
            force12Cb.id = 'detailForce12Btn';
            const mainForce12 = document.getElementById('force12Btn');
            force12Cb.checked = Boolean(mainForce12 && mainForce12.checked);
            force12Cb.addEventListener('change', () => syncForce12(force12Cb.checked));
            force12Label.appendChild(force12Cb);
            force12Label.appendChild(document.createTextNode('Force Hour to 12:00 UTC'));

            const detailTimeSpan = document.createElement('span');
            detailTimeSpan.id = 'detailTimeDisplay';

            timeControls.appendChild(force12Label);
            timeControls.appendChild(detailTimeSpan);
            linksHeader.appendChild(linksTitle);
            linksHeader.appendChild(timeControls);
            hero.appendChild(linksHeader);

            const linksContainer = document.createElement('div');
            linksContainer.className = 'btn-container';
            const matchingCard = Array.from(document.querySelectorAll('.card')).find(
                card => card.getAttribute('data-station-id') === station.id
            );
            if (matchingCard) {{
                matchingCard.querySelectorAll('.btn.dynamic-link').forEach(btn => {{
                    linksContainer.appendChild(btn.cloneNode(true));
                }});
            }}
            hero.appendChild(linksContainer);
            content.appendChild(hero);

            // Complete Excel Fields Table Card
            const tableCard = document.createElement('div');
            tableCard.className = 'detail-table-card';

            const tableHeader = document.createElement('div');
            tableHeader.className = 'detail-table-header';
            const tableTitle = document.createElement('h2');
            tableTitle.textContent = `All Station Fields (${{columns.length}} columns)`;

            const tableTools = document.createElement('div');
            tableTools.className = 'detail-table-tools';

            const filterInput = document.createElement('input');
            filterInput.type = 'text';
            filterInput.id = 'detailFieldFilter';
            filterInput.className = 'detail-field-filter';
            filterInput.placeholder = 'Filter columns or values...';
            filterInput.addEventListener('input', filterDetailRows);

            const hideEmptyLabel = document.createElement('label');
            hideEmptyLabel.className = 'detail-hide-empty-label';
            const hideEmptyCb = document.createElement('input');
            hideEmptyCb.type = 'checkbox';
            hideEmptyCb.id = 'detailHideEmpty';
            hideEmptyCb.addEventListener('change', filterDetailRows);
            hideEmptyLabel.appendChild(hideEmptyCb);
            hideEmptyLabel.appendChild(document.createTextNode('Hide empty fields'));

            tableTools.appendChild(filterInput);
            tableTools.appendChild(hideEmptyLabel);
            tableHeader.appendChild(tableTitle);
            tableHeader.appendChild(tableTools);
            tableCard.appendChild(tableHeader);

            const table = document.createElement('table');
            table.className = 'detail-table';

            const thead = document.createElement('thead');
            const headRow = document.createElement('tr');
            ['#', 'Column', 'Value'].forEach(colText => {{
                const th = document.createElement('th');
                th.textContent = colText;
                headRow.appendChild(th);
            }});
            thead.appendChild(headRow);
            table.appendChild(thead);

            const tbody = document.createElement('tbody');
            tbody.id = 'detailFieldsBody';

            columns.forEach((colName, idx) => {{
                const val = station.values[idx] || '';
                const tr = document.createElement('tr');
                tr.setAttribute('data-col-lower', colName.toLowerCase());
                tr.setAttribute('data-val-lower', val.toLowerCase());
                tr.setAttribute('data-empty', val === '' ? '1' : '0');

                const tdIdx = document.createElement('td');
                tdIdx.className = 'detail-col-index';
                tdIdx.textContent = String(idx + 1);

                const tdName = document.createElement('td');
                tdName.className = 'detail-field-name';
                tdName.textContent = colName;

                const tdVal = document.createElement('td');
                tdVal.className = 'detail-field-value';

                if (val !== '') {{
                    const copySpan = document.createElement('span');
                    copySpan.className = 'copyable';
                    copySpan.setAttribute('data-value', val);
                    copySpan.textContent = val;
                    copySpan.addEventListener('click', () => copyText(copySpan));
                    tdVal.appendChild(copySpan);
                }} else {{
                    const emptySpan = document.createElement('span');
                    emptySpan.className = 'detail-empty-val';
                    emptySpan.textContent = '-';
                    tdVal.appendChild(emptySpan);
                }}

                tr.appendChild(tdIdx);
                tr.appendChild(tdName);
                tr.appendChild(tdVal);
                tbody.appendChild(tr);
            }});

            table.appendChild(tbody);
            tableCard.appendChild(table);
            content.appendChild(tableCard);

            updateAllLinks();
        }}

        // --- 5. Advanced Sort Page ---
        const STRICT_NUMBER_RE = /^[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?$/;
        const COLUMN_INDEX_BY_NAME = new Map(
            STATION_DETAIL_DATA.columns.map((col, idx) => [col, idx])
        );
        const NUMERIC_COLUMNS = new Set(
            STATION_DETAIL_DATA.columns.filter((col, colIdx) => {{
                let hasNonEmpty = false;
                for (const st of STATION_DETAIL_DATA.stations) {{
                    const val = st.values[colIdx];
                    if (val === '') continue;
                    hasNonEmpty = true;
                    if (!STRICT_NUMBER_RE.test(val) || !Number.isFinite(Number(val))) {{
                        return false;
                    }}
                }}
                return hasNonEmpty;
            }})
        );
        const TEXT_COLLATOR = new Intl.Collator(['zh-CN', 'zh', 'en'], {{
            numeric: true,
            sensitivity: 'variant'
        }});

        let advancedSortCriteria = [{{ column: '', direction: 'asc' }}];
        let advancedSortInitialized = false;

        function isAdvancedSortRoute() {{
            if (window.location.hash === '#advanced-sort') return true;
            return new URLSearchParams(window.location.search).get('view') === 'advanced-sort';
        }}

        function compareColumnValues(aVal, bVal, isNumeric, dirSign) {{
            const aEmpty = aVal == null || String(aVal).trim() === '';
            const bEmpty = bVal == null || String(bVal).trim() === '';
            if (aEmpty !== bEmpty) return aEmpty ? 1 : -1;
            if (aEmpty) return 0;

            if (isNumeric) {{
                const diff = Number(aVal) - Number(bVal);
                if (diff !== 0) return diff * dirSign;
                return 0;
            }}

            const cmp = TEXT_COLLATOR.compare(aVal, bVal);
            if (cmp !== 0) return cmp * dirSign;
            return 0;
        }}

        function renderAdvancedSortControls() {{
            const listEl = document.getElementById('advCriteriaList');
            listEl.innerHTML = '';

            advancedSortCriteria.forEach((criterion, index) => {{
                const row = document.createElement('div');
                row.className = 'adv-criterion-row';

                const label = document.createElement('span');
                label.className = 'adv-priority-label';
                label.textContent = index === 0 ? '#1 Sort by' : `#${{index + 1}} Then by`;

                const colSelect = document.createElement('select');
                colSelect.className = 'adv-col-select';
                colSelect.setAttribute('aria-label', `Sort column ${{index + 1}}`);

                const emptyOpt = document.createElement('option');
                emptyOpt.value = '';
                emptyOpt.textContent = '-- Select column --';
                colSelect.appendChild(emptyOpt);

                STATION_DETAIL_DATA.columns.forEach(colName => {{
                    const opt = document.createElement('option');
                    opt.value = colName;
                    opt.textContent = colName;
                    colSelect.appendChild(opt);
                }});
                colSelect.value = criterion.column;
                colSelect.addEventListener('change', () => {{
                    advancedSortCriteria[index].column = colSelect.value;
                    renderAdvancedSortControls();
                    applyAdvancedSort();
                }});

                const dirSelect = document.createElement('select');
                dirSelect.className = 'adv-dir-select';
                dirSelect.setAttribute('aria-label', `Sort direction ${{index + 1}}`);
                [
                    ['asc', 'Ascending'],
                    ['desc', 'Descending']
                ].forEach(([val, text]) => {{
                    const opt = document.createElement('option');
                    opt.value = val;
                    opt.textContent = text;
                    dirSelect.appendChild(opt);
                }});
                dirSelect.value = criterion.direction;
                dirSelect.addEventListener('change', () => {{
                    advancedSortCriteria[index].direction = dirSelect.value;
                    applyAdvancedSort();
                }});

                const rowActions = document.createElement('div');
                rowActions.className = 'adv-row-actions';

                const upBtn = document.createElement('button');
                upBtn.type = 'button';
                upBtn.className = 'btn btn-subtle';
                upBtn.textContent = '↑';
                upBtn.title = 'Move priority up';
                upBtn.disabled = index === 0;
                upBtn.addEventListener('click', () => moveAdvancedSortCriterion(index, -1));

                const downBtn = document.createElement('button');
                downBtn.type = 'button';
                downBtn.className = 'btn btn-subtle';
                downBtn.textContent = '↓';
                downBtn.title = 'Move priority down';
                downBtn.disabled = index === advancedSortCriteria.length - 1;
                downBtn.addEventListener('click', () => moveAdvancedSortCriterion(index, 1));

                const removeBtn = document.createElement('button');
                removeBtn.type = 'button';
                removeBtn.className = 'btn btn-danger-subtle';
                removeBtn.textContent = 'Remove';
                removeBtn.disabled = advancedSortCriteria.length === 1 && !criterion.column;
                removeBtn.addEventListener('click', () => removeAdvancedSortCriterion(index));

                rowActions.appendChild(upBtn);
                rowActions.appendChild(downBtn);
                rowActions.appendChild(removeBtn);

                row.appendChild(label);
                row.appendChild(colSelect);
                row.appendChild(dirSelect);
                row.appendChild(rowActions);
                listEl.appendChild(row);
            }});
        }}

        function addAdvancedSortCriterion() {{
            advancedSortCriteria.push({{ column: '', direction: 'asc' }});
            renderAdvancedSortControls();
            applyAdvancedSort();
        }}

        function moveAdvancedSortCriterion(index, delta) {{
            const targetIndex = index + delta;
            if (targetIndex < 0 || targetIndex >= advancedSortCriteria.length) return;
            const temp = advancedSortCriteria[index];
            advancedSortCriteria[index] = advancedSortCriteria[targetIndex];
            advancedSortCriteria[targetIndex] = temp;
            renderAdvancedSortControls();
            applyAdvancedSort();
        }}

        function removeAdvancedSortCriterion(index) {{
            if (advancedSortCriteria.length <= 1) {{
                advancedSortCriteria[0] = {{ column: '', direction: 'asc' }};
            }} else {{
                advancedSortCriteria.splice(index, 1);
            }}
            renderAdvancedSortControls();
            applyAdvancedSort();
        }}

        function resetAdvancedSort() {{
            advancedSortCriteria = [{{ column: '', direction: 'asc' }}];
            renderAdvancedSortControls();
            applyAdvancedSort();
        }}

        function applyAdvancedSort() {{
            const activeCriteria = advancedSortCriteria
                .filter(item => item.column && COLUMN_INDEX_BY_NAME.has(item.column))
                .map(item => ({{
                    column: item.column,
                    colIdx: COLUMN_INDEX_BY_NAME.get(item.column),
                    isNumeric: NUMERIC_COLUMNS.has(item.column),
                    dirSign: item.direction === 'desc' ? -1 : 1,
                    dirLabel: item.direction === 'desc' ? 'Desc' : 'Asc',
                }}));

            const sortedStations = STATION_DETAIL_DATA.stations.map((station, index) => ({{ station, index }}));
            if (activeCriteria.length > 0) {{
                sortedStations.sort((a, b) => {{
                    for (const criterion of activeCriteria) {{
                        const cmp = compareColumnValues(
                            a.station.values[criterion.colIdx],
                            b.station.values[criterion.colIdx],
                            criterion.isNumeric,
                            criterion.dirSign
                        );
                        if (cmp !== 0) return cmp;
                    }}
                    return a.index - b.index;
                }});
            }}

            const idIdx = COLUMN_INDEX_BY_NAME.get('id');
            const cnNameIdx = COLUMN_INDEX_BY_NAME.get('cn_name');
            const level1Idx = COLUMN_INDEX_BY_NAME.get('level1');

            const primaryCriterion = advancedSortCriteria[0];
            const primaryColName = primaryCriterion && primaryCriterion.column && COLUMN_INDEX_BY_NAME.has(primaryCriterion.column)
                ? primaryCriterion.column
                : '';
            const primaryColIdx = primaryColName ? COLUMN_INDEX_BY_NAME.get(primaryColName) : -1;

            const tbody = document.getElementById('advancedSortBody');
            const fragment = document.createDocumentFragment();
            let missingPrimaryCount = 0;

            sortedStations.forEach(({{ station }}) => {{
                const tr = document.createElement('tr');
                if (primaryColIdx >= 0) {{
                    const primaryVal = station.values[primaryColIdx];
                    if (primaryVal == null || String(primaryVal).trim() === '') {{
                        tr.className = 'adv-missing-primary';
                        missingPrimaryCount++;
                    }}
                }}

                const tdId = document.createElement('td');
                tdId.className = 'adv-col-id';
                tdId.textContent = idIdx !== undefined ? station.values[idIdx] : station.id;

                const tdName = document.createElement('td');
                tdName.textContent = cnNameIdx !== undefined ? station.values[cnNameIdx] : '';

                const tdLevel1 = document.createElement('td');
                tdLevel1.textContent = level1Idx !== undefined ? station.values[level1Idx] : '';

                tr.appendChild(tdId);
                tr.appendChild(tdName);
                tr.appendChild(tdLevel1);
                fragment.appendChild(tr);
            }});

            tbody.innerHTML = '';
            tbody.appendChild(fragment);

            const topMeta = document.getElementById('advancedSortTopMeta');
            const summary = document.getElementById('advSortSummary');
            summary.textContent = '';
            if (activeCriteria.length > 0) {{
                const chain = activeCriteria.map(c => `${{c.column}} (${{c.dirLabel}})`).join(' → ');
                topMeta.textContent = `${{sortedStations.length}} stations · ${{activeCriteria.length}} active sort rule${{activeCriteria.length > 1 ? 's' : ''}}`;
                summary.appendChild(document.createTextNode(`Sorted by: ${{chain}}`));
                if (primaryColName && missingPrimaryCount > 0) {{
                    const missingSpan = document.createElement('span');
                    missingSpan.className = 'adv-missing-note';
                    missingSpan.textContent = ` · ${{missingPrimaryCount}} missing ${{primaryColName}}`;
                    summary.appendChild(missingSpan);
                }}
            }} else {{
                topMeta.textContent = `${{sortedStations.length}} stations · Default order`;
                summary.textContent = 'Default Excel order (no sort criteria selected)';
            }}
        }}

        function renderAdvancedSortPage() {{
            if (!advancedSortInitialized) {{
                advancedSortInitialized = true;
                renderAdvancedSortControls();
            }}
            applyAdvancedSort();
            document.title = 'Advanced Sort | 站点助手';
        }}

        // --- 6. WIGOS Search Page (WMO OSCAR/Surface API) ---
        const OSCAR_API_URL = 'https://oscar.wmo.int/surface/rest/api/search/station';
        const LOCAL_WIGOS_PROXY_URL = 'http://127.0.0.1:1005/api/oscar/search/station';
        const WIGOS_COUNTRIES = {wigos_countries_json};

        let wigosSearchInitialized = false;
        let wigosCurrentResults = [];
        let wigosCurrentQuery = null;
        let wigosCurrentPage = 1;
        let wigosTotalPages = 1;
        let wigosTotalCount = 0;

        function isWigosSearchRoute() {{
            if (window.location.hash === '#wigos-search') return true;
            return new URLSearchParams(window.location.search).get('view') === 'wigos-search';
        }}

        function initWigosSearchPage() {{
            if (wigosSearchInitialized) return;
            wigosSearchInitialized = true;

            const select = document.getElementById('wigosCountrySelect');
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '-- Select country --';
            select.appendChild(placeholder);

            WIGOS_COUNTRIES.forEach(item => {{
                const opt = document.createElement('option');
                opt.value = item.code;
                opt.textContent = `${{item.name}} (${{item.code}})`;
                select.appendChild(opt);
            }});

            document.getElementById('wigosIdInput').addEventListener('keydown', function(e) {{
                if (e.key === 'Enter') searchWigosById();
            }});
            document.getElementById('pkIdInput').addEventListener('keydown', function(e) {{
                if (e.key === 'Enter') lookupPogodaiklimat();
            }});
        }}

        function renderWigosSearchPage() {{
            initWigosSearchPage();
            document.title = 'WIGOS Search | 站点助手';
        }}

        function setWigosButtonsDisabled(disabled) {{
            document.getElementById('wigosIdSearchBtn').disabled = disabled;
            document.getElementById('wigosCountrySearchBtn').disabled = disabled;
            document.getElementById('pkLookupBtn').disabled = disabled;
            document.getElementById('wigosPrevBtn').disabled = disabled || wigosCurrentPage <= 1;
            document.getElementById('wigosNextBtn').disabled = disabled || wigosCurrentPage >= wigosTotalPages;
        }}

        function extractWmo5Digit(raw) {{
            const cleaned = String(raw || '').trim();
            if (/^\\d{{5}}$/.test(cleaned)) return cleaned;
            const m = cleaned.match(/^0-20000-0-(\\d{{5}})$/);
            return m ? m[1] : '';
        }}

        function buildPogodaiklimatUrl(stationId) {{
            const officialUrl = `https://www.pogodaiklimat.ru/station/${{stationId}}.htm`;
            const proxyUrl = (window.location.protocol === 'http:' || window.location.protocol === 'https:')
                ? `/api/pogodaiklimat/station?id=${{encodeURIComponent(stationId)}}`
                : `http://127.0.0.1:1005/api/pogodaiklimat/station?id=${{encodeURIComponent(stationId)}}`;
            return {{ officialUrl, proxyUrl }};
        }}

        function makeCopySpan(val) {{
            const s = document.createElement('span');
            s.className = 'copyable';
            s.setAttribute('data-value', val);
            s.textContent = val;
            s.addEventListener('click', () => copyText(s));
            return s;
        }}

        async function lookupPogodaiklimat(explicitId) {{
            const inputEl = document.getElementById('pkIdInput');
            const raw = explicitId !== undefined ? explicitId : inputEl.value;
            const stationId = extractWmo5Digit(raw);
            const resultBox = document.getElementById('wigosPkResult');

            if (!stationId) {{
                resultBox.className = 'wigos-pk-result';
                resultBox.innerHTML = '';
                showWigosStatus('error', box => {{
                    box.textContent = 'Please enter a single 5-digit WMO ID (e.g. 31478) or 0-20000-0-31478 for pogodaiklimat.ru lookup.';
                }});
                return;
            }}

            inputEl.value = stationId;
            const {{ officialUrl, proxyUrl }} = buildPogodaiklimatUrl(stationId);
            setWigosButtonsDisabled(true);
            showWigosStatus('info', box => {{
                box.textContent = `Looking up single station ${{stationId}} on pogodaiklimat.ru...`;
            }});

            try {{
                const resp = await fetch(proxyUrl, {{ headers: {{ 'Accept': 'application/json' }} }});
                const data = await resp.json();
                if (!resp.ok) {{
                    throw new Error(data.error || `HTTP ${{resp.status}}`);
                }}

                showWigosStatus('success', box => {{
                    box.appendChild(document.createTextNode(`Parsed single station ${{data.stationId}} from `));
                    const a = document.createElement('a');
                    a.href = data.sourceUrl || officialUrl;
                    a.target = '_blank';
                    a.rel = 'noopener';
                    a.textContent = data.sourceUrl || officialUrl;
                    box.appendChild(a);
                }});

                resultBox.className = 'wigos-pk-result visible';
                resultBox.innerHTML = '';
                const grid = document.createElement('div');
                grid.className = 'wigos-pk-grid';

                const addField = (label, node) => {{
                    const wrap = document.createElement('span');
                    const lbl = document.createElement('span');
                    lbl.className = 'wigos-pk-label';
                    lbl.textContent = `${{label}}:`;
                    wrap.appendChild(lbl);
                    wrap.appendChild(node);
                    grid.appendChild(wrap);
                }};

                addField('WMO ID', makeCopySpan(data.stationId));

                const nameLink = document.createElement('a');
                nameLink.className = 'wigos-station-link';
                nameLink.href = data.sourceUrl || officialUrl;
                nameLink.target = '_blank';
                nameLink.rel = 'noopener';
                nameLink.textContent = data.name || '-';
                addField('Name', nameLink);

                if (data.location) {{
                    addField('Location', document.createTextNode(data.location));
                }}

                const latStr = String(data.latitude);
                const lonStr = String(data.longitude);
                addField('Lat', makeCopySpan(latStr));
                addField('Lon', makeCopySpan(lonStr));

                const coordsWrap = makeCopySpan(`${{latStr}}\t${{lonStr}}`);
                coordsWrap.style.whiteSpace = 'pre';
                addField('Coords', coordsWrap);

                if (data.elevation !== null && data.elevation !== undefined) {{
                    addField('Elev', document.createTextNode(`${{data.elevation}} m`));
                }}
                if (data.address) {{
                    addField('Address', document.createTextNode(data.address));
                }}
                if (data.dateStarted) {{
                    addField('Started', document.createTextNode(data.dateStarted));
                }}
                if (data.dateEnded) {{
                    addField('Ended', document.createTextNode(data.dateEnded));
                }}
                if (data.latitudeRaw && data.longitudeRaw) {{
                    addField('DMS', document.createTextNode(`${{data.latitudeRaw}} / ${{data.longitudeRaw}}`));
                }}

                const mapLink = document.createElement('a');
                mapLink.className = 'wigos-map-link';
                mapLink.href = `https://www.google.com/maps?q=${{encodeURIComponent(latStr + ',' + lonStr)}}`;
                mapLink.target = '_blank';
                mapLink.rel = 'noopener';
                mapLink.textContent = 'Google Maps';
                grid.appendChild(mapLink);

                resultBox.appendChild(grid);
            }} catch (err) {{
                resultBox.className = 'wigos-pk-result';
                resultBox.innerHTML = '';
                showWigosStatus('error', box => {{
                    const msg = document.createElement('div');
                    msg.textContent = `Could not parse pogodaiklimat.ru for station ${{stationId}} (${{err.message || 'Failed to fetch'}}).`;
                    box.appendChild(msg);

                    const hint = document.createElement('div');
                    hint.style.marginTop = '6px';
                    hint.appendChild(document.createTextNode('Make sure '));
                    const code = document.createElement('code');
                    code.textContent = 'Run WIGOS Search Server.bat';
                    hint.appendChild(code);
                    hint.appendChild(document.createTextNode(' is running, or open the page directly: '));
                    const a = document.createElement('a');
                    a.href = officialUrl;
                    a.target = '_blank';
                    a.rel = 'noopener';
                    a.textContent = officialUrl;
                    hint.appendChild(a);
                    box.appendChild(hint);
                }});
            }} finally {{
                setWigosButtonsDisabled(false);
            }}
        }}

        function showWigosStatus(type, buildFn) {{
            const box = document.getElementById('wigosStatus');
            box.className = `wigos-status visible ${{type}}`;
            box.innerHTML = '';
            buildFn(box);
        }}

        function normalizeWigosInput(raw) {{
            const cleaned = raw.trim();
            if (!cleaned) return '';
            if (/^\\d{{5}}$/.test(cleaned)) {{
                return `0-20000-0-${{cleaned}}`;
            }}
            return cleaned;
        }}

        function buildOscarUrls(paramsObj) {{
            const qs = new URLSearchParams(paramsObj).toString();
            const officialUrl = `${{OSCAR_API_URL}}?${{qs}}`;
            const candidates = [];
            if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {{
                candidates.push(`/api/oscar/search/station?${{qs}}`);
            }} else {{
                candidates.push(`${{LOCAL_WIGOS_PROXY_URL}}?${{qs}}`);
            }}
            candidates.push(officialUrl);
            return {{ officialUrl, candidates }};
        }}

        async function fetchOscarStations(paramsObj) {{
            const {{ officialUrl, candidates }} = buildOscarUrls(paramsObj);
            let lastError = null;
            for (const url of candidates) {{
                try {{
                    const resp = await fetch(url, {{ headers: {{ 'Accept': 'application/json' }} }});
                    if (!resp.ok) {{
                        const errText = await resp.text();
                        throw new Error(`HTTP ${{resp.status}}: ${{errText.slice(0, 200)}}`);
                    }}
                    const data = await resp.json();
                    return {{ data, officialUrl, viaProxy: url !== officialUrl }};
                }} catch (err) {{
                    lastError = err;
                }}
            }}
            const finalErr = new Error(lastError ? lastError.message : 'Request failed');
            finalErr.officialUrl = officialUrl;
            throw finalErr;
        }}

        function showWigosError(err, officialUrl) {{
            showWigosStatus('error', box => {{
                const msg = document.createElement('div');
                msg.textContent = `Could not load results directly in the browser (${{err.message || 'Failed to fetch'}}).`;
                box.appendChild(msg);

                const hint = document.createElement('div');
                hint.style.marginTop = '6px';
                hint.appendChild(document.createTextNode('The WMO OSCAR/Surface API does not send browser CORS headers for direct local file requests. For live in-page search, run '));
                const code = document.createElement('code');
                code.textContent = 'Run WIGOS Search Server.bat';
                hint.appendChild(code);
                hint.appendChild(document.createTextNode(' and try again.'));
                box.appendChild(hint);

                if (officialUrl) {{
                    const linkLine = document.createElement('div');
                    linkLine.style.marginTop = '6px';
                    linkLine.appendChild(document.createTextNode('Official API URL: '));
                    const a = document.createElement('a');
                    a.href = officialUrl;
                    a.target = '_blank';
                    a.rel = 'noopener';
                    a.textContent = officialUrl;
                    linkLine.appendChild(a);
                    box.appendChild(linkLine);
                }}
            }});
        }}

        async function executeWigosQuery(paramsObj, labelText) {{
            const {{ officialUrl }} = buildOscarUrls(paramsObj);
            setWigosButtonsDisabled(true);
            showWigosStatus('info', box => {{
                box.textContent = `Querying WMO OSCAR/Surface API for ${{labelText}}...`;
            }});

            try {{
                const {{ data, viaProxy }} = await fetchOscarStations(paramsObj);
                const list = Array.isArray(data) ? data : (data.stationSearchResults || []);
                wigosCurrentResults = list;
                wigosTotalCount = Array.isArray(data) ? list.length : (data.totalCount ?? list.length);
                wigosTotalPages = Array.isArray(data) ? 1 : Math.max(1, data.pageCount || 1);
                wigosCurrentPage = Array.isArray(data) ? 1 : (data.pageNumber || 1);

                document.getElementById('wigosResultFilter').value = '';
                document.getElementById('wigosResultsCard').style.display = 'block';
                document.getElementById('wigosTopMeta').textContent = `Last query: ${{labelText}} · ${{wigosTotalCount}} station(s)`;

                showWigosStatus('success', box => {{
                    const summary = document.createElement('div');
                    summary.textContent = `Loaded ${{list.length}} of ${{wigosTotalCount}} matching station(s) for ${{labelText}}${{viaProxy ? ' (via local proxy)' : ''}}.`;
                    box.appendChild(summary);

                    const srcLine = document.createElement('div');
                    srcLine.style.marginTop = '4px';
                    srcLine.appendChild(document.createTextNode('API URL: '));
                    const a = document.createElement('a');
                    a.href = officialUrl;
                    a.target = '_blank';
                    a.rel = 'noopener';
                    a.textContent = officialUrl;
                    srcLine.appendChild(a);
                    box.appendChild(srcLine);
                }});

                renderWigosResults(list);
                updateWigosPagination();
            }} catch (err) {{
                showWigosError(err, err.officialUrl || officialUrl);
            }} finally {{
                setWigosButtonsDisabled(false);
            }}
        }}

        function searchWigosById() {{
            const raw = document.getElementById('wigosIdInput').value;
            const wigosId = normalizeWigosInput(raw);
            if (!wigosId) {{
                showWigosStatus('error', box => {{
                    box.textContent = 'Please enter a WIGOS ID or a 5-digit WMO station number.';
                }});
                return;
            }}
            document.getElementById('wigosIdInput').value = wigosId;
            wigosCurrentQuery = {{ type: 'wigosId', value: wigosId }};
            executeWigosQuery({{ wigosId }}, `WIGOS ID ${{wigosId}}`);
        }}

        function searchWigosByCountry(pageNumber) {{
            const select = document.getElementById('wigosCountrySelect');
            const code = select.value;
            if (!code) {{
                showWigosStatus('error', box => {{
                    box.textContent = 'Please select a country from the dropdown list.';
                }});
                return;
            }}
            const items = Math.max(2, Number(document.getElementById('wigosPageSize').value) || 200);
            const page = Math.max(1, pageNumber || 1);
            const selectedText = select.options[select.selectedIndex].textContent;
            wigosCurrentQuery = {{ type: 'country', code, label: selectedText, items }};
            executeWigosQuery({{ territoryName: code, page: String(page), items: String(items) }}, selectedText);
        }}

        function changeWigosPage(delta) {{
            if (!wigosCurrentQuery || wigosCurrentQuery.type !== 'country') return;
            const nextPage = wigosCurrentPage + delta;
            if (nextPage < 1 || nextPage > wigosTotalPages) return;
            searchWigosByCountry(nextPage);
        }}

        function updateWigosPagination() {{
            const pag = document.getElementById('wigosPagination');
            if (wigosCurrentQuery && wigosCurrentQuery.type === 'country' && wigosTotalPages > 1) {{
                pag.style.display = 'flex';
                document.getElementById('wigosPageInfo').textContent = `Page ${{wigosCurrentPage}} of ${{wigosTotalPages}}`;
                document.getElementById('wigosPrevBtn').disabled = wigosCurrentPage <= 1;
                document.getElementById('wigosNextBtn').disabled = wigosCurrentPage >= wigosTotalPages;
            }} else {{
                pag.style.display = 'none';
            }}
        }}

        function filterWigosResults() {{
            const q = document.getElementById('wigosResultFilter').value.trim().toLowerCase();
            if (!q) {{
                renderWigosResults(wigosCurrentResults);
                return;
            }}
            const filtered = wigosCurrentResults.filter(s => {{
                const hay = [
                    s.wigosId || '',
                    s.name || '',
                    s.territory || '',
                    s.declaredStatus || '',
                    s.stationTypeName || ''
                ].join(' ').toLowerCase();
                return hay.includes(q);
            }});
            renderWigosResults(filtered);
        }}

        function renderWigosResults(rows) {{
            const tbody = document.getElementById('wigosResultsBody');
            const emptyMsg = document.getElementById('wigosEmptyMsg');
            const title = document.getElementById('wigosResultsTitle');
            tbody.innerHTML = '';

            title.textContent = `Results (${{rows.length}} shown of ${{wigosTotalCount}} total)`;

            if (!rows.length) {{
                emptyMsg.style.display = 'block';
                emptyMsg.textContent = wigosCurrentResults.length
                    ? 'No loaded stations match your filter.'
                    : 'No stations returned by WMO OSCAR/Surface API for this query.';
                return;
            }}
            emptyMsg.style.display = 'none';

            const fragment = document.createDocumentFragment();
            rows.forEach(station => {{
                const tr = document.createElement('tr');
                const wigosId = station.wigosId || (station.wigosStationIdentifiers && station.wigosStationIdentifiers[0] && station.wigosStationIdentifiers[0].wigosStationIdentifier) || '';
                const lat = station.latitude !== undefined && station.latitude !== null ? String(station.latitude) : '';
                const lon = station.longitude !== undefined && station.longitude !== null ? String(station.longitude) : '';
                const elev = station.elevation !== undefined && station.elevation !== null ? String(station.elevation) : '';

                const tdWigos = document.createElement('td');
                tdWigos.className = 'wigos-id-cell';
                if (wigosId) {{
                    const copySpan = document.createElement('span');
                    copySpan.className = 'copyable';
                    copySpan.setAttribute('data-value', wigosId);
                    copySpan.textContent = wigosId;
                    copySpan.addEventListener('click', () => copyText(copySpan));
                    tdWigos.appendChild(copySpan);
                }} else {{
                    tdWigos.textContent = '-';
                }}

                const tdName = document.createElement('td');
                if (wigosId) {{
                    const nameLink = document.createElement('a');
                    nameLink.className = 'wigos-station-link';
                    nameLink.href = `https://oscar.wmo.int/surface/#/search/station/stationReportDetails/${{encodeURIComponent(wigosId)}}`;
                    nameLink.target = '_blank';
                    nameLink.rel = 'noopener';
                    nameLink.textContent = station.name || '-';
                    tdName.appendChild(nameLink);
                }} else {{
                    tdName.textContent = station.name || '-';
                }}

                const tdTerritory = document.createElement('td');
                tdTerritory.textContent = station.territory || '-';

                const tdLat = document.createElement('td');
                if (lat) {{
                    const s = document.createElement('span');
                    s.className = 'copyable';
                    s.setAttribute('data-value', lat);
                    s.textContent = lat;
                    s.addEventListener('click', () => copyText(s));
                    tdLat.appendChild(s);
                }} else {{
                    tdLat.textContent = '-';
                }}

                const tdLon = document.createElement('td');
                if (lon) {{
                    const s = document.createElement('span');
                    s.className = 'copyable';
                    s.setAttribute('data-value', lon);
                    s.textContent = lon;
                    s.addEventListener('click', () => copyText(s));
                    tdLon.appendChild(s);
                }} else {{
                    tdLon.textContent = '-';
                }}

                const tdElev = document.createElement('td');
                tdElev.textContent = elev || '-';

                const tdStatus = document.createElement('td');
                tdStatus.textContent = station.declaredStatus || '-';

                const tdType = document.createElement('td');
                tdType.textContent = station.stationTypeName || '-';

                const tdMap = document.createElement('td');
                if (lat && lon) {{
                    const mapLink = document.createElement('a');
                    mapLink.className = 'wigos-map-link';
                    mapLink.href = `https://www.google.com/maps?q=${{encodeURIComponent(lat + ',' + lon)}}`;
                    mapLink.target = '_blank';
                    mapLink.rel = 'noopener';
                    mapLink.textContent = 'Google Maps';
                    tdMap.appendChild(mapLink);
                }} else {{
                    tdMap.textContent = '-';
                }}
                const wmo5 = extractWmo5Digit(wigosId);
                if (wmo5) {{
                    const pkBtn = document.createElement('button');
                    pkBtn.type = 'button';
                    pkBtn.className = 'btn btn-pk-mini';
                    pkBtn.title = `Single-station precise lookup on pogodaiklimat.ru for ${{wmo5}}`;
                    pkBtn.textContent = 'PK';
                    pkBtn.addEventListener('click', () => lookupPogodaiklimat(wmo5));
                    tdMap.appendChild(pkBtn);
                }}

                tr.appendChild(tdWigos);
                tr.appendChild(tdName);
                tr.appendChild(tdTerritory);
                tr.appendChild(tdLat);
                tr.appendChild(tdLon);
                tr.appendChild(tdElev);
                tr.appendChild(tdStatus);
                tr.appendChild(tdType);
                tr.appendChild(tdMap);
                fragment.appendChild(tr);
            }});

            tbody.appendChild(fragment);
        }}

        function renderRoute() {{
            const stationId = getActiveStationId();
            if (stationId !== null && stationId !== '') {{
                document.documentElement.classList.remove('advanced-sort-mode', 'wigos-search-mode');
                document.documentElement.classList.add('detail-mode');
                renderDetailPage(stationId);
                window.scrollTo(0, 0);
            }} else if (isAdvancedSortRoute()) {{
                document.documentElement.classList.remove('detail-mode', 'wigos-search-mode');
                document.documentElement.classList.add('advanced-sort-mode');
                renderAdvancedSortPage();
                window.scrollTo(0, 0);
            }} else if (isWigosSearchRoute()) {{
                document.documentElement.classList.remove('detail-mode', 'advanced-sort-mode');
                document.documentElement.classList.add('wigos-search-mode');
                renderWigosSearchPage();
                window.scrollTo(0, 0);
            }} else {{
                enteredFromList = false;
                document.documentElement.classList.remove('detail-mode', 'advanced-sort-mode', 'wigos-search-mode');
                document.title = '站点助手';
                const targetScrollY = savedListScrollY;
                window.scrollTo(0, targetScrollY);
                requestAnimationFrame(() => window.scrollTo(0, targetScrollY));
            }}
        }}

        function goBackToList() {{
            if (enteredFromList && (
                window.location.hash.startsWith('#station=') ||
                window.location.hash === '#advanced-sort' ||
                window.location.hash === '#wigos-search'
            )) {{
                enteredFromList = false;
                window.history.back();
                return;
            }}
            const params = new URLSearchParams(window.location.search);
            if (params.has('station') || params.get('view') === 'advanced-sort' || params.get('view') === 'wigos-search') {{
                window.location.href = window.location.pathname;
                return;
            }}
            window.location.hash = '';
        }}

        document.getElementById('listView').addEventListener('click', function(e) {{
            const navBtn = e.target.closest('.btn-details, .btn-advanced-sort, .btn-wigos-search');
            if (navBtn) {{
                savedListScrollY = window.scrollY || window.pageYOffset || 0;
                enteredFromList = true;
            }}
        }});

        window.addEventListener('hashchange', renderRoute);

        window.onload = function() {{
            updateAllLinks();
            renderRoute();
        }};
    </script>
</body>
</html>
    """

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(html_content)
    
    print(f"Success! Generated: {os.path.abspath(output_file)}")

# ==========================================
# Main Execution
# ==========================================
if __name__ == "__main__":
    FILE_PATH = get_my_stations_metadata_path()
    
    data = load_and_process_data(FILE_PATH)
    
    if data:
        generate_html(data)
