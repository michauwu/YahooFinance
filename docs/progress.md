# Progress — Yahoo Finance stock data sync

_Last updated: 2026-07-10_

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

- **DB is unreachable from the sandbox container.** Any future DB-touching verification needs to happen on the user's laptop (CachyOS), not in this environment.
- **`.venv` is not portable.** It's gitignored; recreate locally with `python -m venv .venv && pip install -r requirements.txt` whenever needed — don't expect one created in the sandbox to persist or transfer.
- **No rate limiting yet.** If a full run against the entire `finnhub_us_tickers` list gets throttled/blocked by Yahoo, next step is to add delay/backoff (was deliberately left out of MVP).
- yfinance ~1.5.1 was the version installed/tested; pin drift is possible since Yahoo's unofficial API changes without notice.

## Open / next steps

- User is about to trigger a full run against the entire ticker list — outcome (row counts, error rate, runtime, any Yahoo throttling) not yet known as of this note.
- No automated tests exist yet for this script — verification so far is manual/dry-run only.
