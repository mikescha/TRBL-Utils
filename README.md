# TRBL sheet exports

`make_files_from_google_sheet.py` reads the master sheets and writes public
metadata, accepted chronology, and a combined table. `site` is the canonical
base name; `pulse` is separate. Human dates and qualifiers are passed through.
The private `site_name_map.csv` retains source labels and exact PMJ job lookup
strings for the extractors. Never include that map in a reviewer release.

Use `--output-dir <staging-folder> --no-copy` to verify exports without replacing
another project's inputs. Normal execution copies the public CSVs into Final
and the private map into the extractors. The optional `--compatibility-exports`
also builds private Summarizer All files; it is separate from the public export.

Run tests with `.venv\Scripts\python.exe -m unittest discover -s tests -v`.
