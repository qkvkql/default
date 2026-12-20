# Python project migration guidelines

This guide covers the five weather-station projects on Windows. The shared configuration supplies workbook locations. Each project also needs its own Python environment, source files and local data.

## 1. Copy or clone the files

Keep this relative layout under the destination root. The root can be on a different drive.

```text
D:\文档\
├── Overall Configuration\
│   ├── myStationsMetadata.config.json
│   ├── my_stations_metadata.py
│   ├── myStationsMetadata.README.md
│   └── Migration Guidelines.md
└── Python\
    ├── Weather Stations Scraper\
    ├── 计算八点法日均温(q-weather版)\
    ├── Modify Stations Sheet File out of Excel Software\
    ├── 气象站效率工具\
    └── Update Daily Temperature Records to Google Spreadsheets\
```

The projects locate `Overall Configuration` relative to their own Python files. Keep each project directly inside `Python`. Keep the helper beside the shared JSON file.

Copy or clone the project files, including templates, static files and project data. Check for local files that your Git backup may omit. Examples include the scraper's JSON data, the eight-point project's `bulk_stations.csv`, and the Google Sheets console's `settings.json`.

## 2. Restore the Excel workbooks

Copy or sync both workbooks to the destination computer. Edit `Overall Configuration\myStationsMetadata.config.json` to point to their new absolute paths.

```json
{
  "myStationsMetadata": "E:/Weather Data/For_Python_站点信息和记录.xlsx",
  "mongoliaRecords": "E:/Weather Data/蒙古存档.xlsx"
}
```

These are example destination paths. Use the actual locations on the new computer. Forward slashes work in Windows JSON paths. If you use backslashes, write each as `\\`.

The station metadata workbook is used by all five projects. The Mongolia records workbook is used by Weather Stations Scraper. Keep the existing worksheet names and columns. The scraper's worksheet names remain in its local `config.json`.

To check the paths, open PowerShell in the destination root and run

```powershell
$config = Get-Content '.\Overall Configuration\myStationsMetadata.config.json' -Raw | ConvertFrom-Json
Test-Path -LiteralPath $config.myStationsMetadata
Test-Path -LiteralPath $config.mongoliaRecords
```

Both checks should return `True`.

## 3. Install Python and recreate environments

The original computer used Python 3.13.9 when this guide was written. Install a compatible Python version on the destination computer. Create a fresh virtual environment in each project folder. The examples below use the Windows Python launcher and Python 3.13.

From each project folder, run

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
```

If the `py` launcher is unavailable, use the installed Python executable to run `-m venv .venv`. Then install the dependencies for that project.

| Project | Installation command from its folder |
| --- | --- |
| Weather Stations Scraper | `.\.venv\Scripts\python.exe -m pip install flask openpyxl pandas requests beautifulsoup4 pyperclip timezonefinder DrissionPage` |
| 计算八点法日均温(q-weather版) | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt openpyxl` |
| Modify Stations Sheet File out of Excel Software | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` |
| 气象站效率工具 | `.\.venv\Scripts\python.exe -m pip install pandas openpyxl` |
| Update Daily Temperature Records to Google Spreadsheets | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` |

At the time of writing, Weather Stations Scraper and 气象站效率工具 have no `requirements.txt`. The eight-point project's file also needs `openpyxl` installed separately. Review these commands if project imports change.

## 4. Restore other dependencies and settings

- Weather Stations Scraper uses DrissionPage for browser-based scraping. Install a compatible Chromium browser and check that the weather websites are reachable.
- The Station Editor opens Firefox automatically when available. You can open the local URL printed by the program in your browser.
- The Google Sheets console needs its Apps Script deployment URL and matching access key. Restore its local `settings.json` or enter these in the console. Its `.gitignore` excludes `settings.json` and `.venv`. The included `apps_script/Code.gs` is the deployment source.
- Check each project's own configuration for any additional paths or service settings. The shared JSON covers the two workbook paths.

## 5. Launch and verify

Run each command from the corresponding project folder.

| Project | Launch |
| --- | --- |
| Weather Stations Scraper | `.\.venv\Scripts\python.exe app.py` |
| 计算八点法日均温(q-weather版) | `.\.venv\Scripts\python.exe app.py` |
| Modify Stations Sheet File out of Excel Software | `.\.venv\Scripts\python.exe station_editor.py` |
| 气象站效率工具 | `.\.venv\Scripts\python.exe generate_stations.py` |
| Update Daily Temperature Records to Google Spreadsheets | `OpenConsole.bat` |

The Google Sheets launcher expects the project's `.venv` to exist. The other launchers that call `python` need the intended environment active if you use them.

1. Confirm the shared path checks pass.
2. Open each application and check that it loads the expected stations.
3. In the scraper, confirm the Mongolia records workbook can be opened.
4. Preview the Google Sheets import before submitting any updates.
5. Check generated output and workbook changes on a copy if you need to test write operations.

## 6. How the shared configuration works

`my_stations_metadata.py` reads the JSON file and returns the configured paths. The projects use those paths to open their workbooks. The helper also lets the Station Editor and Google Sheets console update `myStationsMetadata`. Edit `mongoliaRecords` directly in the JSON file.

After changing a path, restart programs that have already loaded workbook data. Reload the Station Editor before editing if the shared path changed externally.
