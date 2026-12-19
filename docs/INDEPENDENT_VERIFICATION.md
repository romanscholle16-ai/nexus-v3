# Independent financial verification: NEXUS V3 backtest and paper accounting

Date: 2026-12-19. Test file: `tests/test_independent_verification.py`. No existing engine or test file was changed.

```
cd /home/user/nexus && python3 -m pytest -q tests/test_independent_verification.py
71 passed, 1 xfailed            (whole suite: 189 passed, 1 xfailed)
```

## Resolution after review (coordinator, same day)

These were applied after the review. The tests above were updated to match, and now give **72 passed, 0 xfailed**.

| Finding | Action |
|---|---|
| BUG-1: float remainder turned a legal scale-out into a full take-profit | **Fixed** in `engine.py`: the quantity comparison now uses a tolerance of `qty_step × 1e-6`, and the remainder is snapped to the step grid after a partial close. `test_partial_take_profit_float_remainder` is now a normal regression test. |
| F-1: the liquidation path could not run | **Fixed.** When a bar opens beyond the liquidation price, the engine books a forced `liquidation` at the open (market fill) and charges the separate liquidation fee (qty × liquidation price × rate). This is the cross-margin outcome, and it is conservative versus isolated margin. Tests: `test_gap_beyond_liquidation_is_forced_liquidation_with_fee`, `test_liquidation_only_on_gaps_beyond_liquidation_price`. Gaps between the stop and the liquidation price remain stop fills at the open. |
| F-7: sizing used the flat MMR | **Fixed:** `risk.size_position` now uses `spec.mmr_for(notional)`, like the engine. |
| F-2, F-3, F-4, F-5, F-9, F-10 | Accepted modelling conventions, documented here. The trailing distance is re-read every bar on purpose (an ATR trail follows current volatility). |
| F-6: short-side sizing slack | Accepted. The default 10× leverage cap keeps the 0.5% budget, as verified on every non-gap stop. Do not lower leverage below about 4× with very wide stops. |
| F-8: paper approximations | Accepted and documented. Paper fills are labelled SIMULATED. |

After these changes, all archived experiments were re-run: see `research_archive/cloud_session_2026-12-19/REPRODUCIBILITY.json` and the DEVLOG.

## 1. Scope

| Module | What was checked |
|---|---|
| `nexus/backtest/engine.py` | fill timing, market and limit fills, stop/TP priority, gaps, trailing stop, scale-out, volume cap, funding, CFD financing, tokenized rollover, liquidation, equity reconciliation, look-ahead |
| `nexus/backtest/costs.py` | spread, slippage, fees, funding sign, financing (Wednesday triple), liquidation price, qty rounding |
| `nexus/backtest/metrics.py` | return reconciliation, cost totals, Sharpe, drawdown |
| `nexus/risk/risk.py` | `size_position` (0.5% budget including round-trip costs, round DOWN, min-qty rejection, open-risk and margin caps), `limit_breaches`, `portfolio_gate`, `risk_multiplier` |
| `nexus/paper/engine.py` | `walk_book` VWAP and partial depth; funding catch-up across missed settlements; close accounting (cash moves by exactly net P&L) |
| `nexus/validation/stats.py` | DSR against the Bailey and López de Prado formula, PSR monotonicity, E[max SR], PBO/CSCV against an independent implementation, Monte Carlo edge cases |
| `nexus/strategies/families.py` | causality of every family's signals (truncation) |

## 2. Method

* **Independent reference model.** The test file has its own `ref_*` functions: market fill, fee, gross P&L, floor-to-step (using `Decimal`), round-trip cost, sizing, liquidation price, liquidation fee, funding, financing. They are written from the conventions in the engine docstring (`engine.py:1-22`) and do not import `CostModel` or any other engine helper. The only engine code these tests call is the code under test.
* **Hand-computable scenarios.** Each scenario uses 4–17 synthetic bars built with `conftest.make_df`, with the `flat_spec` fixture (taker 0.1%, maker 0.05%, spread 10 bp, step 0.01). In most cases funding is switched off so that price and fee accounting is tested on its own. Every engine field is compared to the reference value with a tolerance of 1e-9 (relative to max(1, |x|)).
* **Property and invariant runs.** These are random walks of 1,200–2,000 bars, using a causal EMA-cross signal plus TP, trailing stop, limit entries, scale-out, time stop and cost_mult in {1, 1.5, 2, 3}. For every trade they check:
  * gross P&L
  * the maker/taker fee split
  * entry price (market or limit)
  * exit price for each exit reason
  * that qty sits on the step grid
  * qty against reference sizing
  * the risk budget
  * that a non-gap stop-out loses no more than 0.5% including costs
  * funding recomputed from the settlement series, on 1h bars aligned to settlements and on bars offset by 30 minutes
  * CFD financing recomputed rollover by rollover
  * equity reconciliation
* **Look-ahead.** Two checks: (a) truncation: running on `df[:k]` must reproduce every trade that closed before bar k-1, and the equity curve, bit-for-bit; (b) perturbation: rescaling all bars after k by random factors and flipping all later signals must leave the past unchanged.
* **Disagreement policy.** Where my number disagreed with the engine, I re-checked my own math and the engine docstring first. Only a confirmed engine defect is kept as `xfail(strict=True)`. My own errors (two, both in scenario construction) were fixed in the test.

## 3. Results

| # | Check | Result |
|---|---|---|
| 1 | Long stop, no gap: fill 100·(1+6bp)=100.06, qty floor(5/3.320192)=1.50, exit (100.06−3)·(1−6bp)=97.001764, gross, fees, net, risk_amount, entry-bar mark-to-market, final equity | PASS |
| 2 | Long gap through stop fills at open (95·0.9994), not at the stop | PASS |
| 3 | Short gap through stop fills at open (104·1.0006); short P&L sign | PASS |
| 4 | Stop and TP both inside one bar: stop wins | PASS |
| 5 | Long and short TP: trade-through needed, fill exactly at TP, maker fee, no spread | PASS |
| 6 | TP touched exactly (high == TP) does not fill | PASS |
| 7 | Trailing stop ratchets at close, takes effect next bar, fills at the trailed level | PASS |
| 8 | Limit order touched but not traded through: no fill, `limit_unfilled=1`, equity flat | PASS |
| 9 | Limit traded through: fill at limit, maker fee, no spread; sizing still budgets a taker round trip | PASS |
| 10 | Limit with gap through: fill at the better open | PASS |
| 11 | Scale-out 50%, then break-even stop: pro-rata entry fee, maker on the TP leg, taker on the BE leg, risk split, reconciliation | PASS |
| 12 | Scale-out with float remainder (0.03 → 0.02 + 0.01) | **XFAIL, BUG-1** |
| 13 | cost_mult 1.5/2/3 scales spread+slippage, both fees and the sizing round trip | PASS |
| 14 | Volume participation cap (10% of 5 units → 0.5, `partial_fill`) | PASS |
| 15 | Funding exactly at the exit bar's open is owed (long pays, short receives), mark = that bar's open; with stress ×2 a long pays ×2 and a short receives ÷2 | PASS (4 cases) |
| 16 | Funding exactly at the entry bar's open is not owed | PASS |
| 17 | Intrabar settlement (bars at :30) charged at the containing bar's open | PASS |
| 18 | Negative funding: long receives | PASS |
| 19 | History ends early: missing settlements charged \|0.01%\| to both sides (`historical+fallback`) | PASS (2 cases) |
| 20 | CFD financing Tue ×1 + Wed ×3 + Thu ×1, each on that rollover bar's open notional; long 8%/360, short 3%/360; exit at a rollover open is still owed | PASS (2 cases) |
| 21 | Entry at a rollover open: not owed; no Sat/Sun rollovers | PASS |
| 22 | Tokenized rollover = opening price × units × rate × 1 day | PASS |
| 23 | Liquidation price = entry·(1 − side·(1/lev − mmr)); at liq, loss = IM − MM | PASS (8 cases) |
| 24 | Entry rejected when liq is inside the stop: boundary at sd 9.00 vs 9.01 (liq 91.0546) | PASS |
| 25 | Gap beyond the liquidation price is booked as a stop at the open, with no liq fee; loss is larger than isolated margin + liq fee | PASS (finding F-1) |
| 26 | Liquidation never triggers on paths with ±15% gaps | PASS (finding F-1) |
| 27 | Random walks with funding, 4 seeds, cost_mult 1/1.5/2, aligned and offset bars: prices, fees, sizing == reference, risk ≤ 0.5%, non-gap stop loss ≤ 0.5% incl. costs, funding recomputed per trade, reconciliation | PASS |
| 28 | Random-walk feature mix (scale-out, trailing, limit, time stop) × cost_mult 1/2: invariants and reconciliation | PASS (4 cases) |
| 29 | Random-walk CFD financing recomputed per rollover | PASS |
| 30 | No look-ahead, truncation at 4 cut points (with funding; with trailing+limit+scale-out) | PASS (2 cases) |
| 31 | No look-ahead, future bars perturbed and future signals flipped | PASS |
| 32 | All 10 strategy families truncation-invariant | PASS |
| 33 | `size_position` by hand (1.50, risk 4.5, margin 15, liq 91), rounded down and maximal; min_qty rejection; open-risk and margin caps; 3,000 random cases never above 0.5% incl. costs | PASS |
| 34 | `limit_breaches` thresholds, `portfolio_gate` (count, per-instrument, cluster), `risk_multiplier` ∈ [0.25, 1] | PASS |
| 35 | `walk_book` VWAP, depth exhausted, empty book | PASS |
| 36 | Paper: funding catch-up over 30h of missed settlements (published rate where known, else current), `last_carry_ts`, flatten through book VWAP, fees, `pnl_net`, cash Δ == net P&L | PASS |
| 37 | Metrics: net_return == total_return; gross − costs == Σnet; Sharpe by hand; max/avg drawdown by hand | PASS |
| 38 | DSR == hand formula (N = 1, 10, 100, 50 with V[SR]); anchor series | PASS (5 cases) |
| 39 | PSR monotone in the mean shift; DSR falls as trials rise; PSR rises with T | PASS |
| 40 | E[max SR] formula within 3% of Monte Carlo for N = 10, 100, 1000 | PASS |
| 41 | PBO == independent CSCV (70 splits, identical median logit); PBO ∈ [0, 1] | PASS |
| 42 | PBO: pure noise averages about 0.5 (coin flip); overfit-by-construction ≥ 0.9; a real edge ≤ 0.05 | PASS |
| 43 | Monte Carlo of trades, degenerate ±1R cases | PASS |

Counts: 72 test cases. 71 PASS, 1 XFAIL (one genuine bug), 0 FAIL.

Every hand scenario and random run reconciles: final equity == capital + Σ net_pnl to 1e-9, and every trade satisfies net == gross − fees − funding − financing − liq_fee − rollover.

## 4. Bugs

### BUG-1: a legal scale-out is silently turned into a full take-profit (float remainder)

* **Location:** `nexus/backtest/engine.py:293`, `if part >= spec.min_qty and P.qty - part >= spec.min_qty:`
* **Scenario:** capital 60, stop_dist 8, tp_dist 5, tp_frac 0.67, step = min_qty = 0.01. Sizing gives qty 0.03 and the scale-out part is floor(0.0201) = 0.02. The remainder 0.01 equals min_qty, so the scale-out is legal.
* **Expected:** a `take_profit_partial` of 0.02 at 105.06, with 0.01 left at a break-even stop.
* **Actual:** in Python, `0.03 - 0.02 = 0.009999999999999998 < 0.01`, so the engine closes all 0.03 at TP (`exit_reason="take_profit"`).
* **Impact:** the strategy is backtested with different exit logic from the one specified: the whole position is taken at TP. This shows up mainly with small accounts and coarse steps, which is exactly the default 300 USD account. The fix belongs to the owner, not this review: compare in integer steps or with an epsilon, e.g. `P.qty - part >= spec.min_qty - 1e-9`.
* **Test:** `test_partial_take_profit_float_remainder` (xfail strict).
* **Related, cosmetic:** after a partial close, `P.qty -= q` (`engine.py:195`) can leave off-grid residues such as 0.04000000000000001. Accounting stays exact.

## 5. Findings and divergences (not accounting errors)

* **F-1: liquidation can never trigger in the backtester.**
  * Why: `open_pos` rejects any entry whose liquidation price is at or inside the stop (`engine.py:245-247`). Stops only ratchet toward price (trail: `engine.py:308`; break-even: `engine.py:296`). So `hit_liq` (`engine.py:282`, which requires `liq > stop` for longs) is always false, and the liquidation fee (`engine.py:289`) is never charged.
  * Effect: a gap through the liquidation level is booked as a stop at the open. In the test, the gross loss is 10.86 (net 10.96) against an isolated margin of 5.40 plus a 0.59 liq fee.
  * Assessment: conservative (losses are overstated, not understated), but the docstring line "isolated-margin liquidation ... plus a SEPARATE liquidation fee" describes code that never runs. The paper engine has no liquidation model at all.
* **F-2: funding mark is the bar's open.** A settlement inside a bar is valued at that bar's open price (`engine.py:207-209`), not at the price at settlement time. This is an approximation. A settlement exactly at `idx[-1] + tf` is charged to an `end_of_data` position. This edge is ambiguous and conservative for payers.
* **F-3: the volume cap uses the fill bar's own volume** (`engine.py:237-238`). This is a modelling convention (you can take 10% of what trades during the bar). Price signals are unaffected, as the truncation tests confirm.
* **F-4: the trailing distance is read from the current bar's signal row** (`s_trail[i]`, `engine.py:306`). `P.trail`, stored at entry, is never used.
* **F-5: a pending `time_stop` suppresses reading the signal on that bar** (`engine.py:312`). A reversal signal on that bar is lost. This affects behaviour, not accounting.
* **F-6: sizing slack.** The sizing round trip prices both legs at the entry price. For a short, the stop-exit leg trades higher. Algebra: for a non-gap stop, the budget still holds whenever stop_dist < adj·F/(adj + taker), where adj = half-spread + slippage. That works out to about 37% of price for `flat_spec` and about 21% for BTCUSDT on 1h. The liquidation check caps stop_dist at about 9% under the default 10× leverage, so the 0.5% cap holds (verified on every non-gap stop in the random runs). It could be exceeded only with leverage set to about 4× or less and very wide stops. Gap stops can exceed the budget by nature.
* **F-7: tiered MMR inconsistency.** `risk.size_position` uses the flat `spec.mmr` (`risk.py:41`), while the backtester uses the tiered `spec.mmr_for(notional)` (`engine.py:243`). They are identical today because every spec has one tier.
* **F-8: paper approximations.**
  * Paper sizing budgets costs at top of book (`paper/engine.py:230`), but fills walk the book and add latency drift (`:243-245`).
  * Catch-up funding is valued at the current `last` price, not the historical mark (`:158`).
  * Unpublished past settlements use the current predicted rate (`:156`).
* **F-9: `round_qty` epsilon.** `round_qty` adds 1e-9 steps (`costs.py:60`). It can round up by at most 1e-9 of a step, which is negligible. The tests allow a relative tolerance of 1e-9.
* **F-10: statistics conventions.**
  * By default DSR uses V[SR] = 1/T, the null variance of the SR estimator, not the cross-trial variance of SR. Callers should pass `var_sr` from the trials when it is available.
  * PBO on pure noise is about 0.5 by theory (the IS winner lands at a uniformly random OOS rank), not near 1.
  * With insufficient data, `pbo_cscv` returns 1.0 (conservative).

## 6. Limitations

* Fills are simulated approximations on OHLC bars: modelled spread and slippage, no historical order book, and intrabar ordering assumed pessimistic (stop first). Paper fills walk a live OKX book used as a **proxy** for BTCUSDT. They are not BTCC fills.
* BTCC instrument specs (fees, contract sizes, steps, MMR, funding schedule, financing rates, Wednesday triple, liquidation fee) are **unverified**: btcc.com returns HTTP 403 to automated retrieval, so `btcc_specs.json` holds conservative estimates. This review checks that the engine applies whatever spec it is given correctly. It does not check that the spec values are true. Note that many index-CFD brokers charge the triple rollover on Friday rather than Wednesday.
* The paper funding catch-up test mocks the OKX endpoints and runs against the sandbox DB from `tests/conftest.py`. The live server on 127.0.0.1:8765 and `var/` were not touched. The test restores every row and setting it changes.
* Look-ahead tests cover the engine and the shipped strategy families with their first-grid parameters. They do not prove causality for arbitrary user-supplied signal code.
* The statistical checks confirm formula fidelity and qualitative behaviour. They do not confirm that the qualification thresholds built on these statistics are appropriate.
