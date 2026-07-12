#!/usr/bin/env python3
"""
Fetch Yahoo Finance data for every ticker in `finnhub_us_tickers`, save the
raw responses as JSON, and upload the parsed data into `stock_data`.

Usage:
    python fetch_yahoo_stock_data.py

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import json
import logging
import os
import sys
from datetime import date
from pathlib import Path

import mysql.connector
import yfinance as yf
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
_log_dir = Path(__file__).parent.parent / "logs"
_log_dir.mkdir(exist_ok=True)
_log_file = _log_dir / f"fetch_yahoo_stock_data_{date.today()}.log"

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
_responses_dir.mkdir(parents=True, exist_ok=True)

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
# Step 1: tickers
# ---------------------------------------------------------------------------
def fetch_tickers(conn) -> list[str]:
    cursor = conn.cursor()
    cursor.execute("SELECT symbol FROM finnhub_us_tickers ORDER BY symbol")
    symbols = [row[0] for row in cursor.fetchall()]
    cursor.close()
    log.info("Loaded %d tickers from finnhub_us_tickers.", len(symbols))
    return symbols


# ---------------------------------------------------------------------------
# Step 2: fetch from Yahoo Finance
# ---------------------------------------------------------------------------
def fetch_yahoo_data(symbols: list[str]) -> list[dict]:
    responses = []
    total = len(symbols)

    for i, symbol in enumerate(symbols, start=1):
        log.info("[%d/%d] Fetching %s", i, total, symbol)
        try:
            info = yf.Ticker(symbol).info
            if not info or not info.get("symbol"):
                log.warning("No data returned for %s", symbol)
                continue
            info.pop("companyOfficers", None)
            responses.append(info)
        except Exception as exc:
            log.error("Failed to fetch %s: %s", symbol, exc)

    log.info("Fetched %d/%d tickers successfully.", len(responses), total)
    return responses


def save_responses(responses: list[dict]) -> Path:
    out_path = _responses_dir / f"yf_tickers_data_{date.today():%Y%m%d}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(responses, f, indent=4)
    log.info("Wrote %d responses to %s", len(responses), out_path)
    return out_path


# ---------------------------------------------------------------------------
# Step 3: upload to stock_data
# ---------------------------------------------------------------------------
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
    today = date.today()
    log.info("=== Yahoo Finance stock data sync — %s ===", today)

    conn = mysql.connector.connect(**DB_CONFIG)
    try:
        symbols = fetch_tickers(conn)
        responses = fetch_yahoo_data(symbols)
        save_responses(responses)

        columns = get_stock_data_columns(conn)
        upload_to_db(conn, responses, columns, today)
    finally:
        conn.close()

    log.info("=== Sync complete ===")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)
