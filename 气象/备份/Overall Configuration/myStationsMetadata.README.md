# Shared station workbook

Edit `D:\文档\Overall Configuration\myStationsMetadata.config.json` to change the workbook used by the five station projects.

```json
{
  "myStationsMetadata": "D:/文档/GIT SYNC/default/气象/For_Python_站点信息和记录.xlsx",
  "mongoliaRecords": "D:/文档/GIT SYNC/default/气象/蒙古存档.xlsx"
}
```

`myStationsMetadata` is used by all five projects. `mongoliaRecords` is the Mongolia records workbook used by Weather Stations Scraper.

Use an absolute path. Forward slashes work on Windows and avoid escaping backslashes in JSON.

Keep `my_stations_metadata.py` in this folder alongside the JSON file. The five Python projects import it to locate and read the shared setting. The station editor and temperature export console also use it to update that setting. The helper contains no separate workbook path.

The interfaces update myStationsMetadata. Edit mongoliaRecords directly in the JSON file. Reload the station editor after changing the path externally. Restart any running scripts that have already loaded the workbook.

The workbook must retain the sheets and columns expected by each project.
