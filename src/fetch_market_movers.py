#!/usr/bin/env python3
"""
Fetch Yahoo Finance market movers (day gainers, day losers, most actives)
via the predefined screener API, save the raw responses as JSON, and upload
the parsed quotes into `market_movers`.

Intended to run daily after US market close (e.g. via cron), so the quoted
regular-market values represent the closing session.

Usage:
    python fetch_market_movers.py

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
Optional:
    MOVERS_COUNT (default: 25, max: 250)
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

log = db.setup_logging("fetch_market_movers")

_responses_dir = db.PROJECT_ROOT / "data" / "responses"
_responses_dir.mkdir(parents=True, exist_ok=True)

# Predefined Yahoo Finance screener IDs (see yf.PREDEFINED_SCREENER_QUERIES).
SCREENS = ("day_gainers", "day_losers", "most_actives")

# Number of results to pull per screen (Yahoo caps this at 250).
MOVERS_COUNT = int(os.getenv("MOVERS_COUNT", 25))

# Delay between per-screen requests, in seconds. Yahoo has been timing out
# requests made back-to-back; a small pause avoids tripping their rate limiting.
REQUEST_DELAY_SECONDS = float(os.getenv("YF_REQUEST_DELAY_SECONDS", 0.3))

# Longer cooldown applied when Yahoo responds with a rate-limit error.
RATE_LIMIT_DELAY_SECONDS = float(os.getenv("YF_RATE_LIMIT_DELAY_SECONDS", 300))

# Substrings identifying a rate-limit response across yfinance/requests versions.
RATE_LIMIT_MARKERS = ("rate limit", "too many requests", "429")


# ---------------------------------------------------------------------------
# Step 1: fetch the screens from Yahoo Finance
# ---------------------------------------------------------------------------
def fetch_screens() -> dict[str, dict]:
    responses = {}
    total = len(SCREENS)

    for i, screen_name in enumerate(SCREENS, start=1):
        log.info("[%d/%d] Fetching screen '%s' (count=%d)", i, total, screen_name, MOVERS_COUNT)
        try:
            response = yf.screen(screen_name, count=MOVERS_COUNT)
            quotes = response.get("quotes", [])
            if not quotes:
                log.warning("No quotes returned for screen '%s'", screen_name)
                continue
            responses[screen_name] = response
            log.info("  -> %d of %s results", len(quotes), response.get("total", "?"))
        except Exception as exc:
            log.error("Failed to fetch screen '%s': %s", screen_name, exc)
            if any(marker in str(exc).lower() for marker in RATE_LIMIT_MARKERS):
                log.warning(
                    "Rate limit hit — cooling down for %.0fs before continuing.",
                    RATE_LIMIT_DELAY_SECONDS,
                )
                time.sleep(RATE_LIMIT_DELAY_SECONDS)
                continue
        time.sleep(REQUEST_DELAY_SECONDS)

    log.info("Fetched %d/%d screens successfully.", len(responses), total)
    return responses


def save_responses(responses: dict[str, dict]) -> Path:
    out_path = _responses_dir / f"market_movers_{date.today():%Y%m%d}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(responses, f, indent=4, default=str)
    log.info("Wrote %d screen responses to %s", len(responses), out_path)
    return out_path


# ---------------------------------------------------------------------------
# Step 2: upload to market_movers
# ---------------------------------------------------------------------------
def build_upsert_sql(columns: list[str]) -> str:
    placeholders = ", ".join(["%s"] * (len(columns) + 2))
    quoted_columns = ", ".join(f"`{c}`" for c in columns)
    update_clause = ", ".join(f"`{c}` = VALUES(`{c}`)" for c in columns)
    return (
        f"INSERT INTO market_movers (SNPST_DT, screen, {quoted_columns}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {update_clause}"
    )


def upload_to_db(
    conn,
    responses: dict[str, dict],
    columns: list[str],
    snapshot_date: date,
    batch_size: int = db.DEFAULT_BATCH_SIZE,
) -> int:
    sql = build_upsert_sql(columns)
    rows = [
        (snapshot_date, screen_name, *(quote.get(col) for col in columns))
        for screen_name, response in responses.items()
        for quote in response.get("quotes", []) if quote.get("symbol")
    ]
    return db.batched_executemany(conn, sql, rows, batch_size, log=log)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    today = date.today()
    log.info("=== Market movers sync — %s ===", today)

    responses = fetch_screens()
    if not responses:
        raise RuntimeError("No screener data fetched — nothing to upload.")
    save_responses(responses)

    conn = db.get_connection()
    try:
        columns = db.get_columns(
            conn, "market_movers",
            exclude=("id", "SNPST_DT", "screen", "created_at", "updated_at"),
        )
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
