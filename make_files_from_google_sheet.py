"""Export canonical public tables and private extractor source mappings."""
import argparse
import io
import os
import re
import shutil
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

from common import (
    HBC_EXTRACTOR_PATH,
    OLD_ALL_FILE_FOR_STREAMLIT_APP,
    OUTPUT_DIR,
    PMJ_EXTRACTOR_PATH,
    SITE_NAME_MAP_FILENAME,
    TRBL_REVIEWER_DIR,
    fetch_sheet_dataframe,
    save_csv_with_retry,
    transform_value,
)


def validate_breeding_data(df: pd.DataFrame):
    """
    Validates a breeding data pandas DataFrame against a set of business rules
    and exports an error_log.csv with the findings.
    """
    errors = []

    def report_error(site, col, val, issue):
        errors.append({
            "site": site,
            "column": col,
            "value": val if pd.notna(val) else "",
            "issue": issue
        })

    valid_outcomes = [
        "Additions", "Asynchronous", "Complex", "No Colony",
        "No TRBL", "Sequential", "Simple", "Unknown"
    ]

    valid_outcomes = [
        "Abandoned", "No Colony", "No TRBL", 
        "Partially Abandoned", "Successful", "Unknown"
    ]

    breeding_date_columns = [
        "ss_auto", "ss_accpt", "se_auto", "se_accpt", "fcabs_auto", "fcabs_accpt",
        "fcabe_auto", "fcabe_accpt", "is_auto", "is_accpt", "hatch_auto",
        "hatch_accpt", "fo_auto", "fo_accpt", "fd_auto", "fd_accpt",
        "abandon", "partial_abandon"
    ]

    # Chronological order of breeding stages
    chronological_stages = ["ss", "is", "hatch", "fo", "fd"]

    def check_is_valid_date(d_str, expected_year):
        if not expected_year: 
            return False
            
        # Enforce exact YYYY-MM-DD structure (exactly 4 digits, 2 digits, 2 digits)
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', d_str):
            return False
            
        try:
            dt = datetime.strptime(d_str, "%Y-%m-%d")
            return str(dt.year) == expected_year
        except ValueError:
            return False

    def parse_comparable_date(val_str):
            """Extracts a datetime object from valid date strings, ignoring ~, (B), etc. 
            Returns None for inf/ND/missed/continuous."""
            if pd.isna(val_str) or not str(val_str).strip(): 
                return None
                
            v = str(val_str).strip().lstrip("~")
            v = re.sub(r'\([BCE]\)$', '', v)
            try:
                return datetime.strptime(v, "%Y-%m-%d")
            except ValueError:
                return None


    # Dictionary to hold rows grouped by their physical site for pulse evaluation
    sites_data = {}

    # Phase 1: Row-by-Row validation
    for _, row in df.iterrows():
        site = row.get("site", "")

        site_str = str(site).strip() if pd.notna(site) else ""

        year_str = None

        # 1. Canonical sheet label checks (the sheet may include a pulse suffix)
        for col, s_val in [("site", site_str)]:
            if not s_val:
                report_error(site_str, col, s_val, "Value can not be empty")
                continue

            # Must start with a 4-digit number
            match = re.match(r'^(\d{4})(?:\s|$)', s_val)
            if not match:
                report_error(site_str, col, s_val, "Must start with a 4-digit number")
            else:
                yr = int(match.group(1))
                if col == "site":
                    year_str = match.group(1) # save year for the date formatting check
                if not (2017 <= yr <= 2024):
                    report_error(site_str, col, s_val, f"Year {yr} out of range (2017-2024)")

            # Check if it ends in " Pn"
            pn_match = re.search(r' P(\d+)$', s_val)
            if pn_match:
                n = int(pn_match.group(1))
                if n not in [1, 2, 3, 4]:
                    report_error(site_str, col, s_val, f"Invalid pulse number P{n}. Must be P1, P2, P3, or P4")
            else:
                # If site does NOT end in " Pn", outcome must be "No Colony" or "No TRBL"
                if col == "site":
                    outcome_val = str(row.get("outcome", "")).strip()
                    if pd.notna(row.get("outcome")) and outcome_val not in ["No Colony", "No colony", "No TRBL"]:
                        report_error(site_str, "outcome", outcome_val, 
                                     "Since site does not end in Pn, outcome must be 'No Colony' or 'No TRBL'")

        # 2. Breeding type check
        b_type = row.get("outcome")
        if pd.isna(b_type) or str(b_type).strip() not in valid_outcomes:
            report_error(site_str, "outcome", b_type, f"Value must be one of {valid_outcomes}")

        # 3. Outcome check & dependent constraints
        outcome_val = row.get("outcome")
        if pd.isna(outcome_val) or str(outcome_val).strip() not in valid_outcomes:
            report_error(site_str, "outcome", outcome_val, f"Value must be one of {valid_outcomes}")

        # 4. Breeding Date checks
        for d_col in breeding_date_columns:
            if d_col not in df.columns:
                continue
            
            val = row.get(d_col)
            if pd.isna(val) or str(val).strip() == "":
                if d_col not in ["fcabs_auto", "fcabs_accpt", "fcabe_auto", "fcabe_accpt"]:
                    report_error(site_str, d_col, val, "Value can not be empty")
                continue

            v_str = str(val).strip()

            if d_col in ["fcabs_auto", "fcabs_accpt", "fcabe_auto", "fcabe_accpt"]:
                if v_str in ["inf", "missed", "ND", "continuous", "notcalcd", ""]:
                    continue
                if v_str.startswith("~") and check_is_valid_date(v_str[1:], year_str): 
                    continue
                if not v_str.startswith("~") and check_is_valid_date(v_str, year_str): 
                    continue
                report_error(site_str, d_col, val, "Invalid format. Expected YYYY-MM-DD, ~YYYY-MM-DD, or 'ND'")

            elif d_col.endswith("_auto"):
                if v_str in ["inf", "missed", "ND", "continuous", "notcalcd"]: 
                    continue
                if v_str.startswith("~") and check_is_valid_date(v_str[1:], year_str): 
                    continue
                # Allow date with precise (B), (C), or (E) suffix
                match_suffix = re.search(r'^(.*)\(([BCE])\)$', v_str)
                if match_suffix and check_is_valid_date(match_suffix.group(1), year_str): 
                    continue
                if not v_str.startswith("~") and not match_suffix and check_is_valid_date(v_str, year_str): 
                    continue
                report_error(site_str, d_col, val, 
                             "Invalid format. Expected valid date, ~date, date(B/C/E), inf, missed, ND, or continuous")

            elif d_col.endswith("_accpt"):
                if v_str in ["inf", "missed", "ND", "continuous"]: 
                    continue
                if v_str.startswith("~") and check_is_valid_date(v_str[1:], year_str): 
                    continue
                if not v_str.startswith("~") and check_is_valid_date(v_str, year_str): 
                    continue
                report_error(site_str, d_col, val, 
                             "Invalid format. Expected valid date, ~date, inf, missed, ND, or continuous")

            else:
                # Catch-all for abandon, partial_abandon
                if v_str == "ND": 
                    continue
                if v_str.startswith("~") and check_is_valid_date(v_str[1:], year_str): 
                    continue
                if not v_str.startswith("~") and check_is_valid_date(v_str, year_str): 
                    continue
                report_error(site_str, d_col, val, 
                             "Invalid format. Expected valid date, ~date, or 'ND'")


        # 5. Chronological Sequence Checks (Increasing dates & 'inf' propagation)
        for suffix in ["_auto", "_accpt"]:
            seq_cols = [f"{prefix}{suffix}" for prefix in chronological_stages]
            
            # Fetch values in chronological order
            vals = [str(row.get(col, "")).strip() for col in seq_cols if col in df.columns]
            
            # Rule 2: If a breeding date is "inf", everything prior must be "inf"
            for i, val in enumerate(vals):
                if val == "inf":
                    # Check all earlier columns
                    for j in range(i):
                        if vals[j] != "inf":
                            report_error(site_str, seq_cols[i], val, f"Value is 'inf' but prior stage {seq_cols[j]} is not 'inf'")  # noqa: E501
                            break # Only report once per invalid column
            
            # Rule 1: Dates must always be increasing
            parsed_dates = []
            for i, val in enumerate(vals):
                dt = parse_comparable_date(val)
                if dt:
                    parsed_dates.append((seq_cols[i], val, dt))
                    
            for i in range(1, len(parsed_dates)):
                prev_col, prev_val, prev_dt = parsed_dates[i-1]
                curr_col, curr_val, curr_dt = parsed_dates[i]
                
                # Compare the extracted datetime objects
                if curr_dt < prev_dt:
                    report_error(site_str, curr_col, curr_val, 
                                 f"Date is earlier than preceding stage ({prev_col}={prev_val})")

        # 6. Populate sites_data grouped structure for Phase 2 pulse logic
        if site_str:
            pn_match = re.search(r' P(\d+)$', site_str)
            if pn_match:
                pulse_num = int(pn_match.group(1))
                base_loc = site_str[:pn_match.start()].strip()
            else:
                pulse_num = 1
                base_loc = site_str

            if base_loc not in sites_data:
                sites_data[base_loc] = {}
            sites_data[base_loc][pulse_num] = row


    # Phase 2: Inter-pulse (Continuous) Validation
    for _, pulses in sites_data.items():
        if len(pulses) == 1:
            # Only one pulse in physical site: No column can be 'continuous'
            pulse_num = list(pulses.keys())[0]
            row = pulses[pulse_num]
            s_name = str(row.get("site", "")).strip()
            for d_col in breeding_date_columns:
                if d_col in row.index:
                    val = str(row.get(d_col, "")).strip()
                    if val == "continuous":
                        report_error(s_name, d_col, val, "Site has only one pulse; value cannot be 'continuous'")
        else:
            # Multiple pulses: check pairs P2:P1, P3:P2, P4:P3
            for n in [2, 3, 4]:
                if n in pulses and (n-1) in pulses:
                    row_curr = pulses[n]
                    row_prev = pulses[n-1]
                    site_curr = str(row_curr.get("site", "")).strip()

                    # Define dependent column prefixes mapping [Pn] : [P(n-1)]
                    pairs = [
                        ("ss", "se"),
                        ("is", "is"),
                        ("hatch", "hatch"),
                        ("fo", "fd"),
                    ]

                    # Loop through both _accpt and _auto column groups
                    for suffix in ["_accpt", "_auto"]:
                        for curr_prefix, prev_prefix in pairs:
                            curr_col = f"{curr_prefix}{suffix}"
                            prev_col = f"{prev_prefix}{suffix}"

                            if curr_col in row_curr.index and prev_col in row_prev.index:
                                val_curr = str(row_curr.get(curr_col, "")).strip()
                                val_prev = str(row_prev.get(prev_col, "")).strip()

                                # Validate that both are continuous, or neither is continuous
                                if (val_curr == "continuous") and (val_prev != "continuous"):
                                    report_error(site_curr, curr_col, val_curr, 
                                                 f"Value is 'continuous' but {prev_col} in P{n-1} is not.")
                                elif (val_curr != "continuous") and (val_prev == "continuous"):
                                    report_error(site_curr, curr_col, val_curr, 
                                                 f"Value is not 'continuous' but {prev_col} in P{n-1} is.")


    # Phase 3: File Output
    err_df = pd.DataFrame(errors)
    if not err_df.empty:
        # Enforce column order and write 
        err_df = err_df[["site", "column", "value", "issue"]]
        err_df.to_csv(OUTPUT_DIR/"error_log.csv", index=False)
        print(f"Errors found. See {OUTPUT_DIR/'error_log.csv'} for details. {len(err_df)} errors logged.")
    else:
        # Generate an empty CSV file with correct headers if no errors are found
        pd.DataFrame(columns=["site", "column", "value", "issue"]).to_csv(OUTPUT_DIR/"error_log.csv", index=False)
        print(f"No errors found. See {OUTPUT_DIR/'error_log.csv'} to confirm.")



def get_data_from_main_sheet(site_info_df: pd.DataFrame)->pd.DataFrame:
    df = fetch_sheet_dataframe(sheet_name="main", header_row=2)

    #Drop any rows with Skip Site = Y
    valid_site_names = site_info_df["Pretty Site Name"][site_info_df["skip"].str.upper() != "Y"].copy()

    # Site names in the main sheet can end with " P1"-" P4" (case-insensitive), so we need to account for that
    filtered_df = df[
        df["site"].str.replace(r"\s+[Pp][1-4]$", "", regex=True).isin(valid_site_names)
    ].copy()

    return filtered_df


def get_data_from_site_info_sheet()->pd.DataFrame:
    '''
    Fetches the site_info sheet from the Google Sheet and returns it as a DataFrame.
    Filters out rows where "Skip Site" is "Y".
    '''
    df = fetch_sheet_dataframe(sheet_name="site_info", header_row=1)

    #Check that every row has an ID and a name
    if df["Id"].isna().any() or df["Pretty Site Name"].isna().any() or df["Name"].isna().any():
        raise ValueError("Every row in the site_info sheet must have an ID, a Pretty Site Name, and a Name.")

    #Clean the ID and Pretty Site Name columns by stripping leading/trailing spaces
    df["Id"] = df["Id"].astype(str).str.strip()
    df["Pretty Site Name"] = df["Pretty Site Name"].astype(str).str.strip()
    df["Name"] = df["Name"].astype(str).str.strip()

    #Drop any rows with Skip Site = Y
    filtered_df = df[df["skip"].str.upper() != "Y"].copy()

    return filtered_df


def transform_date(val: str, YYYYMMDD_format: bool = True) -> str:
    """Transforms a single date or date-time display value:

    - Formats dates to YYYY-MM-DD or M/D/YYYY depending on YYYYMMDD_format.
    - Preserves HH:MM whenever a time component is present.
    - Preserves optional '~' prefix and '(abc)' suffix on dates.
    - Validates string tokens against the allowed list.
    """
    if pd.isna(val) or val is None:
        return "ND"

    if isinstance(val, (datetime, pd.Timestamp)):
        val_str = val.strftime("%Y-%m-%d %H:%M")
    elif isinstance(val, date):
        val_str = val.strftime("%Y-%m-%d")
    else:
        val_str = str(val).strip()
        # Normalize M/D/YYYY with optional HH:MM(:SS) to YYYY-MM-DD[ HH:MM]
        us_match = re.match(
            r"^(\d{1,2}/\d{1,2}/\d{4})(?:\s+(\d{1,2}:\d{2})(?::\d{2})?)?$",
            val_str,
        )
        if us_match:
            date_part, time_part = us_match.groups()
            norm_date = pd.to_datetime(date_part).strftime("%Y-%m-%d")
            if time_part:
                hh, mm = time_part.split(":")
                val_str = f"{norm_date} {hh.zfill(2)}:{mm}"
            else:
                val_str = norm_date

    if not val_str:
        return "ND"

    # Match YYYY-MM-DD (or YYYY/MM/DD) with optional ~, optional time, and optional suffix
    date_match = re.match(
        r"^(~?)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s](\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z?)?(\(?[A-Za-z]{1,3}\)?)?$",
        val_str,
    )

    if date_match:
        tilde, year, month, day, hour, minute, suffix = date_match.groups()

        if YYYYMMDD_format:
            formatted_date = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
        else:
            formatted_date = f"{int(month)}/{int(day)}/{year}"

        time_str = ""
        if hour is not None:
            formatted_hour = hour.zfill(2) if YYYYMMDD_format else str(int(hour))
            time_str = f" {formatted_hour}:{minute}"

        return f"{tilde or ''}{formatted_date}{time_str}{suffix or ''}"

    allowed_values = {"ND", "Continuous", "missed", "inf"}
    if val_str in allowed_values:
        return val_str

    print(f"Error:'{val_str}'")
    return val_str


def convert_data_to_all_format(df: pd.DataFrame, YYYYMMDD_format: bool = True) -> pd.DataFrame:
    """Transforms input Google Sheet DataFrame into the unified target format."""
    pulse_prefixes = ["p1", "p2", "p3", "p4"]
    pulse_subheadings = [
        "mcstart",
        "mcend",
        "incstart",
        "hatch",
        "fledgestart",
        "fledgedisp",
        "abandon",
        "outcome",
    ]
    outcome_headings = ["Breeding Type", "Complex Types"]

    # 1. Build ordered output column list
    output_cols = ["Name",]
    output_cols.extend(outcome_headings)
    output_cols.extend([f"{p}{sub}" for p in pulse_prefixes for sub in pulse_subheadings])

    output_rows = {}  # Preserves site order and accumulates pulse data

    # 2. Iterate through input rows and map data
    for _, row in df.iterrows():
        raw_site = str(row.get("site", "")).strip()
        if not raw_site:
            continue

        # Extract site name and pulse (e.g. "2017 Rush Ranch P1" -> "2017 Rush Ranch", "p1")
        match = re.match(r"^(.*?)\s+(P[1-4])$", raw_site, re.IGNORECASE)
        if match:
            site_name = match.group(1).strip()
            pulse = match.group(2).lower()
        else:
            site_name = raw_site
            pulse = ""

        # Initialize site record if first time seen
        if site_name not in output_rows:
            output_rows[site_name] = {col: "ND" for col in output_cols if col not in outcome_headings}
            #leave outcome headings default to ""
            output_rows[site_name].update({col: "" for col in outcome_headings})
            output_rows[site_name]["Name"] = site_name
            #set pulse outcome columns to "n/a"
            for p in pulse_prefixes:
                output_rows[site_name][f"{p}outcome"] = "n/a"

        row_dict = output_rows[site_name]

        # 3. Map pulse specific fields
        if pulse:
            mapping = {
                "ss_accpt": f"{pulse}mcstart",
                "se_accpt": f"{pulse}mcend",
                "is_accpt": f"{pulse}incstart",
                "hatch_accpt": f"{pulse}hatch",
                "fo_accpt": f"{pulse}fledgestart",
                "fd_accpt": f"{pulse}fledgedisp",
                "outcome": f"{pulse}outcome",
            }
        else:
            mapping = {
                "outcome": "p1outcome",
            }

        for src_col, target_col in mapping.items():
            if src_col in row and pd.notna(row[src_col]):
                if src_col == "outcome":
                    valid_outcomes = ["Successful", "Abandoned", "Partially Abandoned", 
                                        "No TRBL", "No Colony", "Unknown"]
                    if row[src_col] in valid_outcomes:
                        row_dict[target_col] = row[src_col]
                    else:
                        print(f"Invalid outcome value '{row[src_col]}' for site '{raw_site}'")
                else:
                    val = transform_value(row[src_col], raw_site, src_col,YYYYMMDD_format=YYYYMMDD_format)
                    if val != "ND":
                        row_dict[target_col] = val

        # Handle abandon vs. partial_abandon
        abandon_val = row.get("abandon", None)
        partial_val = row.get("partial_abandon", None)

        abandon_trans = transform_value(abandon_val, raw_site, "abandon",YYYYMMDD_format=YYYYMMDD_format)
        partial_trans = transform_value(
            partial_val, raw_site, "partial_abandon",YYYYMMDD_format=YYYYMMDD_format
        )

        if abandon_trans != "ND":
            row_dict[f"{pulse}abandon"] = abandon_trans
        elif partial_trans != "ND":
            row_dict[f"{pulse}abandon"] = f"{partial_trans}P"

    # 4. Construct final output DataFrame
    out_df = pd.DataFrame(list(output_rows.values()), columns=output_cols)
    return out_df


def save_csv_to_extractors(df: pd.DataFrame, csv_filename: str, *, copy_to_projects: bool = True):
    csv_path = OUTPUT_DIR / csv_filename
    df.to_csv(csv_path, index=False)
    print(f"Successfully created '{csv_path}'")

    if not copy_to_projects:
        return

    # Save to PMJ Extractor
    pmj_dest = os.path.join(PMJ_EXTRACTOR_PATH, os.path.basename(csv_filename))
    shutil.copy(csv_path, pmj_dest)
    print(f"Copied '{csv_filename}' to '{pmj_dest}'")

    # Save to HBC Extractor
    hbc_dest = os.path.join(HBC_EXTRACTOR_PATH, os.path.basename(csv_filename))
    shutil.copy(csv_path, hbc_dest)
    print(f"Copied '{csv_path}' to '{hbc_dest}'")


def validate_site_identity(frame):
    """Validate public names while keeping source names in private maps only."""
    for column in ("Id", "Pretty Site Name"):
        values = frame[column].fillna("").astype(str).str.strip()
        if values.eq("").any() or values.duplicated().any():
            raise ValueError(f"Site map requires unique, nonblank {column}")
    if frame["Pretty Site Name"].str.contains(r"\s+[Pp]\d+$", regex=True).any():
        raise ValueError("Canonical site names must not contain pulse suffixes")


def create_and_save_site_name_map(site_info_df: pd.DataFrame, *, copy_to_projects: bool = True):
    '''
    The site_name_map is used by the Extractor scripts to rename the
    old sites to the new, public-facing names.

    It also contains the PMJ jobs that were used for each site so that the 
    PMJ Extractor knows which results to pull.
    '''
    validate_site_identity(site_info_df)
    site_name_map = site_info_df.copy()
    # Keep only the columns we need
    site_name_map = site_name_map[["Id", "Name", "Pretty Site Name"] 
                   + [col for col in site_name_map.columns if col.startswith("PMJ")]]

    # Save to CSV and copy to the extractor paths
    save_csv_to_extractors(site_name_map, SITE_NAME_MAP_FILENAME, copy_to_projects=copy_to_projects)


def create_and_save_new_all_file_for_compatibility(
        site_info_df: pd.DataFrame, 
        data_df: pd.DataFrame,
        *,
        copy_to_summarizer: bool = True,
    ):
    '''
    The All file contains all data for one site on a single row. So, take the site_info sheet and 
    add to each row the relevant data from the main sheet.

    This is created so that I don't have to change the Summarizer and other code.

    The columns won't be in the same order but I don't think any functionality will break because of that.
    '''

    data_cols_df = convert_data_to_all_format(data_df, YYYYMMDD_format=False)
    all_df = site_info_df.copy()

    if len(all_df) > len(data_cols_df):
        print("Warning: The number of rows in site_info_df is greater than the number of rows in data_cols_df.")
    elif len(all_df) < len(data_cols_df):
        print("Warning: The number of rows in site_info_df is less than the number of rows in data_cols_df.")
    all_df = pd.merge(
        all_df, 
        data_cols_df, 
        left_on="Pretty Site Name",
        right_on="Name",
        how="left",
    )

    for col in ["First Recording", "Last Recording"]:
            all_df[col] = [
                transform_value(val, site, col, YYYYMMDD_format=False) 
                for val, site in zip(all_df[col], all_df["Pretty Site Name"],strict=True)
            ]

    col_map = {
        "Id": "Site ID",
        "Name_x" : "Name",
        "Name_y" : "Pretty Site Name 2",
        "skip" : "Skip Site",
        "p1outcome" : "p1Outcome",
        "p2outcome" : "p2Outcome",
        "p3outcome" : "p3Outcome",
        "p4outcome" : "p4Outcome",
    }
    all_df.rename(columns=col_map, inplace=True)
    all_df["Name"] = all_df["Pretty Site Name"]

    # Save to CSV locally for testing first
    filename = OUTPUT_DIR / "TRBL Analysis Tracking - All(new sheet converted to old format).csv"
    with open(filename, "w", newline="", encoding="utf-8") as f:   
        # Write two newline characters to create two empty lines
        f.write('\n\n')
        # save the data after
        all_df.to_csv(f, index=False)
        print(f"Saved {filename} to project folder")

    # The private app keeps its wide CSV layout and uses canonical site names.
    if copy_to_summarizer:
        shutil.copy(filename, OLD_ALL_FILE_FOR_STREAMLIT_APP)
        print(f"Copied '{filename}' to '{OLD_ALL_FILE_FOR_STREAMLIT_APP}'")


    return


def update_and_save_old_all_sheet(
    input_df: pd.DataFrame,
    spreadsheet_id: str = "1NQVKtxVv7zmODNuvn45TOYf-j-nU_u3Q1W-6Y_nCh-Y",
    gid: str = "0",
) -> pd.DataFrame:
    """
    Downloads the original All tracking sheet
    Updates rows matching 'Name' with input_df data,
    Saves the combined result locally while preserving the top 2 header lines.
    """
    # 1. Direct CSV Download
    csv_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?format=csv&gid={gid}"
    response = requests.get(csv_url)
    response.encoding = 'utf-8' # Force utf-8
    response.raise_for_status()

    # Split lines to isolate top 2 rows from header/data rows. It's 22 due to merged
    # cells with line breaks.
    raw_lines = response.text.splitlines(keepends=True)
    top_metadata_lines = raw_lines[:22]
    table_data = "".join(raw_lines[22:])

    # 2. Parse main sheet into DataFrame starting at Row 3 headers
    main_df = pd.read_csv(io.StringIO(table_data), dtype=str, keep_default_na=False)

    # Strip trailing spaces from strings
    main_df = main_df.map(lambda x: x.strip() if isinstance(x, str) else x)

    if "Pretty Site Name" not in main_df.columns:
        raise KeyError(
            "Column 'Pretty Site Name' was not found in Row 3 headers of the downloaded sheet."
        )

    col_map = {
        "PMJ Name"   : "PMJ Male Song",
        "PMJ Name.1" : "PMJ Male Chorus",
        "PMJ Name.2" : "PMJ Female Chatter",
        "PMJ Name.3" : "PMJ Hatchling",
        "PMJ Name.4" : "PMJ Nestling",
        "PMJ Name.5" : "PMJ Fledgling",
    }
    # Map old column names to new column names in main_df
    main_df.rename(columns=col_map, inplace=True)

    # 3. Update matching rows in main_df
    input_by_site_df = convert_data_to_all_format(input_df)
    for _, input_row in input_by_site_df.iterrows():
        site_name = input_row["Name"]
        match_mask = main_df["Pretty Site Name"] == site_name

        if match_mask.any():
            # Overwrite values for matching columns
            for col in input_by_site_df.columns:
                if col in main_df.columns:
                    main_df.loc[match_mask, col] = input_row[col]
        else:
            print(
                f"Warning: Site '{site_name}' from input_df was not found in the main sheet."
            )

    # 4. Clean the First Recording, Last Recording columns using transform_value()
    for col in ["First Recording", "Last Recording"]:
        main_df[col] = [
            transform_value(val, site, col) 
            for val, site in zip(main_df[col], main_df["Pretty Site Name"],strict=True)
        ]

    # 5. Save modified main sheet locally (preserving original top 2 rows)
    output_filename = OUTPUT_DIR / "TRBL Analysis Tracking - All(old sheet updated to new vals).csv"
    with open(output_filename, "w", encoding="utf-8", newline="") as f:
        f.writelines(top_metadata_lines)
        main_df.to_csv(f, index=False)
    print(f"Successfully updated and saved to '{output_filename}'")

    return main_df


def clean(value: object) -> str:
    """Return a stripped string, treating None as blank."""
    return "" if value is None else str(value).strip()

COLONY_SIZE_PASSTHROUGH = {"NEED", "ND", "No Colony", "Unknown"}
INT_RE = re.compile(r"^\d+$")
RANGE_RE = re.compile(r"^(\d+)\s*[-â€“â€”]\s*(\d+)$")  # Handles hyphen, en-dash, em-dash


def parse_colony_size_metric(val: str) -> str:
    """
    Parses Approx Colony Size field into standard Colony Size metrics.
    Strips out visual comma separators before validation logic executes.
    Returns a tuple: (calculated_value_string, error_message_or_None)
    """
    cleaned = clean(val)
    if cleaned in COLONY_SIZE_PASSTHROUGH:
        return val
    
    # Strip thousands separators so numbers like 10,000 become 10000
    stripped_val = cleaned.replace(",", "")
    
    if INT_RE.match(stripped_val):
        return stripped_val
        
    if range_match := RANGE_RE.match(stripped_val):
        low, high = int(range_match.group(1)), int(range_match.group(2))
        midpoint = (low + high) // 2
        return str(midpoint)
        
    return "error"


def parse_distance_to_colony_metric(val: str) -> str:
    """
    Parses Distance to Colony field into standard Distance metrics.
    Strips out visual comma separators before validation logic executes.
    Returns a string representing the parsed distance in meters, or "error" if parsing fails.
    """
    cleaned = clean(val)
    if cleaned in COLONY_SIZE_PASSTHROUGH:
        return val
    
    # Strip thousands separators so numbers like 10,000 become 10000
    stripped_val = cleaned.replace(",", "")
    no_unit_val = stripped_val.replace(" m", "")
    no_unit_val = no_unit_val.replace("m", "")
    if INT_RE.match(no_unit_val):
        return no_unit_val

    #TODO any other distance processing?
    # if range_match := RANGE_RE.match(stripped_val):
    #     low, high = int(range_match.group(1)), int(range_match.group(2))
    #     midpoint = (low + high) // 2
    #     return str(midpoint)
        
    return "error"




def build_public_tables(site_info_df: pd.DataFrame, data_df: pd.DataFrame):
    """Build public tables without copying files or changing accepted values."""
    validate_site_identity(site_info_df)
    # Implementation for creating breeding_dates.csv
    # Keep only the columns we need
    site_info_cols_needed = [
        "Id", "Pretty Site Name",
        "effective_deployment", "effective_retrieval", 
        "Distance to Colony", "Approx Colony Size", 
        "Substrate", "ecoregion", 
        "Altitude", "Latitude", "Longitude",
        "skip", 
        "breeding_group_id", "is_primary_in_breeding_group", "redundant_of_aru_id", "coordinate_status"
    ]

    data_cols_needed = [
        "site", "outcome", 
        "ss_accpt", "se_accpt", 
        "fcabs_accpt", "fcabe_accpt", 
        "inc_onset", "brood_onset", 
        "flgd_onset", "dispersal", 
        "abandon","partial_abandon"
    ]

    # Subset dataframes to avoid mutating original data
    metadata_df = site_info_df[site_info_cols_needed].copy()
    result_df = data_df[data_cols_needed].copy()

    # Clean up the raw columns from the merged dataframe before parsing new metrics
    # Create a new column to hold the parsed results alongside the originals
    metadata_df["approx_colony_size"] = metadata_df["Approx Colony Size"].apply(parse_colony_size_metric)
    metadata_df["distance_to_colony"] = metadata_df["Distance to Colony"].apply(parse_distance_to_colony_metric)
    metadata_df["first_recording"] = metadata_df["effective_deployment"].apply(transform_date)
    metadata_df["last_recording"] = metadata_df["effective_retrieval"].apply(transform_date)

    # Drop the raw value columns now that we've parsed them
    metadata_df = metadata_df.drop(columns=[
        "Approx Colony Size", 
        "Distance to Colony", 
        "effective_deployment", 
        "effective_retrieval"
    ])

    # Clean up all column names to be lowercase and snake_case for consistency
    metadata_col_map = {
        "Id" : "id",
        "Pretty Site Name": "site",
        "Substrate": "substrate",
        "Altitude": "altitude",
        "Latitude": "latitude",
        "Longitude": "longitude",
    }
    metadata_df = metadata_df.rename(columns=metadata_col_map)

    
    result_col_map = {
        "site" : "pretty_site_name",
        "ss_accpt": "settlement_start",
        "se_accpt": "settlement_end",
        "fcabs_accpt": "first_fc_accepted",
        "fcabe_accpt": "last_fc_accepted",
        "inc_onset": "incubation_onset",
        "brood_onset": "brooding_onset",
        "flgd_onset": "fledging_onset",
        "dispersal": "fledgling_dispersal",
        "abandon": "abandon_date",
        "partial_abandon": "partial_abandon_date",
    }
    result_df = result_df.rename(columns=result_col_map)

    # Add the id to the result_df column for mapping
    site_id_cols_needed = ['id', 'site']
    site_id_df = metadata_df[site_id_cols_needed].copy()

    # 1. Create a temporary merge key by stripping the pulse suffix using regex
    # r" p\d+$" looks for a space, a 'p', and digits at the very end of the string
    # "2017 Rush Ranch p1" -> "2017 Rush Ranch"
    # "2018 Iron Point" -> "2018 Iron Point" (unchanged because regex doesn't match)
    result_df["base_site_name"] = result_df["pretty_site_name"].str.replace(r" [Pp]\d+$", "", regex=True)

    # Extract the 'P' and numbers at the end of the string, and fill misses with ""
    result_df["pulse"] = (
        result_df["pretty_site_name"]
        .str.extract(r" ([Pp]\d+)$", expand=False)
        .fillna("").str.upper()
    )

    # 2. Merge the site info data into the results using that base name
    accepted_chronology_df = pd.merge(
        result_df,
        site_id_df,
        left_on="base_site_name",
        right_on="site",
        how="left", validate="many_to_one"
    )
    # Also make the breeding dates, which I'm not sure we will need in the end but that has all the data in it
    breeding_data_df = pd.merge(
        result_df,
        metadata_df,
        left_on="base_site_name",
        right_on="site",
        how="left", validate="many_to_one"
    )
    if accepted_chronology_df["id"].isna().any():
        raise ValueError("Accepted chronology contains a site absent from site metadata")
    if accepted_chronology_df.duplicated(["id", "pulse"]).any():
        raise ValueError("Accepted chronology contains duplicate id/pulse keys")

    # 3. Drop the temporary mapping columns
    accepted_chronology_df = accepted_chronology_df.drop(columns=["base_site_name", "pretty_site_name"])
    breeding_data_df = breeding_data_df.drop(columns=["site"])

    # 4. Finalize column order and ensure we only have what we need
    breeding_data_col_map = {
        "pretty_site_name": "site",
    }
    breeding_data_df = breeding_data_df.rename(columns=breeding_data_col_map)
    breeding_data_df["site"] = breeding_data_df["base_site_name"]
    breeding_data_cols = [
        "id", "site", "pulse", "outcome", 
        "settlement_start", "settlement_end", 
        "first_fc_accepted", "last_fc_accepted", 
        "incubation_onset", "brooding_onset", 
        "fledging_onset", "fledgling_dispersal", 
        "abandon_date", "partial_abandon_date",
        "first_recording", "last_recording", 
        "distance_to_colony", "approx_colony_size", 
        "altitude", "latitude", "longitude",
        "substrate", "ecoregion",
        "breeding_group_id", "is_primary_in_breeding_group", "redundant_of_aru_id", "coordinate_status"
    ]
    breeding_data_df = breeding_data_df[breeding_data_cols].copy()

    accepted_chronology_cols = [
        "id", "site", "pulse",
        "outcome", 
        "settlement_start", "settlement_end", 
        "first_fc_accepted", "last_fc_accepted", 
        "incubation_onset", "brooding_onset", 
        "fledging_onset", "fledgling_dispersal", 
        "abandon_date", "partial_abandon_date",
    ]
    accepted_chronology_df = accepted_chronology_df[accepted_chronology_cols].copy()

    metadata_cols = [
        "id", "site",
        "first_recording", "last_recording", 
        "distance_to_colony", "approx_colony_size", 
        "altitude", "latitude", "longitude",
        "substrate", "ecoregion",
        "breeding_group_id", "is_primary_in_breeding_group", "redundant_of_aru_id", "coordinate_status"
    ]
    metadata_df = metadata_df[metadata_cols].copy()

    # Save the cleaned and parsed breeding dates to a CSV file
    file_map = {
        "chronology_and_metadata.csv": breeding_data_df,
        "trbl_site_metadata.csv": metadata_df,
        "trbl_accepted_chronology.csv": accepted_chronology_df
    }
    return file_map


def create_and_save_breeding_dates(site_info_df, data_df, *, 
                                   reviewer_dir: Path | None = TRBL_REVIEWER_DIR
):
    file_map = build_public_tables(site_info_df, data_df)
    for file_name, df in file_map.items():
        file_path = OUTPUT_DIR / file_name
        save_csv_with_retry(df, file_path, share=False)
        if reviewer_dir is not None:
            shutil.copy(file_path, reviewer_dir)
            print(f"Copied '{file_path}' to '{reviewer_dir}'")

    return


def main():
    # 1. Parse command-line arguments and setup output directory
    global OUTPUT_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--no-copy", action="store_true", help="Write locally without copying into other projects")
    parser.add_argument("--compatibility-exports", action="store_true", 
                        help="Also update the older tracking-sheet export")
    args = parser.parse_args()
    OUTPUT_DIR = args.output_dir.resolve()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 2. Fetch data from Google Sheets and validate
    site_info_df = get_data_from_site_info_sheet()
    data_df = get_data_from_main_sheet(site_info_df)
    validate_breeding_data(data_df)

    # 3. Create and save the site name map, breeding dates, and compatibility exports
    create_and_save_site_name_map(site_info_df, copy_to_projects=not args.no_copy)
    create_and_save_breeding_dates(site_info_df, data_df, reviewer_dir=None if args.no_copy else TRBL_REVIEWER_DIR)
    create_and_save_new_all_file_for_compatibility(
        site_info_df, data_df, #copy_to_summarizer=not args.no_copy
    )
    if args.compatibility_exports:
        if args.no_copy:
            raise ValueError("--compatibility-exports cannot be combined with --no-copy")
        update_and_save_old_all_sheet(data_df)


if __name__ == "__main__":
    main()
