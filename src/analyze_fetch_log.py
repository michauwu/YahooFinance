#!/usr/bin/env python3
"""
Parse a fetch_yahoo_stock_data.py log file and record problematic tickers
(errored, empty/no-data, or slow fetches) into `ticker_fetch_issues`.

"Slow" is derived from the gap between consecutive "Fetching" log timestamps
— the elapsed time between one ticker's fetch starting and the next one's.

Usage:
    python analyze_fetch_log.py [log_filename] [--slow-threshold SECONDS]

`log_filename` is looked up inside logs/ (defaults to today's
fetch_yahoo_stock_data_<YYYY-MM-DD>.log).

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import argparse
import re
import sys
from datetime import date, datetime

import db

log = db.setup_logging("analyze_fetch_log")

DEFAULT_SLOW_THRESHOLD_SECONDS = 5.0

TS_PATTERN = r"(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"
FETCHING_RE = re.compile(rf"^{TS_PATTERN}\s+INFO\s+\[\d+/\d+\] Fetching (?P<symbol>\S+)\s*$")
ERROR_RE = re.compile(rf"^{TS_PATTERN}\s+ERROR\s+Failed to fetch (?P<symbol>\S+): (?P<msg>.*)$")
NO_DATA_RE = re.compile(rf"^{TS_PATTERN}\s+WARNING\s+No data returned for (?P<symbol>\S+)\s*$")


def parse_log(lines: list[str], slow_threshold: float) -> list[dict]:
    fetches = []  # (timestamp, symbol)
    errors = {}   # symbol -> message
    no_data = set()

    for line in lines:
        m = FETCHING_RE.match(line)
        if m:
            fetches.append((datetime.strptime(m["ts"], "%Y-%m-%d %H:%M:%S"), m["symbol"]))
            continue
        m = ERROR_RE.match(line)
        if m:
            errors[m["symbol"]] = m["msg"]
            continue
        m = NO_DATA_RE.match(line)
        if m:
            no_data.add(m["symbol"])

    issues = []
    for i, (ts, symbol) in enumerate(fetches):
        if symbol in errors:
            issues.append({"symbol": symbol, "issue_type": "error",
                            "detail": errors[symbol], "duration_seconds": None})
        elif symbol in no_data:
            issues.append({"symbol": symbol, "issue_type": "no_data",
                            "detail": None, "duration_seconds": None})
        elif i + 1 < len(fetches):
            duration = (fetches[i + 1][0] - ts).total_seconds()
            if duration > slow_threshold:
                issues.append({"symbol": symbol, "issue_type": "slow",
                                "detail": None, "duration_seconds": round(duration, 2)})

    log.info("Parsed %d fetch attempts: %d errors, %d no-data, %d slow (>%.1fs).",
              len(fetches), len(errors), len(no_data),
              sum(1 for i in issues if i["issue_type"] == "slow"), slow_threshold)
    return issues


UPSERT_SQL = """
INSERT INTO ticker_fetch_issues (symbol, log_date, issue_type, detail, duration_seconds)
VALUES (%s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    detail            = VALUES(detail),
    duration_seconds  = VALUES(duration_seconds),
    created_at        = CURRENT_TIMESTAMP
"""


def upload_issues(issues: list[dict], log_date: date) -> int:
    rows = [
        (i["symbol"], log_date, i["issue_type"], i["detail"], i["duration_seconds"])
        for i in issues
    ]
    conn = db.get_connection()
    try:
        return db.batched_executemany(conn, UPSERT_SQL, rows, log=log)
    finally:
        conn.close()


def log_date_from_filename(filename: str) -> date:
    match = re.search(r"_(\d{4}-\d{2}-\d{2})\.log$", filename)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date()
    log.warning("Could not parse date from filename %s, using today.", filename)
    return date.today()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "log_filename", nargs="?",
        default=f"fetch_yahoo_stock_data_{date.today()}.log",
        help="Log filename inside logs/ (default: today's fetch_yahoo_stock_data log)",
    )
    parser.add_argument(
        "--slow-threshold", type=float, default=DEFAULT_SLOW_THRESHOLD_SECONDS,
        help=f"Seconds above which a fetch is flagged as slow (default: {DEFAULT_SLOW_THRESHOLD_SECONDS})",
    )
    args = parser.parse_args()

    log_path = db.PROJECT_ROOT / "logs" / args.log_filename
    if not log_path.exists():
        raise FileNotFoundError(f"No such log file: {log_path}")

    log_date = log_date_from_filename(args.log_filename)
    log.info("=== Analyzing %s (log date %s) ===", args.log_filename, log_date)

    with open(log_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    issues = parse_log(lines, args.slow_threshold)
    if not issues:
        log.info("No issues found — nothing to upload.")
        return

    inserted = upload_issues(issues, log_date)
    log.info("=== Done. %d issue rows upserted. ===", inserted)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)
