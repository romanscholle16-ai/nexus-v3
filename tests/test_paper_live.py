"""Live paper-trading path against the real OKX feed (skipped if offline). Uses the sandbox DB."""
import json
import numpy as np, pandas as pd, pytest, requests
from sqlalchemy import select

try:
    requests.get("https://www.okx.com/api/v5/public/time", timeout=5).raise_for_status(); ONLINE = True
except Exception:
    ONLINE = False


@pytest.mark.skipif(not ONLINE, reason="OKX unreachable")
def test_paper_signal_fill_stop_cycle(monkeypatch):
    from nexus.core.db import session, Strategy, Experiment, PaperOrder, PaperPosition, PaperSignal, set_setting, get_settings, utcnow
    from nexus.paper import engine as E
    from nexus.strategies import families as F
    st = get_settings(); set_setting("system", {"paused": False}); set_setting("paper", {**st["paper"], "enabled": True})
    with session() as s:
        e = Experiment(hypothesis_id="t", family="forced", instrument="ETHUSDT", timeframe="1h", style="swing", params="{}",
                       fingerprint="paper-live-test", dataset_id=0, train_start=utcnow(), train_end=utcnow(), valid_end=utcnow(),
                       holdout_end=utcnow(), execution_assumptions="{}")
        s.add(e); s.flush()
        s.add(Strategy(experiment_id=e.id, name="forced", family="forced", instrument="ETHUSDT", portfolio="crypto",
                       timeframe="1h", style="swing", params="{}", fingerprint="paper-live-test", stage=10, status="paper"))
    def forced(df, p):       # transition to long on the latest closed bar, tight stop of 2 ATR
        sig = np.zeros(len(df), dtype=int); sig[-1] = 1
        a = (df.high - df.low).rolling(14).mean() * 2
        return F._frame(df, sig, a)
    monkeypatch.setitem(F.FAMILIES, "forced", F.Family("forced", "", forced, {}, ("swing",)))
    ev = E.tick(log=print)
    assert ev["signals"] == 1
    with session() as s:
        o = s.scalars(select(PaperOrder).where(PaperOrder.intent == "open")).first()
        pos = s.scalars(select(PaperPosition)).first()
        sig = s.scalars(select(PaperSignal)).first()
    print("PAPER_ORDER", o.status, o.qty, o.filled_qty, o.fill_price, o.bid, o.ask, o.reason)
    assert sig.action in ("enter", "rejected")
    assert o.simulated is True and o.bid and o.ask and o.bid < o.ask
    if o.status in ("filled", "partial"):
        assert pos.is_open and pos.entry_price >= o.ask and pos.fees_paid > 0   # buy fills at/above the book's best ask
        # same bar again -> idempotent (no duplicate signal/order)
        assert E.tick(log=print)["signals"] == 0
        # force a stop by moving it above market, next tick must close through the real book
        with session() as s:
            p = s.get(PaperPosition, pos.id); p.stop_price = p.entry_price * 1.5
        E.tick(log=print)
        with session() as s:
            p = s.get(PaperPosition, pos.id)
            print("PAPER_CLOSE", p.exit_price, p.pnl_net, p.fees_paid)
            assert not p.is_open and p.pnl_net is not None and p.exit_price > 0
    else:
        assert o.reason   # rejection must state why (e.g. min order vs risk budget)
