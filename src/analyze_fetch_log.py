#!/usr/bin/env python3
"""
Scan every fetch_yahoo_stock_data.py log file in logs/ and record problematic
tickers (errored, empty/no-data, or slow fetches) into `ticker_fetch_issues`.

Dates already present in `processed_logs` are skipped, so this is safe to
re-run repeatedly (e.g. daily via cron) — only new log dates get parsed.
`processed_logs` gets a row for every scanned date regardless of whether any
issues were found, so a clean run isn't re-parsed on the next invocation.

"Slow" is derived from the gap between consecutive "Fetching" log timestamps
— the elapsed time between one ticker's fetch starting and the next one's.

Usage:
    python analyze_fetch_log.py [--slow-threshold SECONDS] [--force]

Requires in .env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
"""

import argparse
import re
import sys
from datetime import date, datetime
from pathlib import Path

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


def upload_issues(conn, issues: list[dict], log_date: date) -> int:
    rows = [
        (i["symbol"], log_date, i["issue_type"], i["detail"], i["duration_seconds"])
        for i in issues
    ]
    return db.batched_executemany(conn, UPSERT_SQL, rows, log=log)


def mark_processed(conn, log_date: date, issue_count: int) -> None:
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO processed_logs (log_date, issue_count)
        VALUES (%s, %s)
        ON DUPLICATE KEY UPDATE
            issue_count  = VALUES(issue_count),
            processed_at = CURRENT_TIMESTAMP
        """,
        (log_date, issue_count),
    )
    conn.commit()
    cursor.close()


def log_date_from_filename(filename: str) -> date | None:
    match = re.search(r"_(\d{4}-\d{2}-\d{2})\.log$", filename)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date()
    return None


def find_log_files() -> list[Path]:
    logs_dir = db.PROJECT_ROOT / "logs"
    return sorted(logs_dir.glob("fetch_yahoo_stock_data_*.log"))


def get_processed_dates(conn) -> set[date]:
    cursor = conn.cursor()
    cursor.execute("SELECT log_date FROM processed_logs")
    dates = {row[0] for row in cursor.fetchall()}
    cursor.close()
    return dates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--slow-threshold", type=float, default=DEFAULT_SLOW_THRESHOLD_SECONDS,
        help=f"Seconds above which a fetch is flagged as slow (default: {DEFAULT_SLOW_THRESHOLD_SECONDS})",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-analyze logs even if their date is already marked processed",
    )
    args = parser.parse_args()

    log_files = find_log_files()
    if not log_files:
        log.info("No fetch_yahoo_stock_data log files found in logs/.")
        return

    conn = db.get_connection()
    try:
        processed_dates = get_processed_dates(conn) if not args.force else set()

        for log_path in log_files:
            log_date = log_date_from_filename(log_path.name)
            if log_date is None:
                log.warning("Skipping %s — could not parse date from filename.", log_path.name)
                continue
            if log_date in processed_dates:
                log.info("Skipping %s — log_date %s already in processed_logs.",
                          log_path.name, log_date)
                continue

            log.info("=== Analyzing %s (log date %s) ===", log_path.name, log_date)
            with open(log_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

            issues = parse_log(lines, args.slow_threshold)
            if issues:
                inserted = upload_issues(conn, issues, log_date)
                log.info("%d issue rows upserted for %s.", inserted, log_path.name)
            else:
                log.info("No issues found in %s.", log_path.name)

            mark_processed(conn, log_date, len(issues))
    finally:
        conn.close()

    log.info("=== Done. ===")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Fatal error: %s", exc)
        sys.exit(1)
