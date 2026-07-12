#!/usr/bin/env python3
"""
Upload a previously saved Yahoo Finance JSON response file into `stock_data`.

Usage:
    python upload_stock_data.py <filename>

`<filename>` is looked up inside data/responses (e.g. yf_tickers_data_20260710.json).

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import argparse
import json
import re
import sys
from datetime import date, datetime

import db

log = db.setup_logging("upload_stock_data")

_responses_dir = db.PROJECT_ROOT / "data" / "responses"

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
def load_responses(filename: str) -> list[dict]:
    path = _responses_dir / filename
    if not path.exists():
        raise FileNotFoundError(f"No such file: {path}")
    with open(path, "r", encoding="utf-8") as f:
        responses = json.load(f)
    log.info("Loaded %d responses from %s", len(responses), path)
    return responses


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
    parser.add_argument("filename", help="JSON filename inside data/responses")
    parser.add_argument(
        "--batch-size", type=int, default=db.DEFAULT_BATCH_SIZE,
        help=f"Rows per INSERT batch (default: {db.DEFAULT_BATCH_SIZE}, override via DB_BATCH_SIZE env var)",
    )
    args = parser.parse_args()

    responses = load_responses(args.filename)
    snapshot_date = snapshot_date_from_filename(args.filename)
    log.info("=== Uploading %s (snapshot date %s) ===", args.filename, snapshot_date)

    conn = db.get_connection()
    try:
        columns = db.get_columns(conn, "stock_data", exclude=("SNPST_DT",))
        upload_to_db(conn, responses, columns, snapshot_date, args.batch_size)
    finally:
        conn.close()

    log.info("=== Upload complete ===")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)
