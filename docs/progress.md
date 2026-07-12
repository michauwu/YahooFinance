# Progress — Yahoo Finance stock data sync

_Last updated: 2026-07-12_

## What's done (2026-07-12 session)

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
- **Upsert idempotency depends on an unverified unique index.** See flag above — confirm `stock_data (SNPST_DT, symbol)` has a unique key before relying on reruns being safe.

## Open / next steps

- **Verify/add the unique index** on `stock_data (SNPST_DT, symbol)` — blocking item for trusting upsert-based reruns.
- **Retry the 2026-07-12 upload** (`data/responses/yf_tickers_data_20260712.json`) using the new batched `upload_stock_data.py` now that the packet-size issue is fixed — outcome not yet confirmed as of this note.
- Check whether the earlier failed run left partial rows for snapshot date 2026-07-12 in `stock_data` before assuming a clean rerun.
- No automated tests exist yet for these scripts — verification so far is manual/dry-run only.
