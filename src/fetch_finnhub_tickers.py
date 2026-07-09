#!/usr/bin/env python3
"""
Download all US stock symbols from Finnhub and upsert them into MySQL.

Usage:
    python fetch_finnhub_tickers.py

Requires in .env:
    FINNHUB_API_KEY, DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import os
import sys
import logging
from datetime import date
from pathlib import Path

import finnhub
import mysql.connector
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
_log_dir = Path(__file__).parent.parent / "logs"
_log_dir.mkdir(exist_ok=True)
_log_file = _log_dir / f"fetch_finnhub_tickers_{date.today()}.log"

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


FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY")
DB_CONFIG = {
    "host":     os.getenv("DB_HOST"),
    "port":     int(os.getenv("DB_PORT", 3306)),
    "database": os.getenv("DB_NAME"),
    "user":     os.getenv("DB_USER"),
    "password": os.getenv("DB_PASSWORD"),
}

# ---------------------------------------------------------------------------
# Upsert SQL
# ---------------------------------------------------------------------------
UPSERT_SQL = """
INSERT INTO finnhub_us_tickers
    (symbol, display_symbol, description, type, mic, figi, share_class_figi, currency, fetched_date)
VALUES
    (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    display_symbol   = VALUES(display_symbol),
    description      = VALUES(description),
    type             = VALUES(type),
    mic              = VALUES(mic),
    figi             = VALUES(figi),
    share_class_figi = VALUES(share_class_figi),
    currency         = VALUES(currency),
    fetched_date     = VALUES(fetched_date),
    updated_at       = CURRENT_TIMESTAMP
"""

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def fetch_symbols() -> list[dict]:
    """Call Finnhub and return the full list of US symbols."""
    if not FINNHUB_API_KEY:
        raise ValueError("FINNHUB_API_KEY is not set in .env")

    log.info("Connecting to Finnhub …")
    client = finnhub.Client(api_key=FINNHUB_API_KEY)

    log.info("Fetching US stock symbols (this may take a moment) …")
    symbols = client.stock_symbols("US")          # full response — list of dicts

    if not symbols:
        raise RuntimeError("Finnhub returned an empty symbol list — aborting.")

    log.info("Received %d symbols from Finnhub.", len(symbols))
    return symbols


def build_rows(symbols: list[dict], today: date) -> list[tuple]:
    """Convert raw Finnhub dicts into DB row tuples."""
    rows = []
    for s in symbols:
        rows.append((
            s.get("symbol"),
            s.get("displaySymbol"),
            s.get("description"),
            s.get("type"),
            s.get("mic"),
            s.get("figi"),
            s.get("shareClassFIGI"),
            s.get("currency"),
            today,
        ))
    return rows


def upsert_to_db(rows: list[tuple]) -> None:
    """Open a single transaction and bulk-upsert all rows."""
    log.info("Connecting to MySQL at %s:%s …", DB_CONFIG["host"], DB_CONFIG["port"])
    conn = mysql.connector.connect(**DB_CONFIG)
    cursor = conn.cursor()

    try:
        log.info("Upserting %d rows …", len(rows))
        cursor.executemany(UPSERT_SQL, rows)
        conn.commit()
        log.info("Done. Rows affected: %d", cursor.rowcount)
    except Exception:
        conn.rollback()
        log.error("DB error — transaction rolled back. Yesterday's data is intact.")
        raise
    finally:
        cursor.close()
        conn.close()


def main() -> None:
    today = date.today()
    log.info("=== Finnhub ticker sync — %s ===", today)

    # 1. Fetch — if this fails, DB is never touched
    symbols = fetch_symbols()

    # 2. Build rows in memory
    rows = build_rows(symbols, today)

    # 3. Upsert inside a single transaction
    upsert_to_db(rows)

    log.info("=== Sync complete ===")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)