#!/usr/bin/env python3
"""
Upload previously saved Yahoo Finance JSON response files into `stock_data`.

Usage:
    python upload_stock_data.py [folder]

`[folder]` is a folder inside data/responses containing one or more
*.json files (default: data/responses itself). Each file is uploaded,
then moved into a `processed/` subfolder of that folder. Files with a
stray trailing comma before the closing `]` (an old-script artifact)
are fixed automatically before parsing.

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import argparse
import json
import re
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import db

log = db.setup_logging("upload_stock_data")

_responses_dir = db.PROJECT_ROOT / "data" / "responses"
PROCESSED_SUBDIR = "processed"

# Fields known to occasionally come back as 'Infinity' / 'NaN' / absurdly
# large numbers from yfinance — coerce these to NULL rather than fail the insert.
SUSPECT_NUMERIC_FIELDS = (
    "forwardPE",
    "trailingPE",
    "priceToSalesTrailing12Months",
    "trailingAnnualDividendYield",
    "lastDividendValue",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def fix_trailing_comma(text: str) -> str:
    """Some old-script JSON files have a stray lone ',' line before the
    closing ']', e.g. '}\\n,\\n]'. Strip it so json.loads doesn't choke."""
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) >= 2 and lines[-2].strip() == ",":
        del lines[-2]
    return "\n".join(lines)


def load_responses(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"No such file: {path}")
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    responses = json.loads(fix_trailing_comma(text))
    log.info("Loaded %d responses from %s", len(responses), path)
    return responses


def find_json_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("*.json") if p.is_file())


def snapshot_date_from_filename(filename: str) -> date:
    match = re.search(r"_(\d{8})\.json$", filename)
    if match:
        return datetime.strptime(match.group(1), "%Y%m%d").date()
    log.warning("Could not parse date from filename %s, using today.", filename)
    return date.today()


def build_row(ticker: dict, columns: list[str]) -> tuple:
    row = []
    for col in columns:
        value = ticker.get(col)
        if col in SUSPECT_NUMERIC_FIELDS and isinstance(value, (int, float, str)):
            if value in ("Infinity", "NaN") or (isinstance(value, (int, float)) and abs(value) > 1_000_000_000):
                value = None
        row.append(value)
    return tuple(row)


def build_upsert_sql(columns: list[str]) -> str:
    placeholders = ", ".join(["%s"] * (len(columns) + 1))
    quoted_columns = ", ".join(f"`{c}`" for c in columns)
    update_clause = ", ".join(f"`{c}` = VALUES(`{c}`)" for c in columns)
    return (
        f"INSERT INTO stock_data (SNPST_DT, {quoted_columns}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {update_clause}"
    )


def upload_to_db(
    conn,
    responses: list[dict],
    columns: list[str],
    snapshot_date: date,
    batch_size: int = db.DEFAULT_BATCH_SIZE,
) -> int:
    sql = build_upsert_sql(columns)
    rows = [
        (snapshot_date, *build_row(ticker, columns))
        for ticker in responses if ticker.get("symbol")
    ]
    return db.batched_executemany(conn, sql, rows, batch_size, log=log)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", nargs="?", default=".",
        help="Folder inside data/responses containing *.json files (default: data/responses itself)",
    )
    parser.add_argument(
        "--batch-size", type=int, default=db.DEFAULT_BATCH_SIZE,
        help=f"Rows per INSERT batch (default: {db.DEFAULT_BATCH_SIZE}, override via DB_BATCH_SIZE env var)",
    )
    args = parser.parse_args()

    folder = _responses_dir if args.folder == "." else _responses_dir / args.folder
    files = find_json_files(folder)
    if not files:
        log.info("No .json files found in %s", folder)
        return

    processed_dir = folder / PROCESSED_SUBDIR
    processed_dir.mkdir(exist_ok=True)

    conn = db.get_connection()
    try:
        columns = db.get_columns(conn, "stock_data", exclude=("SNPST_DT",))
        succeeded, failed = 0, 0
        for path in files:
            try:
                responses = load_responses(path)
                snapshot_date = snapshot_date_from_filename(path.name)
                log.info("=== Uploading %s (snapshot date %s) ===", path.name, snapshot_date)
                upload_to_db(conn, responses, columns, snapshot_date, args.batch_size)
                shutil.move(str(path), str(processed_dir / path.name))
                succeeded += 1
            except Exception as exc:
                log.error("Failed to upload %s: %s", path.name, exc)
                failed += 1
    finally:
        conn.close()

    log.info("=== Upload complete: %d succeeded, %d failed ===", succeeded, failed)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)
