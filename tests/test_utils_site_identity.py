from pathlib import Path
import sys
import unittest

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from make_files_from_google_sheet import build_public_tables, validate_site_identity


class PublicSiteIdentityTests(unittest.TestCase):
    def setUp(self):
        self.metadata = pd.DataFrame([{
            'Id': '7', 'Pretty Site Name': '2018 Canonical Marsh',
            'First Recording': '2018-04-01', 'Last Recording': '2018-07-01',
            'Distance to Colony': '3', 'Approx Colony Size': '100',
            'Substrate': 'Cattails', 'Altitude': '6', 'Latitude': '38', 'Longitude': '-122',
        }])
        self.rows = pd.DataFrame([{
            'site': f'2018 Canonical Marsh P{pulse}', 'breeding_type': 'Sequential',
            'outcome': 'Successful', 'ps_onset': f'2018-0{pulse + 3}-02',
            'inc_onset': 'ND', 'brood_onset': '~2018-05-01',
            'flgd_onset': '2018-05-14(C)', 'dispersal': '2018-06-01',
            'abandon': 'ND', 'partial_abandon': 'ND',
        } for pulse in (1, 2)])

    def test_public_tables_preserve_dates_and_separate_pulses(self):
        tables = build_public_tables(self.metadata, self.rows)
        accepted = tables['trbl_accepted_chronology.csv']
        self.assertEqual(accepted.site.tolist(), ['2018 Canonical Marsh'] * 2)
        self.assertEqual(accepted.pulse.tolist(), ['P1', 'P2'])
        self.assertEqual(accepted.brooding_onset.tolist(), ['~2018-05-01'] * 2)
        self.assertEqual(accepted.fledging_onset.tolist(), ['2018-05-14(C)'] * 2)
        for table in tables.values():
            self.assertFalse({'old_site', 'evidence_site', 'base_site_name'} & set(table.columns))
        self.assertEqual(tables['chronology_and_metadata.csv'].site.tolist(), accepted.site.tolist())

    def test_duplicate_names_or_unmatched_attempts_fail(self):
        with self.assertRaisesRegex(ValueError, 'unique'):
            validate_site_identity(pd.concat([self.metadata, self.metadata]))
        with self.assertRaisesRegex(ValueError, 'absent'):
            build_public_tables(self.metadata, self.rows.assign(site='2018 Other Marsh P1'))
        with self.assertRaisesRegex(ValueError, 'duplicate id/pulse'):
            build_public_tables(self.metadata, pd.concat([self.rows, self.rows]))


if __name__ == '__main__':
    unittest.main()
