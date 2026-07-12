#!/usr/bin/env python3
"""
Shared MySQL client helpers for the YahooFinance data scripts.

Requires in config/.env:
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
Optional:
    DB_BATCH_SIZE (default: 500)
"""

import logging
import os
from datetime import date
from pathlib import Path

import mysql.connector
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent.parent

_env_path = PROJECT_ROOT / "config" / ".env"
load_dotenv(_env_path)

DEFAULT_BATCH_SIZE = int(os.getenv("DB_BATCH_SIZE", 500))


def setup_logging(script_name: str) -> logging.Logger:
    """Configure console + per-day file logging and return a named logger."""
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log_file = log_dir / f"{script_name}_{date.today()}.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )
    return logging.getLogger(script_name)


def get_db_config() -> dict:
    return {
        "host":     os.getenv("DB_HOST"),
        "port":     int(os.getenv("DB_PORT", 3306)),
        "database": os.getenv("DB_NAME"),
        "user":     os.getenv("DB_USER"),
        "password": os.getenv("DB_PASSWORD"),
    }


def get_connection():
    return mysql.connector.connect(**get_db_config())


def get_columns(conn, table: str, exclude: tuple[str, ...] = ()) -> list[str]:
    cursor = conn.cursor()
    cursor.execute(f"SHOW COLUMNS FROM {table}")
    columns = [row[0] for row in cursor.fetchall()]
    cursor.close()
    for col in exclude:
        columns.remove(col)
    return columns


def batched_executemany(
    conn,
    sql: str,
    rows: list[tuple],
    batch_size: int = DEFAULT_BATCH_SIZE,
    log: logging.Logger | None = None,
) -> int:
    """Run executemany in commit-per-batch chunks. Returns total rows affected.

    Each batch commits independently, so on failure any already-committed
    batches remain in the DB — callers should use an idempotent (upsert) SQL
    statement if the operation may need to be retried.
    """
    total = len(rows)
    if log:
        log.info("Executing %d rows in batches of %d …", total, batch_size)

    cursor = conn.cursor()
    inserted = 0
    try:
        for start in range(0, total, batch_size):
            batch = rows[start:start + batch_size]
            cursor.executemany(sql, batch)
            conn.commit()
            inserted += cursor.rowcount
            if log:
                log.info("  batch %d–%d done (rows affected so far: %d/%d)",
                          start + 1, start + len(batch), inserted, total)
        if log:
            log.info("Done. Rows affected: %d", inserted)
        return inserted
    except Exception:
        conn.rollback()
        if log:
            log.error("DB error — transaction rolled back for current batch.")
        raise
    finally:
        cursor.close()
