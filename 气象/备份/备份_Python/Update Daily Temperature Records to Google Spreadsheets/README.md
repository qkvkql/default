# Temperature Records to Google Sheets

A local Python console for previewing and importing daily station temperatures from Excel to a Google Spreadsheet through a bound Apps Script web app.

## Run the console

Double-click `OpenConsole.bat`. It uses the project virtual environment, starts the local server, and opens <http://127.0.0.1:5000>. Keep the server window open while using the console.

If the project dependencies need to be installed or refreshed, run this in PowerShell from the project folder:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Daily import

1. Enter a date in `YYYY-MM-DD` format. The field defaults to the computer's current date.
2. Choose **Preview records** to read the workbook. Any row with an `id`, `cn_name`, and at least one of `min`, `max`, or `avg` is included. Missing temperature cells are sent as blank; rows with all three temperature cells blank, or with no station ID and name, are ignored.
3. Review the preview and choose **Update Google Sheet**. The date is added to each row. A repeated station ID and date updates that row, avoiding duplicates; new ID/date pairs are appended.

The importer looks for those six source columns (`id, cn_name, min, max, avg, data_note`) in row 1, preferring the `站点信息和记录` worksheet. It writes the seven destination columns `id, cn_name, date, min, max, avg, data_note`.

## Apps Script deployment

The project includes the update endpoint in `apps_script/Code.gs`. Paste its latest contents into **Extensions > Apps Script** in the destination spreadsheet. Set the `ACCESS_KEY` value on that one line to the same private key used in the local console; do not replace all matching text in the file. Save, then update the existing deployment through **Deploy > Manage deployments > Edit > New version > Deploy**. If you create a new deployment instead, save its new `/exec` URL in the console.

The first sheet in the spreadsheet must have this header row, in this order:

```text
id | cn_name | date | min | max | avg | data_note
```

The Apps Script should execute as you and allow unauthenticated requests, protected by the shared key. Keep the key private. Local settings, including the key, are stored in `settings.json`, which is excluded from Git.

For best performance as the spreadsheet grows toward hundreds of thousands or 1,000,000 rows, enable the **Google Sheets API** service inside the Apps Script editor (**Services > + > Google Sheets API > Add**) before deploying a new version. If it is not enabled, the script still works using its built-in `SpreadsheetApp` fallback.

## Standalone mobile & browser viewer

`mobile_viewer.html` is a single self-contained HTML file for filtering, sorting, viewing column statistics, and copying TSV data directly from Google Sheets without running Python.

- **How to configure**: Open `mobile_viewer.html`, tap the top-right gear icon, and enter your Apps Script `/exec` URL and Shared access key. Settings are stored only in that browser's `localStorage` (not hardcoded in the HTML file).
- **PC & mobile browsers**: Works directly in PC browsers and Android Edge/Chrome when opened locally or over HTTPS. On iOS (and some Android `file://` viewers where local files restrict `fetch`), host `mobile_viewer.html` on any static HTTPS page (such as GitHub Pages or Cloudflare Pages) and open it in iOS Edge/Chrome/Safari.
