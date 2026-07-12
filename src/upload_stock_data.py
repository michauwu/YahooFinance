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
import logging
import re
import sys
from datetime import date, datetime
from pathlib import Path

import mysql.connector
from dotenv import load_dotenv
import os

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
_log_dir = Path(__file__).parent.parent / "logs"
_log_dir.mkdir(exist_ok=True)
_log_file = _log_dir / f"upload_stock_data_{date.today()}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(_log_file, encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
_env_path = Path(__file__).parent.parent / "config" / ".env"
load_dotenv(_env_path)

DB_CONFIG = {
    "host":     os.getenv("DB_HOST"),
    "port":     int(os.getenv("DB_PORT", 3306)),
    "database": os.getenv("DB_NAME"),
    "user":     os.getenv("DB_USER"),
    "password": os.getenv("DB_PASSWORD"),
}

_responses_dir = Path(__file__).parent.parent / "data" / "responses"

DEFAULT_BATCH_SIZE = int(os.getenv("DB_BATCH_SIZE", 500))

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
    match = re.search(r"(\d{8})", filename)
    if match:
        return datetime.strptime(match.group(1), "%Y%m%d").date()
    log.warning("Could not parse date from filename %s, using today.", filename)
    return date.today()


def get_stock_data_columns(conn) -> list[str]:
    cursor = conn.cursor()
    cursor.execute("SHOW COLUMNS FROM stock_data")
    columns = [row[0] for row in cursor.fetchall()]
    cursor.close()
    columns.remove("SNPST_DT")
    return columns


def build_row(ticker: dict, columns: list[str]) -> tuple:
    row = []
    for col in columns:
        value = ticker.get(col)
        if col in SUSPECT_NUMERIC_FIELDS and isinstance(value, (int, float, str)):
            if value in ("Infinity", "NaN") or (isinstance(value, (int, float)) and abs(value) > 1_000_000_000):
                value = None
        row.append(value)
    return tuple(row)


def upload_to_db(
    conn,
    responses: list[dict],
    columns: list[str],
    snapshot_date: date,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    placeholders = ", ".join(["%s"] * (len(columns) + 1))
    quoted_columns = ", ".join(f"`{c}`" for c in columns)
    sql = f"INSERT INTO stock_data (SNPST_DT, {quoted_columns}) VALUES ({placeholders})"

    rows = []
    for ticker in responses:
        if not ticker.get("symbol"):
            continue
        rows.append((snapshot_date, *build_row(ticker, columns)))

    total = len(rows)
    log.info("Uploading %d rows to stock_data in batches of %d …", total, batch_size)

    cursor = conn.cursor()
    inserted = 0
    try:
        for start in range(0, total, batch_size):
            batch = rows[start:start + batch_size]
            cursor.executemany(sql, batch)
            conn.commit()
            inserted += cursor.rowcount
            log.info("  batch %d–%d done (rows affected so far: %d/%d)",
                      start + 1, start + len(batch), inserted, total)
        log.info("Done. Rows affected: %d", inserted)
        return inserted
    except Exception:
        conn.rollback()
        log.error("DB error — transaction rolled back for current batch.")
        raise
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filename", help="JSON filename inside data/responses")
    parser.add_argument(
        "--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
        help=f"Rows per INSERT batch (default: {DEFAULT_BATCH_SIZE}, override via DB_BATCH_SIZE env var)",
    )
    args = parser.parse_args()

    responses = load_responses(args.filename)
    snapshot_date = snapshot_date_from_filename(args.filename)
    log.info("=== Uploading %s (snapshot date %s) ===", args.filename, snapshot_date)

    conn = mysql.connector.connect(**DB_CONFIG)
    try:
        columns = get_stock_data_columns(conn)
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
