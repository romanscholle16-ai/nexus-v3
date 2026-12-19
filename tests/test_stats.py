import numpy as np
from nexus.validation.stats import pbo_cscv, deflated_sharpe, monte_carlo_trades, expected_max_sharpe, sharpe


def test_pbo_noise_and_edge():
    rng = np.random.default_rng(0)
    M = rng.normal(0, 0.01, (1000, 20))
    assert 0.3 < pbo_cscv(M)["pbo"] < 0.7
    M[:, 3] += 0.003
    assert pbo_cscv(M)["pbo"] < 0.05


def test_dsr_penalises_multiple_testing():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0012, 0.01, 500)
    srs = [sharpe(rng.normal(0, 0.01, 500)) for _ in range(300)]
    one = deflated_sharpe(r, 1)["dsr"]; many = deflated_sharpe(r, 300, float(np.var(srs)))["dsr"]
    assert many < one and many < 0.5


def test_expected_max_sharpe_monotone():
    assert expected_max_sharpe(10, 0.01) < expected_max_sharpe(1000, 0.01)
    assert expected_max_sharpe(1, 0.01) == 0.0


def test_monte_carlo_known_cases():
    good = monte_carlo_trades(np.array([1.0, 1.0, 1.0, -0.5, 1.0]), 0.01, 50)
    bad = monte_carlo_trades(np.array([-1.0, -1.0, 0.5, -1.0, -1.0]), 0.01, 50)
    assert good["p_loss"] < 0.01 and bad["p_loss"] > 0.99
    assert monte_carlo_trades(np.array([1.0]), 0.01, 10)["p_loss"] == 1.0   # insufficient -> fail-safe
