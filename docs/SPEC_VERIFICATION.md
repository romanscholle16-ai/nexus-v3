# BTCC specification verification procedure

**Status (2026-12-19): NO BTCC field is verified.** BTCC's site (btcc.com/en-CA/fees, support-center,
contract pages) returned HTTP 403 to every automated request from the build environment. A web search
found only third-party figures, which conflict with each other: taker fees of 0.045%–0.048% and maker
fees of 0.025%–0.03% at VIP0, from tradersunion.com, bitdegree.org and crypto.news.

Consequences enforced in code:
* `nexus/specs/btcc_specs.json` marks every field `UNVERIFIED` or `CONSERVATIVE_ESTIMATE` and
  records its source. The estimates are deliberately pessimistic. For example, the taker fee is
  0.06%, which is higher than any reported figure.
* Stage 10 (real-time compatibility) reports the unverified fields.
* **Stage 12 (final qualification) is impossible until every critical field is VERIFIED.**
  Strategies that pass stages 1–11 stay in paper trading.
* S&P 500 / Nasdaq 100: we have not confirmed the exact BTCC product. It could be a CFD,
  tokenized futures or something else, and the symbol is also unconfirmed. We model it as a
  CFD-style product with conservative financing.

## How to verify (manual, about 15 minutes, in a normal browser)
1. Open https://www.btcc.com/en-CA/fees and each product's contract-detail page (BTCUSDT, ETHUSDT,
   SOLUSDT, and the S&P 500 / Nasdaq 100 products).
2. For each field in `btcc_specs.json`, **append a new version** to that instrument's `versions`
   list. Never edit an old version. Increment `version`, set `effective_date` and `retrieved_at`,
   then set `value`, `status: "VERIFIED"` and `source` (exact URL plus a quoted phrase).
3. Commit the file. Git history is the change log.
4. Restart NEXUS (`RESTART_NEXUS.bat`). The monitor then retries Stage 12 for strategies that
   passed Stage 11.
