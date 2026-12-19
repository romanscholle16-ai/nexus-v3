"""Independent hand-computed expectations for every cost function."""
import datetime as dt
import pytest
from nexus.backtest.costs import CostModel, funding_payment, financing_charge, liquidation_price, round_qty

CM = CostModel(taker_fee=0.0006, maker_fee=0.0003, spread_bps=2.0, slippage_bps=1.0)


def test_market_fill_long_short():
    # half spread 1bp + slippage 1bp = 2bp against us
    assert CM.market_fill(50_000, +1) == pytest.approx(50_010.0)
    assert CM.market_fill(50_000, -1) == pytest.approx(49_990.0)


def test_fees():
    assert CM.fee(10_000) == pytest.approx(6.0)
    assert CM.fee(10_000, maker=True) == pytest.approx(3.0)
    assert CM.fee(-10_000) == pytest.approx(6.0)


def test_stress_multiplier():
    c2 = CostModel(0.0006, 0.0003, 2.0, 1.0, mult=2.0)
    assert c2.fee(10_000) == pytest.approx(12.0)
    assert c2.market_fill(50_000, 1) == pytest.approx(50_020.0)


def test_roundtrip_cost_per_unit():
    # (spread 2bp + 2*1bp slip) = 4bp of 100 = 0.04 ; fees 2*0.06% of 100 = 0.12 ; total 0.16
    assert CM.roundtrip_cost_per_unit(100.0, 1.0) == pytest.approx(0.16)


def test_funding_sign_and_value():
    # long 0.1 BTC at 60,000, rate +0.01% -> pays 0.6
    assert funding_payment(+1, 0.1, 1.0, 60_000, 0.0001) == pytest.approx(0.6)
    assert funding_payment(-1, 0.1, 1.0, 60_000, 0.0001) == pytest.approx(-0.6)   # short receives
    assert funding_payment(+1, 0.1, 1.0, 60_000, -0.0002) == pytest.approx(-1.2)  # long receives


FIN = {"annual_rate_long": 0.08, "annual_rate_short": 0.03, "day_count": 360}


def test_financing_weekday_and_wednesday_triple():
    tue, wed = dt.date(2024, 1, 2), dt.date(2024, 1, 3)
    assert financing_charge(+1, 9_000, FIN, tue) == pytest.approx(9_000 * 0.08 / 360)      # 2.0
    assert financing_charge(+1, 9_000, FIN, wed) == pytest.approx(6.0)
    assert financing_charge(-1, 9_000, FIN, tue) == pytest.approx(0.75)                   # shorts also charged


def test_liquidation_price():
    # long 10x, mmr 1%: 100 * (1 - (0.1 - 0.01)) = 91
    assert liquidation_price(+1, 100, 10, 0.01) == pytest.approx(91.0)
    assert liquidation_price(-1, 100, 10, 0.01) == pytest.approx(109.0)


def test_round_qty_never_rounds_up():
    assert round_qty(0.0199, 0.01) == pytest.approx(0.01)
    assert round_qty(0.03, 0.01) == pytest.approx(0.03)
    assert round_qty(0.0009, 0.001) == 0.0
