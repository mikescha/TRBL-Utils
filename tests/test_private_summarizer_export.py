from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_files_from_google_sheet as exports


class PrivateSummarizerExportTests(unittest.TestCase):
    def setUp(self):
        self.metadata = pd.DataFrame([{
            "Id": "7", "Name": "2018 Source Marsh",
            "Pretty Site Name": "2018 Canonical Marsh",
            "First Recording": "2018-04-01", "Last Recording": "2018-07-01",
        }])
        self.rows = pd.DataFrame([{
            "site": "2018 Canonical Marsh P1", "breeding_type": "Simple",
            "complex_types": "", "outcome": "Successful",
            "ss_accpt": "2018-04-02(C)", "se_accpt": "2018-04-09",
            "is_accpt": "missed", "hatch_accpt": "~2018-05-01(B)",
            "fo_accpt": "2018-05-14", "fd_accpt": "2018-06-01(E)",
            "abandon": "ND", "partial_abandon": "ND",
        }])

    def read_export(self, directory):
        path = next(directory.glob("TRBL Analysis Tracking - All*.csv"))
        self.assertTrue(path.read_bytes().startswith(b"\n\n"))
        return pd.read_csv(path, skiprows=2, dtype=str, keep_default_na=False)

    def test_wide_export_uses_canonical_name_and_preserves_dates(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with patch.object(exports, "OUTPUT_DIR", directory):
                exports.create_and_save_new_all_file_for_compatibility(
                    self.metadata, self.rows, copy_to_summarizer=False
                )
            row = self.read_export(directory).iloc[0]
            self.assertEqual(row["Name"], "2018 Canonical Marsh")
            self.assertEqual(row["Pretty Site Name"], row["Name"])
            self.assertEqual(row["Site ID"], "7")
            self.assertEqual(row["p1mcstart"], "4/2/2018(C)")
            self.assertEqual(row["p1hatch"], "~5/1/2018(B)")
            self.assertEqual(row["p1incstart"], "missed")
            self.assertEqual(row["p1fledgedisp"], "6/1/2018(E)")
            self.assertEqual(self.metadata.iloc[0]["Name"], "2018 Source Marsh")

    def run_main(self, directory, no_copy=False):
        target = directory / "app-All.csv"
        target.write_bytes(b"existing app edits\n")
        arguments = ["export", "--output-dir", str(directory)]
        if no_copy:
            arguments.append("--no-copy")
        with (
            patch.object(sys, "argv", arguments),
            patch.object(exports, "OUTPUT_DIR", directory),
            patch.object(exports, "OLD_ALL_FILE_FOR_STREAMLIT_APP", target),
            patch.object(exports, "get_data_from_site_info_sheet", return_value=self.metadata),
            patch.object(exports, "get_data_from_main_sheet", return_value=self.rows),
            patch.object(exports, "validate_breeding_data"),
            patch.object(exports, "create_and_save_site_name_map"),
            patch.object(exports, "create_and_save_breeding_dates"),
            patch.object(exports, "update_and_save_old_all_sheet") as older_sheet,
        ):
            exports.main()
            older_sheet.assert_not_called()
        return target

    def test_normal_run_refreshes_summarizer_without_compatibility_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            target = self.run_main(directory)
            row = pd.read_csv(target, skiprows=2).iloc[0]
            self.assertEqual(row["Name"], "2018 Canonical Marsh")
            self.assertEqual(row["p1hatch"], "~5/1/2018(B)")

    def test_no_copy_stages_wide_export_and_preserves_existing_app_file(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            target = self.run_main(directory, no_copy=True)
            self.assertEqual(target.read_bytes(), b"existing app edits\n")
            self.assertEqual(self.read_export(directory).iloc[0]["Name"], "2018 Canonical Marsh")


if __name__ == "__main__":
    unittest.main()
