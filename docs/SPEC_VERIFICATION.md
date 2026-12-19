# BTCC specification verification procedure

**Status (2026-12-19, spec version 3).**

Earlier in the build, every automated request to btcc.com returned HTTP 403. Later the same day, NEXUS
received the official pages (HTTP 200) and recorded these fields as VERIFIED, each with its URL and the
exact quoted text in `nexus/specs/btcc_specs.json`:

| Field | Instruments | Value | Official source (en-CA) |
|---|---|---|---|
| funding (schedule + formula) | BTCUSDT, ETHUSDT, SOLUSDT | every 8 h at 00:00, 08:00, 16:00 UTC; fee = position value × funding rate | support-center/detail/22348642432025 |
| liquidation_fee | BTCUSDT, ETHUSDT, SOLUSDT | 1.2% (fee = liquidation qty × liquidation price × rate) | support-center/detail/25537056593817 |
| rollover | BTCUSDT, ETHUSDT, SOLUSDT | NOT_APPLICABLE ("Cryptocurrency futures trading does not charge rollover fees") | support-center/detail/50574140919193 |

**Still NOT verified** (status REFERENCE_UNCONFIRMED, CONSERVATIVE_ESTIMATE, UNVERIFIED or UNAVAILABLE):
* All instruments: BTCC symbol, product category, contract size, tick size, minimum quantity,
  quantity step, maker fee, taker fee, maximum leverage, margin tiers and trading hours.
  - The fee page renders its table with JavaScript, so the numbers are not in the HTML.
  - Contract details are shown only in the trading interface.
  - The maker 0.030% and taker 0.055% (VIP 0) you supplied are used as REFERENCE_UNCONFIRMED values.
* S&P 500 / Nasdaq 100: the product type (CFD or tokenized futures) is unknown, so it is also unknown
  whether the 1.5% liquidation fee, the 16:00 UTC rollover or CFD overnight financing applies.
  - The CFD page confirms that overnight fees are charged 3× on Wednesdays.
  - The product-specific rate is not published outside the logged-in trading page.

Funding *rates* used in research come from proxy venues: the Binance USDT-M archive for history and
OKX for live data. They are not BTCC's rates.

Consequences enforced in code:
* **Stage 12 (final qualification) is impossible until every critical field is VERIFIED** (or a sourced
  NOT_APPLICABLE). Strategies that pass stages 1–11 stay in paper trading.
* Research and paper trading may use the reference and estimated values, which are labelled as such.

## Fastest way to verify: the dashboard
Open **BTCC Specifications** in the dashboard. For each field, enter the value, the official
`https://www.btcc.com/...` URL and the exact text shown there. Each submission appends a new immutable
version; the API rejects entries without an official URL and a quote. Versions recorded this way live
in the database. To make them permanent for every install, also follow the file procedure below.

## How to verify (manual, about 15 minutes, in a normal browser)
1. Open https://www.btcc.com/en-CA/fees and each product's contract-detail page (BTCUSDT, ETHUSDT,
   SOLUSDT, and the S&P 500 / Nasdaq 100 products).
2. For each field in `btcc_specs.json`, **append a new version** to that instrument's `versions`
   list. Never edit an old version. Increment `version`, set `effective_date` and `retrieved_at`,
   then set `value`, `status: "VERIFIED"` and `source` (exact URL plus a quoted phrase).
3. Commit the file. Git history is the change log.
4. Restart NEXUS (`RESTART_NEXUS.bat`). The monitor then retries Stage 12 for strategies that
   passed Stage 11.
