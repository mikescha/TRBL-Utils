# TRBL sheet exports

`make_files_from_google_sheet.py` reads the master sheets and writes public
metadata, accepted chronology, and a combined table. `site` is the canonical
base name; `pulse` is separate. Human dates and qualifiers are passed through.
The private `site_name_map.csv` retains source labels and exact PMJ job lookup
strings for the extractors. Never include that map in a reviewer release.

Use `--output-dir <staging-folder> --no-copy` to verify exports without replacing
another project's inputs. Normal execution copies the public CSVs into Final,
the private map into the extractors, and the private wide All CSV into
Summarizer. The All CSV retains its existing headers and pulse columns, with
canonical names in `Name`. With `--no-copy`, all files stay in the selected
output folder. The optional `--compatibility-exports` additionally updates the
older tracking-sheet export; it is not needed by Summarizer.

Run tests with `.venv\Scripts\python.exe -m unittest discover -s tests -v`.
