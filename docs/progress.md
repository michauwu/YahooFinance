# Progress — Yahoo Finance stock data sync

_Last updated: 2026-07-30_

## What's done (2026-07-30 session — market movers screener)

- **Promoted `tmp/stockOfDay.py` → `src/fetch_market_movers.py`** (prototype deleted, along with its root-level JSON output files). Fetches the predefined Yahoo screens `day_gainers`, `day_losers`, `most_actives` via `yf.screen()`, dumps the raw combined responses to `data/responses/market_movers_<YYYYMMDD>.json` (backfill insurance — the table is MVP-narrow), then upserts into a new `market_movers` table. Reuses the `db.py` helpers, the rate-limit cooldown pattern, and the introspection-driven upsert from `fetch_yahoo_stock_data.py`.
- **One shared table for all three screens** (decision): `market_movers` with a `screen` discriminator column and `UNIQUE KEY i_snp_scr_sym (SNPST_DT, screen, symbol)` — idempotent daily reruns. MVP columns only: symbol, shortName, regularMarketPrice, regularMarketChange, regularMarketChangePercent, regularMarketVolume, averageDailyVolume3Month (3-month chosen over 10-day as the baseline for spotting unusual volume).
- Added `scripts/market_movers.sql` (DDL) and `MOVERS_COUNT` to `config/.env.example`.
- Intended schedule: daily via cron on the RPi5 after US market close, e.g. `30 22 * * 1-5` (adjust for Pi timezone/DST).
- **Not yet applied to the live DB**: `scripts/market_movers.sql` — apply manually before the first run (DB unreachable from the sandbox, as usual).
- Verified in sandbox: `py_compile` passes; live fetch + DB run must happen on the RPi5.

## What's done (2026-07-12 session, part 2 — perf investigation + ticker health tracking)

- **Resolved the open unique-index question from part 1**: `stock_data` already has `UNIQUE KEY i_snp_sym (SNPST_DT, symbol)` (confirmed by reading `scripts/yf_stock_data.sql`). The upsert conversion from part 1 is safe — no migration needed.
- **Found and fixed a leftover `LIMIT 100` on the ticker query** in `fetch_yahoo_stock_data.py` (`fetch_tickers`) — an artifact from earlier dry-run testing that never got removed. Was silently truncating every run to 100 tickers. Removed.
- **Diagnosed the "old script = 218min, new script = 5.5h" runtime gap.** Root cause: **yfinance version drift**, not the code. User confirmed installing the older package versions (from the old `tmp/` script's environment) into the new script's venv made it fast again — verified via a live side-by-side timestamp comparison at the same ticker checkpoint (676/30851) showing the new script actually running ~30% *faster* once the old yfinance version was in place. Newer yfinance releases apparently do more per-request work (cookie/crumb negotiation, browser impersonation) as Yahoo's anti-bot measures evolved.
  - **Still open**: need the exact working yfinance (and possibly requests/urllib3) version string from the user to pin in `requirements.txt` — not yet provided.
- **Built ticker health tracking**, per user's idea to stop wasting time on chronically bad tickers:
  - `scripts/ticker_fetch_issues.sql` — new table, one row per (symbol, log_date, issue_type), where issue_type ∈ `error` / `no_data` / `slow`.
  - `scripts/processed_logs.sql` — new table tracking which log dates have already been analyzed (`log_date` PK, `issue_count`), so clean runs (zero issues) aren't needlessly re-parsed.
  - `scripts/alter_finnhub_us_tickers_add_active.sql` — adds `active TINYINT(1) DEFAULT 1` to `finnhub_us_tickers`; `scripts/finnhub_us_tickers.sql` snapshot updated to match.
  - `src/analyze_fetch_log.py` — new script. Scans every `fetch_yahoo_stock_data_*.log` in `logs/`, skips dates already in `processed_logs` (safe to cron daily), classifies each ticker fetch as `error` (from "Failed to fetch" log lines), `no_data` (from "No data returned" lines), or `slow` (derived from the gap between consecutive "Fetching" timestamps — no log format change needed, default threshold 5s via `--slow-threshold`). Upserts into `ticker_fetch_issues`, marks the date processed in `processed_logs` regardless of outcome.
  - `fetch_yahoo_stock_data.py`'s ticker query now filters `WHERE active = 1`.
  - **Design decision (user's call): exclusion is manual, not automatic.** `analyze_fetch_log.py` only populates the issues table — a human reviews `ticker_fetch_issues` and flips `finnhub_us_tickers.active = 0` by hand (e.g. `UPDATE finnhub_us_tickers SET active = 0 WHERE symbol IN (...)`). No auto-deactivation logic exists or was requested.
- **Refactored the 4 `src/` scripts into a shared `src/db.py` module** (config/logging/connection/column-introspection/batched-executemany) — see below, still accurate.

## What's done (2026-07-12 session, part 1 — batching + shared db module)

- **Full run on the rpi hit `Lost connection to MySQL server during query`** — a single `executemany` inserting ~29,463 rows (150MB JSON) in one shot almost certainly exceeded `max_allowed_packet`. User confirmed DB itself is fine (reachable via phpMyAdmin), so this was a client-side packet-size issue, not an outage.
- Added `src/upload_stock_data.py` — standalone script to re-upload an already-fetched JSON file from `data/responses/<filename>` without re-fetching from Yahoo. Takes filename as a positional arg, parses snapshot date from the `_YYYYMMDD.json` suffix (falls back to today if unparseable). This exists so a failed/aborted upload can be retried without burning another full Yahoo fetch cycle.
- **Batched all bulk DB writes.** Both `fetch_yahoo_stock_data.py` and `upload_stock_data.py` now insert in chunks (default 500 rows/batch, commit per batch) instead of one giant `executemany`. Batch size configurable via `DB_BATCH_SIZE` env var (`config/.env`) or `--batch-size` CLI flag on the upload script.
- **Refactored shared DB logic into `src/db.py`.** `fetch_finnhub_tickers.py`, `fetch_yahoo_stock_data.py`, and `upload_stock_data.py` had near-identical DB config/logging/connection/column-introspection code — pulled into one module: `setup_logging`, `get_db_config`/`get_connection`, `get_columns`, `batched_executemany`. All three scripts now import `db` instead of duplicating this.
- **Converted `stock_data` writes from plain `INSERT` to `INSERT ... ON DUPLICATE KEY UPDATE`** (matching the pattern `fetch_finnhub_tickers.py` already used for `finnhub_us_tickers`). Reasoning: batched commits mean a mid-run failure leaves earlier batches already committed — a retry with plain INSERT would duplicate those rows. Upsert makes reruns idempotent instead.
  - **⚠️ This requires a unique index on `stock_data (SNPST_DT, symbol)` — not yet confirmed to exist.** Without it, the upsert silently behaves like a plain insert (no conflict ever detected) and duplicates will still occur on retry. Needs: `ALTER TABLE stock_data ADD UNIQUE KEY uq_snpst_symbol (SNPST_DT, symbol);` if missing — **must verify/apply on next session before trusting reruns are safe.**

## What's done

Built `src/fetch_yahoo_stock_data.py` — an MVP that combines the old `tmp/yf_get_ticker_data.py` (fetch) and `tmp/stock_data_upload_json.py` (upload) scripts into one, using the DB instead of flat files.

Flow:
1. Reads tickers from `finnhub_us_tickers.symbol` (populated separately by `src/fetch_finnhub_tickers.py`).
2. Loops over tickers, fetching `yf.Ticker(symbol).info` from Yahoo Finance. No rate-limit throttling (MVP decision — add if Yahoo starts blocking).
3. Skips tickers with no real data — yfinance doesn't raise for invalid symbols, it returns a near-empty dict like `{'trailingPegRatio': None}`, so the check is `not info.get("symbol")`, not just `not info`. Found this via a live dry-run against a fake ticker.
4. Writes all successful responses as one JSON array to `data/responses/yf_tickers_data_<YYYYMMDD>.json` (matches old `tmp/example_resp.json` format).
5. After the loop, introspects `stock_data`'s real columns via `SHOW COLUMNS`, builds one row per ticker (missing fields → `NULL`), coerces known-flaky numeric fields (`forwardPE`, `trailingPE`, `priceToSalesTrailing12Months`, `trailingAnnualDividendYield`, `lastDividendValue`) from `'Infinity'`/`'NaN'`/huge values → `NULL`, and bulk-inserts with `SNPST_DT` = today in a single transaction (commit at the end, rollback on error).

Also:
- Added `yfinance==1.5.1` to `requirements.txt` (was missing).
- Added `data/responses/*.json` to `.gitignore`.
- User confirmed a manual test run (`LIMIT 5` on the ticker query) worked end-to-end on their laptop — DB is not reachable from the sandbox container this was built in, so live DB testing had to happen on the user's machine.
- The `LIMIT 5` used for that test has since been removed — the script now pulls the full ticker list.

## Known gotchas / context for next session

- **DB is unreachable from the sandbox container.** Any future DB-touching verification needs to happen on the user's rpi/laptop, not in this environment. Actual DB work now happens on a Raspberry Pi (per this session's commands), not just the CachyOS laptop mentioned previously.
- **`.venv` is not portable.** It's gitignored; recreate locally with `python -m venv .venv && pip install -r requirements.txt` whenever needed — don't expect one created in the sandbox to persist or transfer.
- **No rate limiting yet.** If a full run against the entire `finnhub_us_tickers` list gets throttled/blocked by Yahoo, next step is to add delay/backoff (was deliberately left out of MVP).
- yfinance ~1.5.1 was the version installed/tested; pin drift is possible since Yahoo's unofficial API changes without notice.
- **Large bulk inserts need batching** — confirmed via a real failure (`Lost connection to MySQL server during query` on a 29k-row single `executemany`). Both fetch and upload scripts now batch by default; don't revert to single-shot `executemany` for `stock_data`.
- **`stock_data` upsert idempotency: confirmed safe.** `UNIQUE KEY i_snp_sym (SNPST_DT, symbol)` already exists — no action needed (previous session's open flag is resolved).
- **yfinance version matters a lot for runtime.** Don't casually bump `yfinance` in `requirements.txt` without re-timing a real run — a version bump alone caused a ~2.5x slowdown (218min → 5.5h) previously. Exact safe version still needs to be pinned (open item below).
- **Three new tables exist only as `.sql` files, not yet applied to the live DB as of this note**: `ticker_fetch_issues`, `processed_logs`, and the `finnhub_us_tickers.active` column (via `alter_finnhub_us_tickers_add_active.sql`). `fetch_yahoo_stock_data.py` and `analyze_fetch_log.py` will error until these are applied.

## Open / next steps

- **Apply the three pending DDL files** on the live DB before running `fetch_yahoo_stock_data.py` or `analyze_fetch_log.py` again: `scripts/ticker_fetch_issues.sql`, `scripts/processed_logs.sql`, `scripts/alter_finnhub_us_tickers_add_active.sql`.
- **Get and pin the working yfinance version** (and check requests/urllib3) into `requirements.txt` — user confirmed a fast run with older packages but hasn't yet supplied the exact version string.
- **Retry the 2026-07-12 upload** (`data/responses/yf_tickers_data_20260712.json`) using the new batched `upload_stock_data.py` now that the packet-size issue is fixed — outcome not yet confirmed as of this note.
- Check whether the earlier failed run left partial rows for snapshot date 2026-07-12 in `stock_data` before assuming a clean rerun (low risk now that upsert + confirmed unique key are in place, but worth a sanity check once).
- Once `ticker_fetch_issues` has real data, review it and manually deactivate chronically bad tickers via `finnhub_us_tickers.active = 0`.
- No automated tests exist yet for these scripts — verification so far is manual/dry-run only.
