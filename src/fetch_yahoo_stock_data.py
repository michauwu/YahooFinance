#!/usr/bin/env python3
"""
Fetch Yahoo Finance data for every ticker in `finnhub_us_tickers`, save the
raw responses as JSON, and upload the parsed data into `stock_data`.

Usage:
    python fetch_yahoo_stock_data.py

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
Optional:
    YF_REQUEST_DELAY_SECONDS (default: 0.3)
    YF_RATE_LIMIT_DELAY_SECONDS (default: 300)
"""

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import yfinance as yf

import db

log = db.setup_logging("fetch_yahoo_stock_data")

_responses_dir = db.PROJECT_ROOT / "data" / "responses"
_responses_dir.mkdir(parents=True, exist_ok=True)

# Delay between per-ticker requests, in seconds. Yahoo has been timing out
# requests made back-to-back; a small pause avoids tripping their rate limiting.
REQUEST_DELAY_SECONDS = float(os.getenv("YF_REQUEST_DELAY_SECONDS", 0.3))

# Longer cooldown applied when Yahoo responds with a rate-limit error.
RATE_LIMIT_DELAY_SECONDS = float(os.getenv("YF_RATE_LIMIT_DELAY_SECONDS", 300))

# Substrings identifying a rate-limit response across yfinance/requests versions.
RATE_LIMIT_MARKERS = ("rate limit", "too many requests", "429")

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
    cursor.execute("SELECT symbol FROM finnhub_us_tickers WHERE active = 1 ORDER BY symbol")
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
            if any(marker in str(exc).lower() for marker in RATE_LIMIT_MARKERS):
                log.warning(
                    "Rate limit hit — cooling down for %.0fs before continuing.",
                    RATE_LIMIT_DELAY_SECONDS,
                )
                time.sleep(RATE_LIMIT_DELAY_SECONDS)
                continue
        time.sleep(REQUEST_DELAY_SECONDS)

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
    today = date.today()
    log.info("=== Yahoo Finance stock data sync — %s ===", today)

    conn = db.get_connection()
    try:
        symbols = fetch_tickers(conn)
        responses = fetch_yahoo_data(symbols)
        save_responses(responses)

        columns = db.get_columns(conn, "stock_data", exclude=("SNPST_DT",))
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
