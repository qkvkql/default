import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

import app as console


class MetadataSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "stations.xlsx"
        workbook = Workbook()
        workbook.active.title = "Other"
        workbook.active.append(["id", "cn_name", "country"])
        workbook.active.append([99, "Other", "蒙古"])
        sheet = workbook.create_sheet("站点信息和记录")
        sheet.append(["id", "cn_name", "country", "level1", "USAF"])
        sheet.append([1, "Station A", "蒙古", "乌布苏", "ABC"])
        sheet.append([2, "Station B", "蒙古", "其他", None])
        sheet.append([3, "Station C", "中国", "乌布苏", "XYZ"])
        sheet.append(["004", "Station D", "蒙古国", "乌布苏省", "abc"])
        sheet.append([None, "No ID", "蒙古", "乌布苏", None])
        workbook.save(self.path)
        workbook.close()
        self.settings = patch.object(console, "load_settings", return_value={"excel_path": str(self.path)})
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.client = console.app.test_client()

    def test_columns_and_combined_criteria(self):
        response = self.client.get("/metadata-columns")
        self.assertEqual(response.json["columns"], ["id", "cn_name", "country", "level1", "USAF"])
        with patch.object(console, "call_apps_script", return_value={"records": [{"id": 1}], "total": 1}) as remote:
            response = self.client.post("/query", json={
                "filter_by": "cn_name", "keyword": "Station A", "start_date": "2026-12-01",
                "end_date": "2026-12-20", "metadata_criteria": [
                    {"column": "country", "keyword": "蒙古"},
                    {"column": "level1", "keyword": "乌布苏"},
                    {"column": "usaf", "keyword": "abc"},
                ],
            })
        self.assertTrue(response.json["ok"])
        self.assertEqual(remote.call_args.args[0], {
            "action": "queryByStationIds", "filterBy": "cn_name", "keyword": "Station A",
            "startDate": "2026-12-01", "endDate": "2026-12-20", "stationIds": ["004", "1"],
        })

    def test_no_matching_ids_does_not_query_remote(self):
        with patch.object(console, "call_apps_script") as remote:
            response = self.client.post("/query", json={"filter_by": "id", "metadata_criteria": [
                {"column": "country", "keyword": "missing"},
            ]})
        self.assertEqual(response.json["records"], [])
        remote.assert_not_called()

    def test_invalid_criteria_and_dates(self):
        for criteria in (None, [{}], [{"column": "country", "keyword": ""}],
                         [{"column": "unknown", "keyword": "x"}]):
            with self.subTest(criteria=criteria):
                response = self.client.post("/query", json={"filter_by": "id", "metadata_criteria": criteria})
                self.assertEqual(response.status_code, 400)
        response = self.client.post("/query", json={"filter_by": "id", "start_date": "2026-12-20", "end_date": "2026-12-01"})
        self.assertEqual(response.status_code, 400)

    def test_existing_query_does_not_need_workbook(self):
        with patch.object(console, "read_station_metadata") as metadata, patch.object(
            console, "call_apps_script", return_value={"columns": ["id"], "rows": [[1]]}
        ) as remote:
            response = self.client.post("/query", json={"filter_by": "id", "keyword": "1"})
        self.assertEqual(response.json["records"], [{"id": 1}])
        self.assertEqual(remote.call_args.args[0]["action"], "query")
        metadata.assert_not_called()


if __name__ == "__main__":
    unittest.main()
